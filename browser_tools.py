"""Browser tools: Chrome profile launching, tab switching/closing/restoring, YouTube playback."""
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
import winreg
from pathlib import Path

import config
import winutils

SITE_SHORTCUTS: dict[str, str] = {
    "gmail": "https://mail.google.com",
    "email": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "youtube": "https://www.youtube.com",
    "yt": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "github": "https://github.com",
    "google": "https://www.google.com",
    "reddit": "https://www.reddit.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "twitch": "https://www.twitch.tv",
    "netflix": "https://www.netflix.com",
    "chatgpt": "https://chatgpt.com",
    "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "news": "https://news.google.com",
    "amazon": "https://www.amazon.com",
    "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com",
}

# Words used to find an already-open tab for a shortcut (tab titles, not hostnames).
TAB_KEYWORDS: dict[str, str] = {
    "email": "gmail", "mail": "gmail", "yt": "youtube", "x": "/ x", "twitter": "/ x",
    "google drive": "google drive", "drive": "google drive", "maps": "google maps", "news": "google news",
}

GMAIL_ACCOUNTS = {
    "main": "https://mail.google.com/mail/u/0/",
    "gaming": "https://mail.google.com/mail/u/1/",
}

BROWSER_NAMES = {"chrome", "google chrome", "edge", "microsoft edge", "browser", "web browser"}
_CURRENT_WORDS = {"", "current", "this", "active", "tab", "this tab", "current tab", "that", "that tab", "the tab"}


# ---------------------------------------------------------------------------
# Chrome launching (always into the Owner profile)
# ---------------------------------------------------------------------------
_profile_cache: str | None = None


def chrome_profile_dir() -> str:
    """Resolve the Chrome profile folder (e.g. 'Profile 1') for the configured person via Local State."""
    global _profile_cache
    if _profile_cache:
        return _profile_cache
    local_state = Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Local State"))
    best = None
    try:
        info_cache = json.loads(local_state.read_text(encoding="utf-8")).get("profile", {}).get("info_cache", {})
        want_short = config.CHROME_PROFILE_NAME.lower()
        want_full = config.CHROME_PROFILE_FULL_NAME.lower()
        scored = []
        for dir_name, info in info_cache.items():
            name = (info.get("name") or "").strip().lower()
            gaia = (info.get("gaia_name") or "").strip().lower()
            given = (info.get("gaia_given_name") or "").strip().lower()
            if name == want_short or given == want_short:
                scored.append((0, dir_name))
            elif gaia == want_full or name == want_full:
                scored.append((1, dir_name))
            elif want_short in f"{name} {gaia} {given}":
                scored.append((2, dir_name))
        if scored:
            best = sorted(scored)[0][1]
    except Exception as exc:
        print(f"[chrome] could not read Local State: {exc}")
    _profile_cache = best or "Default"
    return _profile_cache


def _chrome_exe() -> str:
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as k:
                path = winreg.QueryValue(k, None)
                if path and os.path.exists(path):
                    return path
        except OSError:
            pass
    for candidate in (
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
        r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    ):
        path = os.path.expandvars(candidate)
        if os.path.exists(path):
            return path
    return "chrome"


def launch_chrome(*urls: str) -> str:
    profile = chrome_profile_dir()
    args = [_chrome_exe(), f"--profile-directory={profile}", *urls]
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.DETACHED_PROCESS)
    return f"Opened Chrome ({profile})"


# ---------------------------------------------------------------------------
# UIA tab helpers (Chromium browsers only — never Electron apps like Discord/VS Code)
# ---------------------------------------------------------------------------
def _uia():
    import uiautomation as auto
    return auto


def _browser_controls():
    """[(window_info, uia WindowControl)] for every browser window, front-most first."""
    auto = _uia()
    out = []
    for w in winutils.browser_windows():
        try:
            ctrl = auto.ControlFromHandle(w["hwnd"])
            if ctrl:
                ctrl.GetChildren()  # wakes Chromium's accessibility tree
                out.append((w, ctrl))
        except Exception:
            pass
    return out


def _find_tab(win_ctrl, keyword: str):
    tab = win_ctrl.TabItemControl(RegexName=f"(?i).*{re.escape(keyword)}.*", searchDepth=15)
    return tab if tab.Exists(0.4, 0.05) else None


