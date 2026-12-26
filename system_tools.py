"""System tools: app control, files, Discord, scrolling and key presses."""
import difflib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import config
import winutils
from browser_tools import BROWSER_NAMES, SITE_SHORTCUTS, close_tab, launch_chrome, open_website

_CLAUDE_EXE = os.path.expandvars(r"%LOCALAPPDATA%\AnthropicClaude\Claude.exe")

# Spoken name -> canonical key
APP_ALIASES: dict[str, str] = {
    "chrome": "chrome", "google chrome": "chrome", "browser": "chrome", "web browser": "chrome",
    "edge": "edge", "microsoft edge": "edge",
    "spotify": "spotify",
    "discord": "discord", "lord": "discord",
    "vscode": "vscode", "vs code": "vscode", "visual studio code": "vscode", "code": "vscode",
    "visual studio": "visualstudio",
    "steam": "steam",
    "claude": "claude", "claude desktop": "claude", "cloud": "claude",
    "calculator": "calculator", "calc": "calculator",
    "notepad": "notepad",
    "file explorer": "explorer", "explorer": "explorer", "files": "explorer", "my files": "explorer",
    "task manager": "taskmgr",
    "settings": "settings", "windows settings": "settings",
}

# Canonical key -> (process exe names, title keyword for frame-hosted apps, launch targets in order)
APP_SPECS: dict[str, tuple[set[str], str, list[str]]] = {
    "chrome": ({"chrome.exe"}, "", []),  # launched via launch_chrome (profile aware)
    "edge": ({"msedge.exe"}, "", ["msedge"]),
    "spotify": ({"spotify.exe"}, "", [os.path.expandvars(r"%APPDATA%\Spotify\Spotify.exe"), "spotify:"]),
    "discord": ({"discord.exe"}, "", [os.path.expandvars(r"%LOCALAPPDATA%\Discord\Discord.exe"),  # picks the current version; Update.exe starts the old one
                                    os.path.expandvars(r"%LOCALAPPDATA%\Discord\Update.exe") + "|--processStart Discord.exe", "discord://"]),
    "vscode": ({"code.exe"}, "", [os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"),
                                  os.path.expandvars(r"%ProgramFiles%\Microsoft VS Code\Code.exe")]),
    "visualstudio": ({"devenv.exe"}, "", []),  # launched via its Start-menu entry ("Visual Studio 20xx")
    "steam": ({"steam.exe", "steamwebhelper.exe"}, "steam", ["steam://open/main"]),
    "claude": ({"claude.exe"}, "", [_CLAUDE_EXE]),
    "calculator": ({"calculatorapp.exe"}, "calculator", ["calc"]),
    "notepad": ({"notepad.exe"}, "", ["notepad"]),
    "explorer": ({"explorer.exe"}, "", ["explorer"]),
    "taskmgr": ({"taskmgr.exe"}, "", ["taskmgr"]),
    "settings": ({"systemsettings.exe"}, "settings", ["ms-settings:"]),
}

# Never terminated by close_app.
PROTECTED_PROCESSES = {
    "system", "idle", "registry", "smss.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe",
    "svchost.exe", "winlogon.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe",
    "ctfmon.exe", "conhost.exe", "runtimebroker.exe", "applicationframehost.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "searchhost.exe", "textinputhost.exe",
    "lockapp.exe", "securityhealthsystray.exe", "audiodg.exe", "spoolsv.exe", "msmpeng.exe",
    "python.exe", "pythonw.exe", "ollama.exe", "ollama app.exe", "windhawk.exe",
    "powershell.exe", "pwsh.exe", "cmd.exe", "windowsterminal.exe",
}

# Process aliases for close_app
CLOSE_ALIASES = {
    "chrome": "chrome.exe", "google chrome": "chrome.exe", "edge": "msedge.exe",
    "vs code": "code.exe", "vscode": "code.exe", "visual studio code": "code.exe",
    "visual studio": "devenv.exe", "spotify": "spotify.exe", "discord": "discord.exe",
    "steam": "steam.exe", "claude": "claude.exe", "cloud": "claude.exe",
    "obs": "obs64.exe", "obs studio": "obs64.exe", "premiere": "adobe premiere pro.exe",
    "premiere pro": "adobe premiere pro.exe", "calculator": "calculatorapp.exe", "notepad": "notepad.exe",
    "task manager": "taskmgr.exe",
}

_NO_WINDOW = subprocess.CREATE_NO_WINDOW


def _ps(command: str, timeout: int = 20) -> str:
    res = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", creationflags=_NO_WINDOW, timeout=timeout, check=False)
    return res.stdout.strip() if res.returncode == 0 else ""


# ---------------------------------------------------------------------------
# Installed app index (Get-StartApps -> shell:AppsFolder)
# ---------------------------------------------------------------------------
_apps: dict[str, str] = {}
_apps_lock = threading.Lock()


def load_installed_apps(force: bool = False) -> dict[str, str]:
    global _apps
    with _apps_lock:
        if _apps and not force:
            return _apps
        out = _ps("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress", timeout=40)
        try:
            items = json.loads(out) if out else []
            if isinstance(items, dict):
                items = [items]
            mapping = {}
            for it in items:
                name = (it.get("Name") or "").strip().lower()
                app_id = (it.get("AppID") or "").strip()
                if name and app_id:
                    mapping[name] = app_id
            if mapping:
                _apps = mapping
        except json.JSONDecodeError:
            pass
        return _apps


def prewarm_app_cache() -> None:
    threading.Thread(target=load_installed_apps, daemon=True).start()


# Start-menu name prefixes for known apps (strict: no fuzzy matching, so 'visual studio' never becomes VS Code).
START_MENU_NAMES = {
    "visualstudio": "visual studio 20", "vscode": "visual studio code", "claude": "claude",
    "spotify": "spotify", "discord": "discord", "steam": "steam", "edge": "microsoft edge",
}


def _match_installed(query: str, fuzzy: bool = True):
    for attempt in range(2):
        apps = load_installed_apps(force=attempt == 1)
        if not apps:
            continue
        if query in apps:
            return query, apps[query]
        hits = [n for n in apps if n.startswith(query)]
        if not hits and fuzzy:
            hits = [n for n in apps if query in n]
        if hits:
            best = min(hits, key=len)
            return best, apps[best]
        if not fuzzy:
            continue
        close = difflib.get_close_matches(query, list(apps), n=1, cutoff=0.72)
        if close:
            return close[0], apps[close[0]]
    return None


