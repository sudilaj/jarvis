"""Turn control: Esc-to-cancel, spoken yes/no confirmations, and the current turn's audio stream.

- CANCEL is set when Esc is pressed during a turn. Tools, the brain loop and speech check it.
- ask_yes_no() speaks a question and listens for the answer (voice turns only). Typed commands count as
  already confirmed: typing the command is the confirmation.
"""
import re
import threading
import time

import config

CANCEL = threading.Event()
_state = {"busy": False, "stream": None, "source": "", "asker": None}
VK_ESCAPE = 0x1B


class Cancelled(BaseException):
    """Raised at checkpoints after Esc. BaseException so `except Exception` blocks don't swallow it."""


def begin(source: str, stream=None, asker=None) -> None:
    """asker: for remote turns (Telegram), a function that asks yes/no in the chat instead of by voice."""
    CANCEL.clear()
    import bargein
    bargein.take()  # nothing left over from the last turn
    _state.update(asking=False, asked=False, busy=True, stream=stream, source=source, asker=asker)


def end() -> None:
    _state.update(busy=False, stream=None, source="", asker=None)


def busy() -> bool:
    return _state["busy"]


def source() -> str:
    """Who the running turn belongs to ("wake", "typed", "telegram", "chat" ...), "" when there is none."""
    return _state["source"] if _state["busy"] else ""


def remote() -> bool:
    """The turn came from the phone or from something that runs by itself: nobody is at the keyboard."""
    return _state["asker"] is not None


OWN_BACK = {"t": 0.0}  # when he last pressed Backspace himself: only yours stops the live replies


def checkpoint() -> None:
    if CANCEL.is_set():
        raise Cancelled()


_own_esc = {"until": 0.0}


class own_esc:
    """with turnctl.own_esc(): press Esc in another program. His own Esc must not count as you cancelling
    (24 Dec 2026: he cleared WhatsApp's search with it and cancelled the message he was sending)."""

    def __enter__(self):
        _own_esc["until"] = time.time() + 5

    def __exit__(self, *exc):
        _own_esc["until"] = time.time() + 0.15  # the watcher looks every 25 ms


def _esc_watcher() -> None:
    import ctypes
    get = ctypes.windll.user32.GetAsyncKeyState
    get(VK_ESCAPE)  # clear the "pressed since last call" bit
    while True:
        time.sleep(0.025)
        if not _state["busy"]:
            get(VK_ESCAPE)
            continue
        if time.time() < _own_esc["until"]:
            get(VK_ESCAPE)
            continue
        if get(VK_ESCAPE) & 0x8000 and not CANCEL.is_set():
            print("[cancel] Esc pressed - cancelling this turn")
            CANCEL.set()
            try:
                import island
                island.set_state("idle")
            except Exception:
                pass


def start_esc_watcher() -> None:
    threading.Thread(target=_esc_watcher, daemon=True, name="esc-watcher").start()


# ---------------------------------------------------------------- yes / no

_YES = re.compile(r"\b(yes|yeah|yep|yup|sure|do it|go ahead|send it|confirm|correct|ok(?:ay)?|affirmative|please do|of course)\b", re.I)
_NO = re.compile(r"\b(no|nope|nah|don'?t|do not|cancel|stop|never ?mind|wait|hold on|negative)\b", re.I)


def parse_yes_no(text: str):
    t = (text or "").lower()
    if re.search(r"don'?t (?:need to )?ask|no need to ask|(?:don'?t|do not) need my permission|it was a yes", t):
        return True  # "Don't ask me, do it" / "Yes, but you don't need my permission"
    words = re.findall(r"[a-z']+", t)
    while words and words[0] in ("uh", "um", "er", "erm", "oh", "well", "hmm"):
        words.pop(0)
    if words:  # the first real word decides: "Sure is yes, no?" -> yes, "No, thank you" -> no
        lead = " ".join(words[:2])
        if _NO.match(lead):
            return False
        if _YES.match(lead):
            # "Okay, don't send it" starts with a yes-word but is a no; "Yes. No, wait" is unclear: ask again
            rest = t[_YES.search(t).end():]
            if re.fullmatch(r"[\s,.!-]*(?:no|nope|nah)(?:\s+(?:thanks|thank you|way))?[\s.!]*", rest):  # "ok no", "yeah nah"
                return False if words[0] in ("ok", "okay", "yeah", "yep", "sure") else None
            if re.search(r"\b(?:don'?t|do not|never ?mind|cancel|stop|forget it|leave it)\b", rest):
                return False
            if re.search(r"\b(?:no|nope|nah|wait|hold on|not yet)\b(?!\s*\?*\s*$)", rest) or \
                    re.search(r"[.!?,]\s*(?:no|nope|nah|wait|hold on|not yet)\s*[.!]*$", rest) or \
                    re.match(r"\s*(?:it|that|this)?\s*[?]\s*(?:no|nope|nah)\b", rest):
                return None
            return True
    no, yes = bool(_NO.search(t)), bool(_YES.search(t))
    if no and not yes:
        return False
    if yes and not no:
        return True
    return None


