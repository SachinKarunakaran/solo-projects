"""
MCQ Study Companion
-------------------
A learning overlay for practice questions. Hover over a question, press the
capture hotkey, and a small always-on-top window gives you hints first and
the answer only when you ask for it (or after you lock in a guess).

Hotkeys (Ctrl+Alt on Windows/Linux, Ctrl+Option on Mac):
    Ctrl+Alt+Q   capture the question around the mouse
    Ctrl+Alt+H   show the next hint now
    Ctrl+Alt+1-4 lock in your guess (A-D), then see the answer
    Ctrl+Alt+A   show the answer and explanation
    Ctrl+Alt+X   hide / show the overlay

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
import sys
import threading
import time
import tkinter as tk
import urllib.parse
import urllib.request
from datetime import datetime

import mss
from PIL import Image
from pynput import keyboard, mouse

# ---------------- settings ----------------
PROVIDER = "openai"                 # "openai" or "anthropic"
OPENAI_MODEL = "gpt-4o-mini"        # any vision-capable OpenAI model works
CLAUDE_MODEL = "claude-sonnet-5-5"
BOX_W, BOX_H = 1100, 700      # capture area around the mouse (pixels)
CURSOR_FROM_TOP = 0.3         # cursor sits in the upper third of the box
HINT1_AFTER = 10              # seconds of thinking before hint 1
HINT2_AFTER = 20              # seconds (from the start) before hint 2
LOG_FILE = "study_log.csv"
DOCK_SIDE = "right"           # side panel position on the main screen: "right" or "left"
PANEL_W = 440                 # panel width at 100% display scaling (grows with scaling)

PROMPT = """You are a patient tutor helping a student practise multiple-choice questions.
The image is a screenshot around the student's mouse. Find the ONE multiple-choice
question in it. Ignore menus, tabs, notifications, timers and any other text.

Reply with JSON only, no other text, in exactly this shape:
{
  "found": true,
  "topic": "short topic name",
  "question": "the question in one line",
  "options": [{"label": "A", "text": "..."}, {"label": "B", "text": "..."}],
  "hint1": "2-3 lines: the concept being tested. Do NOT reveal or rule out options.",
  "hint2": "2-3 lines: how to reason it out and which options can be ruled out. Do NOT state the answer.",
  "answer": "A",
  "explanation": "3-5 lines: why the correct option is right.",
  "why_others_wrong": {"B": "one line", "C": "one line"}
}
Label options A, B, C, D in the order shown, even if the screen uses 1-4 or none.
If no multiple-choice question is visible, reply {"found": false}."""

# ---------------- capture ----------------
def capture_around_mouse() -> Image.Image:
    x, y = mouse.Controller().position
    with mss.mss() as sct:
        # pick the monitor the cursor is on
        mon = next(
            (m for m in sct.monitors[1:]
             if m["left"] <= x < m["left"] + m["width"]
             and m["top"] <= y < m["top"] + m["height"]),
            sct.monitors[1],
        )
        w, h = min(BOX_W, mon["width"]), min(BOX_H, mon["height"])
        left = int(x - w / 2)
        top = int(y - h * CURSOR_FROM_TOP)
        left = max(mon["left"], min(left, mon["left"] + mon["width"] - w))
        top = max(mon["top"], min(top, mon["top"] + mon["height"] - h))
        shot = sct.grab({"left": left, "top": top, "width": w, "height": h})
        img = Image.frombytes("RGB", shot.size, shot.rgb)
    img.thumbnail((1500, 1500))  # keeps cost down on high-res screens
    return img


# ---------------- LLM ----------------
def _to_b64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.standard_b64encode(buf.getvalue()).decode()


def _parse_json(text: str) -> dict:
    text = text.strip()
    return json.loads(text[text.find("{"): text.rfind("}") + 1])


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
    why = data.get("why_others_wrong")
    clean = {
        "topic": text("topic"),
        "question": text("question"),
        "options": options,
        "hint1": text("hint1") or "(no hint available)",
        "hint2": text("hint2") or "(no hint available)",
        "answer": text("answer").upper()[:1],
        "explanation": text("explanation"),
        "why_others_wrong": {str(k): str(v) for k, v in why.items()} if isinstance(why, dict) else {},
    }
    if not clean["question"] or not clean["answer"]:
        return None
    return clean


def ask_llm(img: Image.Image) -> dict:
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
                    {"type": "text", "text": PROMPT},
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
                {"type": "text", "text": PROMPT},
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
    in order (hint 1 before hint 2 before the answer). Never blocks the UI."""
    if not telegram_ready():
        return
    if not getattr(telegram_send, "started", False):
        threading.Thread(target=_telegram_sender, daemon=True).start()
        telegram_send.started = True
    _outbox.put(text)