def _shell_open(target: str) -> bool:
    """Launch an exe path, URI, App-Paths name or 'exe|args'."""
    try:
        if "|" in target:
            exe, args = target.split("|", 1)
            if not os.path.exists(exe):
                return False
            subprocess.Popen([exe, *args.split()], creationflags=subprocess.DETACHED_PROCESS)
            return True
        if os.path.isabs(target):
            if not os.path.exists(target):
                return False
            subprocess.Popen([target], creationflags=subprocess.DETACHED_PROCESS)
            return True
        subprocess.Popen(f'start "" "{target}"', shell=True, creationflags=_NO_WINDOW)
        return True
    except Exception as exc:
        print(f"[open_app] launch '{target}' failed: {exc}")
        return False


def _find_app_window(key: str, spoken: str):
    """Front-most existing top-level window for an app, or None."""
    windows = winutils.list_top_windows()
    if key in APP_SPECS:
        exes, title_kw, _ = APP_SPECS[key]
        for w in windows:
            if key == "explorer":
                if w["class"] == "CabinetWClass":
                    return w
                continue
            if w["exe"] in exes:
                return w
            if title_kw and w["exe"] == "applicationframehost.exe" and title_kw in w["title"].lower():
                return w
        return None
    # Unknown app: match exe stem first, then title (never inside a browser window title).
    q = spoken.replace(" ", "")
    for w in windows:
        stem = w["exe"].removesuffix(".exe").replace(" ", "")
        if stem and (q == stem or (len(q) >= 3 and q in stem)):
            return w
    for w in windows:
        if w["exe"] in winutils.BROWSER_EXES:
            continue
        if spoken in w["title"].lower():
            return w
    return None


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
def open_app(app_name: str) -> str:
    """Opens any installed desktop or Store app. If it is already open, brings the existing window to the front instead.

    Args:
        app_name: The app's name, e.g. 'chrome', 'spotify', 'discord', 'claude', 'vs code', 'steam', 'premiere pro'.
    """
    spoken = (app_name or "").strip().lower().removesuffix(".exe")
    if not spoken:
        return "Which app should I open?"
    key = APP_ALIASES.get(spoken, spoken)

    if key not in APP_SPECS and spoken in SITE_SHORTCUTS:
        return open_website(spoken)

    existing = _find_app_window(key, spoken)
    if existing:
        winutils.focus_window(existing["hwnd"])
        return f"{app_name} was already open, so I brought it to the front."

    if key == "chrome":
        return launch_chrome()

    if key in APP_SPECS:
        for target in APP_SPECS[key][2]:
            if _shell_open(target):
                return f"Opening {app_name}."
        match = _match_installed(START_MENU_NAMES.get(key, spoken), fuzzy=False)
        if match:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{match[1]}"], creationflags=_NO_WINDOW)
            return f"Opening {match[0].title()}."
        if not APP_SPECS[key][2]:
            return f"{app_name} doesn't appear to be installed."

    match = _match_installed(spoken)
    if match:
        name, app_id = match
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=_NO_WINDOW)
        return f"Opening {name.title()}."

    return f"I couldn't find an installed app called '{app_name}'."


def minimize_app(app_name: str) -> str:
    """Minimizes an app's windows to the taskbar WITHOUT closing it. Use this for 'minimize', 'hide' or 'put away'.

    Args:
        app_name: e.g. 'discord', 'spotify', 'chrome'. Use 'this' for the window in front, or 'all' to minimize everything.
    """
    import ctypes
    user32 = ctypes.windll.user32
    SW_MINIMIZE = 6
    spoken = (app_name or "").strip().lower().removesuffix(".exe")
    if spoken in ("", "this", "it", "this window", "current", "current window", "the window", "window"):
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "There's no window in front to minimize."
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        return "Minimized the current window."
    if spoken in ("all", "everything", "all windows", "every window", "desktop"):
        _ps("(New-Object -ComObject Shell.Application).MinimizeAll()")
        return "Minimized all windows."

    key = APP_ALIASES.get(spoken, spoken)
    first = _find_app_window(key, spoken)
    if not first:
        return f"{app_name} isn't open."
    count = 0
    for w in winutils.list_top_windows():  # every window of the same app, not just the front one
        if w["hwnd"] == first["hwnd"] or (w["exe"] == first["exe"] and w["exe"] != "applicationframehost.exe"):
            if not user32.IsIconic(w["hwnd"]):
                user32.ShowWindow(w["hwnd"], SW_MINIMIZE)
                count += 1
    return f"Minimized {app_name}." if count else f"{app_name} is already minimized."


def _process_table() -> list[dict]:
    out = _ps("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Process | Select-Object Id, ProcessName, Description, MainWindowTitle | ConvertTo-Json -Compress")
    try:
        data = json.loads(out) if out else []
        return [data] if isinstance(data, dict) else data
    except json.JSONDecodeError:
        return []


def close_app(app_name: str, force: bool = False) -> str:
    """Closes a running desktop app by name, description or window title. Websites/tabs are closed with close_tab instead.

    Args:
        app_name: e.g. 'spotify', 'visual studio', 'obs', 'premiere pro'. Website names like 'youtube' close just that tab.
        force: True only when the user says "force close", "kill it" or "end the task" for an app that won't close.
    """
    query = (app_name or "").strip().lower().removesuffix(".exe")
    if not query:
        return "Which app should I close?"
    if query in SITE_SHORTCUTS and query not in BROWSER_NAMES:
        return close_tab(query)

    target = CLOSE_ALIASES.get(query)
    frame_hwnd = None
    if not target:
        # Store apps live inside ApplicationFrameHost: close that window politely instead.
        for w in winutils.list_top_windows():
            if w["exe"] == "applicationframehost.exe" and query in w["title"].lower():
                frame_hwnd = w["hwnd"]
                break
        if frame_hwnd:
            winutils.close_window(frame_hwnd)
            return f"Closed {app_name}."

        procs = _process_table()
        tiers = ([], [], [])
        for p in procs:
            pname = (p.get("ProcessName") or "").strip()
            if not pname:
                continue
            exe = f"{pname}.exe".lower()
            if exe in PROTECTED_PROCESSES:
                continue
            desc = (p.get("Description") or "").lower()
            title = (p.get("MainWindowTitle") or "").lower()
            if query == pname.lower() or query.replace(" ", "") == pname.lower().replace(" ", ""):
                tiers[0].append(exe)
            elif query in pname.lower() or query in desc:
                tiers[1].append(exe)
            elif title and query in title and exe not in winutils.BROWSER_EXES:
                tiers[2].append(exe)
        for tier in tiers:
            if tier:
                target = tier[0]
                break

    if not target:
        return f"No running app matches '{app_name}'."
    if target.lower() in PROTECTED_PROCESSES:
        return f"Refused: {target} is a protected system process."

    return _close_politely(target, app_name, force)


