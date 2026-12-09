# AI Interview Coach: spec
Product: A candidate picks a topic and a difficulty. An AI interviewer asks
questions one at a time and reacts to each answer. At the end the candidate sees
a report.
Users: students preparing for technical interviews.
Screens:
1. Setup: a topic box and an Easy, Medium or Hard choice.
2. Interview: a chat, and a status line showing the question number.
3. Report: a score out of 100, a Pass or Fail verdict, strengths, things to
improve, and topics to revise.

How the AI is used:
- Start: given the topic and difficulty, ask the first question.
- Each answer: say briefly how strong it was, then probe or ask the next
question.
- End: write a report as JSON.
Rules:
- The topic is 1 to 80 characters. The difficulty is Easy, Medium or Hard.
- An interview has at most 6 questions, and the server enforces it.
- The report always has a score from 0 to 100, a verdict, and three lists.
- The API key never reaches the browser or the repository.
- Text from users and from the model is shown as text, never as HTML.
What can go wrong, and what the user sees:
- The model's report is not valid JSON.
- The model never ends the interview.
- The model service is busy.
- The server restarts in the middle of an interview.
Done when: a full interview works in the browser from setup to report, and each
thing that can go wrong shows a clear message instead of breaking.