"""Projects: "keep this as Groceries", and another day "continue Groceries".

What is kept: what you had just asked him, the document or page in front, and a task he hadn't finished. Text only, on this PC, and only
when you say keep. Passwords and card numbers are taken out. (Coding projects are something else: claude_tools.open_project.)
"""
import difflib
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import config

FILE = config.APPDATA_DIR / "projects.json"
_lock = threading.RLock()
_TASKS = {"do_on_screen": "task", "do_on_website": "task", "walk_me_through": "task", "research_topic": "topic", "make_document": "topic"}
_CUT_OFF = re.compile(r"ran out of|stopped|couldn'?t|gave up|cancelled|not finished|lost track", re.I)


def load() -> list[dict]:
    if not FILE.exists():
        return []
    return json.loads(FILE.read_text(encoding="utf-8"))  # an unreadable file raises, so it's never saved over with an empty one


def _save(items: list[dict]) -> None:
    import activity
    activity.write_json_atomic(FILE, items)


def _norm(s: str) -> str:
    s = re.sub(r"\b(?:the|my|our|a|project|called|named)\b", " ", (s or "").lower())
    return " ".join(re.findall(r"[a-z0-9]+", s))


def find(name: str, items: list[dict] | None = None):
    q = _norm(name)
    items = load() if items is None else items
    if not q:
        return None
    exact = next((p for p in items if _norm(p["name"]) == q), None)
    if exact:
        return exact
    best = max(items, key=lambda p: difflib.SequenceMatcher(None, _norm(p["name"]), q).ratio(), default=None)
    return best if best and difflib.SequenceMatcher(None, _norm(best["name"]), q).ratio() >= 0.8 else None