def _selected_tab(win_ctrl):
    auto = _uia()
    for ctrl, _depth in auto.WalkControl(win_ctrl, maxDepth=15):
        if ctrl.ControlTypeName != "TabItemControl":
            continue
        try:
            if ctrl.GetSelectionItemPattern().IsSelected:
                return ctrl
        except Exception:
            continue
    return None


def _select_tab(tab) -> None:
    try:
        tab.GetSelectionItemPattern().Select()
    except Exception:
        tab.Click(simulateMove=False)


def focus_existing_tab(keyword: str) -> str:
    """Switch to an open tab whose title contains keyword. Returns the tab title, or ''."""
    kw = (keyword or "").strip()
    if not kw:
        return ""
    for info, ctrl in _browser_controls():
        tab = _find_tab(ctrl, kw)
        if tab:
            winutils.focus_window(info["hwnd"])  # restores only if minimised
            _select_tab(tab)
            return tab.Name or kw
    return ""


def _close_tab_control(tab) -> bool:
    """Close one tab via its own Close button (Invoke, then click), else middle-click it."""
    btn = tab.ButtonControl(RegexName=r"(?i)^close", searchDepth=3)
    if btn.Exists(0.2, 0.05):
        try:
            btn.GetInvokePattern().Invoke()
            return True
        except Exception:
            try:
                btn.Click(simulateMove=False)
                return True
            except Exception:
                pass
    rect = tab.BoundingRectangle
    if rect and rect.width() > 0 and rect.height() > 0:
        winutils.middle_click((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        return True
    return False


def _keyword_for(site: str, url: str) -> str:
    if site in TAB_KEYWORDS:
        return TAB_KEYWORDS[site]
    if site in SITE_SHORTCUTS:
        return site
    host = urllib.parse.urlparse(url).netloc.lower()
    parts = [p for p in host.split(".") if p not in ("www", "m", "com", "org", "net", "io", "co", "uk", "tv", "dev", "app")]
    return parts[0] if parts else ""


def _normalize_url(site: str, raw: str) -> str:
    if site in SITE_SHORTCUTS:
        return SITE_SHORTCUTS[site]
    target = raw.strip()
    if target.startswith(("http://", "https://")):
        return target
    if "." in target and " " not in target:
        return f"https://{target}"
    # Bare name like "twitch" -> best guess domain; anything with spaces -> Google search.
    if " " not in target:
        return f"https://www.{target.lower()}.com"
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(target)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
def open_website(url: str, new_tab: bool = False) -> str:
    """Opens a website in Chrome. By default switches to an already-open matching tab instead of duplicating it.

    Args:
        url: Full URL (e.g. 'https://github.com') or a site name (e.g. 'youtube', 'gmail', 'reddit').
        new_tab: True when the user says 'new tab', 'another tab' or 'make a new <site> tab' - always opens a fresh tab.
    """
    site = (url or "").strip().lower()
    if not site:
        return "No website given."
    if site in BROWSER_NAMES:
        from system_tools import open_app
        return open_app(site)

    target = _normalize_url(site, url)
    if not new_tab:
        keyword = _keyword_for(site, target)
        title = focus_existing_tab(keyword) if keyword else ""
        if title:
            return f"{site} was already open, so I switched to that tab ('{title}')."
    launch_chrome(target)
    return f"Opened {target} in a new tab."


def close_tab(tab_name: str = "current") -> str:
    """Closes ONE browser tab (never the whole browser).

    Args:
        tab_name: Site or title of the tab to close (e.g. 'youtube'), or 'current' / 'this' for the active tab.
    """
    raw = (tab_name or "current").strip().lower()
    controls = _browser_controls()
    if not controls:
        return "No browser window is open."

    if raw in _CURRENT_WORDS:
        fg = winutils.user32.GetForegroundWindow()
        # Prefer the browser window that is in front; otherwise the top-most browser window.
        controls.sort(key=lambda pair: 0 if pair[0]["hwnd"] == fg else 1)
        info, ctrl = controls[0]
        if winutils.user32.IsIconic(info["hwnd"]):
            winutils.focus_window(info["hwnd"])
        tab = _selected_tab(ctrl)
        if tab is None:
            return "I couldn't find the active tab."
        title = tab.Name or "current"
        return f"Closed the '{title}' tab." if _close_tab_control(tab) else "I couldn't close the active tab."

    keyword = TAB_KEYWORDS.get(raw, raw)
    for info, ctrl in controls:
        tab = _find_tab(ctrl, keyword)
        if tab:
            if winutils.user32.IsIconic(info["hwnd"]):
                winutils.focus_window(info["hwnd"])
            title = tab.Name or tab_name
            return f"Closed the '{title}' tab." if _close_tab_control(tab) else f"Found '{title}' but couldn't close it."
    return f"No open tab matching '{tab_name}'."


def restore_tabs() -> str:
    """Restores recently closed tabs / the previous session in Chrome (Ctrl+Shift+T), launching the Owner profile if needed."""
    chrome = [w for w in winutils.browser_windows() if w["exe"] == "chrome.exe"]
    if chrome:
        winutils.focus_window(chrome[0]["hwnd"])
        time.sleep(0.15)
        winutils.send_combo("ctrl", "shift", "t")
        return "Restored your closed Chrome tabs."

    launch_chrome()
    for _ in range(30):  # wait up to ~6 s for the window
        time.sleep(0.2)
        chrome = [w for w in winutils.browser_windows() if w["exe"] == "chrome.exe"]
        if chrome:
            break
    if not chrome:
        return "Chrome didn't open in time to restore tabs."
    winutils.focus_window(chrome[0]["hwnd"])
    time.sleep(0.6)
    winutils.send_combo("ctrl", "shift", "t")
    return "Opened Chrome and restored your previous session."


def play_youtube(query: str) -> str:
    """Searches YouTube for a NEW video (not one already visible on screen) and plays the top result.

    Args:
        query: What to search for, e.g. 'Sleep Token Emergence' or 'newest Markiplier video'.
    """
    q = (query or "").strip()
    if not q:
        return "No search query given."
    search_url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q)
    try:
        req = urllib.request.Request(search_url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        })
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        ids = re.findall(r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})"', html) \
            or re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', html)
        if ids:
            watch = f"https://www.youtube.com/watch?v={ids[0]}"
            launch_chrome(watch)
            return f"Playing the top YouTube result for '{q}'."
    except Exception as exc:
        print(f"[youtube] search failed: {exc}")
    launch_chrome(search_url)
    return f"Couldn't pick a video automatically, so I opened YouTube results for '{q}'."


