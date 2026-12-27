"""Show Bolo's coaching on the MacBook Touch Bar (macOS only).

    bar = TouchBar()
    bar.show("Hint: sliding window. Trace the left pointer...")

The text is cut into pages that fit the strip; the < and > buttons turn the
pages and x closes the bar until the next message. Everything runs on the main
thread (call it from the Tk loop, like the rest of the UI).

How it works: a system-modal Touch Bar (the kind Escape-less overlays use) stays
on the strip even while another app has focus. Apple has no public call for
that, so this uses the private NSTouchBar class method
presentSystemModalTouchBar:placement:systemTrayItemIdentifier: (macOS 10.14+;
presentSystemModalFunctionBar: on 10.12.2-10.13). It can break in a future
macOS. If it cannot be shown, TouchBar.available is False and the caller falls
back to the side panel.

Needs: pip install pyobjc-framework-Cocoa
"""
import sys
import textwrap

PAGE_CHARS = 40          # characters per page, tag included (config.yml `touchbar_chars` overrides)
TAG_CHARS = 8            # room kept for the "  (2/5)" page tag
BAR_ID = "com.bolo.touchbar"


def paginate(text: str, width: int = PAGE_CHARS) -> list[str]:
    """Flatten text to one line and cut it into pages of whole words."""
    flat = " ".join(text.split())
    if len(flat) <= width:
        return [flat]
    return textwrap.wrap(flat, width=max(10, width - TAG_CHARS), break_long_words=True) or [""]


class TouchBar:
    available = False

    def __init__(self, page_chars: int = PAGE_CHARS):
        self.page_chars = page_chars
        self.pages, self.page, self.presented = [""], 0, False
        if sys.platform != "darwin":
            self.reason = "Touch Bar output only works on a Mac."
            return
        try:
            import objc
            from AppKit import NSButton, NSCustomTouchBarItem, NSTextField, NSTouchBar
            from Foundation import NSObject
        except ImportError:
            self.reason = "Install PyObjC first: pip install pyobjc-framework-Cocoa"
            return
        self.reason = ""
        self._bar_cls = NSTouchBar
        owner = self

        class Delegate(NSObject):
            def touchBar_makeItemForIdentifier_(self, bar, ident):
                item = NSCustomTouchBarItem.alloc().initWithIdentifier_(ident)
                if ident == "label":
                    item.setView_(owner._label)
                else:
                    title, action = {"prev": ("<", "prev:"), "next": (">", "next:"),
                                     "close": ("x", "close:")}[ident]
                    item.setView_(NSButton.buttonWithTitle_target_action_(title, self, action))
                return item

            def prev_(self, sender):
                owner._turn(-1)

            def next_(self, sender):
                owner._turn(1)

            def close_(self, sender):
                owner._dismiss()

        self._label = NSTextField.labelWithString_("")
        self._delegate = Delegate.alloc().init()
        bar = NSTouchBar.alloc().init()
        bar.setDelegate_(self._delegate)
        bar.setDefaultItemIdentifiers_(["prev", "label", "next", "close"])
        self._bar = bar
        selectors = ("presentSystemModalTouchBar:placement:systemTrayItemIdentifier:",
                     "presentSystemModalFunctionBar:placement:systemTrayItemIdentifier:")
        self._present_sel = next((s for s in selectors if NSTouchBar.respondsToSelector_(s)), None)
        if self._present_sel is None:
            self.reason = "This macOS has no system-modal Touch Bar call."
            return
        self.available = True

    # ---- public ----
    def show(self, text: str):
        """Replace the Touch Bar text and bring the bar up."""
        self.pages, self.page = paginate(text, self.page_chars), 0
        self._render()
        if self.available and not self.presented:
            self._present()

    def hide(self):
        if self.available:
            self._dismiss()

    # ---- internals ----
    def _render(self):
        if not self.available:
            return
        n = len(self.pages)
        tag = f"  ({self.page + 1}/{n})" if n > 1 else ""
        self._label.setStringValue_(self.pages[self.page] + tag)

    def _turn(self, step: int):
        self.page = (self.page + step) % len(self.pages)
        self._render()

    def _present(self):
        try:
            getattr(self._bar_cls, self._present_sel.replace(":", "_"))(self._bar, 1, None)
            self.presented = True
        except Exception as e:
            print(f"Could not show the Touch Bar ({e}).")
            self.available = False

    def _dismiss(self):
        if not self.presented:
            return
        try:
            name = self._present_sel.replace("present", "dismiss").split(":")[0] + ":"
            getattr(self._bar_cls, name.replace(":", "_"))(self._bar)
        except Exception as e:
            print(f"Could not close the Touch Bar ({e}).")
        self.presented = False


if __name__ == "__main__":
    # Quick check on your Mac:  python touchbar.py   (or: python touchbar.py 60 to try 60 characters a page)
    from tkinter import Tk
    tb = TouchBar(int(sys.argv[1]) if len(sys.argv) > 1 else PAGE_CHARS)   # python touchbar.py 60
    print("Touch Bar ready." if tb.available else f"Not available: {tb.reason}")
    root = Tk()
    root.withdraw()
    tb.show("Hint: sliding window. Trace the left pointer as the sum drops below the target, "
            "then count how often the window grows. Press > for more pages, x to close.")
    root.after(30000, root.destroy)
    root.mainloop()
