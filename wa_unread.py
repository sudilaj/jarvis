"""Unread WhatsApp chats, read from WhatsApp's own chat list.

Needed because WhatsApp only tells Windows "You may have new messages" (no name, no text) while its window is closed. With the window
open anywhere, even behind others, the list is read quietly through UI Automation: nothing is clicked, so nothing is marked as read.
If the list can't be read that way, a picture of the window is read instead (only after you asked for it).
"""
import re
import time

import config
import turnctl
import winutils

EXES = ("whatsapp.root.exe", "whatsapp.exe")
_BADGE = re.compile(r"^\W*(\d+)\s+unread(?:\s+messages?)?\W*$", re.I)
_INLINE = re.compile(r"\b(\d+)\s+unread\s+messages?\b", re.I)
_TIME = re.compile(r"^(?:\d{1,2}[:.]\d{2}\s*(?:[ap]\.?m\.?)?|yesterday|today|(?:mon|tues|wednes|thurs|fri|satur|sun)day|\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4})$", re.I)
_JUNK = re.compile(r"^(?:pinned(?: chat)?|muted(?: chat)?|archived|sent|delivered|read|status.*|default-.*|unread|typing.*|online|mention.*|voice message|photo|video|sticker)$", re.I)
_told: dict = {}


def window():
    return next((w["hwnd"] for w in winutils.list_top_windows() if w["exe"].lower() in EXES), None)


def parse_row(texts: list[str], count: int) -> dict | None:
    """The pieces of one chat row, top to bottom -> {"name", "n", "last", "group"}"""
    t = [x.strip() for x in texts if x and x.strip()]
    t = [x for x in t if not _BADGE.match(x) and not _TIME.match(x)]
    if not t:
        return None
    name = t[0]
    rest = [x for x in t[1:] if x != name and not re.fullmatch(r"\W*", x)]
    words = [x for x in rest if not _JUNK.match(x)] or rest
    group, last = False, ""
    if len(words) >= 2 and (":" in t or words[0].endswith(":")):  # "Sam" ":" "lol what": a sender's name means it's a group
        group, last = True, f"{words[0].rstrip(':')}: {words[-1]}"
    elif words:
        last = max(words, key=len) if len(words) > 1 else words[0]
        group = bool(re.match(r"^[^:]{1,30}:\s", last)) and not re.match(r"^https?:", last)
    return {"name": name, "n": count, "last": last, "group": group}


def from_tree(hwnd) -> list[dict] | None:
    """Unread chats from the window's own text, or None when the list isn't readable this way."""
    import uiautomation as auto
    found, seen_any, end = [], 0, time.time() + 5
    r = winutils.window_rect(hwnd) or (0, 0, 1000, 1000)
    split = r[0] + (r[2] - r[0]) * 0.5
    with auto.UIAutomationInitializerInThread():
        for c, _ in auto.WalkControl(auto.ControlFromHandle(hwnd), maxDepth=45):
            if time.time() > end:
                break
            try:
                name = (c.Name or "").strip()
                if not name:
                    continue
                seen_any += 1
                m = _BADGE.match(name)
                if not m or c.BoundingRectangle.left > split:
                    continue
                row = c
                for _ in range(8):  # up to the whole row: name, time, last message and this badge
                    row = row.GetParentControl()
                    if row is None:
                        break
                    texts = [k.Name for k, _ in auto.WalkControl(row, maxDepth=12) if k.ControlTypeName == "TextControl" and k.Name]
                    if len([t for t in texts if not _BADGE.match(t) and not _TIME.match(t)]) >= 2:
                        d = parse_row(texts, int(m.group(1)))
                        if d and d["name"] not in [f["name"] for f in found]:
                            found.append(d)
                        break
            except Exception:
                continue
    return found if seen_any > 25 else None


def from_picture(hwnd) -> list[dict]:
    import chat_reply
    from PIL import ImageGrab
    import system_tools
    if not system_tools._force_foreground(hwnd):
        return []
    time.sleep(0.8)
    img = ImageGrab.grab(bbox=winutils.window_rect(hwnd), all_screens=True)
    img.thumbnail((1800, 1300))
    d = chat_reply._ask_json([img, "This is WhatsApp. Look ONLY at the chat list on the left. Return JSON {\"chats\": [{\"name\": chat name, \"n\": the number in its green unread badge, "
                                   "\"last\": the preview line exactly as shown, \"group\": true if the preview starts with a sender's name and a colon}]} for the chats that have an unread badge, "
                                   "top to bottom, none if there are none. Copy exactly; never invent."])
    return [{"name": str(c["name"]), "n": int(re.sub(r"\D", "", str(c.get("n") or 1)) or 1), "last": str(c.get("last") or ""), "group": bool(c.get("group"))}
            for c in d.get("chats", []) if isinstance(c, dict) and c.get("name")]


