"""Low-level Win32 helpers (ctypes only): windows, focus, keys, mouse, monitors."""
import ctypes
import os
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Physical-pixel coordinates everywhere (screenshots, cursor, window rects).
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

# --- prototypes -------------------------------------------------------------
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.GetWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetShellWindow.restype = wintypes.HWND
user32.GetDesktopWindow.restype = wintypes.HWND
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

SW_RESTORE = 9
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WM_CLOSE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MONITOR_DEFAULTTONEAREST = 2

BROWSER_EXES = {"chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "vivaldi.exe"}


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]


# --- window info ------------------------------------------------------------
def window_title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def window_class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def process_exe(pid: int) -> str:
    """Lower-case executable file name for a PID (e.g. 'chrome.exe'), or ''."""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def window_rect(hwnd):
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


def list_top_windows() -> list[dict]:
    """Visible, titled, app-level top-level windows in Z-order (front-most first)."""
    results: list[dict] = []

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindow(hwnd, GW_OWNER):
            return True
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        title = window_title(hwnd)
        if not title:
            return True
        cls = window_class(hwnd)
        if cls in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return True
        pid = window_pid(hwnd)
        results.append({"hwnd": hwnd, "title": title, "class": cls, "pid": pid, "exe": process_exe(pid)})
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return results


def browser_windows() -> list[dict]:
    return [w for w in list_top_windows() if w["exe"] in BROWSER_EXES and w["class"] == "Chrome_WidgetWin_1"]


# --- focus ------------------------------------------------------------------
def focus_window(hwnd) -> None:
    """Bring a window to the front. Restores ONLY if minimised so maximised windows stay maximised."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SwitchToThisWindow(hwnd, True)
    try:
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.12)


def close_window(hwnd) -> None:
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def foreground_rect():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    return window_rect(hwnd)


# --- fullscreen detection ---------------------------------------------------
def is_foreground_fullscreen() -> bool:
    """True when the foreground window covers its whole monitor (games, fullscreen video)."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd or hwnd in (user32.GetDesktopWindow(), user32.GetShellWindow()):
        return False
    if window_class(hwnd) in ("Progman", "WorkerW") or own_dashboard(hwnd):
        return False  # Jarvis's own full-screen HUD is not a game: he must keep listening
    rect = window_rect(hwnd)
    if not rect:
        return False
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    left, top, right, bottom = rect
    return left <= m.left and top <= m.top and right >= m.right and bottom >= m.bottom


# --- virtual screen ---------------------------------------------------------
def virtual_screen_rect() -> tuple[int, int, int, int]:
    """(left, top, width, height) of the whole multi-monitor desktop in physical pixels."""
    return (
        user32.GetSystemMetrics(76),  # SM_XVIRTUALSCREEN
        user32.GetSystemMetrics(77),  # SM_YVIRTUALSCREEN
        user32.GetSystemMetrics(78),  # SM_CXVIRTUALSCREEN
        user32.GetSystemMetrics(79),  # SM_CYVIRTUALSCREEN
    )


# --- mouse ------------------------------------------------------------------
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000
WHEEL_DELTA = 120


def set_cursor(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))


