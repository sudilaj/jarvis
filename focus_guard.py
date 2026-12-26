"""Focus guard: "keep me off Reels for 20 minutes". While it runs, tabs of those sites are closed as soon as they come to the front.

Only ever starts because you asked, only touches a browser tab it can read as one of those sites, and "let me back" ends it at once and
reopens the last one. It looks at the window title once a second and does nothing at all when it's off.
"""
import json
import re
import threading
import time

import config
import timeparse as tp
import winutils

FILE = config.APPDATA_DIR / "focus_guard.json"
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"}
# spoken name: (how you may say it, what the address looks like, what the tab title looks like if the address can't be read)
SITES = {
    "Reels": (r"(?:insta(?:gram)?\s+)?reels?", r"instagram\.com/reels?\b", r"\breels?\b.*instagram|instagram.*\breels?\b"),
    "Instagram": (r"insta(?:gram)?", r"instagram\.com", r"instagram"),
    "TikTok": (r"tik\s?tok", r"tiktok\.com", r"tiktok"),
    "Shorts": (r"(?:you\s?tube\s+)?shorts", r"youtube\.com/shorts\b", r"#shorts\b"),
    "YouTube": (r"you\s?tube", r"youtube\.com|youtu\.be", r"- youtube\b"),
    "Reddit": (r"reddit", r"reddit\.com", r"\breddit\b"),
    "X": (r"twitter|x\s*\.\s*com|\bx\b", r"(?://|\.|^)(?:x|twitter)\.com", r"/ x\b|\btwitter\b"),
    "Facebook": (r"face\s?book", r"facebook\.com", r"\bfacebook\b"),
    "Twitch": (r"twitch", r"twitch\.tv", r"- twitch\b"),
    "Netflix": (r"netflix", r"netflix\.com", r"\bnetflix\b"),
}
SOCIAL = ["Instagram", "TikTok", "Shorts", "Reddit", "X", "Facebook"]
_lock = threading.RLock()
_run = {"thread": None}


def state() -> dict:
    """{} when nothing is blocked."""
    try:
        s = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return s if s.get("sites") and s.get("until", 0) > time.time() else {}


def _save(s: dict) -> None:
    import activity
    activity.write_json_atomic(FILE, s)


def named(text: str) -> list[str]:
    """The sites in a sentence. "Instagram Reels" is only Reels, "YouTube Shorts" only Shorts."""
    t, out = " " + (text or "").lower() + " ", []
    for name, (say, _, _) in SITES.items():  # the narrow ones come first and use up their words
        if re.search(rf"(?<!\w)(?:{say})(?!\w)", t):
            out.append(name)
            t = re.sub(rf"(?<!\w)(?:{say})(?!\w)", " ", t)
    if re.search(r"social\s+media|the\s+feeds?\b|doom\s?scroll|short\s+videos?", t):
        out += [s for s in SOCIAL if s not in out]
    return out


def blocked(url: str, title: str, sites: list[str]) -> str:
    """Which of the sites this tab is, or ''. The address decides; the title only counts when there is no address."""
    for s in sites:
        _, u, t = SITES[s]
        if url:
            if re.search(u, url, re.I):
                return s
        elif re.search(t, title, re.I):
            return s
    return ""


def address(hwnd: int) -> str:
    """What the browser's address bar says ('' = couldn't read it, or you're typing in it)."""
    try:
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            bar = auto.ControlFromHandle(hwnd).EditControl(searchDepth=14, RegexName=r"(?i).*(address|search bar|search with).*")
            if not bar.Exists(0.4, 0.1) or bar.HasKeyboardFocus:
                return ""
            return (bar.GetValuePattern().Value or "").strip()
    except Exception:
        return ""


_maybe = lambda title, sites: any(re.search(SITES[s][2], title, re.I) for s in sites) or \
    ("Shorts" in sites and re.search(r"youtube", title, re.I)) or ("Reels" in sites and re.search(r"instagram", title, re.I))


