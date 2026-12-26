"""Send a WhatsApp message in a couple of seconds: Ctrl+F, name, Enter, check the chat, paste, check, Enter, check.

Stops rather than guesses: the chat's header or message box must name the right person, WhatsApp must stay in front before every
key, and text you left unsent in that chat is never touched. If it can't tell whether a message went out it says so and
never tries again by itself.

How the real app behaves (seen 24 Dec 2026):
- Windows calls whatever has the keyboard in WhatsApp a nameless Pane, so asking for "the focused control" never finds the message box.
  Look inside the page (the Document) instead: FindAll from there takes 0.05 s, from the window itself 20 s.
- Never call SetFocus on the box: the inner web window comes to the front and keys go nowhere. After Enter the box has the keyboard.
- The box can be labelled with a phone number instead of the name; the header button "Contact info <name>" has the name.
- A pasted file opens a preview ("Add a caption", "Remove attachment", "Send 1 selected"); Esc only asks "Discard selection?".
- The page doesn't redraw while minimised.
"""
import difflib
import re
import time

import config
import turnctl

C = config.USER_CALLSIGN
EXACT = {"name": "", "chat": ""}  # set by inbox while it answers a message: this person means exactly this chat
_BOX = re.compile(r"^(?:type|write)\s+a\s+message(?:\s+to\s+(?:group\s+)?(?P<who>.+?))?\s*$", re.I)
_HEADER = re.compile(r"^(?:contact|group|community|business|profile)\s+(?:info|details)\s+(?P<who>.+)$", re.I | re.S)
_SEND_FILE = re.compile(r"^send\s+\d+\s+selected$", re.I)
_NUMBER = re.compile(r"^[\s+()\d\u202a-\u202e\u2066-\u2069\u00a0-]{6,}$")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


_CLOCK = re.compile(r"^\d{1,2}[:.]\d{2}(?:\s*[ap]\.?\s?m\.?)?$", re.I)


def parse_message(raw: str, parts: list[tuple], before: str = "") -> dict | None:
    """One row of the open chat. raw: its text; parts: [(control type, name)] inside it; before: who sent the row above
    (WhatsApp only names the sender on the first of several messages). None for "Today" and other lines that aren't messages."""
    lines = [x.strip() for x in re.sub("[\ufffc\r]", "\n", raw or "").split("\n")]
    lines = [x for x in lines if x]
    at = next((i for i in range(len(lines) - 1, -1, -1) if _CLOCK.match(lines[i])), None)
    if at is None:
        return None
    clock, lines = re.sub(r"\s+", " ", lines[at]), lines[:at]
    if lines and lines[-1].lower() == "edited":
        lines.pop()
    names = {n for k, n in parts if k == 50026 and n.endswith(":")}
    sender = before
    if lines and any(_norm(lines[0]) == _norm(n) and lines[0].endswith(":") for n in names):
        sender = lines.pop(0)[:-1].strip()
    elif names:
        sender = next(iter(names))[:-1].strip()
    buttons = [n for k, n in parts if k == 50000 and n]
    quote = next((i for i, n in enumerate(buttons) if n.lower() == "quoted message"), None)
    if quote is not None and lines:  # an answer to an older message: leave the older one out
        lines.pop(0)
        old, seen = _norm(buttons[quote + 1]) if quote + 1 < len(buttons) else "", ""
        while len(lines) > 1 and old and _norm(lines[0]) and old.startswith(seen + _norm(lines[0])):
            seen += _norm(lines.pop(0))
    mine = sender.lower() == "you" or any(k == 50006 and n.lower().startswith("msg-") for k, n in parts)
    text, about = " ".join(lines), " ".join(buttons).lower()
    if "voice message" in about and re.fullmatch(r"[\d:.×x\s]*", text):
        text = "a voice message"
    elif not text:
        text = "a video" if "video" in about else "a photo" if "picture" in about or "photo" in about else "a sticker or picture"
    return {"sender": "You" if mine else sender, "text": text, "mine": mine, "time": clock}


def since_mine(msgs: list[dict]) -> list[dict]:
    """What they wrote after your last message."""
    out = []
    for m in reversed(msgs):
        if m["mine"]:
            break
        out.append(m)
    return out[::-1]


