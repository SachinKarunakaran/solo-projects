# AGENTS.md: MCQ Study Companion

## What this project is

A desktop learning companion for practising multiple-choice questions (for example, Scaler Academy practice problems). The user hovers over a question, presses a hotkey, and a small always-on-top overlay coaches them through it: think first, then timed hints, then the answer with a full explanation.

It replaces the manual loop of copying a question into a chatbot. The goal is **learning through productive struggle**, not getting answers faster.

## Guardrails (do not change without the owner's agreement)

- This is a **study tool for practice questions and assignments where help is allowed**. 
- The **answer is never shown first**. Hints come before the answer, unless the user explicitly asks for it (hotkey) or locks in a guess.
- Hints must not reveal the answer. Hint 1 names the concept; Hint 2 helps rule out options.
- **API keys come from environment variables only** (optionally loaded from a `.env` file in this folder or a parent folder). Never hard-code keys or commit them.

## How it works

1. **Capture.** The global hotkey `Ctrl+Alt+Q` grabs a screenshot centred on the mouse cursor (`mss` + `pynput`). The box is wider than it is tall and sits slightly below the cursor.
2. **Understand.** The screenshot goes to a vision LLM with a prompt that asks for strict JSON: topic, question, options, hint1, hint2, answer, explanation and why each other option is wrong. All three levels are generated together, so the hints stay consistent.
3. **Coach.** A state machine releases content over time:
   `idle → loading → thinking → hint1 (after 10 s) → hint2 (after 20 s) → answer`
   - `Ctrl+Alt+H` moves to the next stage early.
   - `Ctrl+Alt+1..4` locks in a guess (A–D), then shows the answer with a correct or incorrect verdict.
   - `Ctrl+Alt+A` shows the answer directly.
   - `Ctrl+Alt+X` hides or shows the overlay.
4. **Log.** Every answered question is appended to `study_log.csv` with: time, topic, question, guess, answer, correct, hints_used, seconds. A question you move past without answering (a new `Ctrl+Alt+Q`) is logged with guess `skipped`.
5. **Output.** `config.yml` sets `output: desktop | phone | both`. Phone output sends the same hint ladder to Telegram, in order: the question, hint 1, hint 2, then the answer (never the answer first). `phone` hides the side panel; the hotkeys still work on the PC. Phone output needs `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (run `python mcq_companion.py --telegram-setup`); without them it falls back to desktop.

## Architecture

| Part | Tech | Notes |
|---|---|---|
| Hotkeys | `pynput.keyboard.GlobalHotKeys` | Runs in its own thread; works while another app has focus |
| Capture | `mss`, `pynput.mouse` | Picks the monitor under the cursor; downscales to at most 1500 px |
| LLM | OpenAI (default) or Anthropic | `PROVIDER` setting; both return the same JSON shape |
| Overlay UI | `tkinter` | Topmost, semi-transparent; must stay on the main thread |
| Side panel | `ctypes` (Win32 `SHAppBarMessage`) | Full-height strip on the main screen edge, registered as an app bar so maximized windows shrink to fit; space is released on hide (`Ctrl+Alt+X`) and on close |
| Concurrency | `threading` + `queue.Queue` | Hotkeys and the LLM worker post events; the UI polls the queue every 100 ms |
| Storage | CSV | `study_log.csv` in the working directory |

All code is currently in `mcq_companion.py`.

## Settings

`config.yml`: `output` (`desktop`, `phone` or `both`). Restart after changing it.

Top of `mcq_companion.py`:

- `PROVIDER`: `"openai"` or `"anthropic"`
- `OPENAI_MODEL` / `CLAUDE_MODEL`: must be vision-capable
- `BOX_W`, `BOX_H`, `CURSOR_FROM_TOP`: capture area
- `HINT1_AFTER`, `HINT2_AFTER`: seconds before each hint
- `LOG_FILE`: progress log path
- `DOCK_SIDE`: `"right"` or `"left"` edge of the main screen
- `PANEL_W`: panel width at 100% display scaling

## Running

```bash
python -m venv .venv
.venv\Scripts\activate            # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt     # uncomment anthropic in it if PROVIDER = "anthropic"
# put OPENAI_API_KEY=sk-... in a .env file here or in any parent folder,
# or set it in the shell (set OPENAI_API_KEY=sk-... / export OPENAI_API_KEY=sk-...)
python mcq_companion.py
```

On macOS, grant the terminal **Accessibility** and **Screen Recording** permissions. The hotkeys use Ctrl+Option.

## Conventions for contributors and agents

- Keep the UI on the main thread. Any slow work (capture, LLM calls) runs in a worker thread and reports back through the event queue.
- New input sources (selected text, a browser extension, a camera) should end in the same JSON shape, so the state machine and UI need no changes. This is the adapter pattern.
- Keep hints short (2–3 lines) and explanations focused (3–5 lines). The overlay is small.
- Prefer small, readable functions over frameworks. This is a personal learning project.
- If the LLM returns invalid JSON or `"found": false`, show a friendly message and return to `idle`. Never crash.

## Roadmap

1. Get the core loop working reliably on Windows (current stage).
2. Use selected text first, with the screenshot as a fallback, when the user has highlighted the question.
3. Add a hotkey to resize the capture box.
4. Add a weak-topics review that reads `study_log.csv` and suggests what to practise.
5. Add a scenario mode: open-ended design, optimization and deployment problems, using the same hint ladder.
6. Later: voice output, a camera or smart-glasses input, and a local model option (Ollama).