def _now_open() -> dict:
    """The window you're in: {"title", "exe", "url"}; the dashboard doesn't count."""
    import agent
    import focus_guard
    import redact
    import winutils
    h = agent._target_window("")
    if not h:
        return {}
    exe = agent._exe(h).lower()
    url = focus_guard.address(h) if exe in focus_guard.BROWSERS else ""
    url = re.sub(r"[?#].*$", "", url) if re.match(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:[/?#:]|$)", url) else ""  # what follows ? can hold secrets
    if re.search(r"youtube\.com/watch", url):
        url = re.sub(r"[&#].*$", "", focus_guard.address(h))
    return {"title": redact.clean(winutils.window_title(h))[:120], "exe": exe, "url": url[:300]}


def _just_now(minutes: float = 30) -> tuple[list[str], dict]:
    """(what you asked in the last half hour, the last task that wasn't finished)"""
    import learning
    import redact
    asked, open_task = [], {}
    for r in learning.load(12):
        if time.time() - r.get("ts", 0) > minutes * 60 or r.get("label") == "bad" and not r.get("tools"):
            continue
        if not re.search(r"\b(?:keep|save)\s+(?:this|that|it)\b", r["user"], re.I):
            asked.append(redact.clean(r["user"])[:200])
        for c in r.get("tools", []):
            if c["name"] in _TASKS:
                cut = r.get("outcome") == "cancelled" or bool(_CUT_OFF.search(c.get("result", "")))
                open_task = {"tool": c["name"], "text": redact.clean(c["args"].get(_TASKS[c["name"]], r["user"]))[:300], "got": redact.clean(c.get("result", ""))[:200]} if cut else {}
    return asked[-4:], open_task


def keep_project(name: str, note: str = "") -> str:
    """Keep what the user is working on under a name, to go on another day: "keep this as a project called Groceries", "save this project as Trip".

    Args:
        name: The project's name.
        note: Something to remember with it, if they said so.
    """
    import journal
    import redact
    name = re.sub(r"^(?:project|called|named)\s+", "", name.strip(" .\"'"), flags=re.I)
    if not name:
        return "What should I call it?"
    asked, task = _just_now()
    here = _now_open()
    docs = [(n, str(p)) for n, p, _ in journal.opened_between(time.time() - 5400, time.time())][:3]
    with _lock:
        items = load()
        p = find(name, items)
        if not p:
            p = {"name": name[:1].upper() + name[1:], "made": time.time(), "notes": []}
            items.append(p)
        p.update(t=time.time(), window=here, docs=docs or p.get("docs", []), asked=asked, task=task)
        if note.strip():
            p["notes"] = (p["notes"] + [{"t": time.time(), "text": redact.clean(note.strip())[:400]}])[-20:]
        _save(items)
    bits = ([f"the page {here['title'].split(' - ')[0]}"] if here.get("url") else []) + ([docs[0][0]] if docs else []) + ([f"\"{asked[-1]}\""] if asked else [])
    return f"Kept as {p['name']}" + (f", with {' and '.join(bits[:3])}" if bits else "") + f". Say continue {p['name']} when you want it back."


def add_project_note(name: str, note: str) -> str:
    """Add a line to a kept project: "note for Groceries: we still need milk".

    Args:
        name: Which project.
        note: What to add.
    """
    import redact
    with _lock:
        items = load()
        p = find(name, items)
        if not p:
            return f"There's no project called {name}. Say keep this as {name} first."
        p["notes"] = (p.get("notes", []) + [{"t": time.time(), "text": redact.clean(note.strip())[:400]}])[-20:]
        p["t"] = time.time()
        _save(items)
    return f"Noted in {p['name']}."


def _ago(t: float) -> str:
    d = (datetime.now().date() - datetime.fromtimestamp(t).date()).days
    return "earlier today" if d == 0 else "yesterday" if d == 1 else f"on {datetime.fromtimestamp(t):%A}" if d < 7 else f"on {datetime.fromtimestamp(t).day} {datetime.fromtimestamp(t):%B}"


def continue_project(name: str = "") -> str:
    """Go on with a kept project: opens its page and document again, says where it stood, and offers to finish a task that was cut off.

    Args:
        name: Which one; empty = the last one.
    """
    import turnctl
    items = load()
    if not items:
        return "You have no projects yet. While you're working on something, say: keep this as, and a name."
    p = find(name, items) if name.strip() else max(items, key=lambda x: x["t"])
    if not p:
        return f"I don't have a project called {name}. I have {', '.join(x['name'] for x in sorted(items, key=lambda x: -x['t'])[:5])}."
    opened, w = [], p.get("window") or {}
    if not turnctl.remote():  # from the phone he only tells you
        try:
            if w.get("url"):
                import browser_tools
                browser_tools.launch_chrome(w["url"] if "://" in w["url"] else "https://" + w["url"])
                opened.append("the page")
            for n, path in p.get("docs", [])[:1]:
                if Path(path).exists():
                    os.startfile(path)
                    opened.append(n)
        except Exception as exc:
            print(f"[projects] couldn't open everything: {exc}")
    notes = [n["text"] for n in p.get("notes", [])[-3:]]
    text = f"{p['name']}, last {_ago(p['t'])}."
    if opened:
        text += f" I've opened {' and '.join(opened)}."
    if p.get("asked"):
        text += f" You had asked: {p['asked'][-1].rstrip('.?!')}."
    if notes:
        text += " Notes: " + "; ".join(x.rstrip(".") for x in notes) + "."
    with _lock:
        items = load()
        cur = find(p["name"], items)
        if cur:
            cur["used"] = time.time()
            _save(items)
    task = p.get("task") or {}
    if task and turnctl.can_ask() and not turnctl.remote():
        if turnctl.ask_yes_no(f"{text} This wasn't finished: {task['text'].rstrip('.')}. Shall I go on with it?", tries=1):
            import tools
            turnctl.USER_SAID["text"] = task["text"]  # you asked for it yourself, then and now
            out = str(tools.TOOL_MAP[task["tool"]](task["text"]))
            if not _CUT_OFF.search(out):
                with _lock:
                    items = load()
                    cur = find(p["name"], items)
                    if cur:
                        cur["task"] = {}
                        _save(items)
            return out
        return "Okay, I left it."
    return text + (f" This wasn't finished: {task['text']}." if task else "")


def list_projects() -> str:
    """The kept projects, the latest first: "what were we working on", "what projects do I have"."""
    items = sorted(load(), key=lambda x: -x["t"])
    if not items:
        return "You have no projects yet. While you're working on something, say: keep this as, and a name."
    return "The last one was " + "; then ".join(f"{p['name']}, {_ago(p['t'])}" for p in items[:4]) + f". Say continue {items[0]['name']} to go on."


def forget_project(name: str) -> str:
    """Delete a kept project (the files and pages themselves stay).

    Args:
        name: Which one.
    """
    import turnctl
    p = find(name)
    if not p:
        return f"I don't have a project called {name}."
    if not turnctl.ask_yes_no(f"Forget the project {p['name']}? The files themselves stay."):
        return "Okay, I kept it."
    with _lock:
        _save([x for x in load() if x["name"] != p["name"]])
    return f"Forgot {p['name']}."


TOOLS = [keep_project, add_project_note, continue_project, list_projects, forget_project]
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:ok(?:ay)?[\s,]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"
_KEEP = re.compile(_L + r"(?:keep|save)\s+(?:this|that|it)\s+(?:as\s+)?(?:(?:a|my|the)\s+)?(?:project\s+(?:called\s+|named\s+|as\s+)?(?P<a>.{2,40}?)|as\s+(?:(?:a|my|the)\s+)?(?P<b>.{2,40}?)\s+project)[.!]*$", re.I)
_KEEP_AS = re.compile(_L + r"keep\s+(?:this|that)\s+as\s+(?P<a>(?!a\b|an\b|it\b|my\b|the\b).{2,30}?)[.!]*$", re.I)
_GO_ON = re.compile(_L + r"(?:continue|carry\s+on\s+with|go\s+on\s+with|resume|go\s+back\s+to|back\s+to|pick\s+up)\s+(?:with\s+)?(?:the\s+|my\s+)?(?P<a>.{2,40}?)(?:\s+project)?[.!]*$", re.I)
_WHAT = re.compile(_L + r"(?:what\s+(?:were|was|are)\s+we\s+(?:working\s+on|doing)(?:\s+(?:last\s+time|before|yesterday))?|(?:what|which)\s+projects\s+(?:do\s+i\s+have|are\s+there)|(?:list|show)\s+(?:me\s+)?my\s+projects)[?.!]*$", re.I)
_NOTE = re.compile(_L + r"(?:add\s+a\s+|make\s+a\s+)?note\s+(?:for|to|in)\s+(?:the\s+|my\s+)?(?P<a>.{2,40}?)(?:\s+project)?\s*[:,]\s*(?P<n>.+)$", re.I)


def fast(text: str) -> str:
    import tools
    t = " ".join(text.split())
    if len(t.split()) > 40:
        return ""
    if _WHAT.match(t):
        return str(tools.TOOL_MAP["list_projects"]())
    m = _KEEP.match(t) or _KEEP_AS.match(t)
    if m:
        d = m.groupdict()
        return str(tools.TOOL_MAP["keep_project"](d.get("a") or d.get("b")))
    m = _NOTE.match(t)
    if m and find(m.group("a")):
        return str(tools.TOOL_MAP["add_project_note"](m.group("a"), m.group("n")))
    m = _GO_ON.match(t)
    if m and find(m.group("a")):  # "continue the video" stays what it was
        return str(tools.TOOL_MAP["continue_project"](m.group("a")))
    return ""
