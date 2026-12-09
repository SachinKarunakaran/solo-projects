"""AI Interview Coach: backend.

Run from the backend folder:
    .venv\\Scripts\\python -m uvicorn main:app --reload
then open http://127.0.0.1:8000

Every error reply has the shape {"error": "<kind>"}. The kinds match
ERROR_MESSAGES in frontend/app.js, which turns them into messages for the user.
"""

import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

import llm_service
import prompts

MAX_QUESTIONS = 6  # the server enforces this, whatever the model does
TOPIC_MAX = 80
ANSWER_MAX = 4000
SESSION_TTL_SECONDS = 2 * 60 * 60
MAX_SESSIONS = 500

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

log = logging.getLogger("interview_coach")
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

app = FastAPI(title="AI Interview Coach")


# ---------------------------------------------------------------------------
# Errors: one kind per thing that can go wrong
# ---------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, status: int, kind: str, detail: str = ""):
        super().__init__(detail or kind)
        self.status = status
        self.kind = kind


@app.exception_handler(ApiError)
async def handle_api_error(_: Request, error: ApiError):
    if error.status >= 500:
        log.warning("%s: %s", error.kind, error)
    return JSONResponse({"error": error.kind}, status_code=error.status)


@app.exception_handler(RequestValidationError)
async def handle_bad_request(_: Request, error: RequestValidationError):
    return JSONResponse({"error": "invalid"}, status_code=400)


@app.exception_handler(Exception)
async def handle_unexpected(_: Request, error: Exception):
    log.exception("Unexpected error")
    return JSONResponse({"error": "unknown"}, status_code=500)


def ask_model(messages: list[dict]) -> str:
    """Call the model and turn its failures into errors the user understands."""
    try:
        return llm_service.complete(messages)
    except llm_service.LLMNotConfigured as error:
        raise ApiError(500, "config", str(error)) from error
    except llm_service.LLMBusy as error:
        raise ApiError(503, "busy", str(error)) from error
    except llm_service.LLMFailed as error:
        raise ApiError(502, "unknown", str(error)) from error


# ---------------------------------------------------------------------------
# Sessions: kept in memory, so a server restart loses them
# ---------------------------------------------------------------------------

class Session:
    def __init__(self, topic: str, difficulty: str):
        self.id = secrets.token_urlsafe(16)
        self.topic = topic
        self.difficulty = difficulty
        self.messages: list[dict] = []  # the conversation as the model sees it
        self.transcript: list[tuple[str, str]] = []  # (speaker, text) for the report
        self.question_number = 0
        self.done = False
        self.report: dict | None = None
        self.last_used = time.time()
        self.lock = threading.Lock()  # one request per interview at a time


sessions: dict[str, Session] = {}
sessions_lock = threading.Lock()


def remove_old_sessions() -> None:
    now = time.time()
    with sessions_lock:
        for key in [k for k, s in sessions.items() if now - s.last_used > SESSION_TTL_SECONDS]:
            del sessions[key]
        while len(sessions) >= MAX_SESSIONS:
            oldest = min(sessions.values(), key=lambda s: s.last_used)
            del sessions[oldest.id]


def get_session(interview_id: str) -> Session:
    session = sessions.get(interview_id)
    if session is None:
        raise ApiError(404, "lost")  # unknown id: most likely the server restarted
    session.last_used = time.time()
    return session


class SessionBusy:
    """Hold the session's lock for one request, or answer 'busy' straight away."""

    def __init__(self, session: Session):
        self.session = session

    def __enter__(self):
        if not self.session.lock.acquire(blocking=False):
            raise ApiError(409, "busy")
        return self.session

    def __exit__(self, *exc):
        self.session.lock.release()


# ---------------------------------------------------------------------------
# Reading the model's JSON replies
# ---------------------------------------------------------------------------

def extract_json(text: str):
    """Parse a JSON object from the model, allowing code fences or extra text around it."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found")
    value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("not a JSON object")
    return value


def parse_turn(raw: str) -> dict:
    """Read one interviewer turn. If it isn't JSON, use the reply as plain text."""
    try:
        data = extract_json(raw)
        text = data.get("text")
        feedback = data.get("feedback")
        done = data.get("done") is True
    except (ValueError, json.JSONDecodeError):
        text, feedback, done = raw, None, False

    text = text.strip() if isinstance(text, str) else ""
    if feedback not in prompts.FEEDBACK_LABELS:
        feedback = None
    return {"feedback": feedback, "text": text, "done": done}


def interviewer_turn(messages: list[dict]) -> tuple[dict, str]:
    """Ask the model for the next turn. Retry once if the reply is empty."""
    for _ in range(2):
        raw = ask_model(messages)
        turn = parse_turn(raw)
        if turn["text"]:
            return turn, raw
    raise ApiError(503, "busy", "The model gave an empty reply twice")


