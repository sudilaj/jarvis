""""Let me show you how to ...": he watches you do it once, says back what he saw, and can then do it himself.

Watches clicks, what you typed into boxes, and Enter, only while a lesson is running (by asking Windows what is under the mouse: no
keyboard hook, so he never sees what you type into password boxes). It becomes one of his routines, so replaying it follows the
same rules as everything else: sending, deleting and paying still ask first.
"""
import re
import threading
import time

import config
import turnctl
import winutils

_run = {"on": False, "phrase": "", "steps": [], "problems": [], "exe": "", "thread": None, "t": 0.0, "box": None}
MAX_MINUTES = 5
_KINDS = ("ButtonControl", "EditControl", "ListItemControl", "TreeItemControl", "TabItemControl", "MenuItemControl", "HyperlinkControl", "CheckBoxControl",
          "ComboBoxControl", "RadioButtonControl", "SplitButtonControl", "DocumentControl")


def _named(ctrl):
    """The nearest thing with a name that he could find again: the control itself or up to 4 levels above it."""
    import agent
    c = ctrl
    for _ in range(5):
        if c is None:
            return None, ""
        try:
            name = agent._PREFIX.sub("", (c.Name or "").strip())[:90]
            if name and c.ControlTypeName in _KINDS:
                return c, name
            c = c.GetParentControl()
        except Exception:
            return None, ""
    return None, ""


def _value(ctrl) -> str:
    try:
        return (ctrl.GetValuePattern().Value or "").strip()
    except Exception:
        return ""


def _leave_box() -> None:
    """You moved on from a text box: note what you typed there."""
    b = _run["box"]
    _run["box"] = None
    if not b:
        return
    now = b["last"]
    if now and now != b["before"]:
        _run["steps"].append({"action": "type", "name": b["name"], "text": now})


def saw_click(ctrl, exe: str) -> None:
    """One click. Kept apart from the watching loop so it can be tested."""
    if exe != _run["exe"]:
        _leave_box()
        if _run["exe"]:
            _run["steps"].append({"action": "open_app", "name": "", "text": exe.replace(".exe", "")})
        _run["exe"] = exe
        _run.setdefault("first", exe)
    c, name = _named(ctrl)
    if c is None:
        _leave_box()
        _run["problems"].append("a click on something without a name")
        return
    if getattr(c, "IsPassword", False):
        _leave_box()
        _run["problems"].append("a password box, which I don't look at")
        return
    if _run["box"] and _run["box"]["name"] == name:
        return
    _leave_box()
    if c.ControlTypeName in ("EditControl", "DocumentControl"):
        v = _value(c)
        _run["box"] = {"ctrl": c, "name": name, "before": v, "last": v}
    else:
        _run["steps"].append({"action": "click", "name": name, "text": ""})


def saw_enter() -> None:
    _leave_box()
    _run["steps"].append({"action": "press", "name": "", "text": "enter"})


def _watch() -> None:
    import uiautomation as auto
    key = winutils.user32.GetAsyncKeyState
    down, enter, last_read = False, False, 0.0
    import agent
    with auto.UIAutomationInitializerInThread():
        while _run["on"] and time.time() - _run["t"] < MAX_MINUTES * 60:
            time.sleep(0.02)
            try:
                d = bool(key(0x01) & 0x8000)
                if d and not down:
                    h = winutils.user32.GetForegroundWindow()
                    c = auto.ControlFromCursor()
                    if c is not None:
                        top = c.GetTopLevelControl()
                        h = top.NativeWindowHandle if top is not None else h
                        exe = agent._exe(h)
                        if not winutils.own_dashboard(h):
                            saw_click(c, exe)
                down = d
                e = bool(key(0x0D) & 0x8000)
                if e and not enter:
                    b = _run["box"]
                    if b and b["last"] != b["before"] or _run["steps"]:
                        saw_enter()
                enter = e
                if _run["box"] and time.time() - last_read > 0.25:  # chat boxes empty themselves on Enter: remember the last text
                    last_read = time.time()
                    v = _value(_run["box"]["ctrl"])
                    if v:
                        _run["box"]["last"] = v
            except Exception as exc:
                _run["problems"].append(f"something I couldn't read ({type(exc).__name__})")
                time.sleep(0.1)
    if _run["on"]:
        _run["on"] = False
        print("[showme] stopped after 5 minutes")