def center_cursor_on_foreground() -> bool:
    rect = foreground_rect()
    if not rect:
        return False
    left, top, right, bottom = rect
    if right - left <= 0 or bottom - top <= 0:
        return False
    set_cursor((left + right) // 2, (top + bottom) // 2)
    return True


def wheel(direction: str, notches: int, interval: float = 0.02) -> None:
    flag = MOUSEEVENTF_HWHEEL if direction in ("left", "right") else MOUSEEVENTF_WHEEL
    delta = WHEEL_DELTA if direction in ("up", "right") else -WHEEL_DELTA
    for _ in range(max(1, notches)):
        user32.mouse_event(flag, 0, 0, delta, 0)  # negative int has the same bits as the DWORD
        time.sleep(interval)


def left_click(x: int, y: int) -> None:
    set_cursor(x, y)
    time.sleep(0.05)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def middle_click(x: int, y: int) -> None:
    set_cursor(x, y)
    time.sleep(0.05)
    user32.mouse_event(MOUSEEVENTF_MIDDLEDOWN, 0, 0, 0, 0)
    user32.mouse_event(MOUSEEVENTF_MIDDLEUP, 0, 0, 0, 0)


# --- keyboard ---------------------------------------------------------------
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002
VK = {
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "left": 0x25, "right": 0x27, "up": 0x26, "down": 0x28,
    "esc": 0x1B, "enter": 0x0D, "space": 0x20, "f5": 0x74, "f11": 0x7A,
    "play_pause": 0xB3, "next_track": 0xB0, "prev_track": 0xB1,
    "mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
}
_EXTENDED = {0x5B, 0x25, 0x26, 0x27, 0x28, 0xB3, 0xB0, 0xB1, 0xAD, 0xAE, 0xAF}


def _vk(key) -> int:
    if isinstance(key, int):
        return key
    key = key.lower()
    if key in VK:
        return VK[key]
    if len(key) == 1:
        return ord(key.upper())
    raise ValueError(f"Unknown key '{key}'")


def send_combo(*keys) -> None:
    """Press keys down in order then release in reverse, e.g. send_combo('ctrl', 'shift', 't')."""
    codes = [_vk(k) for k in keys]
    if 0x1B in codes:
        import turnctl
        with turnctl.own_esc():
            return _send_codes(codes)
    if 0x08 in codes:
        import turnctl
        turnctl.OWN_BACK["t"] = time.time()
    _send_codes(codes)


def _send_codes(codes: list[int]) -> None:
    for c in codes:
        user32.keybd_event(c, 0, KEYEVENTF_EXTENDEDKEY if c in _EXTENDED else 0, 0)
        time.sleep(0.01)
    for c in reversed(codes):
        user32.keybd_event(c, 0, (KEYEVENTF_EXTENDEDKEY if c in _EXTENDED else 0) | KEYEVENTF_KEYUP, 0)
        time.sleep(0.01)


# --- be a polite background process (gaming) ---------------------------------
class _POWER_THROTTLING(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


def run_in_background_mode() -> None:
    """Below-normal priority + Windows 11 EcoQoS: games always win the CPU, and Windows may park us on
    efficiency cores at low clocks. Costs nothing measurable for a voice assistant."""
    h = kernel32.GetCurrentProcess()
    try:
        kernel32.SetPriorityClass(h, 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
    except Exception:
        pass
    try:
        state = _POWER_THROTTLING(1, 0x1, 0x1)  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED on
        kernel32.SetProcessInformation(h, 4, ctypes.byref(state), ctypes.sizeof(state))  # ProcessPowerThrottling
    except Exception:
        pass


# --- hotkey without a keyboard hook -------------------------------------------
_MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
_KEYS = {"backspace": 0x08, "tab": 0x09, "enter": 0x0D, "space": 0x20, "esc": 0x1B, "escape": 0x1B,
         "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
         "pause": 0x13, "scrolllock": 0x91, "`": 0xC0, "capslock": 0x14}


def parse_hotkey(text: str) -> tuple[int, int]:
    mods, vk = 0, 0
    for part in [p.strip().lower() for p in text.split("+") if p.strip()]:
        if part in _MODS:
            mods |= _MODS[part]
        elif part in _KEYS:
            vk = _KEYS[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        else:
            raise ValueError(f"Unknown key '{part}' in hotkey '{text}'")
    if not vk:
        raise ValueError(f"Hotkey '{text}' has no main key")
    return mods, vk


def start_hotkey_listener(hotkey: str, callback) -> bool:
    """Global hotkey via RegisterHotKey: no low-level keyboard hook, so it adds zero input lag in games and
    uses no CPU between presses. Returns False if the combo can't be registered (e.g. taken by another app)."""
    mods, vk = parse_hotkey(hotkey)
    ready, ok = threading.Event(), [False]

    def loop():
        ok[0] = bool(user32.RegisterHotKey(None, 1, mods | 0x4000, vk))  # MOD_NOREPEAT
        ready.set()
        if not ok[0]:
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                try:
                    callback()
                except Exception:
                    pass

    threading.Thread(target=loop, daemon=True, name="hotkey").start()
    ready.wait(2)
    return ok[0]


# --- process stats (no psutil needed) -----------------------------------------
class _FILETIME(ctypes.Structure):
    _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t),
                ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


def own_dashboard(hwnd) -> bool:
    """Jarvis's own dashboard (app window or a browser tab). He may never click there: that's where you approve things."""
    title = window_title(hwnd)
    return title.startswith(("Jarvis \u00b7 ", "Ultron \u00b7 ")) or \
        (title in ("Jarvis", "Ultron") and window_class(hwnd).startswith("WindowsForms10"))  # the app window while its page loads


def own_dashboard_at(x: int, y: int) -> bool:
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
    user32.GetAncestor.restype = wintypes.HWND
    hwnd = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    return bool(hwnd) and own_dashboard(user32.GetAncestor(hwnd, 2))  # GA_ROOT


def hud_showing() -> bool:
    """True while Jarvis's HUD page is really on a screen (not minimised, not behind another window)."""
    found = []

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd) and window_title(hwnd).startswith(("Jarvis \u00b7 HUD", "Ultron \u00b7 HUD")):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    for hwnd in found:
        rect = window_rect(hwnd)
        if rect and own_dashboard_at((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2):
            return True
    return False


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + \
               [(n, ctypes.c_ulonglong) for n in ("total", "avail", "a", "b", "c", "d", "e")]


_last_cpu: tuple = ()


def system_load() -> dict:
    """The whole PC: CPU % since the last call (None the first time) and RAM."""
    global _last_cpu
    idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
    i, k, u = ((f.dwHighDateTime << 32) | f.dwLowDateTime for f in (idle, kern, user))
    cpu = None
    if _last_cpu and (k + u) > _last_cpu[1]:
        cpu = round(max(0.0, 100 * (1 - (i - _last_cpu[0]) / ((k + u) - _last_cpu[1]))), 1)
    _last_cpu = (i, k + u)
    m = _MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return {"cpu_pct": cpu, "ram_pct": m.dwMemoryLoad, "ram_used_gb": round((m.total - m.avail) / 2**30, 1),
            "ram_total_gb": round(m.total / 2**30, 1)}


def battery() -> dict:
    """{"plugged", "percent"}; percent is None on a PC without a battery."""
    class _Power(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte), ("sys", ctypes.c_ubyte),
                    ("life", wintypes.DWORD), ("full", wintypes.DWORD)]
    p = _Power()
    kernel32.GetSystemPowerStatus(ctypes.byref(p))
    return {"plugged": p.ac != 0, "percent": None if p.pct == 255 or p.flag & 128 else p.pct}


def process_times(pid: int):
    """(cpu_seconds, working_set_bytes) for a PID, or None."""
    h = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED_INFORMATION | VM_READ
    if not h:
        return None
    try:
        c, e, k, u = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        if not kernel32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        cpu = ((k.hi << 32 | k.lo) + (u.hi << 32 | u.lo)) / 1e7
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(pmc)
        ctypes.WinDLL("psapi").GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
        return cpu, pmc.WorkingSetSize
    finally:
        kernel32.CloseHandle(h)


# --- single instance --------------------------------------------------------
def acquire_single_instance(name: str = "Local\\JarvisVoiceAssistant", wait_seconds: float = 6.0):
    """Returns a mutex handle, or None if another Jarvis is still running after waiting."""
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    deadline = time.time() + wait_seconds
    while True:
        handle = kernel32.CreateMutexW(None, False, name)
        if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
            return handle
        kernel32.CloseHandle(handle)
        if time.time() > deadline:
            return None
        time.sleep(0.5)
