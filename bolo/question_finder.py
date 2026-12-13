"""Find the question block around the mouse by reading the screen with Windows OCR.

find_question_block() returns (crop_image, box, ocr_text), or None when the
screen has too little text. The caller then falls back to the fixed box.

Method: OCR the whole monitor, take the text line nearest the mouse, then grow
the block up and down while the gap between lines stays small and the lines
sit in the same column. The allowed gap adapts to the page's own spacing, and
lines that look like answer options (A., (B), radio glyphs) always join the block.
"""
import asyncio
import os
import re

from PIL import Image

GAP_FACTOR = 2.6      # a vertical gap bigger than this many line heights ends the block
MAX_GAP = 7.0         # the limit never grows past this many line heights
PAD_X, PAD_Y = 120, 60  # pixels around the block (left padding keeps radio buttons / checkboxes)
MIN_LINES = 2
MIN_W, MIN_H = 1200, 800   # the crop is never smaller than this (extra room goes below: that is where the options are)
DEBUG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_capture_debug.png")
MAX_UP = 12            # most lines kept above the line nearest the mouse (the user points at the question)
_engine = None

# a line that starts like an answer option: "A.", "(B)", "c)", "1.", or a radio / checkbox glyph read as O, 0, o
_OPTION = re.compile(r"^\W{0,2}[\(\[]?([A-Ha-h1-8][\)\].:]|[Oo0@©●○◯☐□]\s)\s*\S")
# a line that ends the block when growing downwards
_BUTTON = re.compile(r"^(submit|next|previous|prev|skip|check|clear|save|finish|continue|back)\b", re.I)


def _get_engine():
    global _engine
    if _engine is None:
        from winrt.windows.media.ocr import OcrEngine
        _engine = OcrEngine.try_create_from_user_profile_languages()
        if _engine is None:
            raise RuntimeError("Windows OCR has no language pack installed")
    return _engine


async def _recognize(bgra: bytes, w: int, h: int):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter
    writer = DataWriter()
    writer.write_bytes(bgra)
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h)
    return await _get_engine().recognize_async(bitmap)


def ocr_lines(bgra: bytes, w: int, h: int) -> list[dict]:
    """Every text line on the image: {"text", "l", "t", "r", "b"} in image pixels."""
    result = asyncio.run(_recognize(bgra, w, h))
    lines = []
    for line in result.lines:
        words = list(line.words)
        if not words:
            continue
        rects = [wd.bounding_rect for wd in words]
        lines.append({
            "text": line.text,
            "l": min(r.x for r in rects), "t": min(r.y for r in rects),
            "r": max(r.x + r.width for r in rects), "b": max(r.y + r.height for r in rects),
        })
    return sorted(lines, key=lambda ln: (ln["t"], ln["l"]))


def pick_block(lines: list[dict], x: float, y: float) -> list[dict]:
    """The lines that make up the question block the point (x, y) is on or nearest to."""
    if not lines:
        return []

    def distance(ln):
        dx = max(ln["l"] - x, 0, x - ln["r"])
        dy = max(ln["t"] - y, 0, y - ln["b"])
        return dx * dx + 4 * dy * dy      # being on the wrong row costs more than being off to the side

    seed = min(lines, key=distance)
    heights = sorted(ln["b"] - ln["t"] for ln in lines)
    line_h = max(heights[len(heights) // 2], 8)      # typical line height on this screen
    limit = GAP_FACTOR * line_h

    block = [seed]
    left, right = seed["l"], seed["r"]
    i = lines.index(seed)

    def same_column(ln):
        return ln["r"] > left - 4 * line_h and ln["l"] < right + 4 * line_h

    for step in (-1, 1):                              # grow up, then down
        kept = 0
        edge = seed
        spacing = 0                                   # biggest gap accepted so far: the page's own rhythm
        j = i + step
        while 0 <= j < len(lines):
            ln = lines[j]
            if not same_column(ln):
                j += step
                continue
            if step > 0 and _BUTTON.match(ln["text"].strip()):
                break
            gap = edge["t"] - ln["b"] if step < 0 else ln["t"] - edge["b"]
            allowed = limit
            if len(block) > 1:                        # follow the page's spacing once it is known
                allowed = max(allowed, 1.5 * spacing)
            if _OPTION.match(ln["text"].strip()):     # option lines belong to the question
                allowed = max(allowed, 2 * limit)
            if gap > min(allowed, MAX_GAP * line_h):
                break
            spacing = max(spacing, gap)
            if step < 0:
                kept += 1
                if kept > MAX_UP:
                    break
            block.append(ln)
            edge = ln
            left, right = min(left, ln["l"]), max(right, ln["r"])
            j += step
    return block


def find_question_block(sct, mon: dict, x: int, y: int):
    """OCR the monitor `mon` (an mss monitor dict) and return (image, box, text)
    for the question block at screen position (x, y), or None."""
    shot = sct.grab(mon)
    lines = ocr_lines(shot.bgra, shot.width, shot.height)
    # mss and the mouse use the same pixels here (the process is DPI aware)
    block = pick_block(lines, x - mon["left"], y - mon["top"])
    if len(block) < MIN_LINES:
        return None
    l = max(0, int(min(ln["l"] for ln in block)) - PAD_X)
    t = max(0, int(min(ln["t"] for ln in block)) - PAD_Y)
    r = min(shot.width, int(max(ln["r"] for ln in block)) + PAD_X)
    b = min(shot.height, int(max(ln["b"] for ln in block)) + PAD_Y)
    # grow a small block to a minimum size, mostly downwards, and keep it on the screen
    if r - l < MIN_W:
        extra = MIN_W - (r - l)
        l, r = max(0, l - extra // 2), min(shot.width, r + extra - extra // 2)
    if b - t < MIN_H:
        extra = MIN_H - (b - t)
        t, b = max(0, t - int(extra * 0.2)), min(shot.height, b + int(extra * 0.8))
    full = Image.frombytes("RGB", shot.size, shot.rgb)
    _save_debug(full, lines, block, (l, t, r, b))
    img = full.crop((l, t, r, b))
    box = {"left": mon["left"] + l, "top": mon["top"] + t, "width": r - l, "height": b - t}
    text = "\n".join(ln["text"] for ln in sorted(block, key=lambda ln: (ln["t"], ln["l"])))
    return img, box, text


def _save_debug(full: Image.Image, lines, block, crop):
    """Save the screenshot with every OCR line boxed in grey, the chosen block in
    red and the final crop in green, so a bad capture can be understood."""
    try:
        from PIL import ImageDraw
        img = full.copy()
        d = ImageDraw.Draw(img)
        for ln in lines:
            d.rectangle((ln["l"], ln["t"], ln["r"], ln["b"]), outline="#999999")
        for ln in block:
            d.rectangle((ln["l"], ln["t"], ln["r"], ln["b"]), outline="red", width=2)
        d.rectangle(crop, outline="#00aa00", width=4)
        img.save(DEBUG_FILE)
    except Exception as e:
        print("Could not save the debug capture:", e)
