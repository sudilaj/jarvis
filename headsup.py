"""Heads-ups: every 30 minutes a few fixed rules look at the calendar, reminders, lists, battery and held messages, and say one line
when something is worth it. No model decides and it never acts. Quiet at night, during games, calls, focus and notes; 5 a day at most.
The rules live in %LOCALAPPDATA%\\Jarvis\\headsup_rules.json: set one to false to switch it off."""
import json
import threading
import time
from datetime import datetime, timedelta

import config

RULES_FILE = config.APPDATA_DIR / "headsup_rules.json"
STATE = config.APPDATA_DIR / "headsup.json"
RULES = {"tomorrow_early": True, "busy_day": True, "old_todos": True, "low_battery": True, "messages_waiting": True, "rain_soon": True, "low_disk": True, "todo_due": True}


def rules() -> dict:
    try:
        return {**RULES, **json.loads(RULES_FILE.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        import activity
        activity.write_json_atomic(RULES_FILE, RULES)
        return dict(RULES)


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def night(now: datetime, span: str | None = None) -> bool:
    a, b = [int(x[:2]) * 60 + int(x[3:5]) for x in (span or getattr(config, "HEADS_UP_QUIET", "22:30-08:00")).split("-")]
    t = now.hour * 60 + now.minute
    return (t >= a or t < b) if a > b else a <= t < b


def candidates(now: datetime, r: dict) -> list[tuple[str, str]]:
    """[(key that stops repeats, line)], most useful first."""
    import planner
    import timeparse as tp
    out, d = [], planner.load()
    live = [i for i in d["items"] if not i.get("done") and i["at"] > now.timestamp()]
    if r["low_battery"]:
        import winutils
        b = winutils.battery() or {}
        if b.get("percent") is not None and not b.get("plugged", b.get("charging", True)) and b["percent"] <= 20:
            out.append((f"batt-{now:%Y%m%d%H}", f"Battery is at {b['percent']} percent and you're not plugged in."))
    if r["tomorrow_early"] and now.hour >= 19:
        t = now + timedelta(days=1)
        early = [i for i in live if i["kind"] == "event" and datetime.fromtimestamp(i["at"]).date() == t.date() and datetime.fromtimestamp(i["at"]).hour < 10]
        if early and not any(i["kind"] == "alarm" for i in live):
            out.append((f"early-{t:%Y%m%d}", f"You have {early[0]['label']} {tp.spoken(datetime.fromtimestamp(early[0]['at']))} and no alarm set."))
    if r["busy_day"] and now.hour < 12:
        n = [i for i in live if i["kind"] == "event" and datetime.fromtimestamp(i["at"]).date() == now.date()]
        if len(n) >= 3:
            out.append((f"busy-{now:%Y%m%d}", f"Busy day: {len(n)} things on your calendar, first {n[0]['label']}."))
    if r.get("todo_due", True):
        due = planner.due_items(now)
        late = [x for x, t in due if datetime.fromtimestamp(t).date() < now.date()]
        today = [x for x, t in due if x not in late and not d["due"].get("to-do", {}).get(x.lower(), {}).get("clock")]
        if today or late:
            out.append((f"due-{now:%Y%m%d}", " ".join(([f"Due today: {', '.join(today[:3])}."] if today else []) + ([f"Overdue: {', '.join(late[:3])}."] if late else []))))
    if r["messages_waiting"]:
        import inbox
        if len(inbox.READY) >= 2:
            out.append((f"msgs-{now:%Y%m%d%H}", f"{len(inbox.READY)} friends have written while you were busy. Say read my messages."))
    if r["old_todos"] and now.hour >= 16:
        todo = d["lists"].get("to-do", [])
        if len(todo) >= 5:
            out.append((f"todo-{now:%Y%W}", f"Your to-do list is up to {len(todo)} things. The oldest is {todo[0]}."))
    if r["low_disk"]:
        import shutil
        free = shutil.disk_usage("C:\\").free / 2 ** 30
        if free < 15:
            out.append((f"disk-{now:%Y%W}", f"Only {free:.0f} gigabytes left on C."))
    return out


def check(now: datetime | None = None, say=None) -> str:
    now = now or datetime.now()
    s = _state()
    today = f"{now:%Y%m%d}"
    shown = [k for k in s.get("shown", []) if k.split("|")[0] >= f"{now - timedelta(days=8):%Y%m%d}"]
    if not getattr(config, "HEADS_UP", True) or night(now) or sum(k.startswith(today + "|") for k in shown) >= int(getattr(config, "HEADS_UP_MAX", 5)):
        return ""
    import modes
    if modes.quiet():
        return ""
    for key, line in candidates(now, rules()):
        if any(k.endswith("|" + key) for k in shown):
            continue
        import activity
        import announce
        (say or (lambda x: announce.say(x, phone=False)))(line)
        activity.write_json_atomic(STATE, {"shown": shown + [f"{today}|{key}"]})  # counted only once it was really given out
        return line
    return ""


def _loop() -> None:
    time.sleep(240)
    while True:
        try:
            check()
            import modes
            import suggest
            if not modes.quiet() and not night(datetime.now()):
                tip = suggest.weekly()
                if tip:
                    import announce
                    announce.say(tip, phone=False)
        except Exception as exc:
            print(f"[headsup] {exc}")
        time.sleep(1800)


def start_background() -> None:
    threading.Thread(target=_loop, daemon=True, name="headsup").start()