def unread(open_it: bool = False) -> list[dict] | None:
    """The unread chats; None when WhatsApp isn't open (and open_it is False) or can't be read."""
    h = window()
    opened = False
    if h is None:
        if not open_it:
            return None
        import agent
        h, opened = agent._target_window("whatsapp"), True
        if not h:
            return None
        for _ in range(24):  # it needs a few seconds to load and fetch what's new
            turnctl.checkpoint()
            time.sleep(0.5)
            got = from_tree(h)
            if got:
                time.sleep(1.5)
                break
    small = open_it and not opened and bool(winutils.user32.IsIconic(h))
    if small:  # the page isn't redrawn while minimised: show it for a moment, without taking the keyboard
        winutils.user32.ShowWindow(h, 4)
        time.sleep(1.0)
    try:
        got = from_tree(h)
        if got is None and open_it:
            print("[whatsapp] chat list not readable as text; reading a picture of it")
            got = from_picture(h)
        return got
    finally:
        if small:
            winutils.user32.ShowWindow(h, 7)
        if opened:  # out of the way, but open: from now on its notifications carry names and words
            winutils.user32.ShowWindow(h, 6)


def spoken(chats: list[dict]) -> str:
    import inbox
    import redact
    people, groups = [c for c in chats if not c["group"]], [c for c in chats if c["group"]]
    out = []
    for c in people[:6]:
        last = redact.clean(re.sub(r"https?://\S+", "a link", c["last"]))[:160].rstrip(". ")
        who = inbox.spoken_name(c["name"])
        out.append(f"{who}: {last}." if c["n"] == 1 and last else f"{who}, {c['n']} messages" + (f", the last one: {last}." if last else "."))
    if len(people) > 6:
        out.append(f"And {len(people) - 6} more people.")
    if groups:
        out.append("Groups: " + ", ".join(f"{c['n']} in {inbox.spoken_name(c['name'])}" for c in groups[:4]) + ".")
    return " ".join(out).replace("?.", "?").replace("!.", "!")


def nothing_personal() -> str:
    """After looking and finding no message from a person."""
    groups = [(name, n) for name, (n, _) in _told.items()]
    if not groups:
        return "Nothing is unread in WhatsApp."
    return "Nothing from a person, only groups: " + ", ".join(f"{n} in {_spoken(name)}" for name, n in groups[:4]) + "."


def _spoken(name: str) -> str:
    import inbox
    return inbox.spoken_name(name)


def news(open_it: bool = False) -> str | None:
    """What is new since the last time he told you: '' = nothing new, None = WhatsApp isn't open."""
    chats = unread(open_it)
    if chats is None:
        return None
    fresh = [c for c in chats if _told.get(c["name"]) != (c["n"], c["last"])]
    _told.clear()
    _told.update({c["name"]: (c["n"], c["last"]) for c in chats})
    if not any(not c["group"] for c in fresh):
        return ""  # groups alone don't interrupt you
    return spoken(fresh)


def read_whatsapp() -> str:
    """Read out the unread WhatsApp chats: who wrote and the last message of each ("any WhatsApp messages?", "read my WhatsApp messages").
    Opens WhatsApp if it's closed. Doesn't mark anything as read."""
    chats = unread(open_it=True)
    if chats is None:
        return "I couldn't open WhatsApp."
    _told.clear()
    _told.update({c["name"]: (c["n"], c["last"]) for c in chats})
    return f"{sum(c['n'] for c in chats)} unread on WhatsApp. {spoken(chats)}" if chats else "No unread WhatsApp messages."


TOOLS = [read_whatsapp]
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"


def fast(text: str) -> str:
    if re.match(_L + r"(?:(?:read|check)(?:\s+out)?(?:\s+me)?\s+(?:my\s+|the\s+)?(?:new\s+|unread\s+)?whats\s?app(?:\s+messages?|\s+chats?)?|(?:do\s+i\s+have\s+|have\s+i\s+got\s+|are\s+there\s+)?any\s+(?:new\s+|unread\s+)?(?:whats\s?app\s+messages?|messages?\s+on\s+whats\s?app)|"
                     r"(?:read|check)\s+(?:my\s+)?(?:new\s+)?messages\s+on\s+whats\s?app|who\s+(?:texted|messaged|wrote\s+to)\s+me\s+on\s+whats\s?app)(?:\s+(?:out\s+)?(?:please|for\s+me))?[.!?]*$", text.strip(), re.I):
        import tools
        return str(tools.TOOL_MAP["read_whatsapp"]())
    return ""
