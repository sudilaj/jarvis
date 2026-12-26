"""Screen vision tools (multi-monitor): read_screen, read_entire_page, click_on_screen."""
import re
import threading
import time

from PIL import ImageGrab

import config
import winutils

_client = None
_readout_lock = threading.Lock()
_pending_readout = ""
_client_lock = threading.Lock()


def _gemini():
    global _client
    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set, so screen vision is unavailable.")
    with _client_lock:  # two threads at once made two clients, and the dropped one closed under a request
        if _client is None:
            from google import genai
            _client = genai.Client(api_key=config.GEMINI_API_KEY)
        return _client


def _grab_all(max_size=(3072, 1728)):
    """Screenshot of every monitor as one image (virtual-screen layout), downscaled to max_size."""
    img = ImageGrab.grab(all_screens=True)
    full_size = img.size
    img.thumbnail(max_size)
    return img, full_size


def pop_readout() -> str:
    """The full text produced by read_entire_page this turn (consumed once)."""
    global _pending_readout
    with _readout_lock:
        text, _pending_readout = _pending_readout, ""
    return text


def _clean_spoken(text: str) -> str:
    text = re.sub(r"[*#`|_]+", " ", text or "")
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.MULTILINE)
    return re.sub(r"[ \t]+", " ", text).strip()


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
def read_screen(question: str = "Describe what is visible on all monitors.") -> str:
    """Takes ONE screenshot of all monitors and answers a quick question about what is visible.

    Args:
        question: What to look for, e.g. 'What videos are on my second monitor?' or 'What does this error say?'.
    """
    img, _ = _grab_all()
    res = _gemini().models.generate_content(
        model=config.GEMINI_MODEL,
        contents=[img, "This single image shows ALL connected monitors laid out side by side. "
                       f"Answer concisely in plain text with no markdown: {question}"],
    )
    return (res.text or "I couldn't read the screen.").strip()


def read_entire_page(pages: int = 5, focus: str = "the open chat or document", from_top: bool = False) -> str:
    """Reads a long chat, report or web page out loud IN FULL by scrolling through it and capturing every part.

    Args:
        pages: Screenfuls to capture while scrolling down (default 5; use 8-12 for very long chats).
        focus: What to read, e.g. 'the Claude conversation' or 'the article'.
        from_top: True to scroll to the very top first (when the user says 'from the beginning/top').
    """
    try:
        total = max(1, min(int(pages), 12))
    except (TypeError, ValueError):
        total = 5

    v_left, v_top, _, _ = winutils.virtual_screen_rect()
    rect = winutils.foreground_rect()
    winutils.center_cursor_on_foreground()
    if from_top:
        winutils.wheel("up", 80, interval=0.005)
        time.sleep(0.4)

    notches = 6
    if rect:
        height = rect[3] - rect[1]
        notches = max(3, int(height * 0.75 / 100))  # ~100 px per notch, keep ~25 % overlap

    shots = []
    for i in range(total):
        full = ImageGrab.grab(all_screens=True)
        if rect:  # crop the all-monitor capture to the active window for sharper text
            box = (max(0, rect[0] - v_left), max(0, rect[1] - v_top),
                   min(full.width, rect[2] - v_left), min(full.height, rect[3] - v_top))
            if box[2] - box[0] > 50 and box[3] - box[1] > 50:
                full = full.crop(box)
        full.thumbnail((2048, 2048))
        shots.append(full)
        if i < total - 1:
            winutils.wheel("down", notches)
            time.sleep(0.45)

    prompt = (
        f"These {len(shots)} screenshots show {focus}, captured top to bottom while scrolling "
        "(consecutive shots overlap). Transcribe ALL of the actual content in order from start to finish, "
        "removing the duplicated overlap between shots and ignoring sidebars, menus, buttons and browser chrome. "
        "For a chat, say who is speaking before each message (e.g. 'You said:' / 'Claude replied:'). "
        "Write it as clean, natural spoken prose for a text-to-speech voice: NO markdown symbols, NO bullet "
        "characters, NO tables (describe rows in words), code read as plain sentences. Do NOT summarise or shorten."
    )
    res = _gemini().models.generate_content(model=config.GEMINI_MODEL, contents=[*shots, prompt])
    text = _clean_spoken(res.text or "")
    if not text:
        return "I couldn't extract any text from the page."

    global _pending_readout
    with _readout_lock:
        _pending_readout = text
    words = len(text.split())
    return (f"Extracted {words} words. The FULL text will be read aloud automatically right after your reply, "
            "so reply with only a very short lead-in (e.g. 'Here it is, Sir.') and do not repeat the text.\n\n"
            f"Preview: {text[:600]}")


def click_on_screen(target: str, double_click: bool = False) -> str:
    """Finds something visible on ANY monitor (video thumbnail/title, button, link) and clicks it.

    Args:
        target: Exact description, e.g. "the video 'I Built a Castle' by Grian" or 'Skip Ad button'.
        double_click: True to double-click (e.g. to open a desktop icon).
    """
    v_left, v_top, v_width, v_height = winutils.virtual_screen_rect()
    img, _ = _grab_all()
    prompt = (
        f"Find: {target}\n"
        "The image shows all connected monitors side by side. Return ONLY the bounding box of the best match "
        "as [ymin, xmin, ymax, xmax] normalised to 0-1000. For a video, box its thumbnail or title. "
        "If it is not visible anywhere, return ONLY: NOT_FOUND"
    )
    res = _gemini().models.generate_content(model=config.GEMINI_MODEL, contents=[img, prompt])
    reply = (res.text or "").strip()
    if "NOT_FOUND" in reply.upper():
        return f"I can't see '{target}' on any monitor."
    nums = [int(n) for n in re.findall(r"-?\d+", reply)][:4]
    if len(nums) < 4:
        return f"I couldn't work out where '{target}' is."
    ymin, xmin, ymax, xmax = (max(0, min(1000, n)) for n in nums)
    x = v_left + int((xmin + xmax) / 2000 * v_width)
    y = v_top + int((ymin + ymax) / 2000 * v_height)
    if winutils.own_dashboard_at(x, y):
        return "Not clicked: that's my own dashboard, and only the user presses buttons there."
    winutils.left_click(x, y)
    if double_click:
        time.sleep(0.08)
        winutils.left_click(x, y)
    return f"Clicked '{target}'."