def read_open(chat: str, screen=None) -> list[dict] | None:
    """The messages of this chat if it happens to be the one open in WhatsApp, else None. Nothing on screen changes."""
    import wa_unread
    s = screen or Screen()
    if screen is None:
        s.hwnd = wa_unread.window()
    if not s.hwnd:
        return None
    who = s.header()
    if not who or not (_same(who, chat) or who.strip() == chat.strip()):
        return None
    return s.messages() or None


def read_by_opening(chat: str, screen=None) -> tuple[list[dict] | None, str]:
    """Open the chat, read it, go back. (messages or None, why not). WhatsApp marks the chat as read."""
    s = screen or Screen()
    if not s.open():
        return None, "I couldn't bring WhatsApp to the front."
    old = s.clipboard()
    try:
        ok, why = _open_chat(s, chat)
        if not ok:
            return None, why.replace(", so nothing was sent", "")
        got = []
        for _ in range(12):  # the newest ones load a moment after the chat opens
            turnctl.checkpoint()
            s.wait(0.25)
            now = s.messages()
            if now and len(now) == len(got):
                break
            got = now
        return (got or None), "" if got else "The chat is open, but I couldn't read it."
    finally:
        _finish(s, old)


class Screen:
    """Everything that touches Windows, so tests can swap in a fake one."""

    def __init__(self):
        import uiautomation as auto
        self.auto = auto
        self.hwnd = None
        self.before, self.was_small = 0, False

    def open(self) -> bool:
        import agent
        import system_tools
        import wa_unread
        self.before = system_tools._user32().GetForegroundWindow()
        h = wa_unread.window()
        self.was_small = bool(h) and bool(system_tools._user32().IsIconic(h))
        self.hwnd = agent._target_window("whatsapp")
        return bool(self.hwnd) and agent._bring(self.hwnd) and self.loaded()

    def loaded(self, seconds: float = 15.0) -> bool:
        """WhatsApp just started shows an empty window for a while. Wait for its search box, or Ctrl+F does nothing."""
        end = time.time() + seconds
        while not self._page(50004):
            turnctl.checkpoint()
            if time.time() > end:
                print("[whatsapp] the page didn't finish loading")
                break  # the checks that follow say what's wrong
            self.wait(0.3)
        return True

    def in_front(self) -> bool:
        import system_tools
        return system_tools._top_level(system_tools._user32().GetForegroundWindow()) == system_tools._top_level(self.hwnd)

    def keys(self, spec: str) -> None:
        import agent
        agent._press(spec)

    def paste(self, text: str) -> None:
        self.auto.SetClipboardText(text)
        self.keys("ctrl+v")

    def paste_file(self, path: str) -> None:
        """Put the file itself on the clipboard (what Ctrl+C in a folder does) and paste it."""
        import ctypes
        from ctypes import wintypes
        k, u = ctypes.windll.kernel32, ctypes.windll.user32
        k.GlobalAlloc.restype = k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalAlloc.argtypes, k.GlobalLock.argtypes, k.GlobalUnlock.argtypes = [wintypes.UINT, ctypes.c_size_t], [ctypes.c_void_p], [ctypes.c_void_p]
        u.SetClipboardData.argtypes, u.SetClipboardData.restype = [wintypes.UINT, ctypes.c_void_p], ctypes.c_void_p
        data = (20).to_bytes(4, "little") + bytes(12) + (1).to_bytes(4, "little") + (str(path) + "\0\0").encode("utf-16-le")  # DROPFILES, Unicode names
        for _ in range(10):
            if u.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            raise OSError("the clipboard is busy")
        try:
            u.EmptyClipboard()
            h = k.GlobalAlloc(0x0002, len(data))
            ctypes.memmove(k.GlobalLock(h), data, len(data))
            k.GlobalUnlock(h)
            if not u.SetClipboardData(15, h):  # CF_HDROP
                raise OSError("the file couldn't be copied")
        finally:
            u.CloseClipboard()
        self.keys("ctrl+v")

    # -- reading the page. Edit = 50004, Button = 50000, Document = 50030, DataItem = 50029
    def _page(self, kind: int) -> list[tuple]:
        """[(name, has the keyboard, element)] of one kind of control in the page."""
        try:
            uia = self.auto.uiautomation._AutomationClient.instance().IUIAutomation
            doc = uia.ElementFromHandle(self.hwnd).FindFirst(4, uia.CreatePropertyCondition(30003, 50030))
            if not doc:
                return []
            found, out = doc.FindAll(4, uia.CreatePropertyCondition(30003, kind)), []
            for i in range(min(found.Length, 500)):
                e = found.GetElement(i)
                try:
                    out.append(((e.CurrentName or "").strip(), bool(e.CurrentHasKeyboardFocus), e))
                except Exception:
                    continue
            return out
        except Exception as exc:
            print(f"[whatsapp] couldn't read the page: {str(exc)[:80]}")
            return []

    def messages(self, last: int = 40) -> list[dict]:
        """[{"sender", "text", "mine", "time"}] of the chat that is open, oldest first. Text only: works behind other windows and
        minimised, clicks nothing, takes about 0.3 s."""
        try:
            client = self.auto.uiautomation._AutomationClient.instance()
            uia, core = client.IUIAutomation, client.UIAutomationCore
            doc = uia.ElementFromHandle(self.hwnd).FindFirst(4, uia.CreatePropertyCondition(30003, 50030))
            pattern = doc.GetCurrentPattern(10014).QueryInterface(core.IUIAutomationTextPattern)
            every, out, sender = uia.CreateTrueCondition(), [], ""
            want = uia.CreateCacheRequest()  # types and names of a whole row in one trip to WhatsApp, not one per piece
            want.AddProperty(30003)
            want.AddProperty(30005)
            for row in [r for name, _, r in self._page(50029) if not name][-last:]:  # the chat list's rows have a name, a message's row doesn't
                try:
                    raw, kids = pattern.RangeFromChild(row).GetText(4000), row.FindAllBuildCache(4, every, want)
                    parts = [(e.CachedControlType, (e.CachedName or "").strip()) for e in (kids.GetElement(i) for i in range(min(kids.Length, 40)))]
                except Exception:
                    continue
                m = parse_message(raw, parts, sender)
                if m:
                    sender = m["sender"]
                    out.append(m)
            return out[-last:]
        except Exception as exc:
            print(f"[whatsapp] couldn't read the messages: {str(exc)[:80]}")
            return []

    def searching(self) -> bool:
        """The keyboard is in the search box: not in a message box, and not in a file preview's caption (Enter sends there)."""
        return any(focus and not _BOX.match(name) and "caption" not in name.lower() for name, focus, _ in self._page(50004)) and not self.previewing()

    def take_back(self, text: str) -> None:
        """You cancelled: empty the box, but only if it holds nothing but his own text."""
        b = self.box()
        if b and b[2] and b[1] and _norm(b[1]) == _norm(text) and self.in_front():
            self.keys("ctrl+a")
            self.keys("backspace")

    def clear_search(self) -> None:
        """Take the name out of the search box, or the chat list stays filtered and unread chats can't be seen."""
        if not self.in_front() or self.previewing():
            return
        self.keys("ctrl+f")
        self.wait(0.2)
        if self.in_front() and self.searching():
            self.keys("ctrl+a")
            self.keys("backspace")

    def results(self) -> list[str]:
        return [name for name, _, _ in self._page(50029) if name]

    def header(self) -> str:
        """The name on top of the open chat."""
        for name, _, _ in self._page(50000):
            m = _HEADER.match(name)
            if m:
                return m.group("who")
        return ""

    def previewing(self) -> bool:
        """A file is waiting to be sent."""
        return any(_SEND_FILE.match(name) for name, _, _ in self._page(50000))

    def shows(self, name: str) -> bool:
        """The preview is up, has the keyboard, and holds this one file."""
        buttons = [n for n, _, _ in self._page(50000)]
        if not any(re.match(r"send\s+1\b", n, re.I) for n in buttons):
            return False
        named = [n for n in buttons if re.search(r"\bitem \d+ of \d+", n, re.I)]
        stem = _norm(name.rsplit(".", 1)[0])[:24]
        if named and stem and re.search(r"\.\w{2,5}\b", named[0]) and stem not in _norm(named[0]):
            return False  # it names another file
        return any(focus and not _BOX.match(n) for n, focus, _ in self._page(50004))

    def _push(self, label: str) -> bool:
        for name, _, e in self._page(50000):
            if name.lower() == label.lower():
                try:
                    self.auto.Control.CreateControlFromElement(e).GetInvokePattern().Invoke()
                    return True
                except Exception:
                    return False
        return False

    def discard(self) -> None:
        """Close a preview without sending it."""
        for _ in range(3):
            if not self.previewing():
                return
            self._push("Discard") or self._push("Remove attachment")
            self.wait(0.7)

    def clipboard(self):
        try:
            return self.auto.GetClipboardText()
        except Exception:
            return None

    def restore(self, old) -> None:
        if old:
            try:
                self.auto.SetClipboardText(old)
            except Exception:
                pass

    def box(self):
        """(label of the open chat's message box, its text, does it have the keyboard) or None."""
        for name, focus, e in self._page(50004):
            if _BOX.match(name):
                try:
                    text = self.auto.Control.CreateControlFromElement(e).GetTextPattern().DocumentRange.GetText(-1) or ""
                except Exception:
                    return name, None, focus
                text = text.replace("\u200b", "").replace("\ufeff", "").strip()
                return name, ("" if _BOX.match(text) else text), focus
        return None

    def leave(self) -> None:
        """Go back to the window you were in. WhatsApp ends up as it was: minimised or behind it."""
        try:
            import system_tools
            u = system_tools._user32()
            if self.before and u.IsWindow(self.before) and system_tools._top_level(self.before) != system_tools._top_level(self.hwnd):
                if self.in_front():
                    system_tools._force_foreground(self.before)
                if self.was_small:
                    u.ShowWindow(self.hwnd, 7)  # minimised, without taking the keyboard
        except Exception as exc:
            print(f"[whatsapp] couldn't go back to your window: {str(exc)[:80]}")

    def wait(self, s: float) -> None:
        time.sleep(s)