# ---------------- config.yml ----------------
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yml")
OUTPUTS = ("desktop", "phone", "both")


def load_output() -> str:
    """Read `output` from config.yml: desktop, phone or both. Falls back to
    desktop if the file, the setting or Telegram is missing."""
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
    if output != "desktop" and not telegram_ready():
        print("config.yml asks for phone output, but Telegram is not set up "
              "(run --telegram-setup): using desktop.")
        output = "desktop"
    print(f"Output: {output}")
    return output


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
        self.win = sys.platform == "win32"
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
class Companion:
    def __init__(self):
        self.events = queue.Queue()
        self.data = None
        self.stage = "idle"       # idle | loading | thinking | hint1 | hint2 | answer
        self.started = 0.0
        self.hints_used = 0
        self.guess = None
        output = load_output()
        self.desktop = output in ("desktop", "both")
        self.phone = output in ("phone", "both")
        self.visible = self.desktop

        self.root = tk.Tk()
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
        self.show("Ready", "Hover over a question and press Ctrl+Alt+Q.")
        self.panel = SidePanel(self.root)
        if self.desktop:
            self.panel.dock()
        else:
            self.root.withdraw()  # phone only: no panel, no screen space taken
            self.to_phone("Study Companion is running. Hover over a question and press Ctrl+Alt+Q.")
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.report_callback_exception = self.on_tk_error   # lets Ctrl+C quit

        self.root.after(100, self.pump)
        self.root.after(1000, self.tick)

    def quit(self):
        self.panel.undock()       # give the screen space back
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

    def question_text(self):
        d = self.data
        return f"[{d.get('topic', '')}]\n{d.get('question', '')}\n\n{self.options_text()}"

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
                    self.show("Something went wrong", f"{e}\n\nPress Ctrl+Alt+Q to try again.")
                    self.to_phone(f"Something went wrong: {e}\nPress Ctrl+Alt+Q to try again.")
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self.pump)

    def on_capture(self):
        if self.stage == "loading":
            return
        if self.desktop and not self.visible:   # bring the overlay back for a new question
            self.on_toggle()
        if self.data and self.stage in ("thinking", "hint1", "hint2"):
            self.guess = "skipped"    # moved on without answering: still log it
            self.log()
            self.data = None
        self.stage = "loading"
        self.show("Reading question...", "")
        threading.Thread(target=self.worker, daemon=True).start()

    def worker(self):
        try:
            data = ask_llm(capture_around_mouse())
            self.events.put(("loaded", data))
        except Exception as e:  # network, key, parsing
            self.events.put(("error", str(e)))

    def on_loaded(self, data):
        data = normalize(data)
        if data is None:
            self.stage = "idle"
            self.show("No question found", "Move the mouse over the question and try again.")
            self.to_phone("No question found. Move the mouse over the question and press Ctrl+Alt+Q again.")
            return
        self.data, self.guess, self.hints_used = data, None, 0
        self.stage, self.started = "thinking", time.time()
        self.render()
        self.to_phone(f"{self.question_text()}\n\nThink it through. Hint 1 in {HINT1_AFTER}s.\n"
                      "Ctrl+Alt+1-4 to guess  |  H next hint  |  A answer")

    def on_error(self, msg):
        self.stage = "idle"
        self.show("Error", msg)
        self.to_phone(f"Error: {msg}")

    def on_next(self):
        if self.stage == "thinking":
            self.stage, self.hints_used = "hint1", 1
            self.to_phone(f"HINT 1\n{self.data['hint1']}")
        elif self.stage == "hint1":
            self.stage, self.hints_used = "hint2", 2
            self.to_phone(f"HINT 2 (last hint)\n{self.data['hint2']}\n\n"
                          "Ctrl+Alt+1-4 to guess  |  H or A to see the answer")
        elif self.stage == "hint2":
            self.on_answer()
            return
        self.render()

    def on_guess(self, label):
        if self.data and self.stage in ("thinking", "hint1", "hint2"):
            self.guess = label
            self.on_answer()

    def on_answer(self):
        if not self.data or self.stage in ("idle", "loading", "answer"):
            return
        self.stage = "answer"
        self.render()
        self.log()
        status, body = self.answer_view()
        self.to_phone(f"{status}\n\n{body}")

    def on_toggle(self):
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
            if self.stage in ("thinking", "hint1"):
                elapsed = time.time() - self.started
                if self.stage == "thinking" and elapsed >= HINT1_AFTER:
                    self.on_next()
                elif self.stage == "hint1" and elapsed >= HINT2_AFTER:
                    self.on_next()
                else:
                    self.render()
        except Exception as e:
            self.stage = "idle"
            self.show("Something went wrong", f"{e}\n\nPress Ctrl+Alt+Q to try again.")
        finally:
            self.root.after(1000, self.tick)

    # ---- what the overlay shows at each stage ----
    def render(self):
        d = self.data
        head = f"[{d.get('topic', '')}]\n{d.get('question', '')}\n\n{self.options_text()}\n\n"
        elapsed = int(time.time() - self.started)
        keys = "Ctrl+Alt+1-4 guess  |  H next hint  |  A answer"
        if self.stage == "thinking":
            left = max(0, HINT1_AFTER - elapsed)
            self.show(f"Think it through... hint in {left}s", head + keys)
        elif self.stage == "hint1":
            left = max(0, HINT2_AFTER - elapsed)
            self.show(f"Hint 1  (next in {left}s)", head + "HINT 1\n" + d["hint1"] + "\n\n" + keys)
        elif self.stage == "hint2":
            self.show("Hint 2  (last hint)",
                      head + "HINT 1\n" + d["hint1"] + "\n\nHINT 2\n" + d["hint2"] + "\n\n"
                      "No more hints. Ctrl+Alt+1-4 to guess  |  H or A to see the answer")
        elif self.stage == "answer":
            status, body = self.answer_view()
            self.show(status, body + "\n\nCtrl+Alt+Q for the next question")

    def answer_view(self):
        """(status line, body) for the answer screen; also what goes to Telegram."""
        d = self.data
        head = f"[{d.get('topic', '')}]\n{d.get('question', '')}\n\n{self.options_text()}\n\n"
        ans = d["answer"]
        if self.guess:
            verdict = "Correct!" if self.guess == ans else f"Not quite: you chose {self.guess}"
        else:
            verdict = "Answer"
        others = "\n".join(f"{k}: {v}" for k, v in d.get("why_others_wrong", {}).items())
        hints = "no hints" if self.hints_used == 0 else f"{self.hints_used} hint(s)"
        elapsed = int(time.time() - self.started)
        return (f"{verdict}  ({hints}, {elapsed}s)",
                head + f"ANSWER: {ans}\n\n{d.get('explanation', '')}\n\n"
                       f"WHY THE OTHERS ARE WRONG\n{others}")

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
        }
        for i, label in enumerate("ABCD", start=1):
            hotkeys[f"<ctrl>+<alt>+{i}"] = (lambda l=label: put(("guess", l)))
        listener = keyboard.GlobalHotKeys(hotkeys)
        listener.start()          # runs in its own thread
        try:
            self.root.mainloop()  # UI stays on the main thread
        finally:
            listener.stop()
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
    if sys.platform != "win32":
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
    make_dpi_aware()
    Companion().run()
