"""Day journal: files made, apps opened, messages sent, searches and what was talked about. Text only, 30 days, local.
"What did I do today?" / "what did I do yesterday?" """
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import config

DIR = config.APPDATA_DIR / "journal"
KEEP_DAYS = 30
_lock = threading.Lock()
_KIND = {"open_app": ("opened", "app_name"), "open_website": ("visited", "url"), "open_file": ("opened", "filename"),
         "create_file": ("made", "name"), "create_folder": ("made the folder", "name"), "create_note": ("wrote the note", "title"),
         "make_document": ("made", "topic"), "send_discord_message": ("messaged", "recipient"), "send_whatsapp_message": ("messaged", "recipient"),
         "search_web": ("looked up", "query"), "research_topic": ("researched", "topic"), "play_spotify": ("played", "query"),
         "play_youtube": ("watched", "query"), "open_valorant": ("played Valorant", ""), "open_netflix": ("opened Netflix", "")}


def _file(d: datetime) -> Path:
    return DIR / f"{d:%Y-%m-%d}.jsonl"


def note(did: str, what: str = "") -> None:
    import redact
    DIR.mkdir(parents=True, exist_ok=True)
    with _lock, _file(datetime.now()).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.time(), "did": did, "what": redact.clean(what)[:120]}, ensure_ascii=False) + "\n")


def from_tools(log: list) -> None:
    """Called after every turn with the tools that ran. Message texts are never kept, only who they went to."""
    try:
        for name, kw, res in log:
            if name not in _KIND or re.match(r"(?i)error|couldn|i can't|cancelled|not sent|nothing was", str(res)):
                continue
            if name.startswith("send_") and not str(res).startswith("Sent"):
                continue
            did, arg = _KIND[name]
            note(did, str(kw.get(arg, "") or (next(iter(kw.values()), "") if arg else "")))
        for old in DIR.glob("*.jsonl"):
            if old.stem < f"{datetime.now() - timedelta(days=KEEP_DAYS):%Y-%m-%d}":
                old.unlink()
    except Exception as exc:
        print(f"[journal] {exc}")