def can_ask() -> bool:
    """True when a question can really reach the user (voice or Telegram); typed and background turns can't ask."""
    return _state["asker"] is not None or _state["stream"] is not None


def ask_yes_no(question: str, tries: int = 2) -> bool:
    """Ask by voice; True only on a clear yes. Typed/text turns return True (the typing was the confirmation)."""
    if not getattr(config, "CONFIRM_RISKY", True):
        return True
    if _state["asker"]:  # remote (Telegram): ask in the chat, never assume yes
        return _state["asker"](question)
    stream = _state["stream"]
    if stream is None:
        return True
    _state["asked"] = True
    import audio
    import bargein
    import island
    for attempt in range(tries):
        checkpoint()
        bargein.take()
        _state["asking"] = True  # a question is always said in full
        try:
            audio.speak(question if attempt == 0 else "Sorry, was that a yes or a no?", CANCEL)
        finally:
            _state["asking"] = False
        checkpoint()
        wav = audio.record_command(stream, initial_wait=getattr(config, "YES_NO_SECONDS", 8.0))
        checkpoint()
        heard = audio.transcribe(wav, answering=True) if wav else ""
        LAST_ANSWER["text"] = heard
        print(f"[confirm] {question!r} -> heard {heard!r}")
        answer = parse_yes_no(heard)
        if answer is not None:
            island.set_state("thinking", "Yes" if answer else "No")
            return answer
    return False


# ---------------------------------------------------------------- messages actually sent (exact text, survives restarts)

SENT_FILE = config.APPDATA_DIR / "sent_messages.json"
LAST_ANSWER = {"text": ""}  # everything the user said when answering the last yes/no question


