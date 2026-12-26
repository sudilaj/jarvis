"""Once a week: things you ask for again and again, offered as a command of your own. It only suggests, never adds, and never asks twice."""
import json
import re
import time
from datetime import datetime

import config

STATE = config.APPDATA_DIR / "suggested.json"
_SKIP = re.compile(r"\?|^(?:what|who|when|where|why|how|is|are|do|does|did|can|yes|yeah|no|ok|okay|sure|hi|hello|hey|thanks|stop|bye)\b|"
                   r"\b(?:when(?:ever)?\s+i\s+say|password|pin|log\s*in|call|reply)\b", re.I)


def _norm(t: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", re.sub(r"^(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+", "", (t or "").lower())))


def found(rows: list[dict]) -> list[tuple[str, list[str]]]:
    """[(key, [steps])] for anything done 3+ times on 2+ days. Never sending, deleting or power."""
    import schedules
    ok = lambda t: t and not schedules._NEVER.search(t) and not _SKIP.search(t)
    seen: dict = {}
    good = [r for r in rows if r.get("outcome") == "done" and r.get("heard")]
    for a, b in zip(good, good[1:]):  # the same two things in a row
        x, y = _norm(a["heard"]), _norm(b["heard"])
        if x != y and 0 < b["ts"] - a["ts"] < 180 and ok(x) and ok(y) and ok(a["heard"]) and ok(b["heard"]):
            seen.setdefault(f"{x} | {y}", ([x, y], []))[1].append(a["ts"])
    for r in good:  # one long request
        x = _norm(r["heard"])
        if len(x.split()) >= 9 and ok(r["heard"]):
            seen.setdefault(x, ([x], []))[1].append(r["ts"])
    hits = [(len(ts), k, steps) for k, (steps, ts) in seen.items() if len(ts) >= 3 and len({datetime.fromtimestamp(t).date() for t in ts}) >= 2]
    return [(k, steps) for _, k, steps in sorted(hits, reverse=True)]


def weekly(now: float | None = None) -> str:
    import activity
    import own_commands
    now = now or time.time()
    try:
        s = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    if now - s.get("t", 0) < 7 * 86400:
        return ""
    rows = [r for r in activity.read(config.HISTORY_FILE) if now - r.get("ts", 0) < 21 * 86400]
    done = set(s.get("done", []))
    have = {_norm(" ".join(c["steps"])) for c in own_commands.load()}
    pick = next(((k, st) for k, st in found(rows) if k not in done and _norm(" ".join(st)) not in have), None)
    activity.write_json_atomic(STATE, {"t": now, "done": sorted(done | ({pick[0]} if pick else set()))})
    if not pick:
        return ""
    steps = ", then ".join(pick[1])
    return f"You often ask me to {steps}. If you'd like one short phrase for it, say: when I say, your phrase, {steps}."