def watch_me(what: str) -> str:
    """Start watching the user do something once, so it can be repeated later ("let me show you how to export the report").

    Args:
        what: What they will ask for later, as a command: "export the report".
    """
    if _run["on"]:
        return f"I'm already watching you {_run['phrase']}. Say that's it when you're done."
    phrase = re.sub(r"^(?:how\s+to\s+|how\s+i\s+|to\s+)", "", what.strip(" .!?"), flags=re.I)
    if len(phrase.split()) < 2:
        return "What should I call it? Say, let me show you how to, and then the thing."
    _run.update(on=True, phrase=phrase, steps=[], problems=[], exe="", t=time.time(), box=None)
    _run.pop("first", None)
    if getattr(config, "_NO_THREADS", False) is False:
        _run["thread"] = threading.Thread(target=_watch, daemon=True, name="showme")
        _run["thread"].start()
    return "I'm watching. Do it at a normal pace, then say hey Jarvis, that's it."


def _tidy(steps: list[dict]) -> list[dict]:
    out = []
    for s in steps:
        if out and s == out[-1] and s["action"] != "press":
            continue  # a double click on the same thing is one step
        out.append(s)
    return out


def _say_step(s: dict) -> str:
    return {"click": f"click {s['name']}", "type": f"type {s['text'][:40]} into {s['name']}", "press": "press Enter", "open_app": f"switch to {s['text']}"}[s["action"]]


def done_showing() -> str:
    """The user finished showing something: say what was seen and save it if they agree."""
    if not _run["on"] and not _run["steps"]:
        return "I wasn't watching anything."
    _run["on"] = False
    if _run["thread"] is not None:
        _run["thread"].join(timeout=2)
    _leave_box()
    import agent
    steps, phrase = _tidy(_run["steps"]), _run["phrase"]
    problems = list(dict.fromkeys(_run["problems"]))
    _run.update(steps=[], problems=[], thread=None)
    if not steps:
        return "I didn't see any steps I could repeat" + (f": only {problems[0]}." if problems else ".")
    if len(steps) > agent.MAX_ROUTINE_STEPS:
        return f"That was {len(steps)} steps, and I can only learn {agent.MAX_ROUTINE_STEPS} at once. Try showing me a shorter part."
    seen = ", then ".join(_say_step(s) for s in steps[:6]) + (f", and {len(steps) - 6} more" if len(steps) > 6 else "")
    warn = f" I missed {problems[0]}, so it may not work." if problems else ""
    if not turnctl.ask_yes_no(f"I saw: {seen}.{warn} Shall I remember that as {phrase}?"):
        return "Okay, I forgot it."
    agent._learn(phrase, _run.get("first") or _run["exe"], steps)
    return f"Got it. Say {phrase}, and I'll do it."


TOOLS = [watch_me, done_showing]
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:please\s+)?"


def fast(text: str) -> str:
    import tools
    t = text.strip()
    m = re.match(_L + r"(?:let\s+me\s+show\s+you|i'?ll\s+show\s+you|i\s+want\s+to\s+(?:show|teach)\s+you|let\s+me\s+teach\s+you|watch\s+me|watch\s+(?:and\s+learn\s+)?how\s+i)\s+(?P<x>(?:how\s+(?:to|i)\s+)?.+?)[.!]*$", t, re.I)
    if m and len(m.group("x").split()) <= 14 and (re.match(r"how\s", m.group("x"), re.I) or re.search(r"\bwatch\b", t, re.I)):
        return str(tools.TOOL_MAP["watch_me"](m.group("x")))
    if (_run["on"] or _run["steps"]) and re.match(_L + r"(?:(?:okay|ok|and|right|alright)[\s,.]+)*(?:that'?s\s+(?:it|all|how\s+(?:you\s+do\s+it|it'?s\s+done))|i'?m\s+done|done|stop\s+watching|finished|i'?m\s+finished)[.!]*$", t, re.I):
        return str(tools.TOOL_MAP["done_showing"]())
    if _run["on"] and re.match(_L + r"(?:never\s?mind|cancel(?:\s+(?:it|that))?|forget\s+(?:it|that))[.!]*$", t, re.I):
        _run.update(on=False, steps=[], box=None)
        return "Okay, I stopped watching and forgot it."
    return ""