def _close_politely(exe: str, app_name: str, force: bool = False) -> str:
    """Ask every window of the app to close, like pressing its X, so it can still offer to save your work."""
    import turnctl
    mine = lambda: [w for w in winutils.list_top_windows() if w["exe"] == exe.lower()]
    wins = mine()
    if wins and not force:
        for w in wins:
            winutils.close_window(w["hwnd"])
        end = time.time() + 5
        while time.time() < end:
            turnctl.checkpoint()
            time.sleep(0.25)
            if not mine():
                return f"Closed {app_name}."
        return (f"I asked {app_name} to close, but it's still open. It may be asking whether to save something, "
                "so have a look at it.")
    # No window (only in the tray), or you asked to force it: ending it can lose work, so ask first
    if not turnctl.ask_yes_no(f"{app_name} {'may lose unsaved work' if wins else 'is only running in the background'}. "
                              "Force it to stop?"):
        return f"Okay, I left {app_name} running."
    res = subprocess.run(["taskkill", "/F", "/T", "/IM", exe], capture_output=True, text=True,
                         creationflags=_NO_WINDOW, check=False)
    return f"Closed {app_name}." if res.returncode == 0 else f"{app_name} wasn't running or couldn't be closed."


def list_running_apps() -> str:
    """Lists the apps that currently have open windows (with window titles)."""
    seen = []
    for w in winutils.list_top_windows():
        label = f"{w['exe'].removesuffix('.exe') or '?'}: {w['title'][:70]}"
        if label not in seen:
            seen.append(label)
    return ("Open windows: " + "; ".join(seen[:25])) if seen else "No app windows are open."


_SKIP_DIRS = {"venv", ".venv", "__pycache__", "node_modules", ".git", "backup_v1", "site-packages", "$recycle.bin"}


def open_file(filename: str) -> str:
    """Finds a file by name in Desktop, Documents, Downloads, Videos, Pictures, Music or C:\\Jarvis and opens it.

    Args:
        filename: Full or partial file name, e.g. 'resume', 'budget.xlsx', 'notes'.
    """
    query = (filename or "").strip().lower()
    if not query:
        return "Which file should I open?"
    home = Path.home()
    roots = [home / d for d in ("Desktop", "Documents", "Downloads", "Videos", "Pictures", "Music")]
    roots.append(config.BASE_DIR)
    onedrive = os.environ.get("OneDrive")
    if onedrive:
        roots += [Path(onedrive) / d for d in ("Desktop", "Documents", "Pictures")]

    q_compact = query.replace(" ", "")
    best = None  # (score, mtime, path)
    deadline = time.time() + 6.0
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, files in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS and not d.startswith(".")]
            for name in files:
                low = name.lower()
                stem = low.rsplit(".", 1)[0]
                if low == query or stem == query:
                    score = 0
                elif stem.startswith(query) or stem.replace(" ", "").startswith(q_compact):
                    score = 1
                elif query in low or q_compact in low.replace(" ", ""):
                    score = 2
                else:
                    continue
                path = os.path.join(dirpath, name)
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    mtime = 0
                cand = (score, -mtime, path)
                if best is None or cand < best:
                    best = cand
            if time.time() > deadline:
                break
        if best and best[0] == 0:
            break

    if not best:
        return f"No file matching '{filename}' was found."
    path = best[2]
    try:
        os.startfile(path)
        return f"Opened {os.path.basename(path)}."
    except Exception as exc:
        return f"Found {os.path.basename(path)} but couldn't open it: {exc}"


def join_discord_channel(channel: str) -> str:
    """Joins one of the user's saved Discord voice channels (VCs) by its nickname and clicks 'Join Voice'.

    Args:
        channel: The saved nickname, e.g. 'sample channel' or 'minecraft lobby' (or a discord:// link).
    """
    import discord_store
    key = (channel or "").strip()
    if key.lower().startswith("discord://"):
        uri, label = key, "that"
    else:
        entry = discord_store.find_channel(key)
        if not entry:
            saved = discord_store.names()
            return (f"I don't have a Discord voice channel saved as '{channel}'. "
                    + (f"Saved ones: {', '.join(saved)}." if saved else "None are saved yet; add them on the dashboard's Discord VCs page."))
        uri, label = f"discord://-/channels/{entry['server_id']}/{entry['channel_id']}", entry["name"]

    # Bring Discord forward (or start it) first so the deep link lands in a running client.
    win = next((w for w in winutils.list_top_windows() if w["exe"] == "discord.exe"), None)
    if win:
        winutils.focus_window(win["hwnd"])
    try:
        os.startfile(uri)
    except OSError:
        subprocess.Popen(f'start "" "{uri}"', shell=True, creationflags=_NO_WINDOW)
    channel = label

    import uiautomation as auto
    deadline = time.time() + (10 if win else 25)  # a cold Discord start takes a while
    while time.time() < deadline:
        time.sleep(0.8)
        wins = [w for w in winutils.list_top_windows() if w["exe"] == "discord.exe"]
        if not wins:
            continue
        try:
            ctrl = auto.ControlFromHandle(wins[0]["hwnd"])
            ctrl.GetChildren()
            btn = ctrl.Control(RegexName=r"(?i)^join voice", searchDepth=30)
            if btn.Exists(0.5, 0.1):
                try:
                    btn.GetInvokePattern().Invoke()
                except Exception:
                    btn.Click(simulateMove=False)
                return f"Joined the {channel} voice channel."
        except Exception as exc:
            print(f"[discord] UIA search failed: {exc}")
    return f"Opened {channel} in Discord; the Join Voice button wasn't visible (you may already be connected)."


def _width(hwnd) -> int:
    import ctypes
    from ctypes import wintypes
    rc = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rc))
    return rc.right - rc.left


def _user32():
    import ctypes
    return ctypes.windll.user32


def _size(hwnd) -> tuple[int, int]:
    import ctypes
    from ctypes import wintypes
    if _user32().IsIconic(hwnd):  # minimised windows report a tiny rect; use their restored size
        class WP(ctypes.Structure):
            _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                        ("ptMin", wintypes.POINT), ("ptMax", wintypes.POINT), ("rc", wintypes.RECT)]
        wp = WP(); wp.length = ctypes.sizeof(WP)
        _user32().GetWindowPlacement(hwnd, ctypes.byref(wp))
        rc = wp.rc
    else:
        rc = wintypes.RECT()
        _user32().GetWindowRect(hwnd, ctypes.byref(rc))
    return rc.right - rc.left, rc.bottom - rc.top


