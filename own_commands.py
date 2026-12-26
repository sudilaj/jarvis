"""Your own commands: "when I say movie time, open Netflix and turn the light blue".

Checked before anything else (exact, or a 90 % match). Steps are ordinary spoken commands, plus "wait 3 seconds" and
"say ...". No shell commands. Up to 12 steps, 3 levels deep. Always confirmed before saving.
"""
import difflib
import json
import re
import time

import config

FILE = config.APPDATA_DIR / "own_commands.json"
MAX_STEPS, MAX_DEPTH = 12, 3
_depth = {"n": 0}


def load() -> list[dict]:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save(items) -> None:
    import activity
    activity.write_json_atomic(FILE, items)


def _norm(t: str) -> str:
    t = re.sub(r"^(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+", "", t.strip(), flags=re.I)
    return " ".join(re.findall(r"[a-z0-9']+", t.lower()))


def find(text: str):
    q = _norm(text)
    if not q:
        return None
    best, score = None, 0.0
    for c in load():
        for p in c["phrases"]:
            s = 1.0 if _norm(p) == q else difflib.SequenceMatcher(None, _norm(p), q).ratio()
            if s > score:
                best, score = c, s
    return best if score >= (0.9 if len(q) > 5 else 1.0) else None


# Steps whose answer is the point ("brief me"): it has to be said, not thrown away
_ASKS = re.compile(r"^(?:please\s+)?(?:brief|tell|what|when|where|who|how|read|check|give\s+me|show\s+me|any)\b|\bbriefing\b", re.I)


def run_steps(steps: list[str], process) -> tuple[list[str], str]:
    """Runs spoken commands in order. Returns (what to say, a question one of them asked or '')."""
    import turnctl
    said, problems = [], []
    for step in steps[:MAX_STEPS]:
        turnctl.checkpoint()
        w = re.match(r"wait\s+(.+)$", step, re.I)
        if w:
            import timeparse
            end = time.time() + min(60, timeparse.duration(w.group(1))[0] or 1)
            while time.time() < end:
                turnctl.checkpoint()
                time.sleep(0.1)
            continue
        s = re.match(r"say\s+(.+)$", step, re.I)
        if s:
            said.append(s.group(1))
            continue
        turnctl.USER_SAID["text"] = step
        reply = str(process(step) or "")
        if reply.rstrip().endswith("?"):
            return said + problems, reply
        if _ASKS.search(step):
            said.append(reply)
        elif re.search(r"\b(couldn'?t|can'?t|failed|isn'?t|error|problem)\b", reply, re.I):
            problems.append(reply)
    return said + problems, ""


def _split(steps: str) -> list[str]:
    parts = re.split(r"\s*(?:;|,?\s+and\s+then\s+|,?\s+then\s+|,\s*(?:and\s+)?|\s+and\s+(?=(?:open|close|play|turn|set|start|stop|say|wait|send|minimi[sz]e|"
                     r"maximi[sz]e|mute|dim|switch|join|search|show|read|go|pause|resume|brief|tell|check|give|launch)\b))", steps.strip(" ."), flags=re.I)
    return [p.strip(" .") for p in parts if p and p.strip(" .")]


def add_own_command(phrase: str, steps: str) -> str:
    """Save the user's own command: a phrase that runs a list of spoken commands.

    Args:
        phrase: What they'll say, e.g. "movie time". Several phrasings can be separated with " / ".
        steps: The commands in order, separated with ";", e.g. "open netflix; turn the light blue; say enjoy".
    """
    import turnctl
    phrases = [p.strip(" .\"'") for p in phrase.split("/") if p.strip(" .\"'")]
    todo = _split(steps)[:MAX_STEPS]
    if not phrases or not todo:
        return "Tell me what you'll say and what I should do."
    if len(_norm(phrases[0]).split()) == 1 and _norm(phrases[0]) in ("yes", "no", "stop", "ok", "okay", "cancel"):
        return "That word is already spoken for. Pick a longer phrase."
    if not turnctl.ask_yes_no(f"When you say {phrases[0]}, I'll {', then '.join(todo)}. Save that?"):
        return "Okay, I didn't save it."
    items = [c for c in load() if not {_norm(p) for p in c["phrases"]} & {_norm(p) for p in phrases}]
    items.append({"phrases": phrases, "steps": todo, "t": time.time()})
    _save(items)
    return f"Saved. Say {phrases[0]} whenever you like."


def manage_own_commands(action: str, phrase: str = "") -> str:
    """List or delete the user's own commands.

    Args:
        action: "list" or "delete".
        phrase: For delete: the phrase.
    """
    items = load()
    if action.lower().startswith("l"):
        return "You have no commands of your own yet." if not items else \
            "Your commands: " + "; ".join(f"{c['phrases'][0]} does {', then '.join(c['steps'])}" for c in items[:8]) + "."
    c = find(phrase)
    if not c:
        return f"I don't have a command called {phrase}."
    _save([x for x in items if x["phrases"] != c["phrases"]])
    return f"Deleted {c['phrases'][0]}."


_DEFINE = re.compile(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:from\s+now\s+on[\s,]+)?(?:when(?:ever)?|every\s+time|if)\s+i\s+say\s+"
                     r"[\"'\u201c]?(?P<p>.+?)[\"'\u201d]?\s*,\s*(?:(?:i\s+want\s+you\s+to|you\s+should|please|then)\s+)?(?P<s>.+?)[.!]*$", re.I)