def entries(day: datetime) -> list[dict]:
    try:
        return [json.loads(x) for x in _file(day).read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        return []


def recent_files(day: datetime) -> list[str]:
    """Names of documents opened that day, from Windows' own Recent list (shortcuts only: nothing is opened)."""
    d = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Recent"
    out = []
    try:
        for f in sorted(d.glob("*.lnk"), key=lambda p: p.stat().st_mtime, reverse=True):
            if datetime.fromtimestamp(f.stat().st_mtime).date() == day.date() and re.search(r"\.(docx?|pptx?|xlsx?|pdf|txt|md|psd|py|html)$", f.stem, re.I):
                out.append(f.stem)
    except OSError:
        pass
    return out[:6]


def day_summary(day: str = "today") -> str:
    """What the user did on a day: apps, files, messages sent (names only), searches.

    Args:
        day: "today", "yesterday" or a weekday.
    """
    d, low = datetime.now(), day.lower()
    if "yesterday" in low:
        d -= timedelta(days=1)
    else:
        import timeparse
        for i, n in enumerate(timeparse.DAYS):
            if n in low:
                d -= timedelta(days=(d.weekday() - i) % 7 or 7)
    groups: dict = {}
    for e in entries(d):
        groups.setdefault(e["did"], {})[e["what"]] = 1
    parts = [f"{k} {', '.join([w for w in v if w][:5])}".strip() for k, v in groups.items()]
    files = recent_files(d)
    if files:
        parts.append("worked on " + ", ".join(files[:4]))
    name = "Today" if d.date() == datetime.now().date() else "Yesterday" if "yesterday" in low else d.strftime("%A")
    return f"{name} you " + "; ".join(parts[:9]) + "." if parts else f"I have nothing noted down for {name.lower() if name in ('Today', 'Yesterday') else name}."


# ---------------------------------------------------------------- where did I leave off
_GAP = 90 * 60  # this long without anything = you had stopped
_DOCS = re.compile(r"\.(docx?|pptx?|xlsx?|pdf|txt|md|psd|csv)$", re.I)  # never programs or scripts


def opened_between(a: float, b: float) -> list[tuple[str, Path, float]]:
    """[(name, shortcut, when)] of documents opened then, newest first, from Windows' own Recent list."""
    d = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Recent"
    out = []
    try:
        for f in d.glob("*.lnk"):
            t = f.stat().st_mtime
            if a <= t <= b and _DOCS.search(f.stem):
                out.append((f.stem, f, t))
    except OSError:
        pass
    return sorted(out, key=lambda x: -x[2])


def last_session(now: float | None = None) -> list[dict]:
    """The entries of the last time you were busy before now: everything up to the latest break of an hour and a half."""
    now = now or time.time()
    es = sorted((e for k in range(7, -1, -1) for e in entries(datetime.fromtimestamp(now) - timedelta(days=k))), key=lambda e: e["t"])
    es = [e for e in es if e["t"] <= now]
    groups: list[list] = []
    for e in es:
        if groups and e["t"] - groups[-1][-1]["t"] < _GAP:
            groups[-1].append(e)
        else:
            groups.append([e])
    if groups and now - groups[-1][-1]["t"] < _GAP:  # that's the session you're in now
        groups.pop()
    return groups[-1] if groups else []


def left_off() -> str:
    """Where the user stopped last time: the document, what they looked up, who they wrote to and what is still open.
    For "where did I leave off", "what was I doing before", "pick up where I left off"."""
    import timeparse as tp
    import turnctl
    now = time.time()
    ses = last_session(now)
    if ses:
        a, b = ses[0]["t"] - 1800, ses[-1]["t"] + _GAP
        docs = opened_between(a, min(b, now))
    else:
        docs = [x for x in opened_between(now - 7 * 86400, now) if now - x[2] > 1800][:3]
        if not docs:
            return "I have nothing noted down from before."
        b = docs[0][2]
    when = datetime.fromtimestamp(ses[-1]["t"] if ses else b)
    days = (datetime.now().date() - when.date()).days
    bits = ([f"you had {' and '.join(x[0] for x in docs[:2])} open"] if docs else [])
    said: dict = {}
    for e in reversed(ses):  # the last things first
        said.setdefault(e["did"], [])
        if e["what"] and e["what"] not in said[e["did"]]:
            said[e["did"]].append(e["what"])
    bits += [f"{k} {', '.join(v[:2])}".strip() for k, v in said.items() if not (docs and k == "worked on")][:4]
    text = f"Last time was {'earlier today' if days == 0 else 'yesterday' if days == 1 else when.strftime('%A')}, until {tp.spoken(when, when)}: {'; '.join(bits)}."
    try:
        import planner
        todo = planner.todo_lines()
        if todo:
            text += f" Still on your to-do list: {'; '.join(todo[:3])}."
    except Exception as exc:
        print(f"[journal] to-dos skipped: {exc}")
    if docs and docs[0][1].exists() and not turnctl.remote() and turnctl.can_ask():
        if turnctl.ask_yes_no(f"{text} Shall I open {docs[0][0]}?", tries=1):
            os.startfile(docs[0][1])
            return f"Opened {docs[0][0]}."
        return "Okay."
    return text


TOOLS = [day_summary, left_off]
_LEFT = re.compile(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:so[\s,]+)?(?:(?:where|what)\s+(?:did\s+i|was\s+i)\s+(?:leave|left|stop|doing|up\s+to|at|working\s+on)(?:\s+(?:off|at))?(?:\s+(?:last\s+(?:time|night)|before|yesterday))?|"
                   r"(?:pick\s+up|carry\s+on|continue)\s+(?:from\s+)?where\s+(?:i|we)\s+left\s+off)[?.!]*$", re.I)


def fast(text: str) -> str:
    if _LEFT.match(text.strip()):
        import tools
        return str(tools.TOOL_MAP["left_off"]())
    m = re.match(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?what\s+(?:did|have)\s+i\s+(?:do|done|been\s+doing|get\s+done)\s*(today|yesterday|on\s+\w+day)?[?.!]*$", text.strip(), re.I)
    return day_summary(m.group(1) or "today") if m else ""
