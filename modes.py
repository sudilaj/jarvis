"""Sleep mode, focus mode and "should I keep quiet right now?".

- Asleep: only "wake up", "I'm back" or "resume listening" get through (or the hotkey).
- quiet(): why nothing should be said unprompted right now (game, call, focus, notes, asleep), or ''.
"""
import re
import time

import config

FILE = config.APPDATA_DIR / "modes.json"
_SLEEP = re.compile(r"^(?:ok(?:ay)?[\s,]+)?(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:you\s+can\s+)?(?:go\s+to\s+sleep|take\s+a\s+nap)|"
                    r"sleep\s+mode|stop\s+listening|pause\s+listening)(?:\s+(?:now|please|for\s+now|jarvis|ultron))*[.!]*$", re.I)
_WAKE = re.compile(r"\b(?:wake\s+up|i'?m\s+back|resume\s+listening|start\s+listening|you\s+can\s+listen)\b", re.I)
_state = {"asleep": False, "notes": False}


def _load() -> dict:
    import json
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(**kw) -> None:
    import activity
    activity.write_json_atomic(FILE, {**_load(), **kw})


def asleep() -> bool:
    return _state["asleep"]


def set_asleep(on: bool) -> None:
    _state["asleep"] = bool(on)


def intercept(text: str, source: str = ""):
    """None = carry on; '' = stay silent (asleep); text = say this."""
    if _state["asleep"]:
        if _WAKE.search(text) or not source.startswith("wake"):
            set_asleep(False)
            if _WAKE.search(text) and len(text.split()) <= 6:
                return f"I'm listening again, {config.USER_CALLSIGN}."
            return None
        return ""
    if _SLEEP.match(text.strip()):
        set_asleep(True)
        return "Going quiet. Say 'wake up' when you need me."
    return None


# ---------------------------------------------------------------- focus
def focus_until() -> float:
    return float(_load().get("focus_until", 0) or 0)


def focusing() -> bool:
    return focus_until() > time.time()


def set_focus(minutes: float) -> None:
    _save(focus_until=time.time() + minutes * 60 if minutes > 0 else 0)


# ---------------------------------------------------------------- quiet
def mic_in_use_by() -> list[str]:
    """Programs holding the microphone right now, from Windows' own privacy record (read only)."""
    import winreg
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    out = []
    for sub in ("", r"\NonPackaged"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + sub) as k:
                i = 0
                while True:
                    try:
                        name = winreg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    if name == "NonPackaged":
                        continue
                    try:
                        with winreg.OpenKey(k, name) as a:
                            if winreg.QueryValueEx(a, "LastUsedTimeStop")[0] == 0:
                                out.append(name.split("#")[-1].lower())
                    except OSError:
                        pass
        except OSError:
            pass
    skip = {"python.exe", "pythonw.exe"} | {s.strip().lower() for s in str(getattr(config, "IGNORE_MIC_APPS", "")).split(",") if s.strip()}
    return [n for n in out if not any(s and s in n for s in skip)]


def in_call() -> bool:
    try:
        return bool(mic_in_use_by())
    except Exception:
        return False


def quiet() -> str:
    import winutils
    if _state["asleep"]:
        return "asleep"
    if _state["notes"]:
        return "taking notes"
    if focusing():
        return "focus mode"
    if winutils.is_foreground_fullscreen():
        return "a fullscreen app"
    if in_call():
        return "a call"
    return ""
