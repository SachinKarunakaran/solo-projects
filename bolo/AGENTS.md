# AGENTS.md: MCQ Study Companion

## What this project is

A desktop learning companion for practising multiple-choice questions (for example, Scaler Academy practice problems). The user hovers over a question, presses a hotkey, and a small always-on-top overlay coaches them through it: think first, then a timed hint, then the answer with a full explanation.

It replaces the manual loop of copying a question into a chatbot. The goal is **learning through productive struggle**, not getting answers faster.

## Guardrails (do not change without the owner's agreement)

- This is a **study tool for practice questions and assignments where help is allowed**. 
- The **answer is never shown first**. The hint comes before the answer, unless the user explicitly asks for it (hotkey) or locks in a guess.
- There is **one hint**, and it must not reveal the answer. It gives a direction: the approach or pattern in a few words (e.g. sliding window, two pointers, nested loops), then which way to look in this question (what to trace, count or compare). If the options are themselves patterns, it does not name one.
- **API keys come from environment variables only** (optionally loaded from a `.env` file in this folder or a parent folder). Never hard-code keys or commit them.

## How it works

1. **Capture.** Double-tapping `Q` (or the global hotkey `Ctrl+Alt+Q`) grabs a screenshot around the mouse cursor (`mss` + `pynput`). The user points at the question, so the box has a little room above the cursor and most of it below, for the options. With `smart_capture: true` (default in `config.yml`), `question_finder.py` OCRs the monitor under the cursor (Windows OCR via `winrt`), takes the text line nearest the mouse, grows the block up and down until a gap of more than ~2.6 line heights, and crops to it; the OCR text is sent to the LLM alongside the image. If OCR finds no block it falls back to the fixed box. With `show_capture_box: true` in `config.yml`, the captured area is outlined for about 2 seconds after the screenshot is taken (never inside it).
2. **Understand.** The screenshot goes to a vision LLM with a prompt that asks for strict JSON: topic, question, options, hint, `multiple` (true when the screen says more than one answer may be correct, or uses checkboxes), `answers` (every correct option), explanation and why each other option is wrong. The hint and the answer are generated together, so they stay consistent. If a question depends on material the model cannot see (a particular spec, document or codebase), the explanation says so, so the student checks it against that material.
3. **Coach.** A state machine releases content over time:
   `idle → loading → thinking → hint (after 15 s) → answer`
   - `Ctrl+Alt+H` shows the hint early; pressed again, it shows the answer.
   - `Ctrl+Alt+1..4` locks in a guess (A–D), then shows the answer with a correct or incorrect verdict.
   - On a **multiple-answer** question, `Ctrl+Alt+1..4` ticks and unticks options instead, and `Ctrl+Alt+A` checks the ticked set. It is correct only if it matches exactly; otherwise the answer screen lists what was missed and what should not be ticked.
   - Double-tapping `A` (or `Ctrl+Alt+A`) shows the answer directly (or checks the ticked options).
   - Double taps (`QQ`, `AA`) count only if both presses are within `DOUBLE_TAP_SECONDS` (0.4 s) with no other key between, never from a held-down key, and never while Ctrl, Alt or Win is held. The letters still reach the focused app, so in a text box `qq` or `aa` is also typed there.
   - `Ctrl+Alt+X` hides or shows the overlay.
4. **Log.** Every answered question is appended to `study_log.csv` with: time, topic, question, guess, answer, correct, hints_used, seconds. Several options are joined with `+`, e.g. guess `A+C`, answer `A+B+D`. A question you move past without answering (a new `QQ` or `Ctrl+Alt+Q`) is logged with guess `skipped`.
5. **Output.** `config.yml` sets `output: desktop | phone | both`. Phone output sends the same hint ladder to Telegram, in order: the question, the hint, then the answer (never the answer first). `phone` hides the side panel; the hotkeys still work on the PC. `touchbar` (Mac only, `touchbar.py`) shows a minimal version of each stage on the MacBook Touch Bar instead (owner-approved exception to the hint rule, Touch Bar only): the question is only its number (`Q5`), the hint is the right answer(s) plus one wrong option (`A or B`, or `A, C, D (one is wrong)` for multiple answers, in letter order), and `AA` shows `Q5 answer: B`. The model returns `number` and `decoy` for this. The line is one thin line paged with `<` `>` (`touchbar_chars` in `config.yml`, default 40 characters a page including the page tag; raise it if the strip has room), `x` to close, `Ctrl+Option+X` hides it. It uses a private NSTouchBar call via PyObjC, so it can break on a new macOS; if unavailable it falls back to Telegram (or the side panel when Telegram is not set up). Smart capture (Windows OCR) is not available on the Mac, so it uses the fixed box. Phone output needs `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (run `python mcq_companion.py --telegram-setup`); without them it falls back to desktop.

### Hotkeys at a glance

| Keys | What it does |
|---|---|
| `Q` `Q` (double-tap) or `Ctrl+Alt+Q` | Capture the question around the mouse |
| `Ctrl+Alt+H` | Show the hint now; press again for the answer |
| `Ctrl+Alt+1..4` | Guess A–D (single answer) or tick/untick A–D (multiple answers) |
| `A` `A` (double-tap) or `Ctrl+Alt+A` | Show the answer, or check the ticked options |
| `Ctrl+Alt+X` | Hide or show the side panel |
| `Z` `Z` (double-tap) or `Ctrl+Alt+Z` | Send the capture to the claude.ai chat window (Windows and Mac): copies the image, focuses the window titled `chat_window`, pastes it (Ctrl+V / Cmd+V). The reply stays in the chat. On the Mac this uses `osascript` (clipboard PNG, System Events to find and raise the window), so the terminal needs Accessibility permission |

6. **Context.** `study_topic` in `config.yml` names the area being studied (Snowflake, DSA, Python, Oracle, AWS/Azure/GCP, CI/CD...); it is added to every prompt and re-read each capture. Beyond that: The `context/` folder holds the documents (`.txt`, `.md`, `.pdf`) for the user's current topic of study or exam prep; swap them to change topic (not committed to git). All are sent with every capture, as is `context.md`. Details of `context.md`: (next to the script; lines starting with `//` are ignored) holds the user's own background notes: exam and version, answering rules, terms. Its text is appended to the prompt for every capture, re-read each time, The total is capped at 60000 characters. It is sent to the LLM provider, so keep private material out of it.