def tick(s: dict, say, close=None, seen: dict | None = None) -> str:
    """One look at the window in front. Returns the site whose tab was closed."""
    hwnd = winutils.user32.GetForegroundWindow()
    if not hwnd or winutils.process_exe(winutils.window_pid(hwnd)).lower() not in BROWSERS:
        return ""
    title = winutils.window_title(hwnd)
    seen = seen if seen is not None else {}
    if not _maybe(title, s["sites"]) or seen.get("fine") == (hwnd, title) and time.time() - seen.get("at", 0) < 4:
        return ""  # an ordinary video is looked at every four seconds, not every second
    url = address(hwnd)
    site = blocked(url, title, s["sites"])
    if not site or not url and site == "YouTube":  # a title alone is too little for that one
        seen.update(fine=(hwnd, title), at=time.time())
        return ""
    if winutils.user32.GetForegroundWindow() != hwnd or winutils.window_title(hwnd) != title:
        return ""  # you moved on while he was looking: never close another tab
    (close or _close)()
    with _lock:
        cur = state()
        if cur:
            cur.update(last=url, closed=cur.get("closed", 0) + 1)
            _save(cur)
    print(f"[guard] closed a {site} tab")
    if time.time() - seen.get("said", 0) > 45:
        seen["said"] = time.time()
        say(f"Not {site}. {left(s)}")
    return site


def _close() -> None:
    import agent
    agent._press("ctrl+w")


def left(s: dict) -> str:
    if s.get("app"):
        return f"You said until you close {s['app']}."
    return f"{tp.spoken_length(max(60, round((s['until'] - time.time()) / 60) * 60)).capitalize()} to go."


def _app_open(name: str) -> bool:
    import agent
    return bool(agent._find_window(name))


def _loop() -> None:
    import announce
    seen, looked, app_gone = {}, 0.0, 0
    s = state()
    while s:
        time.sleep(1)
        try:
            tick(s, lambda x: announce.say(x, phone=False, urgent=True), seen=seen)
            if s.get("app") and time.time() - looked > 5:
                looked = time.time()
                app_gone = 0 if _app_open(s["app"]) else app_gone + 1
                if app_gone >= 2:  # really closed, not just restarting its window
                    _save({})
                    announce.say(f"{s['app']} is closed, so {_list(s['sites'])} {'is' if len(s['sites']) == 1 else 'are'} open again.", phone=False)
        except Exception as exc:
            print(f"[guard] {exc}")
            time.sleep(5)
        before, s = s, state()
        if not s and not before.get("app") and before["until"] <= time.time() + 1:
            announce.say(f"Time's up. {_list(before['sites'])} {'is' if len(before['sites']) == 1 else 'are'} open again.", phone=False)
    _run["thread"] = None


def start_background() -> None:
    """Carries on after a restart; no thread at all when nothing is blocked."""
    with _lock:
        t = _run["thread"]
        if state() and (t is None or not t.is_alive()):
            _run["thread"] = threading.Thread(target=_loop, daemon=True, name="focus-guard")
            _run["thread"].start()


def _list(x: list[str]) -> str:
    return x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1]


# ---------------------------------------------------------------- tools
def keep_me_off(sites: str, how_long: str = "") -> str:
    """Block distracting websites for a while by closing their tabs: "keep me off Reels for 20 minutes", "block TikTok until I close Word".

    Args:
        sites: The sites as the user said them: Reels, Instagram, TikTok, Shorts, YouTube, Reddit, X, Facebook, Twitch, Netflix, or "social media".
        how_long: "20 minutes", "until 5 pm" or "until I close Word". Empty = 30 minutes.
    """
    which = named(sites)
    if not which:
        return f"I can keep you off {_list(list(SITES))}, in the browser. Which one?"
    now, app, until = time.time(), "", 0.0
    m = re.search(r"\b(?:until|till|while)\s+(?:i(?:'m|\s+am)?\s+)?(?:close|quit|exit|finish(?:\s+with)?|(?:done|finished)\s+(?:with|in)|(?:using|in))\s+(?:the\s+|my\s+)?(.+)$", how_long, re.I)
    if m:
        app = re.sub(r"\s+(?:app|please|again)$", "", m.group(1).strip(" ."), flags=re.I)
        if not _app_open(app):
            return f"I don't see {app} open. Open it first, or give me a time."
        app, until = app[:1].upper() + app[1:], now + 8 * 3600
    elif how_long.strip():
        secs, _ = tp.duration(how_long)
        if secs:
            until = now + secs
        else:
            at, _, clock = tp.when(re.sub(r"^\s*(?:until|till)\s+", "at ", how_long, flags=re.I))
            if not at or not clock:
                return "For how long?"
            until = at.timestamp()
    else:
        until = now + 1800
    until = min(until, now + 12 * 3600)
    with _lock:
        old = state()
        if old:
            which = list(dict.fromkeys(old["sites"] + which))
        _save({"sites": which, "until": until, "app": app, "from": now, "closed": old.get("closed", 0)})
    start_background()
    return f"Okay, no {_list(which)} {'until you close ' + app if app else 'for ' + tp.spoken_length(max(60, round((until - now) / 60) * 60))}. Say let me back if you need it."


