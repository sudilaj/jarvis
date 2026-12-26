""""Every morning at 8, tell me the weather": a spoken command on a schedule. Runs like speech, but anything that would need your
yes is refused, because nobody may be there to give it. Not while asleep, in a game or on a call (it waits up to an hour)."""
import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta

import config
import timeparse as tp

FILE = config.APPDATA_DIR / "schedules.json"
_lock = threading.Lock()
_runner = None
_NEVER = re.compile(r"\b(?:send|message|text|dm|email|delete|remove|erase|shut\s?down|restart|reboot|buy|pay|order|post|uninstall|close\s+everything|approve)\b", re.I)


def load() -> list[dict]:
    if not FILE.exists():
        return []
    return json.loads(FILE.read_text(encoding="utf-8"))


def _save(items) -> None:
    import activity
    activity.write_json_atomic(FILE, items)


def next_time(days: list[int], hour: int, minute: int, now: datetime | None = None) -> float:
    now = now or datetime.now()
    for k in range(8):
        d = (now + timedelta(days=k)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if d > now and d.weekday() in days:
            return d.timestamp()
    raise ValueError("no such day")


def add_schedule(command: str, when: str) -> str:
    """Run a spoken command regularly: "every morning tell me the weather", "every weekday at 8 open Spotify".

    Args:
        command: The command, e.g. "tell me the weather". Never sending, deleting or shutting down.
        when: e.g. "every day at 8", "weekdays at 7:30", "every Monday morning".
    """
    if _NEVER.search(command):
        return "I don't send, delete or shut anything down on a schedule: those need you to be there."
    w = when.lower()
    days = [i for i, d in enumerate(tp.DAYS) if d in w or d[:3] + "s" in w.split()] or \
        ([0, 1, 2, 3, 4] if "weekday" in w or "work day" in w else [5, 6] if "weekend" in w else list(range(7)))
    c = tp._clock(tp.digits(w))
    if c:
        h, m = c[0], c[1]
        if not c[2] and h < 12 and re.search(r"evening|afternoon|night", w):
            h += 12
    else:
        h, m = next((v for k, v in tp._PART.items() if k in w), 9), 0
    with _lock:
        items = load()
        items.append({"id": uuid.uuid4().hex[:6], "command": command.strip(" ."), "days": days, "h": h, "m": m, "next": next_time(days, h, m)})
        _save(items)
    name = "every day" if len(days) == 7 else "on weekdays" if days == [0, 1, 2, 3, 4] else "at weekends" if days == [5, 6] else "every " + " and ".join(tp.DAYS[d].capitalize() for d in days)
    return f"Okay, {name} at {datetime(2000, 1, 1, h, m).strftime('%I:%M %p').lstrip('0')}: {command.strip(' .')}."


def manage_schedules(action: str, which: str = "") -> str:
    """List or stop things that run on a schedule.

    Args:
        action: "list" or "stop".
        which: For stop: a word from the command, or "all".
    """
    with _lock:
        items = load()
        if action.lower().startswith("l"):
            return "Nothing runs on a schedule." if not items else "; ".join(f"{i['command']} at {i['h']}:{i['m']:02d}" for i in items) + "."
        q = which.lower().strip()
        left = [] if q == "all" else [i for i in items if q not in i["command"].lower()]
        if not q or len(left) == len(items):
            return "I couldn't find that one."
        _save(left)
    return "Stopped."


def tick(now: float | None = None) -> int:
    import modes
    now, n = now or time.time(), 0
    with _lock:
        items = load()
    due = [i for i in items if i["next"] <= now]
    for i in due:
        late = now - i["next"]
        if late < 3600 and modes.quiet():
            continue  # try again next minute
        with _lock:
            cur = load()
            for x in cur:
                if x["id"] == i["id"]:
                    x["next"] = next_time(x["days"], x["h"], x["m"], datetime.fromtimestamp(now))
            _save(cur)
        if late < 3600 and _runner:
            print(f"[schedule] {i['command']}")
            m = re.match(r"remind\s+me\s+(?:to|that|about)?\s*(.+)$", i["command"], re.I)
            if m:
                import announce
                announce.say(f"Reminder: {m.group(1)}.")
            else:
                _runner(i["command"])
            n += 1
    return n


def _loop() -> None:
    while True:
        time.sleep(30)
        try:
            tick()
        except Exception as exc:
            print(f"[schedule] {exc}")


def start_background(runner) -> None:
    """runner(command) runs one as if spoken, refusing every yes/no question."""
    global _runner
    _runner = runner
    threading.Thread(target=_loop, daemon=True, name="schedules").start()


TOOLS = [add_schedule, manage_schedules]
_W = r"(?P<w>every\s+(?:single\s+)?(?:day|morning|afternoon|evening|night|weekday|weekend|" + "|".join(tp.DAYS) + r")s?(?:\s+(?:morning|afternoon|evening|night))?(?:\s+at\s+[\w:.]+(?:\s*[ap]\.?m\.?|\s+(?:thirty|fifteen))?)?)"


def fast(text: str) -> str:
    t = re.sub(r"^(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+", "", text.strip(), flags=re.I).rstrip(".!")
    m = re.match(_W + r"\s*,?\s+(?:i\s+want\s+you\s+to\s+|please\s+)?(?P<c>(?:tell|open|play|read|give|check|start|set|turn|show|say|remind)\b.+)$", t, re.I)
    return add_schedule(m.group("c"), m.group("w")) if m and len(t.split()) < 25 else ""
