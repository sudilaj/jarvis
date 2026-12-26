"""Screen memory (OFF until you say "turn on screen memory"): the WORDS of the window in front, every 30 seconds, kept 24 hours.

No screenshots. It stays on this PC: answers are never put into the conversation that goes to the cloud. Skipped: password managers,
banks, pages with a password box, private windows, browsers whose address can't be read, games, and lines with codes or card numbers.
"""
import re
import sqlite3
import threading
import time
from datetime import datetime

import config

DB = config.APPDATA_DIR / "screenlog.sqlite"
_state = {"on": None, "slow": {}}
_SKIP_APP = re.compile(r"1password|bitwarden|keepass|lastpass|dashlane|nordpass|proton ?pass|authenticator|credential|lockapp|riotclient|banking", re.I)
_SKIP_PAGE = re.compile(r"bank|paypal|wise\.com|stripe|checkout|payment|/pay|login|signin|sign-in|accounts\.google|password|authn?|coinbase|binance|patient|health", re.I)
_PRIVATE = re.compile(r"incognito|inprivate|private browsing|\(private\)", re.I)
_BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"}


def _db():
    c = sqlite3.connect(DB, timeout=3)
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS seen USING fts5(t UNINDEXED, app, title, body)")
    return c


def enabled() -> bool:
    import modes
    v = modes._load().get("screen_memory")
    return bool(getattr(config, "SCREEN_MEMORY", False)) if v is None else bool(v)


def set_enabled(on: bool) -> str:
    import modes
    modes._save(screen_memory=bool(on))
    return "Screen memory is on. I keep the words on your screen for 24 hours, on this PC only." if on else "Screen memory is off."


def allowed(exe: str, title: str, url: str | None, has_password: bool) -> bool:
    if has_password or _SKIP_APP.search(exe) or _SKIP_APP.search(title) or _PRIVATE.search(title):
        return False
    if exe in _BROWSERS:
        return bool(url) and not _SKIP_PAGE.search(url)
    return not re.search(r"\bbank\b|password", title, re.I)


def clean_lines(lines: list[str]) -> list[str]:
    import redact
    out, seen = [], set()
    for x in lines:
        x = re.sub(r"\s+", " ", x).strip()
        if len(x) < 4 or x in seen or re.search(r"\b\d{4,8}\b.{0,40}\bcode\b|\bcode\b.{0,40}\b\d{4,8}\b", x, re.I) or "[hidden]" in redact.clean(x):
            continue
        seen.add(x)
        out.append(x)
    return out


def _read(hwnd, exe: str) -> tuple[list[str], str | None, bool]:
    """(texts, address, is there a password box)"""
    import uiautomation as auto
    texts, url, pw, end = [], None, False, time.time() + 1.5
    for c, _ in auto.WalkControl(auto.ControlFromHandle(hwnd), maxDepth=30):
        if time.time() > end:
            _state["slow"][exe] = (time.time(), min(3600, 2 * _state["slow"].get(exe, (0, 150))[1]))
            return [], url, True  # too slow to be sure what's on it: leave it out
        kind, name = c.ControlTypeName, (c.Name or "")
        if kind == "EditControl":
            pw = pw or bool(getattr(c, "IsPassword", False))
            if exe in _BROWSERS and url is None and re.search(r"address|search bar", name, re.I):
                try:
                    url = c.GetValuePattern().Value or None
                except Exception:
                    pass
        elif kind in ("TextControl", "HyperlinkControl", "ListItemControl", "DocumentControl") and name and len(texts) < 200:
            texts.append(name[:300])
    return texts, url, pw


def tick() -> bool:
    import winutils
    h = winutils.user32.GetForegroundWindow()
    if not h or winutils.own_dashboard(h) or winutils.is_foreground_fullscreen():
        return False
    exe, title = winutils.process_exe(winutils.window_pid(h)), winutils.window_title(h)
    t, wait = _state["slow"].get(exe, (0, 0))
    if time.time() - t < wait or not title or _SKIP_APP.search(exe) or _PRIVATE.search(title):
        return False
    texts, url, pw = _read(h, exe)
    if not allowed(exe, title, url, pw):
        return False
    return store(exe, title, texts)


