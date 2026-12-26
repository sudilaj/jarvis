"""Your morning: the first time you sit down in the morning he offers your routine, waits five seconds for "not today", then runs it.

Off until you make one ("my morning routine is: open Discord, play some music, then brief me"). Once a day, only after three hours or more
away from the PC, never in a game, on a call or in focus mode. The steps are ordinary spoken commands, so sending still asks first.
"""
import json
import re
import threading
import time
from datetime import date, datetime

import config

FILE = config.APPDATA_DIR / "morning.json"
FROM, TO, AWAY = 5, 12, 3 * 3600
_event = threading.Event()
_NOT = re.compile(r"\b(?:not\s+(?:today|now|yet)|no|nope|nah|skip|stop|cancel|don'?t|never\s?mind|leave\s+it)\b", re.I)
_LATER = re.compile(r"\b(?:later|wait|in\s+a\s+(?:bit|minute|while)|not\s+(?:now|yet)|hold\s+on|give\s+me)\b", re.I)


def load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(**kw) -> None:
    import activity
    activity.write_json_atomic(FILE, {**load(), **kw})


def due(s: dict, now: datetime, idle: float) -> bool:
    """Is this the first sit-down of the morning? s["seen"] = when you were last at the PC before now."""
    return bool(s.get("steps")) and not s.get("off") and s.get("last") != now.date().isoformat() and FROM <= now.hour < TO and idle < 20 \
        and now.timestamp() - s.get("seen", 0) >= AWAY and now.timestamp() >= s.get("again", 0)


def _loop() -> None:
    import group_chat
    import modes
    import turnctl
    held = False
    while True:
        time.sleep(15)
        try:
            s = load()
            if not s.get("steps") or s.get("off"):
                continue
            now, idle = datetime.now(), group_chat._idle_seconds()
            if s.get("again", 0) and s.get("last") != now.date().isoformat() and date.fromtimestamp(s["again"]) == now.date():
                held = True  # you said "later"
            if held or due(s, now, idle):
                held = True  # you're back, but maybe in a game or on a call: he waits for a better moment
                if now.hour >= TO or s.get("last") == now.date().isoformat():
                    held = False
                elif now.timestamp() >= s.get("again", 0) and idle < 60 and not turnctl.busy() and not modes.quiet():
                    held = False
                    _event.set()
                    time.sleep(60)
                continue
            if idle < 60 and now.timestamp() - s.get("seen", 0) > 120:
                _save(seen=now.timestamp())
        except Exception as exc:
            print(f"[morning] {exc}")
            time.sleep(60)


def start_background() -> None:
    threading.Thread(target=_loop, daemon=True, name="morning").start()


def take() -> bool:
    if _event.is_set():
        _event.clear()
        return True
    return False


def go(ask, process) -> str:
    """The turn itself. ask(question) returns your answer or ''; process(step) runs a command. Returns what to say."""
    import own_commands
    import timeparse as tp
    s = load()
    today = date.today().isoformat()
    _save(last=today, seen=time.time())  # whatever happens next, once a day
    heard = ask(f"Good morning. Your morning in five seconds. Say not today to skip it.")
    if heard and _LATER.search(heard):
        secs = tp.duration(heard)[0] or 1800
        _save(last="", again=time.time() + secs, seen=0)
        return f"Okay, I'll ask again in {tp.spoken_length(secs)}."
    if heard and _NOT.search(heard):
        return "Okay, not today."
    said, question = own_commands.run_steps(s.get("steps", []), process)
    return " ".join(said + [question]).strip()


# ---------------------------------------------------------------- tools
def set_morning_routine(steps: str) -> str:
    """Set what happens the first time the user sits down in the morning: "my morning routine is open Discord, play some music, then brief me".

    Args:
        steps: The spoken commands in order, separated with ";", e.g. "open Discord; play some music; brief me".
    """
    import own_commands
    import turnctl
    todo = own_commands._split(steps)[:own_commands.MAX_STEPS]
    if not todo:
        return "What should happen in the morning?"
    if not turnctl.ask_yes_no(f"In the morning I'll {', then '.join(todo)}. Save that?"):
        return "Okay, I didn't save it."
    _save(steps=todo, off=False, last=date.today().isoformat(), seen=time.time(), again=0)
    return "Saved. From tomorrow I'll offer it the first time you sit down in the morning, and you can say not today."


def morning_routine(action: str = "read") -> str:
    """The morning routine: read it, run it now, or switch it on or off.

    Args:
        action: "read", "run", "on" or "off".
    """
    s, a = load(), action.lower().strip()
    if not s.get("steps"):
        return "You don't have a morning routine yet. Say: my morning routine is, and what I should do."
    if a in ("off", "stop", "disable"):
        _save(off=True)
        return "Your morning routine is off. Say turn on my morning routine to get it back."
    if a in ("on", "enable"):
        _save(off=False)
        return "Your morning routine is on."
    if a in ("run", "start", "now"):
        import brain
        import own_commands
        said, question = own_commands.run_steps(s["steps"], lambda x: brain.process_command(x, _chained=True)[0])
        _save(last=date.today().isoformat())
        return " ".join(said + [question]).strip() or "That's your morning done."
    return f"In the morning I {', then '.join(s['steps'])}." + (" It's switched off at the moment." if s.get("off") else "")


TOOLS = [set_morning_routine, morning_routine]
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"
_SET = re.compile(_L + r"(?:(?:(?:set|make|change)\s+)?my\s+morning\s+routine\s*(?:is|to|should\s+be|:)\s*|(?:when(?:ever)?|every\s+time)\s+i\s+(?:first\s+)?(?:sit\s+down|start|turn\s+on\s+(?:the|my)\s+(?:pc|laptop|computer))\s+(?:in\s+the\s+morning|every\s+morning)\s*,?\s*)(?P<s>.{4,}?)[.!]*$", re.I)
_DO = re.compile(_L + r"(?P<v>run|start|do|begin|turn\s+on|enable|turn\s+off|stop|disable|read|what(?:'s|\s+is))\s+my\s+morning\s+routine(?:\s+(?:now|please))?[?.!]*$", re.I)


def fast(text: str) -> str:
    import tools
    t = " ".join(text.split())
    m = _SET.match(t)
    if m:
        return str(tools.TOOL_MAP["set_morning_routine"](m.group("s")))
    m = _DO.match(t)
    if m:
        v = m.group("v").lower()
        a = "on" if v in ("turn on", "enable") else "off" if v in ("turn off", "stop", "disable") else "read" if v.startswith(("what", "read")) else "run"
        return str(tools.TOOL_MAP["morning_routine"](a))
    return ""