def _discord_in_front() -> bool:
    """True when the foreground window belongs to discord.exe (any of its windows)."""
    import ctypes
    from ctypes import wintypes
    fg = _user32().GetForegroundWindow()
    pid = wintypes.DWORD()
    _user32().GetWindowThreadProcessId(fg, ctypes.byref(pid))
    return winutils.process_exe(pid.value) == "discord.exe"


def _describe_foreground() -> str:
    import ctypes
    from ctypes import wintypes
    fg = _user32().GetForegroundWindow()
    pid = wintypes.DWORD()
    _user32().GetWindowThreadProcessId(fg, ctypes.byref(pid))
    return f"{winutils.process_exe(pid.value)} / {winutils.window_title(fg)!r}"


def _force_foreground(hwnd, tries: int = 3) -> bool:
    """Bring Discord to the front even when a background process (pythonw) asks, and confirm it worked."""
    import ctypes
    from ctypes import wintypes
    import uiautomation as auto
    u = _user32()
    k = ctypes.windll.kernel32
    for attempt in range(tries):
        if not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)  # SW_RESTORE: un-hides from the tray and restores if minimised
        fg_tid = u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)
        me_tid = k.GetCurrentThreadId()
        tgt_tid = u.GetWindowThreadProcessId(hwnd, None)
        attached = []
        for a, b in ((me_tid, fg_tid), (fg_tid, tgt_tid)):  # share input state so Windows allows the switch
            if a and b and a != b and u.AttachThreadInput(a, b, True):
                attached.append((a, b))
        try:
            u.keybd_event(0x12, 0, 0, 0); u.keybd_event(0x12, 0, 2, 0)  # tap Alt: lifts the foreground lock
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            u.SwitchToThisWindow(hwnd, True)
        finally:
            for a, b in attached:
                u.AttachThreadInput(a, b, False)
        try:
            auto.ControlFromHandle(hwnd).SetActive()  # UIA activation works around the background focus lock
        except Exception:
            pass
        time.sleep(0.25)
        # A real click on Discord's own title bar activates it like a user would (nothing to press there).
        rc = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rc))
        if u.WindowFromPoint(wintypes.POINT((rc.left + rc.right) // 2, rc.top + 8)) and _top_level(
                u.WindowFromPoint(wintypes.POINT((rc.left + rc.right) // 2, rc.top + 8))) == hwnd:
            auto.Click((rc.left + rc.right) // 2, rc.top + 8, waitTime=0.25)
        if _top_level(u.GetForegroundWindow()) == _top_level(hwnd):  # works for any app (WhatsApp too), not just Discord
            return True
        if attempt >= 1:  # Windows' focus lock still holds: minimise + restore is a switch Windows always allows
            u.ShowWindow(hwnd, 6)   # SW_MINIMIZE
            time.sleep(0.2)
            u.ShowWindow(hwnd, 9)   # SW_RESTORE
            time.sleep(0.35)
            if _top_level(u.GetForegroundWindow()) == _top_level(hwnd):
                return True
        print(f"[focus] attempt {attempt + 1} failed; in front: {_describe_foreground()}")
    return False


def _top_level(hwnd):
    return _user32().GetAncestor(hwnd, 2)  # GA_ROOT


def _pick_message_box(boxes: list[tuple], title: str):
    """boxes: [(name, (left, top, right, bottom), ctrl)]. Discord names the box 'Message @friend', 'Message #channel'
    or, in a group DM, just 'Message <group name>'. Prefers the open conversation's box over a thread's side panel."""
    import re
    norm = lambda t: re.sub(r"[\W_]+", "", (t or "").lower())
    boxes = [b for b in boxes if re.match(r"(?i)message\s+\S", b[0] or "") and b[1][2] > b[1][0] and b[1][3] > b[1][1]]
    if not boxes:
        return None
    head = norm((title or "").removesuffix(" - Discord").split(" | ")[0])
    named = [b for b in boxes if head and norm(b[0][7:]) == head]
    return min(named or boxes, key=lambda b: (b[1][0], -b[1][1]))[2]


def _discord_message_box(hwnd):
    """The message box of the open conversation (DM, group DM or channel), with keyboard focus in it, or None."""
    import turnctl
    import uiautomation as auto
    for attempt in range(3):  # UI Automation fails now and then while Discord is still drawing the chat
        try:
            boxes = []
            for c, _ in auto.WalkControl(auto.ControlFromHandle(hwnd), maxDepth=60):
                if c.ControlTypeName == "EditControl":
                    r = c.BoundingRectangle
                    boxes.append((c.Name or "", (r.left, r.top, r.right, r.bottom), c))
            box = _pick_message_box(boxes, winutils.window_title(hwnd) or "")
            if box is not None:
                box.SetFocus()
                time.sleep(0.15)
                if not box.HasKeyboardFocus and _discord_in_front():
                    box.Click(simulateMove=False, waitTime=0.15)
                if box.HasKeyboardFocus:
                    return box
                print("[discord] found the message box but couldn't focus it")
            else:
                print(f"[discord] no message box yet; text boxes seen: {[b[0][:40] for b in boxes]}")
        except Exception as exc:
            print(f"[discord] message box lookup failed (try {attempt + 1}): {exc}")
        turnctl.checkpoint()  # Esc still cancels while we retry
        time.sleep(0.5)
    return None


def _box_holds(box, text: str, want: bool, seconds: float):
    """Wait until the message box holds the text (or no longer does): True or False, None if the box can't be read."""
    import re
    word = max(re.findall(r"\w+", text), key=len, default="").lower()  # Discord draws emojis its own way: look for one word
    until = time.time() + seconds
    while True:
        try:
            now = (box.GetValuePattern().Value or "").replace("\ufeff", "").strip().lower()
        except Exception:
            return None
        if (word in now if word else bool(now)) == want:
            return True
        if time.time() > until:
            return False
        time.sleep(0.1)


def _find_discord_main_window():
    """Discord's real UI window, even when it's hidden in the tray. Skips the overlay and helper windows by title and
    size, never by window class: Discord's rewritten app (Dec 2026) changed the class, and he thought it was closed."""
    import ctypes
    from ctypes import wintypes
    u = _user32()
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        title = winutils.window_title(hwnd) or ""
        if title == "Discord" or title.endswith(" - Discord"):
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            w, h = _size(hwnd)
            if winutils.process_exe(pid.value) == "discord.exe" and w >= 500 and h >= 400:
                found.append({"hwnd": hwnd, "title": title, "visible": bool(u.IsWindowVisible(hwnd))})
        return True

    u.EnumWindows(cb, 0)
    found.sort(key=lambda w: not w["visible"])  # prefer a visible one
    return found[0] if found else None


def _wake_discord() -> None:
    """Ask Discord to show its main window (works when it's closed to the tray), or start it."""
    launcher = os.path.expandvars(r"%LOCALAPPDATA%\Discord\Discord.exe")  # what the Start menu uses: always the current version
    updater = os.path.expandvars(r"%LOCALAPPDATA%\Discord\Update.exe")
    if os.path.exists(launcher):
        subprocess.Popen([launcher], creationflags=_NO_WINDOW)
    elif os.path.exists(updater):
        subprocess.Popen([updater, "--processStart", "Discord.exe"], creationflags=_NO_WINDOW)
    else:
        os.startfile("discord://-/channels/@me")


def _discord_window(wait_s: float = 10.0):
    w = _find_discord_main_window()
    if w and w["visible"]:
        return w
    _wake_discord()
    deadline = time.time() + wait_s
    while time.time() < deadline:
        time.sleep(0.25)
        w = _find_discord_main_window()
        if w and _user32().IsWindowVisible(w["hwnd"]):
            return w
    return w  # may still be hidden; _force_foreground will try SW_RESTORE


_PRONOUNS = {"her", "him", "them", "she", "he", "they", "my girlfriend", "my boyfriend", "gf", "bf", "babe", "my babe"}


def send_discord_message(recipient: str, message: str) -> str:
    """Sends a Discord direct message (DM) to a friend from the Discord desktop app.

    Args:
        recipient: The friend's saved nickname or Discord username, e.g. 'FriendY'.
        message: Only the message text itself, without filler like 'saying' or 'that', e.g. "I'm hopping on".
    """
    import re
    import uiautomation as auto
    import discord_store
    import turnctl

    message = (message or "").replace("\\n", "\n").strip()  # the model sometimes writes a literal "\n"
    if not message:
        return "What should the message say?"
    target, _saved = discord_store.resolve_contact(recipient)
    if not target:
        return "Who should I send it to?"
    if not _saved and target.lower() in _PRONOUNS:
        return (f"I don't know who '{recipient}' is on Discord, so nothing was sent. "
                "Say their name, or save them under Apps, Discord, Friends.")

    print(f"[discord] DM to '{recipient}' -> resolved username '{target}' (saved contact: {_saved})")

    was_running = _find_discord_main_window() is not None
    win = _discord_window()
    if not win:
        seen = [w["title"] for w in winutils.list_top_windows() if w["exe"] == "discord.exe"]
        print(f"[discord] no main window; Discord's windows: {seen}")
        return ("Discord is running, but I couldn't find its main window, so nothing was sent." if seen
                else "Discord didn't open, so I couldn't send the message.")
    if not was_running:
        time.sleep(2.5)  # cold start: let the client finish loading
    hwnd = win["hwnd"]
    if not _force_foreground(hwnd):
        print(f"[discord] couldn't focus Discord; in front: {_describe_foreground()}")
        return f"Could not bring Discord to the front, {config.USER_CALLSIGN}, so the message was not sent."

    def in_discord() -> bool:  # hard gate before every batch of keystrokes: never type into another app
        return _discord_in_front()

    old_clip = None
    try:
        old_clip = auto.GetClipboardText()
    except Exception:
        pass
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    before = winutils.window_title(hwnd) or ""

    def is_their_dm(title: str) -> bool:
        # Discord titles a DM "@<display name> - Discord"; the display name can differ from the username.
        if not title.startswith("@"):
            return False
        shown = norm(title.removesuffix(" - Discord"))
        return (title != before or norm(target) in shown or shown in norm(target)
                or difflib.SequenceMatcher(None, norm(target), shown).ratio() >= 0.6)

    def try_open(query: str) -> str:
        if not in_discord():
            return ""
        auto.SendKeys("{Ctrl}k", waitTime=0.3)
        auto.SendKeys("{Ctrl}a{Back}", waitTime=0.05)
        auto.SetClipboardText(query)
        if not in_discord():
            return ""
        auto.SendKeys("{Ctrl}v", waitTime=0.85)
        if not in_discord():
            return ""
        auto.SendKeys("{Enter}", waitTime=0.1)
        deadline = time.time() + 3  # the window title updates a moment after the DM opens
        while time.time() < deadline:
            t = winutils.window_title(hwnd) or ""
            if is_their_dm(t):
                return t
            time.sleep(0.15)
        return ""

    try:
        title = try_open(f"@{target}") or try_open(target)  # '@' limits results to people; plain name as fallback
        print(f"[discord] DM window title after search: {winutils.window_title(hwnd)!r}")
        if not in_discord():
            return f"Discord lost focus, {config.USER_CALLSIGN}, so the message was not sent."
        if not title:
            with turnctl.own_esc():
                auto.SendKeys("{Esc}", waitTime=0.1)
            return (f"I couldn't open a DM with '{target}', so nothing was sent. "
                    "Check their exact username on the dashboard's Discord page.")
        opened = norm(title.removesuffix(" - Discord"))
        if not _saved and opened != norm(target) and difflib.SequenceMatcher(None, norm(target), opened).ratio() < 0.85:
            # an unsaved name only matched loosely ("her" opened someone): never message a guess
            print(f"[discord] opened {title!r} for unsaved '{target}': not a close match, not sending")
            return (f"Searching Discord for '{target}' opened {title.removesuffix(' - Discord')} instead, so nothing was "
                    "sent. Save the right person under Apps, Discord, Friends.")
        time.sleep(0.5)  # let the message box take focus
        box = _discord_message_box(hwnd)
        if box is None:
            print("[discord] message box not found or not focused; not pasting")
            return f"The DM opened but I couldn't find its message box, {config.USER_CALLSIGN}, so nothing was sent."
        if not in_discord():
            return f"Discord lost focus, {config.USER_CALLSIGN}, so the message was not sent."
        auto.SetClipboardText(message)
        auto.SendKeys("{Ctrl}v", waitTime=0.15)
        if _box_holds(box, message, True, 1.5) is False:
            return f"The text didn't reach Discord's message box, {config.USER_CALLSIGN}, so nothing was sent."
        if not in_discord():
            return f"Discord lost focus before sending, {config.USER_CALLSIGN}; the message is typed in but not sent."
        auto.SendKeys("{Enter}", waitTime=0.1)
        if _box_holds(box, message, False, 2.5) is False:
            return f"The message is still in Discord's box, {config.USER_CALLSIGN}, so it was not sent."
    finally:
        if old_clip:
            try:
                auto.SetClipboardText(old_clip)
            except Exception:
                pass
    shown = title.removesuffix(" - Discord").lstrip("@")
    return f"Sent '{' '.join(message.split())}' to {shown or target} on Discord."


def scroll_screen(direction: str = "down", amount: int = 8) -> str:
    """Scrolls the active window (on any monitor) up, down, left or right.

    Args:
        direction: 'up', 'down', 'left' or 'right'.
        amount: Number of wheel notches (default 8; 15-25 for a big scroll).
    """
    d = (direction or "down").strip().lower()
    if d not in ("up", "down", "left", "right"):
        return f"Unknown scroll direction '{direction}'."
    try:
        steps = max(1, min(int(amount), 60))
    except (TypeError, ValueError):
        steps = 8
    winutils.center_cursor_on_foreground()  # wheel events go to the window under the cursor
    winutils.wheel(d, steps)
    return f"Scrolled {d}."


_KEY_ACTIONS = {
    "play_pause": ("play_pause",), "pause": ("play_pause",), "play": ("play_pause",), "resume": ("play_pause",),
    "mute": ("mute",), "unmute": ("mute",),
    "volume_up": ("volume_up",), "volume_down": ("volume_down",),
    "next_track": ("next_track",), "next": ("next_track",), "skip": ("next_track",),
    "prev_track": ("prev_track",), "previous": ("prev_track",), "previous_track": ("prev_track",),
    "fullscreen": ("f",), "escape": ("esc",), "esc": ("esc",), "enter": ("enter",), "space": ("space",),
    "back": ("alt", "left"), "go_back": ("alt", "left"), "refresh": ("f5",), "reload": ("f5",),
}


def press_key(action: str, times: int = 1) -> str:
    """Sends a media or keyboard action to the PC / active window.

    Args:
        action: One of play_pause, mute, volume_up, volume_down, next_track, prev_track, fullscreen, escape, enter, space, back, refresh.
        times: How many times to press it (e.g. 5 for 'turn the volume up a lot'). Default 1.
    """
    key = (action or "").strip().lower().replace(" ", "_").replace("-", "_")
    combo = _KEY_ACTIONS.get(key)
    if not combo:
        return f"Unsupported key action '{action}'."
    try:
        n = max(1, min(int(times), 50))
    except (TypeError, ValueError):
        n = 1
    if key in ("enter", "space") and winutils.own_dashboard(winutils.user32.GetForegroundWindow()):
        return "Not pressed: that's my own dashboard, and only the user presses buttons there."
    for _ in range(n):
        winutils.send_combo(*combo)
        time.sleep(0.03)
    return f"Pressed {key}" + (f" x{n}." if n > 1 else ".")


# ---------------------------------------------------------------- Spotify

_SPOTIFY_IDLE_TITLES = {"", "spotify", "spotify premium", "spotify free"}


def _spotify_window():
    """The main Spotify.exe window (largest visible titled one), or None."""
    best, area = None, 0
    for w in winutils.list_top_windows():
        if w["exe"] != "spotify.exe":
            continue
        r = winutils.window_rect(w["hwnd"])
        if not r:
            continue
        a = (r[2] - r[0]) * (r[3] - r[1])
        if a > area:
            best, area = w, a
    return best


_QUERY_STOP = {"by", "the", "a", "an", "on", "spotify", "song", "play", "my", "playlist", "album"}


def _query_words(query: str) -> list[str]:
    import re
    return [w for w in re.findall(r"[a-z0-9']+", query.lower()) if w not in _QUERY_STOP][:4]


def _matches(text: str, words: list[str]) -> bool:
    t = text.lower()
    return bool(words) and sum(w in t for w in words) >= max(1, len(words) - 1)


def _spotify_title_to_words(title: str) -> str:
    """Spotify's window title is 'Artist - Song' while playing -> 'Song by Artist'."""
    if " - " in title:
        artist, song = title.split(" - ", 1)
        return f"{song} by {artist}"
    return title


def _spotify_playing(hwnd, words) -> str:
    t = winutils.window_title(hwnd)
    if t and t.lower() not in _SPOTIFY_IDLE_TITLES and (not words or any(w in t.lower() for w in words)):
        return t
    return ""


def play_spotify(query: str, kind: str = "auto", add_to_queue: bool = False) -> str:
    """Play a specific song, artist, album or one of the user's playlists on Spotify (or add a song to the queue).

    Args:
        query: What to play, e.g. "Midnight City by M83", "Struck Troy", "my chill playlist".
        kind: "song", "artist", "playlist" or "auto" (guess).
        add_to_queue: True for "queue X" / "add X to the queue" instead of playing it now.
    """
    import urllib.parse
    import uiautomation as auto
    query = (query or "").strip()
    if not query:
        return "What should I play on Spotify, Sir?"
    kind = (kind or "auto").lower().replace("song", "auto") if kind != "artist" else "artist"

    # 1) Spotify API (exact song, playlists, queue) when it's connected
    try:
        import spotify_api
        if spotify_api.connected():
            if add_to_queue:
                t = spotify_api.find_track(query)
                if not t:
                    return f"Spotify found nothing for {query}, Sir."
                spotify_api.queue(t["uri"])
                return f"Added {spotify_api.describe(t)} to the queue, Sir."
            return spotify_api.play_request(query, kind) + ", Sir."
    except Exception as exc:
        print(f"[spotify] API failed ({exc}); clicking in the app instead")

    if add_to_queue:
        return "Queueing needs the Spotify connection (dashboard -> Settings -> Spotify), Sir."
    # 2) The app: open search results, wait for a Play button that matches what was asked, press it
    if not _spotify_window():
        os.startfile("spotify:")
        for _ in range(24):
            time.sleep(0.25)
            if _spotify_window():
                break
        time.sleep(2.0)
    os.startfile(f"spotify:search:{urllib.parse.quote(query)}")
    words = _query_words(query)
    w = None
    for _ in range(20):
        time.sleep(0.25)
        w = _spotify_window()
        if w:
            break
    if not w:
        return "Spotify did not open, Sir."
    hwnd = w["hwnd"]
    left, top, right, bottom = winutils.window_rect(hwnd)
    bar_top = bottom - max(110, int((bottom - top) * 0.16))  # never the player bar's Play/Pause

    def candidates():
        found = []
        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(hwnd)
            deadline = time.time() + 2.0
            for ctrl, _d in auto.WalkControl(root, maxDepth=30):
                if time.time() > deadline:
                    break
                try:
                    name = ctrl.Name or ""
                    if not name.lower().startswith("play ") or not _matches(name, words):
                        continue
                    r = ctrl.BoundingRectangle
                    if r.bottom >= bar_top or r.width() <= 0:
                        continue
                    found.append((r.top, r.left, name, ctrl))
                except Exception:
                    continue
        return sorted(found, key=lambda f: (f[0], f[1]))

    end = time.time() + 6.0
    while time.time() < end:  # wait for the RESULTS, not a button left over from the last page
        try:
            cands = candidates()
        except Exception as exc:
            print(f"[spotify] UIA scan failed: {exc}")
            cands = []
        if cands:
            _, _, name, ctrl = cands[0]
            print(f"[spotify] clicking {name!r}")
            try:
                ctrl.GetInvokePattern().Invoke()
            except Exception:
                winutils.focus_window(hwnd)
                ctrl.Click(simulateMove=False)
            for _ in range(8):
                time.sleep(0.25)
                t = _spotify_playing(hwnd, words)
                if t:
                    return f"Playing {_spotify_title_to_words(t)} on Spotify, Sir."
            break
        time.sleep(0.4)

    # 3) Fallback: double-click the top result card / first song row, then check it's the right song
    winutils.focus_window(hwnd)
    for x, y in ((left + 320, top + 240), (left + 620, top + 215)):
        winutils.left_click(x, y)
        time.sleep(0.1)
        winutils.left_click(x, y)
        time.sleep(1.2)
        t = _spotify_playing(hwnd, words)
        if t:
            return f"Playing {_spotify_title_to_words(t)} on Spotify, Sir."
    return f"The search for {query} came up, but I couldn't get the right song to start, Sir."


def spotify_volume(percent: int = -1, change: str = "") -> str:
    """Set Spotify's OWN volume (not the whole PC): "set Spotify volume to 60", "turn Spotify up/down", "Spotify to 100%".

    Args:
        percent: 0-100 to set exactly, or -1 when using change.
        change: "up" or "down" (by 15) when no exact percent was given.
    """
    try:
        import spotify_api
        if spotify_api.connected():
            if percent < 0:
                cur = spotify_api.get_volume() or 50
                percent = cur + (15 if change == "up" else -15)
            return f"Spotify's volume is now {spotify_api.set_volume(percent)}%, Sir."
    except Exception as exc:
        print(f"[spotify] API volume failed ({exc}); using the Windows mixer")
    return set_app_volume("spotify", percent, change)


def set_app_volume(app_name: str, percent: int = -1, change: str = "") -> str:
    """Set ONE app's volume in the Windows volume mixer (e.g. Discord quieter, Spotify louder), not the master volume.

    Args:
        app_name: The app, e.g. "spotify", "discord", "chrome".
        percent: 0-100 to set exactly, or -1 when using change.
        change: "up" or "down" (by 15) when no exact percent was given.
    """
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
    from ctypes import POINTER, c_float, c_int, c_uint, c_void_p, c_wchar_p, c_ulong
    try:
        comtypes.CoInitialize()
    except OSError:
        pass

    class ISimpleAudioVolume(IUnknown):
        _iid_ = GUID("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
        _methods_ = [
            COMMETHOD([], HRESULT, "SetMasterVolume", (["in"], c_float, "v"), (["in"], c_void_p, "ctx")),
            COMMETHOD([], HRESULT, "GetMasterVolume", (["out"], POINTER(c_float), "v")),
            COMMETHOD([], HRESULT, "SetMute", (["in"], c_int, "m"), (["in"], c_void_p, "ctx")),
            COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(c_int), "m")),
        ]

    _x = [(["in"], c_void_p, "a")]

    class IAudioSessionControl2(IUnknown):
        _iid_ = GUID("{bfb7ff88-7239-4fc9-8fa2-07c950be9c6d}")
        _methods_ = [COMMETHOD([], HRESULT, f"U{i}", *_x) for i in range(9)] + [  # IAudioSessionControl (9)
            COMMETHOD([], HRESULT, "GetSessionIdentifier", (["out"], POINTER(c_wchar_p), "s")),
            COMMETHOD([], HRESULT, "GetSessionInstanceIdentifier", (["out"], POINTER(c_wchar_p), "s")),
            COMMETHOD([], HRESULT, "GetProcessId", (["out"], POINTER(c_ulong), "p")),
        ]

    class IAudioSessionEnumerator(IUnknown):
        _iid_ = GUID("{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_int), "c")),
            COMMETHOD([], HRESULT, "GetSession", (["in"], c_int, "i"), (["out"], POINTER(POINTER(IAudioSessionControl2)), "s")),
        ]

    class IAudioSessionManager2(IUnknown):
        _iid_ = GUID("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetAudioSessionControl", *_x, (["in"], c_ulong, "b"), (["out"], POINTER(c_void_p), "o")),
            COMMETHOD([], HRESULT, "GetSimpleAudioVolume", *_x, (["in"], c_ulong, "b"), (["out"], POINTER(c_void_p), "o")),
            COMMETHOD([], HRESULT, "GetSessionEnumerator", (["out"], POINTER(POINTER(IAudioSessionEnumerator)), "e")),
        ]

    comtypes_, GUID_, PROPERTYKEY, IMMDeviceEnumerator, _ = _audio_com()
    enum = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), IMMDeviceEnumerator, comtypes.CLSCTX_ALL)
    dev = enum.GetDefaultAudioEndpoint(0, 1)  # eRender, eMultimedia
    iid = IAudioSessionManager2._iid_
    import ctypes
    ptr = dev.Activate(ctypes.byref(iid), comtypes.CLSCTX_ALL, None)
    mgr = ctypes.cast(ptr, POINTER(IAudioSessionManager2))
    sessions = mgr.GetSessionEnumerator()
    want = app_name.lower().replace(".exe", "").replace(" ", "")
    hit = []
    for i in range(sessions.GetCount()):
        s = sessions.GetSession(i)
        try:
            pid = s.GetProcessId()
        except Exception:
            continue
        if pid and want in winutils.process_exe(pid).replace(" ", ""):
            hit.append(s.QueryInterface(ISimpleAudioVolume))
    if not hit:
        return f"{app_name} isn't playing any sound right now, Sir, so it isn't in the volume mixer."
    cur = round(hit[0].GetMasterVolume() * 100)
    if percent < 0:
        percent = cur + (15 if change == "up" else -15)
    percent = max(0, min(100, int(percent)))
    for v in hit:
        v.SetMasterVolume(percent / 100.0, None)
    return f"{app_name.title()}'s volume is now {percent}%, Sir."


# ---------------------------------------------------------------- audio output

_AUDIO_ALIASES = {
    "speaker": ["speaker", "realtek", "laptop"], "speakers": ["speaker", "realtek", "laptop"],
    "laptop": ["speaker", "realtek", "laptop"], "laptop speaker": ["speaker", "realtek", "laptop"],
    "laptop speakers": ["speaker", "realtek", "laptop"],
    "headphones": ["headphone", "headset", "earbud", "buds", "airpods", "hands-free"],
    "headphone": ["headphone", "headset", "earbud", "buds", "airpods", "hands-free"],
    "headset": ["headset", "headphone", "earbud", "buds", "hands-free"],
    "earbuds": ["earbud", "buds", "airpods", "headphone", "headset"],
    "earphones": ["earphone", "earbud", "buds", "headphone", "headset"],
}


def _audio_com():
    import ctypes
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
    from ctypes import POINTER, c_void_p, c_wchar_p, c_uint, c_ushort, c_ulong

    class PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", GUID), ("pid", c_ulong)]

    class PROPVARIANT(ctypes.Structure):
        _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort),
                    ("pwszVal", c_wchar_p), ("pad", c_void_p)]

    class IPropertyStore(IUnknown):
        _iid_ = GUID("{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_ulong), "c")),
            COMMETHOD([], HRESULT, "GetAt", (["in"], c_ulong, "i"), (["out"], POINTER(PROPERTYKEY), "k")),
            COMMETHOD([], HRESULT, "GetValue", (["in"], POINTER(PROPERTYKEY), "k"),
                      (["out"], POINTER(PROPVARIANT), "v")),
        ]

    class IMMDevice(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [
            COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"), (["in"], c_ulong, "ctx"),
                      (["in"], c_void_p, "p"), (["out"], POINTER(c_void_p), "o")),
            COMMETHOD([], HRESULT, "OpenPropertyStore", (["in"], c_ulong, "a"),
                      (["out"], POINTER(POINTER(IPropertyStore)), "s")),
            COMMETHOD([], HRESULT, "GetId", (["out"], POINTER(c_wchar_p), "id")),
            COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(c_ulong), "st")),
        ]

    class IMMDeviceCollection(IUnknown):
        _iid_ = GUID("{0BD7A1BE-7A1A-44DB-8397-CC5392387B5E}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_uint), "c")),
            COMMETHOD([], HRESULT, "Item", (["in"], c_uint, "i"), (["out"], POINTER(POINTER(IMMDevice)), "d")),
        ]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], c_uint, "flow"), (["in"], c_ulong, "mask"),
                      (["out"], POINTER(POINTER(IMMDeviceCollection)), "c")),
            COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], c_uint, "flow"), (["in"], c_uint, "role"),
                      (["out"], POINTER(POINTER(IMMDevice)), "d")),
        ]

    _x = [(["in"], c_void_p, "a"), (["in"], c_void_p, "b"), (["in"], c_void_p, "c")]

    class IPolicyConfig(IUnknown):
        _iid_ = GUID("{f8679f50-850a-41cf-9c72-430f290290c8}")
        _methods_ = [COMMETHOD([], HRESULT, f"Unused{i}", *_x) for i in range(10)] + [
            COMMETHOD([], HRESULT, "SetDefaultEndpoint", (["in"], c_wchar_p, "id"), (["in"], c_uint, "role")),
        ]

    return comtypes, GUID, PROPERTYKEY, IMMDeviceEnumerator, IPolicyConfig