def clean_list(value) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("expected a list")
    items = [item.strip()[:300] for item in value if isinstance(item, str) and item.strip()]
    return items[:6]


def parse_report(raw: str) -> dict:
    """Check the report has a score from 0 to 100, a verdict and three lists."""
    data = extract_json(raw)

    score = data.get("score")
    if isinstance(score, str):
        score = float(score.strip())
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 100:
        raise ValueError("score must be a number from 0 to 100")

    verdict = str(data.get("verdict", "")).strip().capitalize()
    if verdict not in ("Pass", "Fail"):
        raise ValueError("verdict must be Pass or Fail")

    summary = data.get("summary")
    return {
        "score": round(score),
        "verdict": verdict,
        "summary": summary.strip()[:500] if isinstance(summary, str) else "",
        "strengths": clean_list(data.get("strengths")),
        "improvements": clean_list(data.get("improvements")),
        "topics_to_revise": clean_list(data.get("topics_to_revise")),
    }


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------

class StartRequest(BaseModel):
    topic: str
    difficulty: Literal["Easy", "Medium", "Hard"]

    @field_validator("topic")
    @classmethod
    def check_topic(cls, value: str) -> str:
        value = " ".join(value.split())
        if not 1 <= len(value) <= TOPIC_MAX:
            raise ValueError(f"topic must be 1 to {TOPIC_MAX} characters")
        return value


class AnswerRequest(BaseModel):
    interview_id: str = Field(max_length=100)
    answer: str

    @field_validator("answer")
    @classmethod
    def check_answer(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= ANSWER_MAX:
            raise ValueError(f"answer must be 1 to {ANSWER_MAX} characters")
        return value


class ReportRequest(BaseModel):
    interview_id: str = Field(max_length=100)


def turn_reply(session: Session, turn: dict) -> dict:
    return {
        "question_number": session.question_number,
        "max_questions": MAX_QUESTIONS,
        "done": session.done,
        "message": {"feedback": turn["feedback"], "text": turn["text"]},
    }


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "llm_configured": llm_service.is_configured(),
        "active_interviews": len(sessions),
    }


@app.post("/api/start")
def start(body: StartRequest):
    remove_old_sessions()
    session = Session(body.topic, body.difficulty)
    messages = [
        {"role": "system", "content": prompts.interviewer_prompt(body.topic, body.difficulty, MAX_QUESTIONS)},
        {"role": "user", "content": prompts.START_MESSAGE},
    ]

    turn, raw = interviewer_turn(messages)

    session.messages = messages + [{"role": "assistant", "content": raw}]
    session.transcript.append(("Interviewer", turn["text"]))
    session.question_number = 1
    turn["feedback"] = None  # nothing to judge yet
    with sessions_lock:
        sessions[session.id] = session
    return {"interview_id": session.id, **turn_reply(session, turn)}


@app.post("/api/answer")
def answer(body: AnswerRequest):
    session = get_session(body.interview_id)
    with SessionBusy(session):
        if session.done:
            raise ApiError(409, "invalid", "The interview is already over")

        is_last = session.question_number >= MAX_QUESTIONS
        user_text = body.answer + ("\n\n" + prompts.LAST_ANSWER_NOTE if is_last else "")
        messages = session.messages + [{"role": "user", "content": user_text}]

        # If this fails (busy, etc.) the session is unchanged, so the user can resend.
        turn, raw = interviewer_turn(messages)

        if is_last and not turn["done"]:
            # The model didn't end the interview: the server does.
            turn["text"] += "\n\nThat's the end of the interview: you've answered all the questions. Your report is ready."
        session.done = turn["done"] or is_last

        session.messages = messages + [{"role": "assistant", "content": raw}]
        session.transcript.append(("Candidate", body.answer))
        session.transcript.append(("Interviewer", turn["text"]))
        if not session.done:
            session.question_number += 1
        return turn_reply(session, turn)


@app.post("/api/report")
def report(body: ReportRequest):
    session = get_session(body.interview_id)
    with SessionBusy(session):
        session.done = True  # asking for the report ends the interview
        if session.report is not None:
            return session.report

        transcript = "\n\n".join(f"{who}: {text}" for who, text in session.transcript)
        messages = [
            {"role": "system", "content": "You grade mock interviews and reply only with JSON."},
            {"role": "user", "content": prompts.report_prompt(session.topic, session.difficulty, transcript)},
        ]

        # The model's report may not be valid JSON: try twice, then tell the user.
        for attempt in (1, 2):
            raw = ask_model(messages)
            try:
                session.report = parse_report(raw)
                return session.report
            except (ValueError, json.JSONDecodeError) as error:
                log.warning("Report attempt %d was not valid: %s", attempt, error)
        raise ApiError(502, "bad_report")


# The page itself, served from the same address so /api/... calls just work.
# Mounted last so the API routes above take priority.
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