## Architecture

| Part | Tech | Notes |
|---|---|---|
| Hotkeys | `pynput.keyboard.GlobalHotKeys` + `Listener` | Ctrl+Alt hotkeys and the `QQ`/`AA` double taps (`DoubleTap` class) each run in their own thread; they work while another app has focus |
| Capture | `mss`, `pynput.mouse` | Picks the monitor under the cursor; downscales to at most 1500 px |
| LLM | OpenAI (default), Anthropic, or `claude_cli` | `provider` in `config.yml` (or `PROVIDER`); all return the same JSON shape. `claude_cli` runs `claude -p` (Claude Code, own login, no API key, ~8 s), found via `claude_path`, PATH or the VS Code extension |
| Overlay UI | `tkinter` | Topmost, semi-transparent; must stay on the main thread |
| Side panel | `ctypes` (Win32 `SHAppBarMessage`) | Full-height strip on the main screen edge, registered as an app bar so maximized windows shrink to fit; space is released on hide (`Ctrl+Alt+X`) and on close |
| Concurrency | `threading` + `queue.Queue` | Hotkeys and the LLM worker post events; the UI polls the queue every 100 ms |
| Storage | CSV | `study_log.csv` in the working directory |

All code is currently in `mcq_companion.py`.

## Settings

`config.yml`: `output` (`desktop`, `phone` or `both`), `show_capture_box`, `smart_capture` and `start_at_login` (`true` or `false`). Restart after changing it. `start_at_login` adds or removes Bolo's sign-in entry each time Bolo starts. The entry is named "Bolero" and launches only `mcq_companion.py`, so the system's startup list shows what it is (a bare python entry would not). Windows: a shortcut in your Startup folder (the old registry Run entry is removed; runs with `pythonw.exe`, no console window). Mac: `~/Library/LaunchAgents/com.bolo.studycompanion.plist` pointing at a launcher script `~/Library/Application Support/Bolo/Bolero`. Run Bolo once after changing it. The old name `start_with_windows` still works if `start_at_login` is absent. Platform checks use `IS_WIN` / `IS_MAC` at the top of `mcq_companion.py`.

Top of `mcq_companion.py`:

- `PROVIDER`: `"openai"` or `"anthropic"`
- `OPENAI_MODEL` / `CLAUDE_MODEL`: must be vision-capable
- `BOX_W`, `BOX_H`, `CURSOR_FROM_TOP`: capture area (`CURSOR_FROM_TOP = 0.1`: 10% of the box above the cursor)
- `HINT_AFTER`: seconds of thinking before the hint
- `LOG_FILE`: progress log path
- `DOCK_SIDE`: `"right"` or `"left"` edge of the main screen
- `PANEL_W`: panel width at 100% display scaling
- `DOUBLE_TAP_SECONDS`: how fast the two taps of `QQ` / `AA` must be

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
- Keep the hint short (2–4 lines) and explanations focused (3–5 lines). The overlay is small.
- Prefer small, readable functions over frameworks. This is a personal learning project.
- If the LLM returns invalid JSON or `"found": false`, show a friendly message and return to `idle`. Never crash.

## Roadmap

1. Get the core loop working reliably on Windows (current stage).
2. Use selected text first, with the screenshot as a fallback, when the user has highlighted the question.
3. Add a hotkey to resize the capture box.
4. Add a weak-topics review that reads `study_log.csv` and suggests what to practise.
5. Add a scenario mode: open-ended design, optimization and deployment problems, using the same hint ladder.
6. Later: voice output, a camera or smart-glasses input, and a local model option (Ollama).
