"""
MCQ Study Companion
-------------------
A learning overlay for practice questions. Hover over a question, press the
capture hotkey, and a small always-on-top window gives you hints first and
the answer only when you ask for it (or after you lock in a guess).

Hotkeys (Ctrl+Alt on Windows/Linux, Ctrl+Option on Mac):
    Q Q          (double-tap) capture the question around the mouse; Ctrl+Alt+Q also works
    A A          (double-tap) show the answer / check your ticks; Ctrl+Alt+A also works
    Ctrl+Alt+Q   capture the question around the mouse
    Ctrl+Alt+H   show the hint now (press again for the answer)
    Ctrl+Alt+1-4 lock in your guess (A-D), then see the answer
                 (multiple-answer questions: tick/untick options, then Ctrl+Alt+A)
    Ctrl+Alt+A   show the answer and explanation (or check your ticked options)
    Ctrl+Alt+X   hide / show the overlay
    Z Z          (double-tap) or Ctrl+Alt+Z: send the capture to the claude.ai chat
                 window (paste there) instead of the API; the reply stays in the chat

Setup (OpenAI, the default):
    pip install openai mss pillow pynput
    set OPENAI_API_KEY=sk-...         (Windows)
    export OPENAI_API_KEY=sk-...      (Mac/Linux)
    python mcq_companion.py

To use Claude instead: pip install anthropic, set ANTHROPIC_API_KEY,
and change PROVIDER below to "anthropic".

Use it for practice and learning, not for graded or proctored tests.
"""

import base64
import csv
import io
import json
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
import urllib.parse
import urllib.request
from datetime import datetime

import mss
import question_finder
import touchbar
from PIL import Image
from pynput import keyboard, mouse

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

# ---------------- settings ----------------
PROVIDER = "openai"                 # "openai", "anthropic" or "claude_cli" (config.yml `provider` overrides)
CLAUDE_CLI_MODEL = "claude-sonnet-5-5"   # model for claude_cli (config.yml `claude_cli_model` overrides)
OPENAI_MODEL = "gpt-4o-mini"        # any vision-capable OpenAI model works
CLAUDE_MODEL = "claude-sonnet-5-5"
BOX_W, BOX_H = 1200, 800      # capture area around the mouse (pixels)
CURSOR_FROM_TOP = 0.1         # point at the question: a little room above, most of the box below for the options
HINT_AFTER = 15               # seconds of thinking before the hint
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "study_log.csv")
DOCK_SIDE = "right"           # side panel position on the main screen: "right" or "left"
PANEL_W = 440                 # panel width at 100% display scaling (grows with scaling)
DOUBLE_TAP_SECONDS = 0.4      # QQ / AA: both taps within this time, no other key between

PROMPT = """You are a patient tutor helping a student practise multiple-choice questions.
The image is a screenshot around the student's mouse. Find the ONE multiple-choice
question in it, together with any code, table, chart or passage it refers to (read it
carefully: the answer depends on it). Ignore menus, tabs, notifications, timers and other text.

Reply with JSON only, no other text, in exactly this shape:
{
  "found": true,
  "topic": "short topic name",
  "number": "the question number shown on screen, such as 5 or 12 (digits only; empty string if none is visible)",
  "question": "the question in one line",
  "context": "everything the question refers to, copied exactly: code, a table, chart values, a passage or a diagram's labels. Keep line breaks and indentation. Empty string if the question stands alone.",
  "options": [{"label": "A", "text": "..."}, {"label": "B", "text": "..."}],
  "hint": "2-3 lines giving a DIRECTION, the way to approach this question, not its answer. Start with the approach or pattern in a few words (for code: e.g. sliding window, two pointers, prefix sum, recursion, nested loops; for other questions: the rule, formula or concept to apply), then say which way to look, such as what to trace, count, compute or compare in THIS question. Never state, point to or strongly imply the correct option. If the options themselves are approaches or patterns, do not name one: describe how to decide between them instead.",
  "multiple": false,
  "answers": ["A"],
  "decoy": "B",
  "explanation": "3-5 lines: why the correct option(s) are right. When the question uses code or data, show the working with the actual values or lines from it.",
  "why_others_wrong": {"B": "one line", "C": "one line"}
}
"decoy" is ONE option that is NOT correct but is the most tempting wrong choice.
Label options A, B, C, D in the order shown, even if the screen uses 1-4 or none.
Set "multiple" to true if the screen says more than one answer may be correct, or the
options are checkboxes; otherwise false.
"answers" lists EVERY correct option. Judge each option on its own: in a multiple-answer
question any number of options, even all of them, can be correct. A single-answer question
has exactly one. "why_others_wrong" covers only the options that are NOT correct.
The hint must not reveal which options, or how many, are correct.
If the question is about specific material you cannot see (a particular spec, document or
codebase), answer from what is visible and general knowledge, and say in the explanation
that the student should check it against that material.
Use ONLY the options actually visible in the image: never invent, guess or complete options.
If the question is visible but its options are not (cut off or missing), reply {"found": false}.
If no multiple-choice question is visible, reply {"found": false}."""

# ---------------- capture ----------------
def capture_around_mouse(smart: bool = False) -> tuple[Image.Image, dict, str]:
    """Screenshot the question around the mouse. Returns the image, the box
    (left, top, width, height in screen pixels) so it can be outlined, and the
    OCR text ("" when the fixed box was used).

    smart=True reads the screen with OCR and crops to the question block under
    the mouse; if that fails, the fixed BOX_W x BOX_H box is used instead."""
    x, y = mouse.Controller().position
    with mss.mss() as sct:
        # pick the monitor the cursor is on
        mon = next(
            (m for m in sct.monitors[1:]
             if m["left"] <= x < m["left"] + m["width"]
             and m["top"] <= y < m["top"] + m["height"]),
            sct.monitors[1],
        )
        if smart:
            try:
                found = question_finder.find_question_block(sct, mon, int(x), int(y))
            except Exception as e:
                print(f"Smart capture failed ({e}): using the fixed box.")
                found = None
            if found:
                img, box, text = found
                img.thumbnail((1500, 1500))
                return img, box, text
            print("Smart capture found no question block: using the fixed box.")
        w, h = min(BOX_W, mon["width"]), min(BOX_H, mon["height"])
        left = int(x - w / 2)
        top = int(y - h * CURSOR_FROM_TOP)
        left = max(mon["left"], min(left, mon["left"] + mon["width"] - w))
        top = max(mon["top"], min(top, mon["top"] + mon["height"] - h))
        box = {"left": left, "top": top, "width": w, "height": h}
        shot = sct.grab(box)
        img = Image.frombytes("RGB", shot.size, shot.rgb)
    img.thumbnail((1500, 1500))  # keeps cost down on high-res screens
    return img, box, ""