def _same(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    return bool(a) and bool(b) and (a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.92)


LOST = "WhatsApp lost focus, so nothing was sent."


def _who(s, box) -> str:
    """Whose chat is open: the message box says so, or the header when the box only has a phone number."""
    who = (_BOX.match(box[0]).group("who") or "").strip()
    if not who or _NUMBER.match(who):
        return s.header() or who
    return who


def _open_chat(s, chat: str) -> tuple[bool, str]:
    """Open exactly this chat and check its name. (ready to type, why not)"""
    if s.previewing():
        return False, "There's a file waiting in WhatsApp that you haven't sent, so I left it alone."
    box = s.box()
    if not (box and box[2] and _same(_who(s, box), chat)):  # already there: nothing to search for
        for _ in range(2):
            if not s.in_front():
                return False, LOST
            s.keys("ctrl+f")
            s.wait(0.25)
            if s.searching():
                break
            s.keys("escape")  # something was open over the chat list
            s.wait(0.2)
        else:
            return False, "I couldn't get to WhatsApp's search box, so nothing was sent."
        if not s.in_front():
            return False, LOST
        s.keys("ctrl+a")
        s.paste(" ".join(re.sub(r"[^\w\s.'&+-]", " ", chat).split()) or chat)  # emojis in a name only confuse the search
        want = _norm(chat)
        for _ in range(16):
            turnctl.checkpoint()
            s.wait(0.15)
            if any(want and want in _norm(r) for r in s.results()):
                s.wait(0.25)
                break
        else:
            return False, f"I can't find a chat called {chat} in WhatsApp, so nothing was sent."
        if not s.in_front():
            return False, LOST
        s.keys("enter")
        box = None
        for _ in range(20):
            turnctl.checkpoint()
            s.wait(0.15)
            box = s.box()
            if box and box[2] and _same(_who(s, box), chat):
                break
        if not box:
            return False, f"I couldn't open the chat with {chat}, so nothing was sent."
    who = _who(s, box)
    if not _same(who, chat):
        return False, f"WhatsApp opened {who or 'a chat I cannot identify'} instead of {chat}, so nothing was sent."
    if box[1]:
        return False, f"You have an unsent message to {chat} in WhatsApp, so I left it alone."
    if not box[2]:
        return False, f"The chat with {chat} is open, but I couldn't get into its message box, so nothing was sent."
    return (True, "") if s.in_front() else (False, LOST)


def _finish(s, old) -> None:
    try:
        s.clear_search()
    except Exception as exc:
        print(f"[whatsapp] search not cleared: {str(exc)[:80]}")
    s.restore(old)
    s.leave()


def send(chat: str, text: str, screen=None) -> tuple[bool, str]:
    """(sent for certain, what to say). chat: the exact name of the chat in WhatsApp."""
    s = screen or Screen()
    if not s.open():
        return False, "I couldn't bring WhatsApp to the front, so nothing was sent."
    old = s.clipboard()
    try:
        ok, why = _open_chat(s, chat)
        if not ok:
            return False, why
        turnctl.checkpoint()
        s.paste(text)
        s.wait(0.25)
        if turnctl.CANCEL.is_set():
            s.take_back(text)
            turnctl.checkpoint()
        now = s.box()
        if now is None or not _same(_who(s, now), chat):
            return False, "The chat changed while I was typing, so I stopped before sending."
        if now[1] is not None and _norm(text)[:60] not in _norm(now[1]):
            return False, "The text didn't land in the box, so nothing was sent."
        if not s.in_front():
            return False, "WhatsApp lost focus; the message is typed in but not sent."
        if turnctl.CANCEL.is_set():
            s.take_back(text)
            turnctl.checkpoint()
        s.keys("enter")
        for _ in range(12):
            s.wait(0.15)
            now = s.box()
            if now and now[1] == "":
                return True, f"Sent to {chat} on WhatsApp."
        if now and now[1]:
            return False, "The message is still in the box, so it was not sent."
        return False, f"I pressed send, but I can't tell whether it reached {chat}. Have a look; I won't try again by myself."
    finally:
        _finish(s, old)


def send_file_to(chat: str, path, screen=None) -> tuple[bool, str]:
    return send_files_to(chat, [path], screen)


def send_files_to(chat: str, paths, screen=None) -> tuple[bool, str]:
    """(all sent for certain, what to say). One after the other, checking the chat before each; stops at the first problem."""
    from pathlib import Path
    s = screen or Screen()
    if not s.open():
        return False, "I couldn't bring WhatsApp to the front, so nothing was sent."
    old, gone, paths = s.clipboard(), [], [Path(p) for p in paths]
    try:
        for p in paths:
            if gone:
                s.wait(0.6)  # the chat takes the keyboard back
            try:
                ok, why = _one_file(s, chat, p)
            except turnctl.Cancelled:
                if gone:
                    print(f"[whatsapp] stopped after {len(gone)} of {len(paths)} files")
                raise
            if not ok:
                return False, why if not gone else f"{spoken_list(gone)} went to {chat}, but {spoken_file(p)} didn't go through. " + why.replace("so nothing was sent", "so I stopped").replace("nothing was sent", "I stopped")
            gone.append(p)
        return True, f"Sent {spoken_list(gone) if len(gone) <= 4 else str(len(gone)) + ' files'} to {chat} on WhatsApp."
    finally:
        _finish(s, old)


def _one_file(s, chat: str, path) -> tuple[bool, str]:
    """Presses Enter only while WhatsApp shows this file's preview."""
    ok, why = _open_chat(s, chat)
    if not ok:
        return False, why
    try:
        s.paste_file(str(path))
        for _ in range(24):
            turnctl.checkpoint()
            s.wait(0.25)
            if s.shows(path.name):
                break
        else:
            s.discard()
            return False, "WhatsApp didn't show the file, so nothing was sent."
        if not _same(s.header() or chat, chat):
            s.discard()
            return False, "The chat changed, so I stopped before sending."
        turnctl.checkpoint()
    except turnctl.Cancelled:
        s.discard()
        raise
    if not s.in_front():
        return False, "WhatsApp lost focus; the file is waiting there but not sent."
    s.keys("enter")
    for _ in range(40):
        s.wait(0.25)
        if not s.previewing():  # the preview closed by itself: it went into the chat
            return True, f"Sent {spoken_file(path)} to {chat} on WhatsApp."
    return False, f"I pressed send, but I can't tell whether {spoken_file(path)} reached {chat}. Have a look; I won't try again by myself."


def spoken_short(paths) -> str:
    """For many files: "10 files: A, B, C and 7 more". Up to four are all named."""
    full = spoken_list(paths)
    return full if len(paths) <= 4 or full[:1].isdigit() else f"{len(paths)} files, {', '.join(spoken_file(p) for p in paths[:3])} and {len(paths) - 3} more,"


def spoken_list(paths) -> str:
    names = [spoken_file(p) for p in paths]
    if len(names) > 1 and len(set(names)) == 1:  # "the photo and the photo"
        return f"{len(names)} {names[0].removeprefix('the ')}s"
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}" if names else "nothing"


