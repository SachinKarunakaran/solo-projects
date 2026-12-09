"use strict";

/*
 * AI Interview Coach: front end.
 *
 * There is no backend yet. With USE_MOCK = true every call is answered by
 * fake replies below: three questions, then a finished state, then a fixed
 * report. Later, set USE_MOCK = false and the same functions call the server.
 *
 * Safety rule: text from the user or the model is only ever shown with
 * textContent, never innerHTML.
 *
 * Mock test words (type one as your answer to see an error banner):
 *   !busy       the model service is busy
 *   !restart    the server restarted and lost the interview
 *   !badreport  the model's report is not valid JSON (shown when you ask for the report)
 */

const USE_MOCK = false;
const MOCK_DELAY_MS = 900;
const TOPIC_MAX = 80;
const DIFFICULTIES = ["Easy", "Medium", "Hard"];

/* ------------------------------------------------------------------ */
/* Errors                                                              */
/* ------------------------------------------------------------------ */

// Each kind of failure has one clear message for the user.
const ERROR_MESSAGES = {
  busy: "The interviewer is busy right now. Your answer is kept. Please wait a moment and press Send again.",
  lost: "This interview was lost because the server restarted. Please start a new interview.",
  bad_report: "We couldn't build your report this time. Please press \"See my report\" to try again.",
  too_long: "The interview reached its question limit, so it has ended. You can see your report now.",
  network: "Can't reach the server. Check your connection and try again.",
  config: "The server isn't set up yet: the AI key is missing or was rejected. Please tell the person running this app.",
  invalid: "Something in the request was not accepted. Please check your input.",
  unknown: "Something went wrong. Please try again.",
};

class ApiError extends Error {
  constructor(kind, detail) {
    super(detail || kind);
    this.kind = kind in ERROR_MESSAGES ? kind : "unknown";
  }
}

/* ------------------------------------------------------------------ */
/* API layer: mock now, real server later                              */
/* ------------------------------------------------------------------ */

const api = USE_MOCK ? createMockApi() : createServerApi();

// Used once USE_MOCK is false. Endpoints are placeholders for the backend.
function createServerApi() {
  async function post(path, body) {
    let response;
    try {
      response = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    } catch {
      throw new ApiError("network");
    }
    let data = null;
    try {
      data = await response.json();
    } catch {
      // Leave data as null: handled below.
    }
    if (!response.ok) {
      throw new ApiError(data && data.error ? data.error : "unknown");
    }
    if (data === null) throw new ApiError("unknown");
    return data;
  }

  return {
    start: (topic, difficulty) => post("/api/start", { topic, difficulty }),
    answer: (interviewId, answer) => post("/api/answer", { interview_id: interviewId, answer }),
    report: (interviewId) => post("/api/report", { interview_id: interviewId }),
  };
}

function createMockApi() {
  const MAX_QUESTIONS = 6; // what the server will enforce
  const MOCK_QUESTIONS = 3; // the mock ends after three questions
  const interviews = new Map();

  const wait = () => new Promise((resolve) => setTimeout(resolve, MOCK_DELAY_MS));

  const questions = [
    (topic) =>
      `Let's begin with ${topic}. In your own words, what is the core idea, and where have you used it?`,
    () =>
      "Next: what is a common mistake people make with this, and how would you avoid it in real code?",
    () =>
      "Last one: you need to make this work for a million items. What changes, and what is the time complexity?",
  ];

  const feedback = ["Strong answer", "Mostly right", "Good start"];

  const reactions = [
    "Clear explanation, and a good concrete example.",
    "Right idea. You could also mention how you'd test for it.",
    "Good thinking about scale. Stating the worst case as well would make it complete.",
  ];

  return {
    async start(topic, difficulty) {
      await wait();
      const id = `mock-${Date.now()}`;
      interviews.set(id, { topic, difficulty, asked: 1 });
      return {
        interview_id: id,
        question_number: 1,
        max_questions: MAX_QUESTIONS,
        done: false,
        message: { feedback: null, text: questions[0](topic) },
      };
    },

    async answer(interviewId, answer) {
      await wait();
      const command = answer.trim().toLowerCase();
      if (command === "!busy") throw new ApiError("busy");
      if (command === "!restart") {
        interviews.delete(interviewId);
        throw new ApiError("lost");
      }

      const interview = interviews.get(interviewId);
      if (!interview) throw new ApiError("lost");
      if (command === "!badreport") interview.badReport = true;

      const index = interview.asked - 1;
      const isLast = interview.asked >= MOCK_QUESTIONS;

      if (isLast) {
        interview.finished = true;
        return {
          question_number: interview.asked,
          max_questions: MAX_QUESTIONS,
          done: true,
          message: {
            feedback: feedback[index],
            text: `${reactions[index]}\n\nThat's the end of the interview. Thank you! Your report is ready.`,
          },
        };
      }

      interview.asked += 1;
      return {
        question_number: interview.asked,
        max_questions: MAX_QUESTIONS,
        done: false,
        message: {
          feedback: feedback[index],
          text: `${reactions[index]}\n\n${questions[interview.asked - 1](interview.topic)}`,
        },
      };
    },

    async report(interviewId) {
      await wait();
      const interview = interviews.get(interviewId);
      if (!interview) throw new ApiError("lost");
      if (interview.badReport) {
        interview.badReport = false; // the next try works
        throw new ApiError("bad_report");
      }
      return {
        score: 74,
        verdict: "Pass",
        summary: "You explained core ideas clearly. A little more depth on performance would push this into the 80s.",
        strengths: [
          "Clear explanation of the core idea, with a real example.",
          "Spotted a common mistake and said how to avoid it.",
          "Thought about how the solution behaves at scale.",
        ],
        improvements: [
          "State time complexity for both the average and the worst case.",
          "Give a short code example when the question invites one.",
          "Say how you would test your solution.",
        ],
        topics_to_revise: ["Big-O worst cases", "Edge cases", "Testing strategies"],
      };
    },
  };
}