def run(text: str, process) -> str | None:
    """None if this isn't one of your commands. process(step) runs a spoken command and returns its reply."""
    m = _DEFINE.match(text.strip())
    if m and re.match(r"(?:open|close|play|turn|set|start|stop|say|wait|send|minimi|maximi|mute|dim|switch|join|search|show|read|go|pause|resume|launch|run)", m.group("s"), re.I):
        return add_own_command(m.group("p"), m.group("s"))
    c = find(text)
    if not c or _depth["n"] >= MAX_DEPTH:
        return None
    _depth["n"] += 1
    try:
        said, question = run_steps(c["steps"], process)
    finally:
        _depth["n"] -= 1
    return question or " ".join(said) or f"Done, {config.USER_CALLSIGN}."


# ---------------------------------------------------------------- "remember that as my study setup"
_LOOK_BACK = 20 * 60
_POINTS = re.compile(r"\b(?:it|this|that|these|those|them|him|her|one|again|same|instead|too|also)\b", re.I)
_REDO = {"open_app": lambda a: f"open {a.get('app_name', '')}", "open_website": lambda a: f"open {a.get('url', '')}",
         "play_spotify": lambda a: f"play {a.get('query', '')} on Spotify", "focus_mode": lambda a: f"focus mode for {a.get('minutes')} minutes" if int(a.get("minutes") or 0) else "",
         "set_volume": lambda a: f"volume {a['percent']}" if int(a.get("percent", -1) or -1) >= 0 else "", "play_music": lambda a: "play some music",
         "minimize_app": lambda a: f"minimize {a.get('app_name', '')}"}
_AS_SAID = {"control_govee_light", "set_app_volume", "set_audio_output", "keep_me_off", "open_netflix", "open_valorant", "join_discord_channel", "play_youtube", "window_control",
            "set_timer", "open_file", "spotify_volume", "show_on_hud", "open_project"}


def recent_steps(now: float | None = None) -> list[str]:
    """What you had him do in the last 20 minutes, as commands that can be said again. Never sending, deleting or power."""
    import learning
    now, out = now or time.time(), []
    for r in learning.load(40):
        if now - r.get("ts", 0) > _LOOK_BACK or r.get("label") == "bad" or r.get("outcome") not in ("done", "ok"):
            continue
        for c in r.get("tools", []):
            if re.match(r"(?i)couldn|i couldn|error|cancelled|i can't|no |not ", c.get("result", "")):
                continue
            name, step = c["name"], ""
            if name in _REDO:
                step = _REDO[name](c.get("args", {}))
            elif name in _AS_SAID and len(r["tools"]) == 1 and not _POINTS.search(r["user"]) and len(r["user"].split()) <= 14:
                step = re.sub(r"^(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+", "", r["user"], flags=re.I).strip(" .!")
            step = " ".join(step.split())
            if len(step.split()) > 1 or step.startswith("focus"):
                out = [x for x in out if x.lower() != step.lower()] + [step]
    return out[-MAX_STEPS:]


def open_now() -> list[str]:
    """The programs (and the web page) that are open now, as commands."""
    import agent
    import focus_guard
    import winutils
    out = []
    for w in winutils.list_top_windows():
        exe = w["exe"].lower()
        if exe in agent.OWN_EXES or exe in ("explorer.exe", "applicationframehost.exe", "systemsettings.exe", "textinputhost.exe", "windowsterminal.exe", "taskmgr.exe"):
            continue
        step = ""
        if exe in focus_guard.BROWSERS:
            url = focus_guard.address(w["hwnd"])
            step = "open " + re.sub(r"^https?://(?:www\.)?|[?#].*$", "", url).rstrip("/") if re.match(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:[/?#]|$)", url) else ""
        step = step or f"open {exe.removesuffix('.exe').removesuffix('.root')}"
        if step not in out:
            out.append(step)
    return out[:6]


def remember_setup(name: str) -> str:
    """Save what the user just had you do (or, if nothing, the programs that are open) under a name, so saying the name does it all again:
    "remember that as my study setup", "save this as movie night".

    Args:
        name: What to call it, e.g. "study setup".
    """
    name = re.sub(r"^(?:my|the|a)\s+", "", name.strip(" .\"'"), flags=re.I)
    if not name:
        return "What should I call it?"
    steps = recent_steps() or open_now()
    if not steps:
        return "There's nothing to remember yet. Have me open what you need first, then say it again."
    return add_own_command(f"{name} / start my {name} / open my {name} / {name} please", "; ".join(steps))


_SETUP = re.compile(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:ok(?:ay)?[\s,]+)?(?:please\s+)?(?:remember|save|keep)\s+(?:that|this|it|all\s+(?:that|this)|what\s+(?:i|you|we)\s+just\s+did|these)\s+as\s+"
                    r"(?:(?:my|a|the)\s+)?(?P<n>(?:\w+[\s'-]){0,4}?(?:set\s?up|mode|routine|layout|workspace))[.!]*$", re.I)


def fast(text: str) -> str:
    m = _SETUP.match(" ".join(text.split()))
    if not m or re.search(r"\bmorning\s+routine", m.group("n"), re.I):
        return ""
    import tools
    return str(tools.TOOL_MAP["remember_setup"](m.group("n")))


TOOLS = [add_own_command, manage_own_commands, remember_setup]