def spoken_file(path) -> str:
    """"the photo" for IMG-20261203-WA0030.jpg: nobody wants that read out. Real names stay."""
    stem, ext = path.stem, path.suffix.lower()
    kind = "photo" if ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".bmp") else "video" if ext in (".mp4", ".mov", ".mkv", ".webm") else "file"
    coded = re.fullmatch(r"(?:img|vid|dsc|pxl|screenshot|screen shot|whatsapp (?:image|video)|photo|image|aud|doc)?[\W_\d]*(?:wa|at|am|pm|copy|[a-f\d]{8,}|[\W_\d])*", stem, re.I)
    return f"the {kind}" if coded else path.name


def which_file(words: str):
    """The file meant by "this", "the presentation you made", "what I just downloaded", a path or a name; None when unsure."""
    from pathlib import Path
    w = (words or "").strip().strip('"')
    p = Path(w)
    if len(w) > 3 and p.is_absolute() and p.is_file():
        return p
    low = w.lower()
    if re.fullmatch(r"(?:this|it|that)?\s*(?:file|one|photo|picture|document)?", low):
        import selection
        files = selection.explorer_files()
        if len(files) == 1:
            return files[0]
        if files:
            return None
    if re.search(r"download", low):
        import desktop
        fs = desktop.recent_downloads()
        return fs[0] if fs else None
    import documents
    last = Path(documents._state().get("last", "") or "x")
    if last.is_file() and (re.search(r"\byou\s+(?:just\s+)?made\b|\bjust\s+made\b", low) or re.fullmatch(r"(?:it|this|that|(?:the|my)\s+(?:last\s+)?(?:presentation|slides|deck|document|report|essay|pdf|file))", low)):
        return last
    import file_tools
    best = file_tools.find_best(re.sub(r"\b(?:the|my|file|called|named)\b", " ", w))
    return best