/* ------------------------------------------------------------------ */
/* Report checking: never trust the shape of a report                  */
/* ------------------------------------------------------------------ */

function checkReport(data) {
  const isList = (value) => Array.isArray(value) && value.every((item) => typeof item === "string");
  const ok =
    data &&
    Number.isFinite(data.score) &&
    data.score >= 0 &&
    data.score <= 100 &&
    (data.verdict === "Pass" || data.verdict === "Fail") &&
    isList(data.strengths) &&
    isList(data.improvements) &&
    isList(data.topics_to_revise);
  if (!ok) throw new ApiError("bad_report");
  return data;
}

/* ------------------------------------------------------------------ */
/* Page elements and state                                             */
/* ------------------------------------------------------------------ */

const $ = (id) => document.getElementById(id);

const el = {
  banner: $("banner"),
  bannerText: $("banner-text"),
  bannerClose: $("banner-close"),

  screens: {
    setup: $("screen-setup"),
    interview: $("screen-interview"),
    report: $("screen-report"),
  },

  setupForm: $("setup-form"),
  topic: $("topic"),
  startButton: $("start-button"),

  statusQuestion: $("status-question"),
  statusTopic: $("status-topic"),
  progressBar: $("progress-bar"),
  chat: $("chat"),
  answerForm: $("answer-form"),
  answer: $("answer"),
  sendButton: $("send-button"),
  endButton: $("end-button"),
  finished: $("finished"),
  lost: $("lost"),
  lostButton: $("lost-button"),
  reportButton: $("report-button"),

  reportMeta: $("report-meta"),
  reportScore: $("report-score"),
  reportVerdict: $("report-verdict"),
  reportSummary: $("report-summary"),
  reportStrengths: $("report-strengths"),
  reportImprove: $("report-improve"),
  reportRevise: $("report-revise"),
  newButton: $("new-button"),
  harderButton: $("harder-button"),
};

const state = {
  interviewId: null,
  topic: "",
  difficulty: "Medium",
  questionNumber: 0,
  maxQuestions: 6,
  done: false,
  waiting: false,
};

/* ------------------------------------------------------------------ */
/* Small UI helpers                                                    */
/* ------------------------------------------------------------------ */

function showScreen(name) {
  for (const [key, section] of Object.entries(el.screens)) {
    section.hidden = key !== name;
  }
  window.scrollTo(0, 0);
}

function showError(errorOrKind) {
  const kind = typeof errorOrKind === "string" ? errorOrKind : errorOrKind && errorOrKind.kind;
  el.bannerText.textContent = ERROR_MESSAGES[kind] || ERROR_MESSAGES.unknown;
  el.banner.hidden = false;
  if (!(errorOrKind instanceof ApiError) && typeof errorOrKind !== "string") {
    console.error(errorOrKind);
  }
}

function showMessage(text) {
  el.bannerText.textContent = text;
  el.banner.hidden = false;
}

function clearError() {
  el.banner.hidden = true;
  el.bannerText.textContent = "";
}

function difficultyValue() {
  const checked = el.setupForm.querySelector('input[name="difficulty"]:checked');
  return checked ? checked.value : "Medium";
}

