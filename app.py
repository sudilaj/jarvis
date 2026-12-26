"""Jarvis desktop app window.

A native Windows window (WebView2 engine, no browser UI) for the dashboard. It's a separate, short-lived
process: when you close the window it exits completely and uses nothing. Jarvis and the supervisor keep
running in the background (tray icon).
The window draws on the low-power graphics chip (the processor's built-in one on this laptop), never the gaming card, and the
page stops drawing while a game is in front.
"""
import ctypes
import os
import subprocess
import sys
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

BASE = Path(__file__).resolve().parent
APPDATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Jarvis"
APPDATA.mkdir(parents=True, exist_ok=True)
if sys.stdout is None or sys.stderr is None:
    _log = open(APPDATA / "app.log", "a", encoding="utf-8", buffering=1, errors="replace")
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

PORT = 47821
URL = f"http://127.0.0.1:{PORT}/"
ICON = BASE / "assets" / "jarvis.ico"
ULTRON_ICON = BASE / "assets" / "ultron.ico"
PYTHONW = BASE / "venv" / "Scripts" / "pythonw.exe"
TITLE = "Jarvis"

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
user32.GetForegroundWindow.restype = wintypes.HWND
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# Title-bar colours per state (Windows 11 lets apps colour their caption).
CAPTION = {"on": (0x1F, 0x3B, 0x63), "busy": (0x6B, 0x4A, 0x12), "off": (0x9A, 0x55, 0x3A)}
ULTRON_CAPTION = {"on": (0x5C, 0x07, 0x0C), "busy": (0x6B, 0x2A, 0x0A), "off": (0x2B, 0x14, 0x16)}


def _windows_of(pid: int) -> list[int]:
    found = []

    def cb(hwnd, _):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, buf, 256)
            if buf.value.startswith("WindowsForms10"):
                found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found


def _find_existing_window() -> int:
    """Our window in another app.py process (single-window app)."""
    found = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if buf.value.split(" ·")[0] in (TITLE, "Ultron") and cls.value.startswith("WindowsForms10"):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found[0] if found else 0


def _supervisor_alive() -> bool:
    try:
        with urllib.request.urlopen(URL + "api/ping", timeout=1.5) as r:
            return b"jarvis-dashboard" in r.read()
    except Exception:
        return False


def ensure_supervisor() -> bool:
    if _supervisor_alive():
        return True
    subprocess.Popen([str(PYTHONW), str(BASE / "dashboard.py"), "--background"], cwd=str(BASE),
                     creationflags=subprocess.DETACHED_PROCESS)
    for _ in range(40):
        time.sleep(0.4)
        if _supervisor_alive():
            return True
    return False


class Api:
    """Called from the page: window.pywebview.api.set_chrome(title, state)."""

    # Attributes MUST be underscore-prefixed: pywebview exposes every public attribute of js_api to the
    # page and walks into it, and walking the native window object freezes the UI thread.
    def __init__(self):
        self._hwnd = 0
        self._window = None
        self._icon = None
        self._full = False

    def _set_icon(self, path: Path) -> None:
        if not self._hwnd or self._icon == path or not path.exists():
            return
        for size, which in ((16, 0), (32, 1)):  # ICON_SMALL, ICON_BIG (title bar + taskbar)
            h = user32.LoadImageW(None, str(path), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            if h:
                user32.PostMessageW(wintypes.HWND(self._hwnd), 0x0080, which, h)  # WM_SETICON
        self._icon = path

    def is_full(self) -> bool:
        return self._full

    def fullscreen(self, on: bool) -> bool:
        """The HUD's full-screen mode, on whichever monitor the window is on."""
        if self._window is not None and bool(on) != self._full:
            self._full = bool(on)
            self._window.toggle_fullscreen()
        return self._full

    def set_chrome(self, title: str, state: str) -> bool:
        self._last = (title, state)  # re-applied once the window handle is known
        if self._window is not None:
            self._window.set_title(title)
        if self._hwnd:
            ultron = title.startswith("Ultron")
            self._set_icon(ULTRON_ICON if ultron else ICON)
            colours = ULTRON_CAPTION if ultron else CAPTION
            r, g, b = colours.get(state, colours["on"])
            color = wintypes.DWORD(r | g << 8 | b << 16)
            white = wintypes.DWORD(0x00FFFFFF)
            none = wintypes.DWORD(1)  # DWMSBT_NONE: pywebview turns on Mica in dark mode, which hides caption colours
            hwnd = wintypes.HWND(self._hwnd)
            dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(none), 4)   # system backdrop
            dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)  # caption colour
            dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(white), 4)  # caption text
        return True


def _decorate(window, api: Api) -> None:
    """After the window shows: our icon (title bar + taskbar) and a coloured caption."""
    for _ in range(50):
        hwnds = _windows_of(os.getpid())
        if hwnds:
            api._hwnd = hwnds[0]
            break
        time.sleep(0.1)
    if not api._hwnd:
        return
    api.set_chrome(*getattr(api, "_last", (TITLE, "busy")))


def main() -> None:
    # Own taskbar identity (not grouped under "Python"), and draw the window on the NVIDIA card (the user's choice, 25 Dec 2026;
    # --force_low_power_gpu puts it back on the built-in chip). The page stops drawing while a game is in front.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Jarvis.Assistant")
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = "--force_high_performance_gpu --autoplay-policy=no-user-gesture-required"  # the second: the HUD's own quiet sounds

    existing = _find_existing_window()
    if existing:
        if user32.IsIconic(existing):
            user32.ShowWindow(existing, 9)
        user32.SetForegroundWindow(existing)
        return

    if not ensure_supervisor():
        ctypes.windll.user32.MessageBoxW(None, "Jarvis' background service didn't start.\n"
                                               f"See {APPDATA / 'dashboard.log'}", "Jarvis", 0x10)
        return

    import webview

    api = Api()
    window = webview.create_window(TITLE, URL, width=1360, height=900, min_size=(980, 680),
                                   background_color="#F3F4F7", js_api=api, text_select=True)
    api._window = window
    window.events.shown += lambda: _decorate(window, api)
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(APPDATA / "webview"))


if __name__ == "__main__":
    main()
