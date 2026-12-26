"""Long-term memory extras on top of memories.md: refuse secrets, "forget that ...", "shall I replace that?", and picking the
few facts that matter for a sentence. Facts stay in Chat_Memories/memories.md, one dated line each."""
import re
from collections import Counter

import config
import memory
import turnctl

_SECRET = re.compile(r"\b(?:pass\s?word|passcode|pin(?:\s+(?:code|number))?|cvv|card\s+number|credit\s+card|debit\s+card|secret\s+key|api\s+key|recovery\s+(?:code|phrase)|seed\s+phrase|otp)\b", re.I)
_STOP = set("the a an my is are was were i you he she it they that this to of in on at for and or with his her their your be has have do does what who when where".split())


def _words(s: str) -> set:
    return {re.sub(r"(?:'s|s)$", "", w) for w in re.findall(r"[a-z0-9']+", s.lower())} - _STOP


def lines() -> list[str]:
    return [x for x in memory._read(memory.MEMORIES_FILE, limit=200000).splitlines() if x.strip().startswith("- ")]


def is_secret(fact: str) -> bool:
    import redact
    return bool(_SECRET.search(fact) and re.search(r"\d|\bis\b|:", fact)) or "[hidden]" in redact.clean(fact)


def _topic(fact: str):
    """("my favourite colour", "blue") for "my favourite colour is blue", else None."""
    f = re.sub(r"^-\s*(?:\[[^\]]*\]\s*)?", "", fact).strip(" .")
    m = re.match(r"(?P<k>(?:my|the user'?s?|user'?s?|[A-Z]\w+'s)\s+[\w' -]{2,40}?)\s+(?:is|are|=)\s+(?P<v>.+)$", f, re.I)
    if not m:
        return None
    return frozenset(_words(re.sub(r"^(?:my|the user'?s?|user'?s?)\s+", "", m.group("k"), flags=re.I))), m.group("v").strip().lower()


def conflict(fact: str) -> str:
    new = _topic(fact)
    for x in lines() if new and new[0] else []:
        old = _topic(x)
        if old and old[0] == new[0] and old[1] != new[1]:
            return x
    return ""


def _rewrite(drop: str, add: str = "") -> None:
    with memory._file_lock:
        text = memory.MEMORIES_FILE.read_text(encoding="utf-8")
        keep = [x for x in text.splitlines() if x != drop]
        tmp = memory.MEMORIES_FILE.with_suffix(".tmp")
        tmp.write_text("\n".join(keep) + "\n", encoding="utf-8")
        tmp.replace(memory.MEMORIES_FILE)


def save_memory(fact: str) -> str:
    """Saves an important long-term fact, preference or rule about the user. Never passwords, PINs or card numbers.

    Args:
        fact: The information to remember, as one clear sentence in the user's own words.
    """
    if is_secret(fact):
        return "I don't keep passwords, PINs or card numbers. A password manager is the place for that."
    old = conflict(fact)
    if old:
        was = re.sub(r"^-\s*(?:\[[^\]]*\]\s*)?", "", old)
        if turnctl.can_ask():
            if turnctl.ask_yes_no(f"I have: {was} Shall I replace that?"):
                _rewrite(old)
            else:
                return "Okay, I kept what I had."
    if any(_words(re.sub(r"\[[^\]]*\]", "", x)) == _words(fact) for x in lines()):
        return "I already know that."
    return memory.save_memory(fact)


def forget_memory(about: str) -> str:
    """Forget something saved in long-term memory. Always asks first.

    Args:
        about: What to forget, e.g. "my favourite colour".
    """
    q = _words(re.sub(r"\b(?:forget|remember|everything|about|anything)\b", " ", about, flags=re.I))
    scored = sorted(((len(q & _words(x)) / max(1, len(q)), x) for x in lines()), reverse=True)
    if not q or not scored or scored[0][0] < 0.6:
        return "I don't have anything saved about that."
    x = scored[0][1]
    said = re.sub(r"^-\s*(?:\[[^\]]*\]\s*)?", "", x)
    if not turnctl.can_ask() and turnctl._state.get("source") not in ("typed", "text") or not turnctl.ask_yes_no(f"Forget this: {said}?"):
        return "Okay, I kept it."
    _rewrite(x)
    return "Forgotten."


def relevant(text: str, n: int = 3) -> list[str]:
    """The best few saved facts for this sentence: rare words count more."""
    all_ = lines()
    df = Counter(w for x in all_ for w in _words(x))
    q = _words(text)
    s = sorted(((sum(1 / df[w] for w in q & _words(x)), x) for x in all_), reverse=True)
    return [re.sub(r"^-\s*(?:\[[^\]]*\]\s*)?", "", x) for v, x in s[:n] if v > 0]


TOOLS = [save_memory, forget_memory]