function setDifficulty(value) {
  const radio = el.setupForm.querySelector(`input[name="difficulty"][value="${value}"]`);
  if (radio) radio.checked = true;
}

/* ------------------------------------------------------------------ */
/* Chat rendering: textContent only                                    */
/* ------------------------------------------------------------------ */

function addParagraphs(parent, text) {
  const parts = String(text)
    .split(/\n\s*\n/)
    .map((part) => part.trim())
    .filter(Boolean);
  for (const part of parts) {
    const p = document.createElement("p");
    p.textContent = part;
    parent.append(p);
  }
}

function addMessage(role, text, feedbackLabel) {
  const item = document.createElement("li");
  item.className = role === "ai" ? "msg msg-ai" : "msg msg-user";

  const who = document.createElement("span");
  who.className = "who";
  who.textContent = role === "ai" ? "Interviewer" : "You";
  item.append(who);

  if (feedbackLabel) {
    const badge = document.createElement("span");
    badge.className = "feedback";
    badge.textContent = feedbackLabel;
    item.append(badge);
  }

  addParagraphs(item, text);
  el.chat.append(item);
  item.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return item;
}

function addTyping() {
  const item = document.createElement("li");
  item.className = "msg msg-ai msg-typing";
  item.textContent = "Interviewer is thinking…";
  el.chat.append(item);
  item.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return item;
}

function addEndNote(text) {
  const item = document.createElement("li");
  item.className = "msg msg-end";
  item.textContent = text;
  el.chat.append(item);
}

function updateStatus() {
  const n = Math.min(state.questionNumber, state.maxQuestions);
  el.statusQuestion.textContent = state.done
    ? "Interview finished"
    : `Question ${n} of ${state.maxQuestions}`;
  el.statusTopic.textContent = `${state.topic} · ${state.difficulty}`;
  const percent = state.done ? 100 : Math.round((n / state.maxQuestions) * 100);
  el.progressBar.style.width = `${percent}%`;
}

/* Disable inputs while a reply is on its way. */
function setWaiting(waiting) {
  state.waiting = waiting;
  el.sendButton.disabled = waiting;
  el.endButton.disabled = waiting;
  el.reportButton.disabled = waiting;
  el.startButton.disabled = waiting;
  el.answer.readOnly = waiting;
  el.sendButton.textContent = waiting ? "Waiting…" : "Send answer";
}

function setFinished() {
  state.done = true;
  el.answerForm.hidden = true;
  el.finished.hidden = false;
  updateStatus();
  el.reportButton.focus();
}

/* ------------------------------------------------------------------ */
/* Screen 1: Setup                                                     */
/* ------------------------------------------------------------------ */

async function handleStart(event) {
  event.preventDefault();
  if (state.waiting) return;
  clearError();

  const topic = el.topic.value.trim();
  const difficulty = difficultyValue();

  if (topic.length < 1 || topic.length > TOPIC_MAX) {
    showMessage(`Please enter a topic between 1 and ${TOPIC_MAX} characters.`);
    el.topic.focus();
    return;
  }
  if (!DIFFICULTIES.includes(difficulty)) {
    showMessage("Please choose Easy, Medium or Hard.");
    return;
  }

  setWaiting(true);
  el.startButton.textContent = "Starting…";
  try {
    const data = checkReply(await api.start(topic, difficulty));
    resetInterview();
    state.interviewId = data.interview_id;
    state.topic = topic;
    state.difficulty = difficulty;
    state.questionNumber = data.question_number;
    state.maxQuestions = data.max_questions || 6;
    showScreen("interview");
    addMessage("ai", data.message.text, data.message.feedback);
    updateStatus();
    el.answer.focus();
  } catch (error) {
    showError(error);
  } finally {
    setWaiting(false);
    el.startButton.textContent = "Start interview";
  }
}

/* ------------------------------------------------------------------ */
/* Screen 2: Interview                                                 */
/* ------------------------------------------------------------------ */

function resetInterview() {
  state.interviewId = null;
  state.questionNumber = 0;
  state.done = false;
  el.chat.replaceChildren();
  el.answer.value = "";
  el.answerForm.hidden = false;
  el.finished.hidden = true;
  el.lost.hidden = true;
}