# ---------------- LLM ----------------
def _to_b64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.standard_b64encode(buf.getvalue()).decode()


def _parse_json(text: str) -> dict:
    text = text.strip()
    return json.loads(text[text.find("{"): text.rfind("}") + 1])


def _answer_labels(value) -> list[str]:
    """Turn ["A", "C"], "A, C", "A" or "a and c" into ["A", "C"]."""
    if isinstance(value, str):
        value = re.findall(r"\b[A-Za-z]\b", value)
    if not isinstance(value, list):
        return []
    return [str(v).strip().upper()[:1] for v in value if str(v).strip()]


def normalize(data) -> dict | None:
    """Turn whatever the LLM returned into the exact shape the UI expects.
    Returns None if there is no usable question, so the UI never crashes on
    a missing or oddly typed field."""
    if not isinstance(data, dict) or not data.get("found"):
        return None
    text = lambda k: str(data.get(k) or "").strip()
    options = [
        {"label": str(o.get("label") or "?").strip(), "text": str(o.get("text") or "").strip()}
        for o in (data.get("options") or []) if isinstance(o, dict)
    ]
    labels = {o["label"] for o in options}
    answers = _answer_labels(data.get("answers")) or _answer_labels(data.get("answer"))
    answers = sorted({a for a in answers if not labels or a in labels})
    why = data.get("why_others_wrong")
    decoy = (_answer_labels(data.get("decoy")) or [""])[0]
    if decoy in answers or (labels and decoy not in labels):   # unusable: take the first wrong option
        decoy = next((o["label"] for o in options if o["label"] not in answers), "")
    clean = {
        "topic": text("topic"),
        "question": text("question"),
        "context": text("context"),
        "options": options,
        "hint": text("hint") or "(no hint available)",
        "number": re.sub(r"\D", "", text("number"))[:4],     # digits only, "" if not shown
        "decoy": decoy,
        "answers": answers,                    # every correct option, e.g. ["A", "B", "D"]
        "answer": "+".join(answers),            # the same as one string: "A+B+D" (or "A")
        "multiple": data.get("multiple") is True or len(answers) > 1,
        "explanation": text("explanation"),
        "why_others_wrong": ({str(k): str(v) for k, v in why.items() if str(k) not in answers}
                             if isinstance(why, dict) else {}),
    }
    if not clean["question"] or not clean["answer"]:
        return None
    return clean