def record_sent(recipient: str, text: str, app: str = "discord") -> None:
    import json
    try:
        items = json.loads(SENT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        items = []
    items.append({"to": recipient, "app": app, "text": text, "t": time.time()})
    SENT_FILE.parent.mkdir(parents=True, exist_ok=True)
    SENT_FILE.write_text(json.dumps(items[-30:], ensure_ascii=False, indent=1), encoding="utf-8")


def sent_messages(limit: int = 6) -> list[dict]:
    import json
    try:
        return json.loads(SENT_FILE.read_text(encoding="utf-8"))[-limit:]
    except (OSError, ValueError):
        return []


def last_sent_to(name: str):
    """The last message sent to someone (matched loosely: 'friend1' finds Friend1 / friend1_username)."""
    import difflib
    n = _plain(name)
    best, score = None, 0.0
    for m in reversed(sent_messages(30)):
        to = _plain(m["to"])
        s = 1.0 if n and (n in to or to in n) else difflib.SequenceMatcher(None, n, to).ratio()
        if s > score + 0.01:
            best, score = m, s
    return best if score >= 0.6 else None


# ---------------------------------------------------------------- "the user dictated this exact message"

USER_SAID = {"text": ""}  # the request being handled right now (set by brain.process_command)


def _plain(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", (s or "").lower()))


def user_dictated(message: str) -> bool:
    """True when the message is the user's own words from this request ("text X saying <message>"), so sending it
    needs no "Send ...?" check. Messages Jarvis wrote himself still get asked about."""
    import difflib
    said, msg = _plain(USER_SAID["text"]), _plain(message)
    if not msg or not said:
        return False
    if msg in said:
        return True
    words, n = said.split(), len(msg.split())
    best = max((difflib.SequenceMatcher(None, msg, " ".join(words[i:i + n])).ratio()
                for i in range(max(1, len(words) - n + 1))), default=0.0)
    return best >= 0.85  # small differences: Gemini trimmed "saying", fixed a typo, added punctuation


# ---------------------------------------------------------------- pending reply drafts ("reply for me")

DRAFT_SECONDS = 300
DRAFT: dict = {}            # {"to", "app", "text", "t"} - a reply Jarvis suggested and offered to send
PREAPPROVED = {"text": ""}  # text the user already said yes to: no second "Send ...?" for it


def draft_fresh() -> bool:
    return bool(DRAFT) and time.time() - DRAFT.get("t", 0) < DRAFT_SECONDS


def draft_message(recipient: str, text: str, app: str = "discord") -> str:
    """Store a reply YOU (Jarvis) wrote for the user to send to a friend, when they ask "X texted me saying ..., how
    would you reply?". After calling this, say the reply and ask "Send it to <name>?" - do NOT send it yourself.

    Args:
        recipient: Who it's for (the friend's name as the user said it).
        text: The reply you wrote: casual texting style, under 20 words.
        app: "discord" (default) or "whatsapp".
    """
    DRAFT.clear()
    DRAFT.update(to=recipient.strip(), app=(app or "discord").lower(), text=sign(text), t=time.time())
    return (f"Draft saved for {recipient} (the signature is added automatically): {DRAFT['text']!r}. "
            f"Now say the message (without the signature) and ask: Send it to {recipient}?")


def forward_message(original_recipient: str, to: str) -> str:
    """Send someone the EXACT message Jarvis already sent to another person ("send Friend3 the message you sent
    Friend1", "forward that to X too"). Never rewrite it: this resends the stored text word for word.

    Args:
        original_recipient: Who the message was first sent to, e.g. "Friend1".
        to: Who to send it to now, e.g. "Friend3".
    """
    import tools
    m = last_sent_to(original_recipient)
    if not m:
        return f"I haven't sent {original_recipient} anything recently that I can find."
    PREAPPROVED["text"] = m["text"]  # the user asked for exactly this message to go to this person
    try:
        return tools.TOOL_MAP["send_discord_message"](to, m["text"])
    finally:
        PREAPPROVED["text"] = ""


def unsir(text: str) -> str:
    """In Ultron mode, drop the "Sir" that fixed replies and tool messages carry."""
    if (getattr(config, "PERSONALITY", "") or "").lower() != "ultron" or not text:
        return text
    text = re.sub(r"\s*,\s*\b[Ss]ir\b(?=\s*[.?!,;:\-]|\s*$)", "", text)
    text = re.sub(r"\bSir\b(?=\s*[.?!;:]|\s*$)", "", text)
    return re.sub(r"(^|[.?!]\s+)Sir,\s*(\w)", lambda m: m.group(1) + m.group(2).upper(), text).strip()


def signature() -> str:
    """The sign-off of whoever is active: Jarvis "-J", Ultron "-U" ("" = none)."""
    if (getattr(config, "PERSONALITY", "") or "").lower() == "ultron":
        return (getattr(config, "ULTRON_SIGNATURE", "-U") or "").strip()
    return (getattr(config, "MESSAGE_SIGNATURE", "-J") or "").strip()


def _any_signature() -> str:
    """Regex matching either character's sign-off."""
    sigs = {"-J", "-U", (getattr(config, "MESSAGE_SIGNATURE", "") or "").strip(),
            (getattr(config, "ULTRON_SIGNATURE", "") or "").strip()}
    return "(?:" + "|".join(re.escape(s) for s in sorted(sigs - {""}, key=len, reverse=True)) + ")"


def unsigned(text: str) -> str:
    """The message without a trailing sign-off from either character."""
    return re.sub(rf"(?:^|\s+){_any_signature()}\s*$", "", (text or "").strip(), flags=re.I).strip()


def is_signed(text: str) -> bool:
    """True when the assistant wrote this one (it ends in either sign-off)."""
    return bool(re.search(rf"(?:^|\s){_any_signature()}\s*$", text or "", flags=re.I))


def sign(text: str) -> str:
    """Messages the assistant writes himself end with the signature on its own line ("...treat.\\n-J")."""
    sig = signature()
    t = (text or "").replace("\\n", "\n").strip().strip('"').strip()
    if sig:
        # the model may copy the other character's sign-off from the history: replace it
        t = unsigned(re.sub(rf"^\s*{_any_signature()}(?=\s)", "", t, flags=re.I))
        t = f"{t}\n{sig}"
    return t


def take_draft() -> dict:
    d = dict(DRAFT) if draft_fresh() else {}
    DRAFT.clear()
    return d


def listen_for_followup(seconds: float, pause: float | None = None):
    """Record a follow-up answer without the wake word. Returns the text or ''."""
    stream = _state["stream"]
    if stream is None:
        return ""
    import audio
    wav = audio.record_command(stream, initial_wait=seconds, trailing=pause)
    if not wav:
        return ""
    return audio.finish_sentence(stream, wav, audio.transcribe(wav, answering=True))


def ask_text(question: str, seconds: float = 8.0, pause: float | None = None) -> str:
    """Ask for a missing detail ("Who to?") and return the answer, or '' (typed turns can't be asked)."""
    if _state["stream"] is None:
        return ""
    _state["asked"] = True
    import audio
    import bargein
    bargein.take()
    _state["asking"] = True
    try:
        audio.speak(question, CANCEL)
    finally:
        _state["asking"] = False
    checkpoint()
    heard = listen_for_followup(seconds, pause)
    checkpoint()
    print(f"[ask] {question!r} -> heard {heard!r}")
    return heard


_address = {"n": 0}


def address(text: str) -> str:
    """Fixed replies all end in ", Sir". Keep it in about one of ADDRESS_EVERY, never in questions."""
    every = int(getattr(config, "ADDRESS_EVERY", 3) or 1)
    c = re.escape(config.USER_CALLSIGN)
    if every <= 1 or not re.search(rf",\s*{c}\s*[.!?]", text or ""):
        return text
    _address["n"] += 1
    if _address["n"] % every == 1 and not text.rstrip().endswith("?"):
        return text
    return re.sub(rf",\s*{c}(?=\s*[.!?:])", "", text)