async function handleSend(event) {
  event.preventDefault();
  if (state.waiting || state.done) return;
  clearError();

  const answer = el.answer.value.trim();
  if (!answer) {
    showMessage("Please type an answer before sending.");
    el.answer.focus();
    return;
  }

  setWaiting(true);
  const userMessage = addMessage("user", answer);
  const typing = addTyping();
  try {
    const data = checkReply(await api.answer(state.interviewId, answer));
    typing.remove();
    el.answer.value = ""; // only cleared once the answer got through
    state.questionNumber = data.question_number;
    if (data.max_questions) state.maxQuestions = data.max_questions;
    addMessage("ai", data.message.text, data.message.feedback);

    if (data.done) {
      addEndNote("The interview is over.");
      setFinished();
    } else if (state.questionNumber > state.maxQuestions) {
      // The server should never let this happen, but don't loop forever.
      showError("too_long");
      setFinished();
    } else {
      updateStatus();
      el.answer.focus();
    }
  } catch (error) {
    typing.remove();
    userMessage.remove(); // the answer stays in the box to send again
    showError(error);
    if (error.kind === "lost") lockInterview();
  } finally {
    setWaiting(false);
  }
}

/* After the server loses the interview, nothing more can be sent. */
function lockInterview() {
  state.done = true;
  el.answerForm.hidden = true;
  el.finished.hidden = true;
  el.lost.hidden = false;
  addEndNote("This interview can't continue.");
  el.statusQuestion.textContent = "Interview lost";
}

/* Check a chat reply has the shape we expect before showing it. */
function checkReply(data) {
  const ok =
    data &&
    Number.isInteger(data.question_number) &&
    typeof data.done === "boolean" &&
    data.message &&
    typeof data.message.text === "string" &&
    (data.message.feedback == null || typeof data.message.feedback === "string");
  if (!ok) throw new ApiError("unknown");
  return data;
}

function handleEnd() {
  if (state.waiting) return;
  clearError();
  addEndNote("You ended the interview.");
  setFinished();
  loadReport();
}

async function loadReport() {
  if (state.waiting) return;
  clearError();
  setWaiting(true);
  el.reportButton.textContent = "Building your report…";
  try {
    const data = checkReport(await api.report(state.interviewId));
    renderReport(data);
    showScreen("report");
  } catch (error) {
    showError(error);
  } finally {
    setWaiting(false);
    el.reportButton.textContent = "See my report";
  }
}

/* ------------------------------------------------------------------ */
/* Screen 3: Report                                                    */
/* ------------------------------------------------------------------ */

function fillList(list, items) {
  list.replaceChildren();
  for (const text of items) {
    const li = document.createElement("li");
    li.textContent = text;
    list.append(li);
  }
}

function renderReport(report) {
  el.reportMeta.textContent = `${state.topic} · ${state.difficulty} · ${state.questionNumber} question${state.questionNumber === 1 ? "" : "s"}`;
  el.reportScore.textContent = String(Math.round(report.score));
  el.reportVerdict.textContent = report.verdict;
  el.reportVerdict.className = report.verdict === "Pass" ? "verdict verdict-pass" : "verdict verdict-fail";
  el.reportSummary.textContent = typeof report.summary === "string" ? report.summary : "";
  el.reportSummary.hidden = !el.reportSummary.textContent;
  fillList(el.reportStrengths, report.strengths);
  fillList(el.reportImprove, report.improvements);
  fillList(el.reportRevise, report.topics_to_revise);

  const harder = DIFFICULTIES[DIFFICULTIES.indexOf(state.difficulty) + 1];
  el.harderButton.textContent = harder ? "Same topic, harder" : "Same topic again";
}

function goToSetup(topic, difficulty) {
  clearError();
  resetInterview();
  el.topic.value = topic || "";
  setDifficulty(difficulty || "Medium");
  showScreen("setup");
  el.topic.focus();
}

/* ------------------------------------------------------------------ */
/* Wire up events                                                      */
/* ------------------------------------------------------------------ */

el.bannerClose.addEventListener("click", clearError);
el.setupForm.addEventListener("submit", handleStart);
el.answerForm.addEventListener("submit", handleSend);
el.endButton.addEventListener("click", handleEnd);
el.reportButton.addEventListener("click", loadReport);
el.lostButton.addEventListener("click", () => goToSetup(state.topic, state.difficulty));
el.newButton.addEventListener("click", () => goToSetup("", "Medium"));
el.harderButton.addEventListener("click", () => {
  const next = DIFFICULTIES[DIFFICULTIES.indexOf(state.difficulty) + 1] || state.difficulty;
  goToSetup(state.topic, next);
});

el.answer.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    el.answerForm.requestSubmit();
  }
});

if (USE_MOCK) console.info("AI Interview Coach: running with mock replies (USE_MOCK = true).");