def find_claude_cli() -> str:
    """Path of the Claude Code program: `claude_path` in config.yml, else `claude` on
    PATH, else the copy inside the newest VS Code Claude Code extension."""
    import glob
    import shutil
    path = load_text("claude_path", "")
    if path:
        if not os.path.isfile(path):
            raise RuntimeError(f"claude_path in config.yml does not exist: {path}")
        return path
    path = shutil.which("claude")
    if path:
        return path
    pattern = os.path.join(os.path.expanduser("~"), ".vscode", "extensions",
                           "anthropic.claude-code-*", "resources", "native-binary", "claude*")
    for p in sorted(glob.glob(pattern), reverse=True):
        if os.path.isfile(p):
            return p
    # a program started from the Dock or at login often has a short PATH: try the usual places
    home = os.path.expanduser("~")
    for p in (os.path.join(home, ".local", "bin", "claude"),
              os.path.join(home, ".claude", "local", "claude"),
              "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        if os.path.isfile(p):
            return p
    raise RuntimeError("Claude Code was not found. Install it, or set claude_path in config.yml.")


def ask_claude_cli(img: Image.Image, prompt: str) -> dict:
    """Ask through the Claude Code CLI (`claude -p`): runs on your Claude login, no API key."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory(prefix="bolo_") as folder:
        path = os.path.join(folder, "question.png")
        img.save(path)
        full = (f"Read the image file {path} (it is a screenshot) and follow these instructions.\n\n"
                + prompt)
        try:
            run = subprocess.run(
                [find_claude_cli(), "-p", "--allowedTools", "Read", "--model", CLAUDE_CLI_MODEL],
                input=full, capture_output=True, text=True, encoding="utf-8",
                cwd=folder, timeout=120,
                creationflags=0x08000000 if IS_WIN else 0)   # no console window
        except subprocess.TimeoutExpired:
            raise RuntimeError("Claude Code took too long (over 2 minutes).")
    if run.returncode != 0:
        raise RuntimeError("Claude Code failed: " + (run.stderr or run.stdout).strip()[:300])
    return _parse_json(run.stdout)


HERE = os.path.dirname(os.path.abspath(__file__))
CONTEXT_FILE = os.path.join(HERE, "context.md")      # short notes of your own
CONTEXT_DIR = os.path.join(HERE, "context")          # your current study material
CONTEXT_MAX_CHARS = 60000                            # total sent with every question
_doc_cache: dict = {}                                # path -> (modified time, text)


def _read_document(path: str) -> str:
    """Text of one study document: .txt, .md or .pdf (PDF needs: pip install pypdf)."""
    mtime = os.path.getmtime(path)
    if path in _doc_cache and _doc_cache[path][0] == mtime:
        return _doc_cache[path][1]
    ext = os.path.splitext(path)[1].lower()
    text = ""
    try:
        if ext in (".txt", ".md"):
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        elif ext == ".pdf":
            try:
                from pypdf import PdfReader
            except ImportError:
                print(f"context: {os.path.basename(path)} skipped, run: pip install pypdf")
            else:
                text = "\n".join((page.extract_text() or "") for page in PdfReader(path).pages)
        else:
            print(f"context: {os.path.basename(path)} skipped (only .txt, .md and .pdf are read).")
    except Exception as e:
        print(f"context: could not read {os.path.basename(path)} ({e}).")
    _doc_cache[path] = (mtime, text.strip())
    return _doc_cache[path][1]


def load_context() -> str:
    """Background for the questions: your notes in context.md (lines starting with // are
    comments) plus every document in the context/ folder, your current topic of study.
    Read again on every capture (documents only when changed), so you can swap them while
    Bolo runs. Empty when there is nothing. Total length is capped; the rest is dropped."""
    parts = []
    try:
        with open(CONTEXT_FILE, encoding="utf-8") as f:
            notes = "\n".join(ln.rstrip() for ln in f if not ln.lstrip().startswith("//")).strip()
        if notes:
            parts.append("NOTES:\n" + notes)
    except OSError:
        pass
    if os.path.isdir(CONTEXT_DIR):
        for name in sorted(os.listdir(CONTEXT_DIR)):
            path = os.path.join(CONTEXT_DIR, name)
            if name.startswith((".", "README")) or not os.path.isfile(path):
                continue
            text = _read_document(path)
            if text:
                parts.append(f"DOCUMENT {name}:\n{text}")
    text = "\n\n".join(parts)
    if len(text) > CONTEXT_MAX_CHARS:
        print(f"context: {len(text)} characters is too much: only the first {CONTEXT_MAX_CHARS} "
              "are used. Use fewer or shorter documents.")
        text = text[:CONTEXT_MAX_CHARS]
    return text


def ask_llm(img: Image.Image, ocr_text: str = "") -> dict:
    prompt = PROMPT
    topic = load_text("study_topic", "")        # read each time: change it without a restart
    if topic:
        prompt += (f"\n\nThe student is currently studying or sitting an exam in: {topic}. "
                   "Read the question in that area: use that product's, language's or cloud's own "
                   "terms, syntax, version and documentation, not another vendor's.")
    context = load_context()
    if context:
        prompt += ("\n\nBackground the student gave you about these questions (the exam, course, "
                   "product version, terms, rules). Use it to understand what a question is asking "
                   "and to choose the answer, and prefer it over general knowledge where they differ:\n"
                   + context)
    if ocr_text:
        prompt += ("\n\nThe image is already cropped to the question. Text read from it by OCR "
                   "(may contain mistakes, trust the image where they differ):\n" + ocr_text)
    if PROVIDER == "claude_cli":
        return ask_claude_cli(img, prompt)
    b64 = _to_b64(img)
    if PROVIDER == "openai":
        from openai import OpenAI
        client = OpenAI()  # reads OPENAI_API_KEY
        resp = client.chat.completions.create(
            model=OPENAI_MODEL,
            max_tokens=1500,
            response_format={"type": "json_object"},
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"}},
                ],
            }],
        )
        return _parse_json(resp.choices[0].message.content)

    import anthropic
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
    msg = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=1500,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image",
                 "source": {"type": "base64", "media_type": "image/png", "data": b64}},
                {"type": "text", "text": prompt},
            ],
        }],
    )
    return _parse_json("".join(b.text for b in msg.content if b.type == "text"))


# ---------------- Telegram (optional) ----------------
# Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env to get each answered
# question on your phone. Run `python mcq_companion.py --telegram-setup` to
# find your chat id. Without both values, nothing is sent.
def _telegram(method: str, params: dict | None = None) -> dict:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    data = urllib.parse.urlencode(params).encode() if params else None
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}",
                                data, timeout=15) as r:
        return json.load(r)


def telegram_ready() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


_outbox = queue.Queue()


def _telegram_sender():
    while True:
        text = _outbox.get()
        try:
            _telegram("sendMessage", {"chat_id": os.environ["TELEGRAM_CHAT_ID"],
                                      "text": text[:4000]})   # Telegram limit is 4096
        except Exception as e:
            print("Telegram send failed:", e)
        finally:
            _outbox.task_done()


def telegram_flush(timeout: float = 5):
    """Wait (briefly) for queued messages to go out before the program exits."""
    end = time.time() + timeout
    while _outbox.unfinished_tasks and time.time() < end:
        time.sleep(0.1)


def telegram_send(text: str):
    """Queue text for your Telegram chat. One background sender keeps messages
    in order (the question, then the hint, then the answer). Never blocks the UI."""
    if not telegram_ready():
        return
    if not getattr(telegram_send, "started", False):
        threading.Thread(target=_telegram_sender, daemon=True).start()
        telegram_send.started = True
    _outbox.put(text)


# ---------------- config.yml ----------------
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yml")
OUTPUTS = ("desktop", "phone", "both", "touchbar")


def load_output() -> str:
    """Read `output` from config.yml: desktop, phone, both or touchbar. Falls back
    to desktop if the file, the setting, Telegram or the Touch Bar is missing."""
    output = "desktop"
    try:
        import yaml
        with open(CONFIG_FILE, encoding="utf-8") as f:
            output = str((yaml.safe_load(f) or {}).get("output", "desktop")).strip().lower()
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"Could not read config.yml ({e}): using desktop.")
    if output not in OUTPUTS:
        print(f"config.yml: output must be one of {', '.join(OUTPUTS)}, got '{output}': using desktop.")
        output = "desktop"
    if output in ("phone", "both") and not telegram_ready():
        print("config.yml asks for phone output, but Telegram is not set up "
              "(run --telegram-setup): using desktop.")
        output = "desktop"
    if output == "touchbar":
        bar = touchbar.TouchBar()
        if not bar.available:
            output = "phone" if telegram_ready() else "desktop"
            print(f"config.yml asks for touchbar output, but: {bar.reason} Using {output}.")
    print(f"Output: {output}")
    return output


def load_flag(name: str, label: str) -> bool:
    """Read a true/false setting from config.yml. Off if missing or invalid."""
    try:
        import yaml
        with open(CONFIG_FILE, encoding="utf-8") as f:
            value = (yaml.safe_load(f) or {}).get(name, False)
    except FileNotFoundError:
        return False
    except Exception as e:
        print(f"Could not read config.yml ({e}): {label} off.")
        return False
    if not isinstance(value, bool):
        print(f"config.yml: {name} must be true or false, got '{value}': using false.")
        return False
    print(f"{label}: {'on' if value else 'off'}")
    return value


def load_login_flag() -> bool:
    """`start_at_login` in config.yml; the old name `start_with_windows` still works."""
    try:
        import yaml
        with open(CONFIG_FILE, encoding="utf-8") as f:
            has_new = "start_at_login" in (yaml.safe_load(f) or {})
    except Exception:
        has_new = True      # load_flag reports any problem with the file
    if has_new:
        return load_flag("start_at_login", "Start at login")
    return load_flag("start_with_windows", "Start at login (old name start_with_windows)")


def load_touchbar_chars() -> int:
    """`touchbar_chars` in config.yml: characters per Touch Bar page (default 40)."""
    value = load_text("touchbar_chars", str(touchbar.PAGE_CHARS))
    try:
        return max(15, min(int(value), 200))
    except ValueError:
        print(f"config.yml: touchbar_chars must be a number, got '{value}': using {touchbar.PAGE_CHARS}.")
        return touchbar.PAGE_CHARS


def load_text(name: str, default: str) -> str:
    """Read a text setting from config.yml, or the default if missing."""
    try:
        import yaml
        with open(CONFIG_FILE, encoding="utf-8") as f:
            value = (yaml.safe_load(f) or {}).get(name, default)
    except Exception:
        return default
    return default if value is None else str(value).strip()


# ---------------- claude.ai chat (ZZ) ----------------
def _osascript(script: str, *args: str, timeout: float = 10) -> str:
    """Run AppleScript (Mac). Arguments reach the script as `argv`, never inside its text."""
    import subprocess
    run = subprocess.run(["osascript", "-e", script, *args],
                         capture_output=True, text=True, timeout=timeout)
    if run.returncode != 0:
        raise RuntimeError("AppleScript failed: " + (run.stderr or run.stdout).strip()[:300])
    return run.stdout.strip()


def copy_image_to_clipboard(img: Image.Image):
    """Put the image on the clipboard, so a paste puts it into a chat."""
    if IS_MAC:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="bolo_") as folder:
            path = os.path.join(folder, "capture.png")
            img.convert("RGB").save(path)
            _osascript("on run argv\n"
                       "set the clipboard to (read (POSIX file (item 1 of argv)) as «class PNGf»)\n"
                       "end run", path)
        return
    import ctypes
    from ctypes import wintypes
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="BMP")
    dib = buf.getvalue()[14:]            # a clipboard DIB is a BMP without its file header
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    k32.GlobalAlloc.restype = wintypes.HANDLE
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [wintypes.HANDLE]
    k32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    handle = k32.GlobalAlloc(0x0042, len(dib))      # GMEM_MOVEABLE | GMEM_ZEROINIT
    ptr = k32.GlobalLock(handle)
    ctypes.memmove(ptr, dib, len(dib))
    k32.GlobalUnlock(handle)
    for _ in range(20):                  # another app may hold the clipboard for a moment
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("could not open the clipboard")
    try:
        u32.EmptyClipboard()
        if not u32.SetClipboardData(8, handle):     # CF_DIB
            raise RuntimeError("could not copy the image to the clipboard")
    finally:
        u32.CloseClipboard()


def focus_window(title_part: str) -> bool:
    """Bring the first visible window whose title contains title_part to the front.
    Code editors that merely mention it in their title are skipped."""
    if IS_MAC:
        # needs the Accessibility permission (System Events reads window titles)
        script = (
            'on run argv\n'
            'set wanted to item 1 of argv\n'
            'tell application "System Events"\n'
            '  repeat with p in (every process whose background only is false)\n'
            '    try\n'
            '      repeat with w in (every window of p)\n'
            '        set t to name of w\n'
            '        if t contains wanted and t does not contain "Visual Studio Code" '
            'and t does not contain "bolo" then\n'
            '          try\n'
            '            set value of attribute "AXMinimized" of w to false\n'
            '          end try\n'
            '          set frontmost of p to true\n'
            '          perform action "AXRaise" of w\n'
            '          return "ok"\n'
            '        end if\n'
            '      end repeat\n'
            '    end try\n'
            '  end repeat\n'
            'end tell\n'
            'return "none"\n'
            'end run')
        return _osascript(script, title_part) == "ok"
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    found = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def check(hwnd, _):
        if u32.IsWindowVisible(hwnd):
            n = u32.GetWindowTextLengthW(hwnd)
            if n:
                b = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, b, n + 1)
                t = b.value.lower()
                if title_part.lower() in t and "visual studio code" not in t and "bolo" not in t:
                    found.append(hwnd)
                    return False
        return True

    u32.EnumWindows(proc_type(check), 0)
    if not found:
        return False
    hwnd = found[0]
    if u32.IsIconic(hwnd):
        u32.ShowWindow(hwnd, 9)          # SW_RESTORE
    # Windows only lets the foreground app hand over focus: borrow its input thread.
    k32 = ctypes.windll.kernel32
    fore = u32.GetForegroundWindow()
    fore_thread = u32.GetWindowThreadProcessId(fore, None)
    this_thread = k32.GetCurrentThreadId()
    attached = bool(fore_thread) and fore_thread != this_thread \
        and u32.AttachThreadInput(this_thread, fore_thread, True)
    try:
        u32.keybd_event(0x12, 0, 0, 0)   # a tap of Alt also unlocks SetForegroundWindow
        u32.keybd_event(0x12, 0, 2, 0)
        u32.BringWindowToTop(hwnd)
        u32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            u32.AttachThreadInput(this_thread, fore_thread, False)
    for _ in range(10):                  # confirm it really came to the front
        if u32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.05)
    return False


def send_to_chat(img: Image.Image, window: str, prompt: str, send: bool, delay: float):
    """ZZ: copy the screenshot, focus the claude.ai window, paste it (and a short
    prompt, and Enter when send is true). The reply stays in the chat."""
    if not (IS_WIN or IS_MAC):
        raise RuntimeError("ZZ (claude.ai chat) only works on Windows and Mac.")
    copy_image_to_clipboard(img)
    if not focus_window(window):
        raise RuntimeError(f"Could not bring a window with '{window}' in its title to the front. "
                           "Is claude.ai open in its own window? (The screenshot is on the "
                           "clipboard: paste it with " + ("Cmd+V" if IS_MAC else "Ctrl+V") + ".)")
    time.sleep(delay)
    kb = keyboard.Controller()
    with kb.pressed(keyboard.Key.cmd if IS_MAC else keyboard.Key.ctrl):   # paste
        kb.press("v")
        kb.release("v")
    time.sleep(1.0)                      # let the chat attach the image
    if prompt:
        kb.type(prompt)
        time.sleep(0.2)
    if send:
        kb.press(keyboard.Key.enter)
        kb.release(keyboard.Key.enter)


STARTUP_NAME = "Bolero"    # the name the system's startup list shows


def apply_autostart(enabled: bool):
    """Make Bolo start when you sign in (or stop doing so), to match
    `start_at_login` in config.yml. The entry is named "Bolero" and
    launches only this script, so the startup list shows what it is (a bare
    python entry would not). No admin rights; only Bolo's own entry is touched.
    Windows: a shortcut in your Startup folder. Mac: a LaunchAgent plus a small
    launcher script named "Bolero"."""
    script = os.path.abspath(__file__)
    if IS_MAC:
        import plistlib
        agents = os.path.expanduser("~/Library/LaunchAgents")
        plist = os.path.join(agents, "com.bolo.studycompanion.plist")
        folder = os.path.expanduser("~/Library/Application Support/Bolo")
        launcher = os.path.join(folder, STARTUP_NAME)
        old_launcher = os.path.join(folder, "Bolo Study Companion")   # earlier name
        if os.path.exists(old_launcher):
            os.remove(old_launcher)
        try:
            if enabled:
                os.makedirs(agents, exist_ok=True)
                os.makedirs(folder, exist_ok=True)
                with open(launcher, "w", encoding="utf-8") as f:
                    f.write(f'#!/bin/sh\ncd "$(dirname "{script}")" || exit 1\n'
                            f'exec "{sys.executable}" "{script}"\n')
                os.chmod(launcher, 0o755)
                with open(plist, "wb") as f:
                    plistlib.dump({"Label": "com.bolo.studycompanion",
                                   "ProgramArguments": [launcher],
                                   "RunAtLoad": True}, f)
            else:
                for path in (plist, launcher):
                    if os.path.exists(path):
                        os.remove(path)
        except OSError as e:
            print(f"Could not update the Mac login entry: {e}")
        return
    if not IS_WIN:
        if enabled:
            print("start_at_login only works on Windows and Mac: ignored.")
        return
    import subprocess
    import winreg
    # an older Bolo used a registry Run entry, which the startup list shows only as "python": remove it
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, "BoloStudyCompanion")
    except OSError:
        pass
    startup = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu",
                           "Programs", "Startup")
    link = os.path.join(startup, STARTUP_NAME + ".lnk")
    old = os.path.join(startup, "Bolo Study Companion.lnk")      # earlier name
    if os.path.exists(old):
        os.remove(old)
    try:
        if enabled:
            # pythonw.exe runs without a console window.
            exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            if not os.path.exists(exe):
                exe = sys.executable
            env = dict(os.environ, BOLO_LNK=link, BOLO_EXE=exe, BOLO_ARGS=f'"{script}"',
                       BOLO_DIR=os.path.dirname(script), BOLO_DESC=STARTUP_NAME + " (" + script + ")")
            ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:BOLO_LNK);"
                  "$s.TargetPath=$env:BOLO_EXE;$s.Arguments=$env:BOLO_ARGS;"
                  "$s.WorkingDirectory=$env:BOLO_DIR;$s.Description=$env:BOLO_DESC;$s.Save()")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           env=env, check=True, capture_output=True, timeout=30,
                           creationflags=0x08000000)
        elif os.path.exists(link):
            os.remove(link)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"Could not update the Windows startup entry: {e}")


CAPTURE_BOX_SECONDS = 2
CAPTURE_BOX_COLOUR = "#40c070"


class CaptureBoxFlash:
    """Briefly outlines the area that was just captured, so you can see what
    the AI was shown. Drawn after the screenshot, so it is never in it."""

    KEY = "#ff00fe"   # this colour is made see-through (Windows only)
    BORDER = 4

    def __init__(self, root: tk.Tk):
        self.root = root
        self.window = None

    def show(self, box: dict):
        self.hide()
        w, h, b = box["width"], box["height"], self.BORDER
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.attributes("-transparentcolor", self.KEY)  # inside: see-through and click-through
        except tk.TclError:
            win.destroy()   # no see-through windows here (not Windows): skip the outline
            return
        win.configure(bg=self.KEY)
        win.geometry(f"{w}x{h}+{box['left']}+{box['top']}")
        canvas = tk.Canvas(win, bg=self.KEY, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        canvas.create_rectangle(b // 2, b // 2, w - b // 2, h - b // 2,
                                outline=CAPTURE_BOX_COLOUR, width=b)
        self.window = win
        win.after(CAPTURE_BOX_SECONDS * 1000, self.hide)

    def hide(self):
        if self.window is not None:
            try:
                self.window.destroy()
            except tk.TclError:
                pass
            self.window = None


def telegram_setup():
    """Print the chat id(s) that have messaged your bot, and send a test message."""
    if not os.environ.get("TELEGRAM_BOT_TOKEN"):
        print("1. In Telegram, message @BotFather, send /newbot and follow the steps.\n"
              "2. Put the token it gives you in .env:  TELEGRAM_BOT_TOKEN=123456:ABC...\n"
              "3. Send any message to your new bot, then run this again.")
        return
    if os.environ.get("TELEGRAM_CHAT_ID"):
        _telegram("sendMessage", {"chat_id": os.environ["TELEGRAM_CHAT_ID"],
                                  "text": "Study Companion is connected."})
        print("Test message sent. Check Telegram.")
        return
    chats = {}
    for u in _telegram("getUpdates").get("result", []):
        chat = (u.get("message") or {}).get("chat")
        if chat:
            chats[chat["id"]] = chat.get("first_name") or chat.get("title") or ""
    if not chats:
        print("No messages yet. Send any message to your bot in Telegram, then run this again.")
    for cid, name in chats.items():
        print(f"Found chat with {name}. Add this line to .env:  TELEGRAM_CHAT_ID={cid}")


# ---------------- docking ----------------
class SidePanel:
    """Docks the overlay as a full-height strip on the main screen's edge.

    On Windows it registers as an "app bar" (like the taskbar), so maximized
    windows such as the browser or Teams shrink to leave room for it. The
    space is given back when the panel is hidden or closed. Elsewhere it just
    places the window at the screen edge."""

    ABM_NEW, ABM_REMOVE, ABM_QUERYPOS, ABM_SETPOS = 0, 1, 2, 3
    ABE_LEFT, ABE_RIGHT = 0, 2

    def __init__(self, root):
        self.root = root
        self.registered = False
        self.win = IS_WIN
        if not self.win:
            return
        import ctypes
        from ctypes import wintypes

        class APPBARDATA(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                        ("uCallbackMessage", wintypes.UINT), ("uEdge", wintypes.UINT),
                        ("rc", wintypes.RECT), ("lParam", wintypes.LPARAM)]

        self.ctypes, self.wintypes, self.APPBARDATA = ctypes, wintypes, APPBARDATA
        self.shell = ctypes.windll.shell32
        self.shell.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(APPBARDATA)]
        self.shell.SHAppBarMessage.restype = ctypes.c_size_t
        self.user = ctypes.windll.user32
        self.user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]

    def _width(self):
        return int(PANEL_W * self.root.winfo_fpixels("1i") / 96)  # follow display scaling

    def _data(self):
        self.root.update_idletasks()
        d = self.APPBARDATA()
        d.cbSize = self.ctypes.sizeof(d)
        d.hWnd = int(self.root.wm_frame(), 16)        # the real top-level window
        d.uCallbackMessage = 0x8000 + 1                # WM_APP + 1 (notifications unused)
        d.uEdge = self.ABE_RIGHT if DOCK_SIDE == "right" else self.ABE_LEFT
        return d

    def dock(self):
        pw = self._width()
        if not self.win:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            left = sw - pw if DOCK_SIDE == "right" else 0
            self.root.geometry(f"{pw}x{sh - 80}+{left}+0")
            return
        d = self._data()
        if not self.registered:
            self.shell.SHAppBarMessage(self.ABM_NEW, self.ctypes.byref(d))
            self.registered = True
        sw, sh = self.user.GetSystemMetrics(0), self.user.GetSystemMetrics(1)
        d.rc = self.wintypes.RECT(sw - pw, 0, sw, sh) if DOCK_SIDE == "right" \
            else self.wintypes.RECT(0, 0, pw, sh)
        self.shell.SHAppBarMessage(self.ABM_QUERYPOS, self.ctypes.byref(d))  # avoid the taskbar
        if DOCK_SIDE == "right":
            d.rc.left = d.rc.right - pw
        else:
            d.rc.right = d.rc.left + pw
        self.shell.SHAppBarMessage(self.ABM_SETPOS, self.ctypes.byref(d))    # reserve the strip
        r = d.rc
        HWND_TOPMOST, SWP_NOACTIVATE = -1, 0x0010
        self.user.SetWindowPos(d.hWnd, HWND_TOPMOST, r.left, r.top,
                               r.right - r.left, r.bottom - r.top, SWP_NOACTIVATE)
        self.root.update()
        # pin the size so Tk does not shrink the window back to fit its content
        self.root.geometry(f"{self.root.winfo_width()}x{self.root.winfo_height()}")

    def undock(self):
        if self.win and self.registered:
            self.shell.SHAppBarMessage(self.ABM_REMOVE, self.ctypes.byref(self._data()))
            self.registered = False


# ---------------- overlay app ----------------
class DoubleTap:
    """Calls an action when a plain letter key is tapped twice quickly, e.g. Q Q.

    The letters still reach the app you are in (Bolo can't block them), so this
    is strict to avoid accidents: both taps within DOUBLE_TAP_SECONDS, no other
    key in between, a held-down key (auto-repeat) never counts, and nothing
    counts while Ctrl, Alt or Win is held (so Ctrl+Alt+Q Q doesn't fire twice)."""

    MODIFIERS = {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r,
                 keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr,
                 keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r}

    def __init__(self, actions: dict, window: float = DOUBLE_TAP_SECONDS, clock=time.monotonic):
        self.actions = {k.lower(): v for k, v in actions.items()}
        self.window, self.clock = window, clock
        self.last_char, self.last_time = None, 0.0
        self.held = None          # the key that is down right now (to spot auto-repeat)
        self.mods_down = set()

    @staticmethod
    def _id(key):
        vk = getattr(key, "vk", None) or getattr(getattr(key, "value", None), "vk", None)
        return vk if vk is not None else str(key)

    def on_press(self, key):
        if key in self.MODIFIERS:
            self.mods_down.add(key)
        key_id = self._id(key)
        if key_id == self.held:
            return                # auto-repeat from holding the key down
        self.held = key_id
        char = getattr(key, "char", None)
        char = char.lower() if isinstance(char, str) and len(char) == 1 else None
        if self.mods_down or char not in self.actions:
            self.last_char = None  # any other key breaks the double tap
            return
        now = self.clock()
        if char == self.last_char and now - self.last_time <= self.window:
            self.last_char = None
            self.actions[char]()
        else:
            self.last_char, self.last_time = char, now

    def on_release(self, key):
        self.mods_down.discard(key)
        if self._id(key) == self.held:
            self.held = None


class Companion:
    def __init__(self):
        self.events = queue.Queue()
        self.data = None
        self.stage = "idle"       # idle | loading | thinking | hint | answer
        self.started = 0.0
        self.hints_used = 0
        self.guess = None
        self.picks = set()        # ticked options on a multiple-answer question
        output = load_output()
        self.desktop = output in ("desktop", "both")
        self.phone = output in ("phone", "both")
        self.bar = touchbar.TouchBar(load_touchbar_chars()) if output == "touchbar" else None
        self.visible = self.desktop
        self.show_capture_box = load_flag("show_capture_box", "Capture box outline")
        self.smart_capture = load_flag("smart_capture", "Smart capture (OCR)")
        global PROVIDER, CLAUDE_CLI_MODEL
        PROVIDER = load_text("provider", PROVIDER).lower()
        if PROVIDER not in ("openai", "anthropic", "claude_cli"):
            print(f"config.yml: provider must be openai, anthropic or claude_cli, got '{PROVIDER}': using openai.")
            PROVIDER = "openai"
        CLAUDE_CLI_MODEL = load_text("claude_cli_model", CLAUDE_CLI_MODEL)
        print(f"Provider: {PROVIDER}")
        self.chat_window = load_text("chat_window", "Claude")
        self.chat_prompt = load_text("chat_prompt", "")
        self.chat_send = load_flag("chat_send", "ZZ sends the message")
        try:
            self.chat_delay = float(load_text("chat_delay", "0.8"))
        except ValueError:
            self.chat_delay = 0.8

        self.root = tk.Tk()
        self.capture_flash = CaptureBoxFlash(self.root)
        self.root.title("Study Companion")
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.92)
        self.root.configure(bg="#1e1e2e")

        self.status = tk.Label(self.root, text="", fg="#a6e3a1", bg="#1e1e2e",
                               font=("Segoe UI", 11, "bold"), anchor="w")
        self.status.pack(fill="x", padx=10, pady=(8, 2))
        self.body = tk.Text(self.root, wrap="word", fg="#cdd6f4", bg="#1e1e2e",
                            font=("Segoe UI", 10), relief="flat", height=16)
        self.body.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.show("Ready", "Hover over a question and double-tap Q (or Ctrl+Alt+Q).")
        self.panel = SidePanel(self.root)
        if self.desktop:
            self.panel.dock()
        else:
            self.root.withdraw()  # phone / Touch Bar only: no panel, no screen space taken
            self.to_phone("Study Companion is running. Hover over a question and double-tap Q (or Ctrl+Alt+Q).")
            self.to_bar("Bolo is ready. Hover over a question and double-tap Q.")
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.report_callback_exception = self.on_tk_error   # lets Ctrl+C quit

        self.root.after(100, self.pump)
        self.root.after(1000, self.tick)

    def quit(self):
        self.panel.undock()       # give the screen space back
        if self.bar:
            self.bar.hide()
        self.root.destroy()

    def on_tk_error(self, exc, val, tb):
        """Tk swallows exceptions in callbacks, including Ctrl+C. Quit on Ctrl+C,
        print anything else and keep running."""
        if issubclass(exc, KeyboardInterrupt):
            print("Stopping Study Companion.")
            self.to_phone("Study Companion stopped.")
            self.quit()
        else:
            import traceback
            traceback.print_exception(exc, val, tb)

    # ---- UI helpers ----
    def show(self, status, text):
        self.status.config(text=status)
        self.body.config(state="normal")
        self.body.delete("1.0", "end")
        self.body.insert("end", text)
        self.body.config(state="disabled")

    def to_phone(self, text):
        if self.phone:
            telegram_send(text)

    def to_bar(self, text):
        """Short text for the Touch Bar (it is one thin line, paged with < >)."""
        if self.bar:
            self.bar.show(text)
            if not self.bar.available:   # the Touch Bar failed while running: use Telegram
                self.bar = None
                if telegram_ready():      # the short Q7 / "A or B" text is for the Touch Bar only
                    self.phone = True
                    telegram_send("The Touch Bar stopped working: the next messages come here in full.")

    def bar_q(self):
        """The question number for the Touch Bar: Q5 (Q? when none was visible)."""
        return "Q" + (self.data.get("number") or "?")

    def bar_hint(self):
        """Touch Bar hint: the right answer(s) plus one wrong option, in letter order so
        the wrong one is not given away: 'A or B', or 'A, C, D' for multiple answers."""
        d = self.data
        labels = sorted(set(d["answers"]) | ({d["decoy"]} if d.get("decoy") else set()))
        if len(labels) < 2:
            return " or ".join(labels)
        if d["multiple"]:
            return ", ".join(labels) + " (one is wrong)"
        return " or ".join(labels)

    def question_text(self):
        d = self.data
        more = "\n(More than one answer may be correct.)" if d.get("multiple") else ""
        ctx = f"\n\n{d['context']}" if d.get("context") else ""
        return f"[{d.get('topic', '')}]\n{d.get('question', '')}{ctx}{more}\n\n{self.options_text()}"

    def picks_text(self):
        return ", ".join(sorted(self.picks))

    def keys_text(self):
        """The hotkey line for the thinking and hint stages."""
        after_hint = self.stage == "hint"
        if self.data.get("multiple"):
            ticked = f"Ticked: {self.picks_text() or 'nothing yet'}\n"
            return ticked + "Ctrl+Alt+1-4 tick/untick  |  AA check (or see the answer)" + (
                "" if after_hint else "  |  H hint now")
        if after_hint:
            return "Ctrl+Alt+1-4 to guess  |  H or AA to see the answer"
        return "Ctrl+Alt+1-4 to guess  |  H hint now  |  AA answer"

    def options_text(self):
        return "\n".join(f"{o['label']}. {o['text']}" for o in self.data.get("options", []))

    # ---- events from hotkeys / worker ----
    def pump(self):
        try:
            while True:
                kind, *args = self.events.get_nowait()
                try:
                    getattr(self, "on_" + kind)(*args)
                except Exception as e:  # never let one bad event stop the loop
                    self.stage = "idle"
                    self.show("Something went wrong", f"{e}\n\nPress QQ to try again.")
                    self.to_phone(f"Something went wrong: {e}\nPress QQ to try again.")
                    self.to_bar(f"Something went wrong: {e}. Press QQ to try again.")
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self.pump)

    def on_capture(self):
        if self.stage == "loading":
            return
        if self.desktop and not self.visible:   # bring the overlay back for a new question
            self.on_toggle()
        if self.data and self.stage in ("thinking", "hint"):
            self.guess = "skipped"    # moved on without answering: still log it
            self.log()
            self.data = None
        self.stage = "loading"
        self.capture_flash.hide()   # an old outline must not end up in the new screenshot
        self.show("Reading question...", "")
        self.to_bar("Reading question...")
        threading.Thread(target=self.worker, daemon=True).start()

    def worker(self):
        try:
            img, box, ocr_text = capture_around_mouse(self.smart_capture)
            if self.show_capture_box:
                self.events.put(("captured", box))   # drawn on the UI thread
            data = ask_llm(img, ocr_text)
            self.events.put(("loaded", data))
        except Exception as e:  # network, key, parsing
            self.events.put(("error", str(e)))

    def on_chat(self):
        """ZZ: send the screenshot to the claude.ai chat instead of the API."""
        if self.stage == "loading":
            return
        threading.Thread(target=self.chat_worker, daemon=True).start()

    def chat_worker(self):
        try:
            img, box, _ = capture_around_mouse(self.smart_capture)
            if self.show_capture_box:
                self.events.put(("captured", box))
            topic = load_text("study_topic", "")     # read each time, like for QQ
            prompt = (f"Topic: {topic}. " if topic and self.chat_prompt else "") + self.chat_prompt
            send_to_chat(img, self.chat_window, prompt, self.chat_send, self.chat_delay)
            self.events.put(("chat_done",))
        except Exception as e:
            self.events.put(("error", str(e)))

    def on_chat_done(self):
        self.show("Sent to Claude", "The reply is in your claude.ai chat.")
        self.to_phone("Sent to the Claude chat: read the reply there.")

    def on_captured(self, box):
        self.capture_flash.show(box)

    def on_loaded(self, data):
        data = normalize(data)
        if data is None:
            self.stage = "idle"
            self.show("No question found", "Move the mouse over the question and try again.")
            self.to_phone("No question found. Move the mouse over the question and press QQ again.")
            self.to_bar("No question found. Move the mouse over it and press QQ.")
            return
        self.data, self.guess, self.hints_used, self.picks = data, None, 0, set()
        self.stage, self.started = "thinking", time.time()
        self.render()
        self.to_phone(f"{self.question_text()}\n\nThink it through. Hint in {HINT_AFTER}s.\n"
                      + self.keys_text())
        self.to_bar(f"{self.bar_q()}. Hint in {HINT_AFTER}s.")

    def on_error(self, msg):
        self.stage = "idle"
        self.show("Error", msg)
        self.to_phone(f"Error: {msg}")
        self.to_bar(f"Error: {msg}")

    def on_next(self):
        if self.stage == "thinking":
            self.stage, self.hints_used = "hint", 1
            self.to_phone(f"HINT\n{self.data['hint']}\n\n" + self.keys_text())
            self.to_bar(f"{self.bar_q()} hint: {self.bar_hint()}")
        elif self.stage == "hint":
            self.on_answer()
            return
        self.render()

    def on_guess(self, label):
        if not (self.data and self.stage in ("thinking", "hint")):
            return
        if self.data["multiple"]:
            # tick or untick; AA (or Ctrl+Alt+A) checks the ticked options
            self.picks ^= {label}
            self.render()
            self.to_phone(f"Ticked: {self.picks_text() or 'nothing'}  (AA to check)")
            self.to_bar(f"Ticked: {self.picks_text() or 'nothing'}  (AA to check)")
        else:
            self.guess = label
            self.on_answer()

    def on_answer(self):
        if not self.data or self.stage in ("idle", "loading", "answer"):
            return
        if self.data["multiple"] and self.picks:
            self.guess = "+".join(sorted(self.picks))
        self.stage = "answer"
        self.render()
        self.log()
        status, body = self.answer_view()
        self.to_phone(f"{status}\n\n{body}")
        d = self.data
        self.to_bar(f"{self.bar_q()} answer: {', '.join(d['answers'])}")

    def on_toggle(self):
        if self.bar:              # Touch Bar: close it (the next message brings it back)
            self.bar.hide()
            return
        if not self.desktop:      # phone only: there is no panel to show
            return
        self.visible = not self.visible
        if self.visible:
            self.root.deiconify()
            self.panel.dock()      # take the strip back
        else:
            self.panel.undock()    # other windows can use the full screen
            self.root.withdraw()

    # ---- timer: auto-release hints ----
    def tick(self):
        try:
            if self.stage == "thinking":
                if time.time() - self.started >= HINT_AFTER:
                    self.on_next()
                else:
                    self.render()   # update the countdown
        except Exception as e:
            self.stage = "idle"
            self.show("Something went wrong", f"{e}\n\nPress QQ to try again.")
        finally:
            self.root.after(1000, self.tick)

    # ---- what the overlay shows at each stage ----
    def render(self):
        d = self.data
        head = self.question_text() + "\n\n"
        elapsed = int(time.time() - self.started)
        if self.stage == "thinking":
            left = max(0, HINT_AFTER - elapsed)
            self.show(f"Think it through... hint in {left}s", head + self.keys_text())
        elif self.stage == "hint":
            self.show("Hint", head + "HINT\n" + d["hint"] + "\n\n" + self.keys_text())
        elif self.stage == "answer":
            status, body = self.answer_view()
            self.show(status, body + "\n\nQQ for the next question")

    def answer_view(self):
        """(status line, body) for the answer screen; also what goes to Telegram."""
        d = self.data
        head = self.question_text() + "\n\n"
        ans = d["answer"]
        shown = ", ".join(d["answers"])
        detail = ""
        if self.guess:
            mine = self.guess.replace("+", ", ")
            verdict = "Correct!" if self.guess == ans else f"Not quite: you chose {mine}"
            if self.guess != ans and d["multiple"]:
                chosen, right = set(self.guess.split("+")), set(d["answers"])
                missed, extra = sorted(right - chosen), sorted(chosen - right)
                parts = ([f"Missed: {', '.join(missed)}"] if missed else []) + \
                        ([f"Should not tick: {', '.join(extra)}"] if extra else [])
                detail = "  |  ".join(parts) + "\n"
        else:
            verdict = "Answer"
        label = "CORRECT ANSWERS" if len(d["answers"]) > 1 else "ANSWER"
        others = "\n".join(f"{k}: {v}" for k, v in d.get("why_others_wrong", {}).items())
        others_block = f"\n\nWHY THE OTHERS ARE WRONG\n{others}" if others else ""
        hints = "no hint" if self.hints_used == 0 else "with hint"
        elapsed = int(time.time() - self.started)
        return (f"{verdict}  ({hints}, {elapsed}s)",
                head + f"{label}: {shown}\n{detail}\n{d.get('explanation', '')}{others_block}")

    # ---- progress log for reviewing weak topics ----
    def log(self):
        d = self.data
        ans = d["answer"]
        guessed = self.guess not in (None, "skipped")
        new = not os.path.exists(LOG_FILE)
        with open(LOG_FILE, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "topic", "question", "guess", "answer",
                            "correct", "hints_used", "seconds"])
            w.writerow([datetime.now().isoformat(timespec="seconds"), d.get("topic"),
                        d.get("question"), self.guess or "", ans,
                        self.guess == ans if guessed else "",
                        self.hints_used, int(time.time() - self.started)])

    # ---- run ----
    def run(self):
        put = self.events.put
        hotkeys = {
            "<ctrl>+<alt>+q": lambda: put(("capture",)),
            "<ctrl>+<alt>+h": lambda: put(("next",)),
            "<ctrl>+<alt>+a": lambda: put(("answer",)),
            "<ctrl>+<alt>+x": lambda: put(("toggle",)),
            "<ctrl>+<alt>+z": lambda: put(("chat",)),
        }
        for i, label in enumerate("ABCD", start=1):
            hotkeys[f"<ctrl>+<alt>+{i}"] = (lambda l=label: put(("guess", l)))
        listener = keyboard.GlobalHotKeys(hotkeys)
        listener.start()          # runs in its own thread
        taps = DoubleTap({"q": lambda: put(("capture",)), "a": lambda: put(("answer",)),
                          "z": lambda: put(("chat",))})
        tap_listener = keyboard.Listener(on_press=taps.on_press, on_release=taps.on_release)
        tap_listener.start()      # QQ / AA, also in its own thread
        try:
            self.root.mainloop()  # UI stays on the main thread
        finally:
            listener.stop()
            tap_listener.stop()
            telegram_flush()
            try:
                self.panel.undock()   # also on Ctrl+C or a crash
            except Exception:
                pass


def load_env():
    """Load API keys from the nearest .env file: this folder or any folder above
    it (so the .env can live outside the project). Variables already set in the
    environment win. Needs python-dotenv; without it, only real env vars are used."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        print("python-dotenv not installed: using environment variables only.")
        return
    here = os.path.dirname(os.path.abspath(__file__))
    while True:
        path = os.path.join(here, ".env")
        if os.path.isfile(path):
            load_dotenv(path)
            return
        parent = os.path.dirname(here)
        if parent == here:
            return
        here = parent


def make_dpi_aware():
    """On Windows with display scaling (125%, 150%...), make the mouse position
    and the screenshot use the same physical pixels. Must run before Tk starts."""
    if not IS_WIN:
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # per-monitor (Win 8.1+)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()    # older Windows
        except Exception:
            pass


if __name__ == "__main__":
    load_env()
    if "--telegram-setup" in sys.argv:
        telegram_setup()
        sys.exit()
    apply_autostart(load_login_flag())
    make_dpi_aware()
    Companion().run()