def _playback_devices() -> list[tuple[str, str]]:
    """[(friendly_name, endpoint_id)] for active playback devices."""
    comtypes, GUID, PROPERTYKEY, IMMDeviceEnumerator, _ = _audio_com()
    enum = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), IMMDeviceEnumerator,
                                     comtypes.CLSCTX_ALL)
    key = PROPERTYKEY(GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 14)  # PKEY_Device_FriendlyName
    col = enum.EnumAudioEndpoints(0, 1)  # eRender, DEVICE_STATE_ACTIVE
    out = []
    for i in range(col.GetCount()):
        dev = col.Item(i)
        name = dev.OpenPropertyStore(0).GetValue(key).pwszVal or ""
        out.append((name, dev.GetId()))
    return out


def set_audio_output(device_name: str) -> str:
    """Switch the Windows default playback device, e.g. to laptop speakers or headphones/earbuds.

    Args:
        device_name: The device to switch to, e.g. "speakers", "laptop speaker", "headphones", "earbuds" or part of its name.
    """
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    try:
        devices = _playback_devices()
    except Exception as e:
        return f"I couldn't read the audio devices, Sir: {e}"
    if not devices:
        return "No playback devices are active, Sir."
    want = (device_name or "").lower().strip()
    want = re_sub_words(want)
    names = [n for n, _ in devices]
    match = None
    for n, dev_id in devices:  # direct name match first
        if want and (want in n.lower() or n.lower() in want):
            match = (n, dev_id)
            break
    if not match:
        for alias in _AUDIO_ALIASES.get(want, [w for w in want.split() if len(w) > 2]):
            match = next(((n, d) for n, d in devices if alias in n.lower()), None)
            if match:
                break
    if not match:
        close = difflib.get_close_matches(want, [n.lower() for n in names], n=1, cutoff=0.5)
        if close:
            match = next((n, d) for n, d in devices if n.lower() == close[0])
    if not match:
        return f"I couldn't find '{device_name}', Sir. Available outputs: {', '.join(names)}."
    _, GUID, _, _, IPolicyConfig = _audio_com()
    policy = comtypes.CoCreateInstance(GUID("{870af99c-171d-4f9e-af0d-e63df40c2bc9}"), IPolicyConfig,
                                       comtypes.CLSCTX_ALL)
    for role in (0, 1, 2):  # eConsole, eMultimedia, eCommunications
        policy.SetDefaultEndpoint(match[1], role)
    return f"Switched audio output to {match[0]}, Sir."


def re_sub_words(text: str) -> str:
    import re
    text = re.sub(r"\b(my|the|to|output|audio|device|sound)\b", " ", text)
    return " ".join(text.split())
