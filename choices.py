""""Which one?" lists: up to 6 items, open for 120 seconds. "The second one", "number 3", "last", "none of them"."""
import difflib
import re
import time

import timeparse as tp

_open: dict = {}
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6}


def offer(question: str, items: list[str], pick) -> str:
    """pick(index) runs the choice and returns what to say."""
    items = items[:6]
    _open.clear()
    _open.update(items=items, pick=pick, t=time.time(), title=question)
    _publish()
    return f"{question} " + ", ".join(f"{i + 1}, {x}" for i, x in enumerate(items)) + "?"


def _publish() -> None:
    """The dashboard is another program: it shows the open list from this file."""
    import activity
    import config
    try:
        activity.write_json_atomic(config.APPDATA_DIR / "choices.json", {"items": _open.get("items", []), "t": _open.get("t", 0), "title": _open.get("title", "")})
    except OSError:
        pass


def shown() -> dict:
    """For the dashboard: the list that is open right now, or {}."""
    import json
    import config
    try:
        d = json.loads((config.APPDATA_DIR / "choices.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if d.get("items") and time.time() - d.get("t", 0) < 120 else {}


def current() -> dict:
    return {"title": _open["title"], "items": _open["items"]} if _open and time.time() - _open["t"] < 120 else {}


def index_of(text: str, items: list[str]):
    """0-based index, -1 for "none", None when the sentence isn't an answer to the list."""
    t = tp.digits(re.sub(r"[^\w\s']", " ", text.lower())).strip()
    if re.fullmatch(r"(?:no\s+)?(?:none(?: of (?:them|these|those))?|neither|never ?mind|cancel|forget it|no|nope)", t):
        return -1
    if len(t.split()) <= 6:
        m = re.search(r"\b(?:number|option|item)\s+(\d)\b", t) or re.fullmatch(r"(?:the\s+)?(\d)(?:\s+(?:please|one))?", t)
        n = int(m.group(1)) if m else next((v for k, v in _ORD.items() if re.search(rf"\b{k}\b", t)), 0)
        if re.search(r"\blast\b", t):
            n = len(items)
        if 1 <= n <= len(items):
            return n - 1
        words = re.sub(r"^(?:the|open|play|it's|its)\s+|\s+(?:one|1|please)$", "", t)
        scored = sorted(((difflib.SequenceMatcher(None, words, x.lower()).ratio() + (0.4 if words and words in x.lower() else 0), i)
                         for i, x in enumerate(items)), reverse=True)
        if scored and scored[0][0] >= 0.72 and (len(scored) == 1 or scored[0][0] - scored[1][0] > 0.08):
            return scored[0][1]
    return None


def answer(text: str) -> str:
    """'' if no list is open or this isn't an answer to it."""
    if not current():
        return ""
    i = index_of(text, _open["items"])
    if i is None:
        return ""
    pick = _open["pick"]
    _open.clear()
    _publish()
    return "Okay, none of them." if i < 0 else str(pick(i))


def click(i: int) -> str:
    """A click from the dashboard (-1 closes the list)."""
    if not current():
        return ""
    pick, n = _open["pick"], len(_open["items"])
    _open.clear()
    _publish()
    return str(pick(i)) if 0 <= i < n else ""