def let_me_back(reopen: bool = True) -> str:
    """End the focus guard early ("let me back", "unblock TikTok", "stop blocking Instagram").

    Args:
        reopen: True to open the page that was closed last again.
    """
    with _lock:
        s = state()
        if not s:
            return "Nothing is blocked."
        _save({})
    url = s.get("last", "")
    if reopen and url and s.get("closed"):
        import browser_tools
        try:
            browser_tools.launch_chrome(url if "://" in url else "https://" + url)
            return f"{_list(s['sites'])} {'is' if len(s['sites']) == 1 else 'are'} open again."
        except Exception as exc:
            print(f"[guard] couldn't reopen: {exc}")
    return f"Okay, {_list(s['sites'])} {'is' if len(s['sites']) == 1 else 'are'} open again."


def focus_guard_status() -> str:
    """What the focus guard is blocking and for how much longer."""
    s = state()
    if not s:
        return "Nothing is blocked."
    n = s.get("closed", 0)
    return f"I'm keeping you off {_list(s['sites'])}. {left(s)}" + (f" I've closed {n} tab{'s' if n != 1 else ''}." if n else "")


TOOLS = [keep_me_off, let_me_back, focus_guard_status]
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:ok(?:ay)?|so|alright)[\s,]+)*(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"
_KEEP = re.compile(_L + r"(?:keep\s+me\s+(?:off|away\s+from|out\s+of)|block|don'?t\s+let\s+me\s+(?:on|open|go\s+on|watch|onto|use)|no\s+more|lock\s+me\s+out\s+of|stop\s+me\s+(?:from\s+)?(?:going\s+on|opening|watching|using))\s+"
                   r"(?P<s>.+?)(?:\s+(?P<t>(?:for|until|till|while)\s+.+?))?(?:\s+please)?[.!?]*$", re.I)
_BACK = re.compile(_L + r"(?:let\s+me\s+(?:back(?:\s+(?:in|on|onto\s+\w+|in\s+to\s+\w+))?|(?:on|onto|watch)\s+(?P<s>.+?)(?:\s+again)?)|(?:unblock|stop\s+blocking)(?:\s+(?P<u>.+?))?|(?:stop|end|turn\s+off)\s+(?:the\s+)?(?:focus\s+guard|block(?:ing)?))(?:\s+(?:please|now))*[.!?]*$", re.I)
_HOW = re.compile(_L + r"(?:what(?:'s|\s+is|\s+are\s+you)\s+(?:blocked|blocking)|how\s+long\s+(?:until\s+(?:i\s+can|you\s+let\s+me)\b.*|(?:am\s+i|is\s+\w+)\s+blocked.*)|is\s+(?:the\s+)?focus\s+guard\s+on)[.!?]*$", re.I)


def fast(text: str) -> str:
    import tools
    t = " ".join(text.split())
    if len(t.split()) > 20:
        return ""
    m = _KEEP.match(t)
    if m and named(m.group("s")) and not re.search(r"\b(?:at|every|when|whenever|if)\b", m.group("s"), re.I):
        return str(tools.TOOL_MAP["keep_me_off"](m.group("s"), m.group("t") or ""))
    m = _BACK.match(t)
    if m and (state() or named(m.group("s") or m.group("u") or "")):
        return str(tools.TOOL_MAP["let_me_back"]())
    if _HOW.match(t):
        return str(tools.TOOL_MAP["focus_guard_status"]())
    return ""
