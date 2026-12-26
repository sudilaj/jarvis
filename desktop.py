"""Windows, mouse, keyboard and power by voice: maximise, bring back, switch to, show the desktop, close everything,
"open my C drive", a numbered mouse grid ("show the grid", "zoom 14", "click 14", "drag 14 to 20"), "type ...", "press ctrl t",
Chrome profiles by name, "the file I just downloaded", lock, and shut down (asks twice, then waits 30 s)."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import config
import timeparse as tp
import turnctl
import winutils

C = config.USER_CALLSIGN
u = winutils.user32
SW = {"maximise": 3, "minimise": 6, "restore": 9}


# ---------------------------------------------------------------- windows
def _windows(name: str) -> list[dict]:
    """Windows matching a spoken name, largest first (the first one is often a helper)."""
    q = re.sub(r"[^a-z0-9 ]", "", name.lower()).strip()
    out = []
    for w in winutils.list_top_windows():
        exe = re.sub(r"\.exe$", "", w["exe"].lower())
        if winutils.own_dashboard(w["hwnd"]) and q not in ("jarvis", "ultron", "dashboard"):
            continue
        tail = re.split(r"\s[-\u2013\u2014|]\s", w["title"].lower())[-1]
        if q and (q in exe or q in tail or q.replace(" ", "") in exe or re.search(rf"\b{re.escape(q)}\b", w["title"].lower())):
            r = winutils.window_rect(w["hwnd"]) or (0, 0, 0, 0)
            out.append({**w, "area": (r[2] - r[0]) * (r[3] - r[1]), "strong": q in exe or q in tail})
    return sorted(out, key=lambda w: (not w["strong"], -w["area"]))


def _front():
    h = u.GetForegroundWindow()
    return h if h and winutils.window_title(h) else None


def window_control(action: str, app_name: str = "this") -> str:
    """Maximise, minimise, restore or switch to an open window.

    Args:
        action: "maximise", "minimise", "restore" or "switch".
        app_name: The app, or "this" for the window in front.
    """
    a = action.lower().replace("z", "s")
    if app_name.lower().strip() in ("", "this", "it", "this window", "the window", "window"):
        h, title = _front(), "it"
    else:
        ws = _windows(app_name)
        if not ws:
            return f"I can't find an open window called {app_name}."
        h, title = ws[0]["hwnd"], app_name
    if not h:
        return "There's no window in front."
    if a.startswith("switch"):
        import system_tools
        return f"Here's {title}, {C}." if system_tools._force_foreground(h) else f"Windows wouldn't let me bring {title} forward."
    if a not in SW:
        return "I can maximise, minimise, restore or switch to a window."
    u.ShowWindow(h, SW[a])
    if a != "minimise":
        winutils.focus_window(h)
    return f"{ {'maximise': 'Maximised', 'minimise': 'Minimised', 'restore': 'Restored'}[a]} {title}, {C}."


def show_desktop() -> str:
    """Show or bring back the desktop (Win+D)."""
    winutils.send_combo("win", "d")
    return f"There you go, {C}."


def close_everything() -> str:
    """Close every open window politely, after listing them and asking. Apps can still ask to save."""
    ws = [w for w in winutils.list_top_windows() if not winutils.own_dashboard(w["hwnd"])
          and w["exe"] not in ("textinputhost.exe", "applicationframehost.exe", "python.exe", "pythonw.exe")]
    if not ws:
        return "Nothing is open."
    names = list(dict.fromkeys(re.sub(r"\.exe$", "", w["exe"]).capitalize() for w in ws))
    if not turnctl.ask_yes_no(f"Close {', '.join(names[:8])}{' and more' if len(names) > 8 else ''}?"):
        return "Okay, I left them open."
    for w in ws:
        winutils.close_window(w["hwnd"])
    time.sleep(3)
    left = [w for w in ws if u.IsWindow(w["hwnd"]) and u.IsWindowVisible(w["hwnd"])]
    return "Everything is closed." if not left else \
        f"{len(left)} still open, probably asking to save: " + ", ".join(re.sub(r'\.exe$', '', w["exe"]) for w in left[:4]) + "."


def open_drive(letter: str = "C") -> str:
    """Open a drive in File Explorer.

    Args:
        letter: The drive letter.
    """
    d = f"{letter.strip()[:1].upper()}:\\"
    if not os.path.isdir(d):
        return f"There's no {letter.upper()} drive."
    os.startfile(d)
    return f"Opened your {letter[:1].upper()} drive, {C}."


# ---------------------------------------------------------------- mouse grid
_grid: dict = {}
COLS, ROWS = 12, 8


def _monitor(hwnd=None) -> tuple[int, int, int, int]:
    """The monitor of the window in front, or of this window (any monitor, negative coordinates allowed)."""
    import ctypes
    mi = winutils.MONITORINFO()
    mi.cbSize = ctypes.sizeof(winutils.MONITORINFO)
    u.GetMonitorInfoW(u.MonitorFromWindow(hwnd or u.GetForegroundWindow(), 2), ctypes.byref(mi))
    m = mi.rcMonitor
    return m.left, m.top, m.right - m.left, m.bottom - m.top


def _draw(rect, cols, rows) -> None:
    hide_grid()
    p = subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")), str(Path(__file__).with_name("grid_overlay.py")),
                          *map(str, map(int, rect)), str(cols), str(rows)], creationflags=subprocess.CREATE_NO_WINDOW)
    _grid.update(rect=rect, cols=cols, rows=rows, t=time.time(), proc=p)


def hide_grid() -> None:
    p = _grid.pop("proc", None)
    if p and p.poll() is None:
        p.terminate()
    _grid.clear()


def cell(n: int, rect, cols: int, rows: int) -> tuple[int, int, float, float]:
    """(centre x, centre y, cell width, cell height) of a numbered square."""
    if not 1 <= n <= cols * rows:
        raise ValueError(f"the numbers go from 1 to {cols * rows}")
    x, y, w, h = rect
    cw, ch = w / cols, h / rows
    return int(x + ((n - 1) % cols + .5) * cw), int(y + ((n - 1) // cols + .5) * ch), cw, ch


def mouse_grid(action: str, number: int = 0, to_number: int = 0) -> str:
    """The numbered mouse grid over the screen.

    Args:
        action: "show", "hide", "click", "double click", "right click", "zoom" or "drag".
        number: The square.
        to_number: For drag: where to drop.
    """
    a = action.lower()
    if a == "hide":
        hide_grid()
        return "Grid's gone."
    if a == "show" or not _grid or time.time() - _grid.get("t", 0) > 60:
        _draw(_monitor(), COLS, ROWS)
        return "There's the grid. Say click, or zoom, and a number." if a == "show" else "The grid is up now. Say that again."
    rect, cols, rows = _grid["rect"], _grid["cols"], _grid["rows"]
    try:
        x, y, cw, ch = cell(number, rect, cols, rows)
        end = cell(to_number, rect, cols, rows) if a == "drag" else None
    except ValueError as exc:
        return f"{str(exc).capitalize()}."
    if a == "zoom":
        _draw((int(x - cw / 2), int(y - ch / 2), int(cw), int(ch)), 3, 3)
        return "Zoomed in. Pick 1 to 9."
    hide_grid()
    time.sleep(0.15)
    if winutils.own_dashboard_at(x, y):
        return "That's my own dashboard: I leave that to you."
    if a == "drag":
        winutils.set_cursor(x, y)
        u.mouse_event(2, 0, 0, 0, 0)
        for i in range(1, 13):
            winutils.set_cursor(int(x + (end[0] - x) * i / 12), int(y + (end[1] - y) * i / 12))
            time.sleep(0.02)
        u.mouse_event(4, 0, 0, 0, 0)
        return "Moved it."
    if a.startswith("right"):
        winutils.set_cursor(x, y)
        u.mouse_event(8, 0, 0, 0, 0)
        u.mouse_event(16, 0, 0, 0, 0)
    else:
        for _ in range(2 if a.startswith("double") else 1):
            winutils.left_click(x, y)
            time.sleep(0.05)
    return "Clicked."


# ---------------------------------------------------------------- keyboard
def type_text(text: str) -> str:
    """Type words into whatever box has the keyboard right now. Never presses Enter.

    Args:
        text: Exactly what to type.
    """
    import agent
    import uiautomation as auto
    if not text.strip():
        return "What should I type?"
    if winutils.own_dashboard(u.GetForegroundWindow()):
        return "My own dashboard is in front; click the box you want first."
    try:
        f = auto.GetFocusedControl()
        if f and getattr(f, "IsPassword", False):
            return "That's a password box. You'll have to type that yourself."
    except Exception:
        pass
    agent._paste(text)
    return "Typed it."


_RISKY_KEYS = re.compile(r"alt\s*\+\s*f4|ctrl\s*\+\s*[wq]\b|ctrl\s*\+\s*shift\s*\+\s*w|(?:shift\s*\+\s*)?delete\b", re.I)


def press_keys(keys: str) -> str:
    """Press a key or shortcut, e.g. "ctrl+t", "alt+tab", "f5", "enter".

    Args:
        keys: Keys joined with +.
    """
    import agent
    spec = re.sub(r"\s*(?:\+|plus|and|\s)\s*", "+", keys.lower().replace("control", "ctrl").replace("windows", "win").replace("page up", "pageup")
                  .replace("page down", "pagedown").strip())
    if winutils.own_dashboard(u.GetForegroundWindow()):
        return "My own dashboard is in front, and I don't press keys there."
    try:
        agent._keys(spec)
    except ValueError as exc:
        return f"I don't know that key ({exc})."
    if _RISKY_KEYS.search(spec) and not turnctl.ask_yes_no(f"Press {spec.replace('+', ' ')}? That can close or delete something."):
        return "Okay, I didn't."
    agent._press(spec)
    return f"Pressed {spec.replace('+', ' ')}."


# ---------------------------------------------------------------- Chrome profiles
def chrome_profiles() -> list[dict]:
    try:
        f = Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Local State"))
        info = json.loads(f.read_text(encoding="utf-8"))["profile"]["info_cache"]
    except (OSError, ValueError, KeyError):
        return []
    return [{"dir": d, "name": i.get("name", ""), "full": i.get("gaia_name", ""), "mail": i.get("user_name", "")} for d, i in info.items()]


def open_chrome_profile(profile: str, website: str = "") -> str:
    """Open Chrome in one particular profile. Only when the user names the profile.

    Args:
        profile: The profile's name as said.
        website: Optional address to open there.
    """
    import difflib
    import browser_tools
    q = profile.lower().strip()
    ps, best = chrome_profiles(), None
    for key in (lambda p: [p["dir"].lower()], lambda p: [p["name"].lower()], lambda p: [p["mail"].lower().split("@")[-1].split(".")[0]],
                lambda p: [*p["full"].lower().split(), p["mail"].lower().split("@")[0]]):
        best = next((p for p in ps if q in key(p)), None)
        if best:
            break
    if not best:
        m = difflib.get_close_matches(q, [p["name"].lower() for p in ps], 1, 0.75)
        best = next((p for p in ps if m and p["name"].lower() == m[0]), None)
    if not best:
        return f"I don't see a Chrome profile called {profile}. You have " + ", ".join(p["name"] for p in ps[:8]) + "."
    args = [browser_tools._chrome_exe(), f"--profile-directory={best['dir']}", "--new-window"]
    if website:
        args.append(browser_tools._normalize_url(website, website))
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS)
    return f"Opened Chrome as {best['name']}, {C}."


# ---------------------------------------------------------------- just downloaded
def recent_downloads(hours: float = 2) -> list[Path]:
    """Files from up to 2 hours before the newest one, newest first."""
    import file_tools
    files = [f for f in file_tools.KNOWN["downloads"].iterdir() if f.is_file() and f.suffix.lower() not in file_tools._SKIP_SUFFIX and f.name != "desktop.ini"]
    age = lambda f: max(f.stat().st_ctime, f.stat().st_mtime)
    files.sort(key=age, reverse=True)
    return [f for f in files if age(files[0]) - age(f) <= hours * 3600] if files else []


def just_downloaded(kind: str = "", open_with: str = "") -> str:
    """The files the user just downloaded: open the newest, or show them.

    Args:
        kind: "", or a type like "photos", "pdf", "video".
        open_with: Optional app to open it in, e.g. "photoshop".
    """
    import choices
    import file_tools
    fs = recent_downloads()
    k = re.sub(r"s$", "", kind.lower().strip())
    if k and k != "file":
        ext = file_tools.KIND_WORDS.get(k) or {f".{k}"}
        fs = [f for f in fs if f.suffix.lower() in ext]
    if not fs:
        return f"I don't see any new {kind or 'files'} in Downloads."
    if len(fs) == 1 or not k and not open_with:
        return open_with_app(fs[0], open_with)
    if kind.lower().endswith("s") and not open_with:  # "the photos I just downloaded": show them together
        subprocess.Popen(["explorer", "/select,", str(fs[0])])
        return f"{len(fs)} {kind}, the newest is {file_tools._spoken_name(fs[0].name)}. They're in Downloads."
    return choices.offer("Which one?", [file_tools._spoken_name(f.name) for f in fs[:6]], lambda i: open_with_app(fs[i], open_with))


_NEVER_OPEN = {".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".scr", ".reg", ".lnk", ".com", ".hta", ".jar"}


def open_with_app(path: Path, app: str = "") -> str:
    import file_tools
    import system_tools
    path = Path(path)
    if path.suffix.lower() in _NEVER_OPEN and not turnctl.ask_yes_no(f"{path.name} is a program. Run it?"):
        return "Okay, I left it."
    if not app:
        os.startfile(path)
        return f"Opened {file_tools._spoken_name(path.name)}, {C}."
    if "lightroom" in app.lower():
        return system_tools.open_app(app) + " Passing it files would upload them, so pick the folder in its Local tab."
    m = system_tools._match_installed(app.lower())
    target = str(m[1] if isinstance(m, tuple) else m or "")
    exe = _exe_of(target) or _app_path(app)
    if not exe:
        return _default(path, app)
    subprocess.Popen([exe, str(path)], creationflags=subprocess.DETACHED_PROCESS)
    return f"Opened {file_tools._spoken_name(path.name)} in {app}, {C}."


def _default(path: Path, app: str) -> str:
    os.startfile(path)
    return f"I couldn't pass it to {app}, so I opened it in its usual app."


_FOLDERS = {"{6D809377-6AF0-444B-8957-A3773F02200E}": "ProgramFiles", "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}": "ProgramFiles(x86)"}


def _app_path(app: str) -> str:
    """The program Windows registers under this name ("excel" -> ...\\EXCEL.EXE), or ''."""
    import winreg
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{app.lower().strip()}.exe") as k:
                p = winreg.QueryValue(k, None).strip('"')
                if os.path.isfile(p):
                    return p
        except OSError:
            pass
    return ""


def _exe_of(target: str) -> str:
    for guid, var in _FOLDERS.items():
        if target.upper().startswith(guid):
            target = os.environ.get(var, "") + target[len(guid):]
    if target.lower().endswith(".exe") and os.path.isfile(target):
        return target
    if target.lower().endswith(".lnk") and os.path.isfile(target):
        try:
            import comtypes.client
            t = comtypes.client.CreateObject("WScript.Shell").CreateShortcut(target).TargetPath
            return t if t.lower().endswith(".exe") and os.path.isfile(t) else ""
        except Exception:
            pass
    return ""


# ---------------------------------------------------------------- power
def lock_pc() -> str:
    """Lock the PC."""
    import ctypes
    return "Locked." if ctypes.windll.user32.LockWorkStation() else "Windows wouldn't lock."


def power(action: str) -> str:
    """Shut down or restart the PC. Asks twice, then waits 30 seconds; "cancel shutdown" stops it.

    Args:
        action: "shut down", "restart" or "cancel".
    """
    a = action.lower()
    if "cancel" in a or "abort" in a:
        r = subprocess.run(["shutdown", "/a"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return "Cancelled. The PC stays on." if r.returncode == 0 else "No shutdown was waiting."
    word = "restart" if "restart" in a or "reboot" in a else "shut down"
    if not turnctl.can_ask() and turnctl._state.get("source") not in ("typed", "text"):
        return "I need your yes for that, and I can't ask right now."
    if not turnctl.ask_yes_no(f"You want me to {word} the PC?") or \
            not turnctl.ask_yes_no("Unsaved work will be lost. Are you sure?"):
        return "Okay, the PC stays on."
    subprocess.run(["shutdown", "/r" if word == "restart" else "/s", "/t", "30"], creationflags=subprocess.CREATE_NO_WINDOW)
    return f"{'Restarting' if word == 'restart' else 'Shutting down'} in 30 seconds. Say cancel shutdown to stop it."


TOOLS = [window_control, show_desktop, close_everything, open_drive, mouse_grid, type_text, press_keys, open_chrome_profile, just_downloaded, lock_pc, power]

# ---------------------------------------------------------------- instant phrases
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"
_E = r"(?:\s+(?:please|for\s+me|thanks|jarvis|again|now))*[.!?]*$"


def fast(text: str) -> str:
    t = re.sub(r"\s+", " ", text.strip())
    if len(t.split()) > 14 and not re.match(_L + r"type\s", t, re.I):
        return ""
    is_ = lambda rx: re.match(_L + rx + _E, t, re.I)
    n = re.match(_L + r"(?P<a>(?:double|right)[\s-]click|click|zoom(?:\s+(?:in\s+)?(?:on|to))?|drag)\s+(?:on\s+)?(?:number\s+|square\s+)?(?P<n>\d+)"
                 r"(?:\s+to\s+(?:number\s+)?(?P<m>\d+))?" + _E, tp.digits(t), re.I)
    if n and not (n.group("a").lower() == "drag" and not n.group("m")):
        return mouse_grid(re.sub(r"[\s-]+", " ", n.group("a").lower()).replace(" in", "").split(" on")[0].split(" to")[0], int(n.group("n")), int(n.group("m") or 0))
    if is_(r"(?:show|open|bring\s+up)\s+(?:me\s+)?(?:the\s+)?(?:mouse\s+)?grid"):
        return mouse_grid("show")
    if is_(r"(?:hide|close|remove)\s+(?:the\s+)?(?:mouse\s+)?grid"):
        return mouse_grid("hide")
    if is_(r"(?:show(?:\s+me)?|go\s+to)\s+(?:the\s+|my\s+)?desktop"):
        return show_desktop()
    if is_(r"close\s+(?:everything|all\s+(?:my\s+|the\s+)?(?:windows|apps|programs)|all\s+of\s+(?:them|it))"):
        return close_everything()
    m = is_(r"open\s+(?:up\s+)?(?:my\s+|the\s+)?(?P<d>[a-z])[\s:]*drive")
    if m:
        return open_drive(m.group("d"))
    m = is_(r"(?P<a>maximi[sz]e|restore|bring\s+back|un-?minimi[sz]e|switch\s+to|go\s+back\s+to|focus\s+on)\s*(?:the\s+|my\s+)?(?P<x>.*?)(?:\s+(?:window|app))?")
    if m and len(m.group("x").split()) <= 3 and not re.search(r"\b(tabs?|jarvis|ultron|mode|light|dark|song|track)\b", m.group("x"), re.I):
        a = m.group("a").lower()
        act = "maximise" if a.startswith("max") else "switch" if a.startswith(("switch", "go", "focus")) else "restore"
        if act == "switch" and not m.group("x"):
            return ""
        r = window_control(act, m.group("x") or "this")
        return "" if r.startswith("I can't find") else r
    m = re.match(_L + r"type\s+(?!of\b|in\s+chat)(?P<x>.+)$", t, re.I)
    if m:
        return type_text(m.group("x").strip().strip("\"\u201c\u201d"))
    m = is_(r"press\s+(?:the\s+)?(?P<k>(?:(?:ctrl|control|alt|shift|win|windows)[\s+]+(?:and\s+)?)*(?:[a-z0-9]|f\d{1,2}|enter|return|escape|esc|tab|space|backspace|delete|home|end|page\s?up|page\s?down|up|down|left|right))(?:\s+key)?")
    if m:
        return press_keys(m.group("k"))
    m = is_(r"open\s+(?:up\s+)?(?:the\s+|that\s+)?(?P<k>[a-z]+)\s+(?:that\s+)?(?:i(?:'ve)?\s+)?just\s+downloaded(?:\s+(?:in|with)\s+(?P<a>.+?))?")
    if m:
        return just_downloaded("" if m.group("k").lower() in ("file", "thing", "one") else m.group("k"), m.group("a") or "")
    if is_(r"lock\s+(?:my\s+|the\s+)?(?:pc|computer|laptop|screen)"):
        return lock_pc()
    if is_(r"(?:cancel|abort|stop)\s+(?:the\s+)?(?:shut\s?down|restart|reboot)"):
        return power("cancel")
    m = is_(r"(?P<a>shut\s?down|turn\s+off|power\s+off|restart|reboot)\s+(?:my\s+|the\s+)?(?:pc|computer|laptop)")
    if m:
        return power(m.group("a").replace("turn off", "shut down"))
    return ""