def youtube_playback(action: str = "play") -> str:
    """Plays/unpauses, pauses or restarts the YouTube video that is ALREADY open in a browser tab. Never starts another video.

    Args:
        action: 'play' (also unpause/resume), or 'pause'.
    """
    want = "pause" if (action or "").strip().lower() in ("pause", "stop") else "play"
    auto = _uia()

    def button(ctrl):
        for c, _ in auto.WalkControl(ctrl, maxDepth=45):
            if c.ControlTypeName == "ButtonControl" and "ytp-play-button" in (c.ClassName or ""):
                return c
        return None
    wins = _browser_controls()
    hit = next(((i, c) for i, c in wins if "youtube" in i["title"].lower()), None)  # YouTube is the visible tab
    if not hit:
        if not focus_existing_tab("youtube"):
            return "There's no YouTube tab open."
        time.sleep(0.8)
        hit = next(((i, c) for i, c in _browser_controls() if "youtube" in i["title"].lower()), None)
    btn = None
    for _ in range(4):
        btn = button(hit[1]) if hit else None
        if btn:
            break
        time.sleep(0.5)
    if not btn:
        return "Your YouTube tab doesn't have a video open."
    winutils.focus_window(hit[0]["hwnd"])
    offers = (btn.Name or "").lower()  # the button names what it WILL do: 'Pause (k)' means it's playing
    if want == "play" and offers.startswith("pause"):
        return "The video is already playing."
    if want == "pause" and not offers.startswith("pause"):
        return "The video is already paused."
    btn.GetInvokePattern().Invoke()
    return "Playing the video you had open." if want == "play" else "Paused the video."


def open_gmail(account: str = "main") -> str:
    """Opens Gmail for the 'main' or 'gaming' Google account, reusing an open Gmail tab for main.

    Args:
        account: 'main' or 'gaming'.
    """
    key = "gaming" if "gam" in (account or "").lower() else "main"
    if key == "main":
        title = focus_existing_tab("gmail")
        if title:
            return "Gmail was already open, so I switched to it."
    launch_chrome(GMAIL_ACCOUNTS[key])
    return f"Opened Gmail ({key})."