def store(exe: str, title: str, texts: list[str], t: float | None = None) -> bool:
    body = "\n".join(clean_lines(texts))[:6000]
    if not body:
        return False
    c = _db()
    try:
        last = c.execute("SELECT body FROM seen ORDER BY rowid DESC LIMIT 1").fetchone()
        if last and last[0] == body:
            return False
        c.execute("INSERT INTO seen VALUES (?,?,?,?)", (t or time.time(), exe.removesuffix(".exe"), title[:200], body))
        c.execute("DELETE FROM seen WHERE CAST(t AS REAL) < ?", (time.time() - 86400,))
        c.commit()
    finally:
        c.close()
    return True


def _loop() -> None:
    import ctypes
    ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), -2)
    import uiautomation as auto
    with auto.UIAutomationInitializerInThread():
        while True:
            time.sleep(30)
            try:
                import turnctl
                if enabled() and not turnctl.busy():
                    tick()
            except Exception as exc:
                if "-2147220991" not in str(exc):  # a window closed while he was reading it
                    print(f"[screenlog] {str(exc)[:120]}")


def start_background() -> None:
    threading.Thread(target=_loop, daemon=True, name="screenlog").start()


def find(what: str) -> str:
    q = " ".join(f'"{w}"' for w in re.findall(r"\w+", what))
    if not q or not DB.exists():
        return "Screen memory has nothing yet."
    c = _db()
    try:
        r = c.execute("SELECT t, app, title FROM seen WHERE seen MATCH ? ORDER BY CAST(t AS REAL) DESC LIMIT 20", (q,)).fetchall()
    finally:
        c.close()
    if not r:
        return f"I haven't seen {what} on your screen in the last day."
    when, app, title = r[0]
    return f"In {app}, {_ago(float(when))}: {title}."


def around(minutes: float) -> str:
    c = _db()
    try:
        t = time.time() - minutes * 60
        r = c.execute("SELECT DISTINCT app, title FROM seen WHERE CAST(t AS REAL) BETWEEN ? AND ? LIMIT 5", (t - 600, t + 600)).fetchall()
    finally:
        c.close()
    return "You were looking at " + "; ".join(f"{t} in {a}" for a, t in r) + "." if r else "I have nothing from then."


def forget(minutes: float) -> str:
    if DB.exists():
        c = _db()
        try:
            c.execute("DELETE FROM seen WHERE CAST(t AS REAL) > ?", (time.time() - minutes * 60,))
            c.commit()
            c.execute("INSERT INTO seen(seen) VALUES('optimize')")
            c.commit()
            c.isolation_level = None
            c.execute("VACUUM")
        finally:
            c.close()
    return "Forgotten."


def _ago(t: float) -> str:
    m = (time.time() - t) / 60
    return "just now" if m < 2 else f"{m:.0f} minutes ago" if m < 90 else f"at {datetime.fromtimestamp(t):%I:%M %p}".replace(" 0", " ")


_P = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:please\s+)?"


def fast(text: str) -> str:
    """Only these phrases reach it: there is no tool for the AI, so nothing here can leave the PC or be guessed into a delete."""
    t = text.strip().rstrip(".!?")
    m = re.match(_P + r"turn\s+(?P<a>on|off)\s+(?:the\s+|my\s+)?screen\s+memory$|" + _P[1:] + r"turn\s+(?:the\s+|my\s+)?screen\s+memory\s+(?P<b>on|off)$", t, re.I)
    if m:
        return set_enabled((m.group("a") or m.group("b")).lower() == "on")
    import timeparse
    m = re.match(_P + r"forget\s+(?P<w>.*)\bscreen\b(?P<x>.*)$", t, re.I)
    if m:
        s = timeparse.duration(m.group("w") + " " + m.group("x"))[0] or (3600 if "hour" in t.lower() else 86400)
        return forget(s / 60)
    if not enabled():
        return ""
    m = re.match(_P + r"where\s+(?:did|have)\s+i\s+(?:see|seen|read)\s+(?:the\s+|that\s+)?(?P<x>.+)$", t, re.I)
    if m:
        return find(m.group("x"))
    m = re.match(_P + r"what\s+was\s+i\s+(?:looking\s+at|doing|reading)\s+(?P<x>.+?)\s+ago$", t, re.I)
    if m and timeparse.duration(m.group("x"))[0]:
        return around(timeparse.duration(m.group("x"))[0] / 60)
    return ""