_COUNT = {"two": 2, "both": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_NOT_NAMES = r"\b(?:the|these|those|this|that|both|all|every|everything|of|them|my|two|three|four|five|six|\d|files?|selected|in|there|please|and|whole|folder|contents?)\b"


def how_many(words: str) -> int:
    """2 for "these two files", 0 when no number was said."""
    m = re.search(r"\b(two|both|three|four|five|six|[2-9])\b", (words or "").lower())
    return (_COUNT.get(m.group(1)) or int(m.group(1))) if m else 0


def find_folder(name: str):
    """The folder called this: a full path, Downloads and the like, one that's open on screen, or one directly in C:, your home or your personal folders."""
    import os
    from pathlib import Path
    import file_tools
    w = (name or "").strip().strip('".')
    p = Path(w)
    if len(w) > 3 and p.is_absolute():
        return p if p.is_dir() else None
    q = _norm(re.sub(r"\bfolder\b", "", w, flags=re.I))
    if len(q) < 3:
        return None
    if w.lower().split(" folder")[0] in file_tools.KNOWN:
        return Path(file_tools.KNOWN[w.lower().split(" folder")[0]])
    places = []
    try:
        import selection
        places += [x["folder"] for x in selection.folder_windows() if x["folder"].is_dir()]
    except Exception:
        pass
    for root in (Path(os.environ.get("SystemDrive", "C:") + "\\"), Path.home(), *(Path(file_tools.KNOWN[k]) for k in ("desktop", "documents", "downloads"))):
        try:
            places += [d for d in root.iterdir() if d.is_dir() and not d.name.startswith((".", "$"))]
        except OSError:
            continue
    same = [d for d in places if _norm(d.name) == q]
    if same:
        return same[0]
    near = sorted(((difflib.SequenceMatcher(None, _norm(d.name), q).ratio(), str(d)) for d in {str(x): x for x in places}.values()), reverse=True)
    return Path(near[0][1]) if near and near[0][0] >= 0.84 and (len(near) == 1 or near[0][0] - near[1][0] >= 0.04) else None


def _words(s: str) -> set:
    return set(re.findall(r"[a-z0-9]{3,}", (s or "").lower())) - {"the", "and", "one", "ones", "for", "file", "files", "with", "other", "this", "that", "these", "those", "not", "all", "both", "version", "copy", "new"}


def pick_named(words: str, files: list) -> list:
    """The files whose names were said: "Give It Back and the moon one". Whole names first, then a word only one of them has."""
    left, out = _norm(words), []
    for p in sorted(files, key=lambda p: -len(_norm(p.stem))):
        n = _norm(p.stem)
        if len(n) >= 3 and n in left:
            left, _ = left.replace(n, " ", 1), out.append(p)
    said = _words(words)
    for p in out:
        said -= _words(p.stem)
    for p in files:
        others = {w for o in files if o != p for w in _words(o.stem)}
        if p not in out and said & (_words(p.stem) - others):
            out.append(p)
    return [p for p in files if p in out]


def _choose(words: str, files: list) -> list:
    """An answer to "which ones?": all of them, all but one, or names."""
    if re.search(r"\b(?:except|but\s+not|not\s+the|without|apart\s+from)\b", words, re.I):
        no = pick_named(re.split(r"\b(?:except|but\s+not|not\s+the|without|apart\s+from)\b", words, maxsplit=1, flags=re.I)[1], files)
        return [p for p in files if p not in no] if no else []
    named = pick_named(words, files)
    return named or (list(files) if re.search(r"\b(?:all|every|everything)\b", words, re.I) else [])


def which_files(words: str, folder: str = "") -> tuple[list, str]:
    """(the files meant, or [], and why not)."""
    from pathlib import Path
    words = (words or "").strip()
    if not folder:
        paths = [Path(x.strip().strip('"')) for x in re.split(r"[\n;|]|,\s*(?=[A-Za-z]:\\)|\s+and\s+(?=[A-Za-z]:[\\/])", words) if x.strip()]
        if paths and all(p.is_absolute() for p in paths):
            if all(p.is_file() for p in paths):
                return paths, ""
            if len(paths) == 1 and paths[0].is_dir():
                folder, words = str(paths[0]), ""
    if folder:
        d = find_folder(folder)
        if d is None:
            return [], f"I can't find a folder called {folder}. Open it and select the files, then tell me to send these files."
        files = sorted((p for p in d.iterdir() if p.is_file() and not p.name.startswith((".", "~$")) and p.name.lower() not in ("desktop.ini", "thumbs.db")), key=lambda p: p.name.lower())
        if not files:
            return [], f"There are no files in {d.name}."
        got, n = pick_named(words, files), how_many(words)
        if got and (not n or n == len(got)):
            return got, ""
        rest = re.sub(r"[^\w]+", "", re.sub(_NOT_NAMES, " ", words, flags=re.I))
        if not rest and (len(files) == n or not n and (len(files) == 1 or re.search(r"\b(?:all|every)", words, re.I))):
            return files, ""
        names = ", ".join(p.stem for p in files[:6]) + (f" and {len(files) - 6} more" if len(files) > 6 else "")
        count = next((w for w, k in _COUNT.items() if k == n), str(n)) + " " if n else "ones "
        why = f"There {'is' if len(files) == 1 else 'are'} {len(files)} file{'' if len(files) == 1 else 's'} in {d.name}: {names}. Which {count}do you mean?"
        answer = turnctl.ask_text(why)
        got = _choose(answer, files) if answer else []
        return (got, "") if got else ([], why + " Nothing was sent.")
    if re.search(r"\bfiles\b|\bthese\b|\bthose\b|\bboth\b", words, re.I) and not re.sub(r"[^\w]+", "", re.sub(_NOT_NAMES, " ", words, flags=re.I)):
        import selection
        n = how_many(words)
        got = selection.selected_files(n)
        if got and (not n or n == len(got)):
            return got, ""
        return [], (f"You have {len(got)} selected, not {n}: {spoken_list(got)}. " if got else "No files are selected in a folder window. ") + "Select the right ones, or tell me which folder they are in."
    one = which_file(words)
    if one:
        return [one], ""
    try:  # names of files in a folder that's open on screen
        import selection
        for w in selection.folder_windows():
            if w["folder"].is_dir():
                got = pick_named(words, [p for p in w["folder"].iterdir() if p.is_file()])
                if got:
                    return got, ""
    except Exception:
        pass
    parts = [x.strip() for x in re.split(r",|\band\b", words) if x.strip()]
    found = [which_file(x) for x in parts] if len(parts) > 1 else [None]
    return (found, "") if all(found) else ([], f"I couldn't tell which file you mean by {words or 'that'}. Select it in its folder, or tell me its name and folder.")


def send_whatsapp_file(recipient: str, file: str, folder: str = "") -> str:
    """Send one or more files (presentation, photo, PDF...) to someone on WhatsApp. Always asks first, naming the files and the person.

    Args:
        recipient: The person or group as the user said it.
        file: Which file or files, in the user's words: "the presentation you made", "this", "these two files", "Report and Budget", a name or a full path.
        folder: The folder they are in, if the user named one: "Some Folder", "C:/Work". Else empty.
    """
    if not recipient.strip() or recipient.lower().strip() in ("him", "her", "them", "it"):
        return "I don't know who that is, so nothing was sent. Say their name."
    files, why = which_files(file, folder)
    return send_files(recipient, files) if files else why


def send_files(recipient: str, files: list) -> str:
    """Ask once, naming everything, then send. Not a tool: the files are known exactly here."""
    import people
    if len(files) > 10:
        return f"That's {len(files)} files. I send up to ten at a time, so nothing was sent."
    for p in files:
        if p.is_dir():
            return f"{p.name} is a folder, and WhatsApp only takes files. Nothing was sent."
        if p.suffix.lower() in (".exe", ".bat", ".cmd", ".ps1", ".msi", ".vbs", ".js", ".scr", ".env", ".key", ".pem", ".kdbx"):
            return f"I don't send {p.suffix} files, so nothing was sent."
    who, how = people.find(recipient)
    chat = (who["whatsapp"] or who["name"]) if who else recipient.strip()
    if not turnctl.can_ask() and turnctl._state["source"] != "typed":
        return "I need you there to confirm before I send a file."
    print(f"[whatsapp] files: {', '.join(p.name for p in files)}")
    if not turnctl.ask_yes_no(f"Send {spoken_short(files)} to {who['name'] if who else chat} on WhatsApp?"):
        return "Okay, nothing was sent."
    if who and how in ("sound", "fuzzy"):
        people.heard_as(who["name"], recipient)
    ok, reply = send_files_to(chat, files)
    return reply.replace(chat, who["name"]) if who else reply


def send_whatsapp_message(recipient: str, message: str) -> str:
    """Send a WhatsApp message to one person or group from the desktop app.

    Args:
        recipient: The person or group as the user said it (never "him" or "her": work out who is meant first).
        message: Only the message itself, exactly as dictated.
    """
    import people
    recipient, message = (recipient or "").strip(), (message or "").replace("\\n", "\n").strip()
    if not recipient:
        recipient = turnctl.ask_text("Who to?")
    if not message:
        message = turnctl.ask_text("What should I say?")
    if not recipient or not message:
        return "Nothing was sent: I need a name and a message."
    if recipient.lower() in ("him", "her", "them", "he", "she", "they", "it"):
        return "I don't know who that is, so nothing was sent. Say their name."
    if EXACT["chat"] and recipient == EXACT["name"]:
        ok, reply = send(EXACT["chat"], message)
        return f"Sent '{' '.join(message.split())}' to {recipient} on WhatsApp." if ok else reply
    p, how = people.find(recipient)
    chat = (p["whatsapp"] or p["name"]) if p else recipient
    if how == "fuzzy" and not turnctl.ask_yes_no(f"Do you mean {p['name']}?"):
        return "Okay, nothing was sent. Say the name again."
    ok, reply = send(chat, message)
    if ok and p and how in ("sound", "fuzzy"):
        people.heard_as(p["name"], recipient)
    return f"Sent '{' '.join(message.split())}' to {chat} on WhatsApp." if ok else reply


TOOLS = [send_whatsapp_message, send_whatsapp_file]
