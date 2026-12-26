"""open_valorant(account): sign in to the Riot Client with a saved account and press Play.

Works on the Riot Client window only, through Windows' accessibility tree. No AI sees the login page: the username and
password go from riot_store straight to the keyboard, never through the clipboard, a prompt, a log or a tool result.
It submits a login once only (repeated tries can lock an account) and leaves captchas and 2FA codes to the user.
It never touches the game itself.
"""
import ctypes
import functools
import json
import re
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

from _ctypes import COMError

import config
import island
import riot_store
import turnctl
import winutils

CLIENT_EXES = {"riot client.exe", "riotclientux.exe"}
GAME_EXES = ("valorant.exe", "valorant-win64-shipping.exe")
INSTALLS = Path(r"C:\ProgramData\Riot Games\RiotClientInstalls.json")
_NO_WINDOW = subprocess.CREATE_NO_WINDOW
_LOGIN_ERROR = re.compile(r"(?i)(credentials|username or password).*(match|incorrect|invalid|wrong)|"
                          r"(incorrect|invalid|wrong) (username|password|credentials|login)|too many (attempts|requests)|rate limit")


class LoginProblem(Exception):
    """Message is safe to say out loud."""


# ------------------------------------------------------------------ the Riot Client window
def _client_path() -> str:
    try:
        d = json.loads(INSTALLS.read_text(encoding="utf-8"))
        p = d.get("rc_live") or d.get("rc_default") or ""
    except (OSError, ValueError):
        p = ""
    p = p or r"C:\Riot Games\Riot Client\RiotClientServices.exe"
    return p if Path(p).exists() else ""


def _launch(*args) -> None:
    subprocess.Popen([_client_path(), *args], creationflags=_NO_WINDOW)


def _game_running() -> bool:
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, errors="replace",
                         creationflags=_NO_WINDOW).stdout.lower()
    return any(f'"{e}"' in out for e in GAME_EXES)


def _window():
    return next((w["hwnd"] for w in winutils.list_top_windows()
                 if (w["exe"] or "").lower() in CLIENT_EXES and "riot client" in (w["title"] or "").lower()), None)


def _controls(hwnd) -> list:
    import uiautomation as auto
    try:
        return [c for c, _ in auto.WalkControl(auto.ControlFromHandle(hwnd), maxDepth=50)]
    except Exception as exc:  # the page is being redrawn
        print(f"[riot] page not readable yet ({type(exc).__name__})")
        return []


def _focus(hwnd) -> None:
    """Bring the client forward. Windows often refuses a background program, so share input state and tap Alt."""
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    for _ in range(12):  # the client restarts itself while signing in
        if winutils.user32.GetForegroundWindow() == hwnd:
            return
        me, fg = k.GetCurrentThreadId(), u.GetWindowThreadProcessId(wintypes.HWND(u.GetForegroundWindow()), None)
        attached = bool(fg and fg != me and u.AttachThreadInput(me, fg, True))
        try:
            u.keybd_event(0x12, 0, 0, 0)
            u.keybd_event(0x12, 0, 2, 0)
            winutils.focus_window(hwnd)
            u.BringWindowToTop(wintypes.HWND(hwnd))
        finally:
            if attached:
                u.AttachThreadInput(me, fg, False)
        if winutils.user32.GetForegroundWindow() != hwnd:
            try:
                import uiautomation as auto
                auto.ControlFromHandle(hwnd).SetFocus()
            except Exception:
                pass
        time.sleep(0.35)
    if winutils.user32.GetForegroundWindow() != hwnd:
        raise LoginProblem("I couldn't bring the Riot Client to the front")


def _click(hwnd, ctrl) -> None:
    _focus(hwnd)
    ctrl.Click(simulateMove=False, waitTime=0.2)


def _pause(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        turnctl.checkpoint()  # Esc cancels
        time.sleep(0.1)


# ------------------------------------------------------------------ reading the page
def _page_read(default):
    """The client redraws its page all the time, which kills the controls just read: treat that as 'not there yet'."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args):
            try:
                return fn(*args)
            except (COMError, TypeError):  # TypeError: the window closed mid-read (the client restarts itself on launch)
                return default
        return wrapper
    return deco


@_page_read(None)
def _login_boxes(ctrls):
    """(username box, password box) when the sign-in page is showing, else None."""
    edits = [c for c in ctrls if c.ControlTypeName == "EditControl" and c.BoundingRectangle.width() > 0]
    pw = next((c for c in edits if c.IsPassword), None)
    if pw is None:
        return None
    above = [c for c in edits if not c.IsPassword and c.BoundingRectangle.top < pw.BoundingRectangle.top]
    return (max(above, key=lambda c: c.BoundingRectangle.top), pw) if above else None


@_page_read(())
def _profile_buttons(hwnd, ctrls) -> list:
    """Buttons at the top right that might be the profile picture (it has no fixed name)."""
    l, t, r, b = winutils.window_rect(hwnd)
    found = []
    for c in ctrls:
        if c.ControlTypeName != "ButtonControl" or (c.Name or "") in ("Minimize window", "Close window"):
            continue
        q = c.BoundingRectangle
        if q.width() > 0 and q.left > l + (r - l) * 0.75 and t + (b - t) * 0.03 < q.top < t + (b - t) * 0.13:
            found.append(c)
    return sorted(found, key=lambda c: not (c.AutomationId or "").strip())[:3]


@_page_read(None)
def _sign_out_item(ctrls):
    return next((c for c in ctrls if c.ControlTypeName == "MenuItemControl" and re.fullmatch(r"(?i)sign out|log ?out", c.Name or "")
                 and not c.IsOffscreen), None)


@_page_read("")
def _riot_id(ctrls) -> str:
    """'Name#TAG' from the open profile menu (three separate texts: name, '#', tag)."""
    texts = [c.Name or "" for c in ctrls if c.ControlTypeName == "TextControl"]
    for i in range(1, len(texts) - 1):
        if texts[i] == "#" and texts[i - 1] and texts[i + 1]:
            return f"{texts[i - 1]}#{texts[i + 1]}"
    return ""


def _open_profile_menu(hwnd) -> list:
    """The page's controls with the profile menu open, or [] if it couldn't be opened."""
    for attempt in range(2):
        ctrls = _controls(hwnd)
        if _sign_out_item(ctrls):
            return ctrls
        for n in range(3):
            buttons = _profile_buttons(hwnd, _controls(hwnd))
            if n >= len(buttons):
                break
            _click(hwnd, buttons[n])
            for _ in range(5):  # the menu shows up in the accessibility tree a moment after the click
                _pause(0.5)
                ctrls = _controls(hwnd)
                if _sign_out_item(ctrls):
                    return ctrls
        _pause(0.8)
    return []


def _wait_ready(timeout: float) -> str:
    """'login' or 'home' once the client has loaded."""
    end = time.time() + timeout
    while time.time() < end:
        hwnd = _window()
        if hwnd:
            ctrls = _controls(hwnd)
            if _login_boxes(ctrls):
                return "login"
            if _profile_buttons(hwnd, ctrls):
                return "home"
        _pause(0.8)
    raise LoginProblem("the Riot Client didn't finish loading")


# ------------------------------------------------------------------ typing
class _KI(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _MI(ctypes.Structure):  # only here so INPUT has the size Windows expects
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", _KI), ("mi", _MI)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _send_unit(unit: int) -> None:
    ev = (_INPUT * 2)()
    for i, flags in enumerate((0x0004, 0x0004 | 0x0002)):  # KEYEVENTF_UNICODE down, then up
        ev[i].type = 1
        ev[i].u.ki = _KI(0, unit, flags, 0, 0)
    if ctypes.windll.user32.SendInput(2, ev, ctypes.sizeof(_INPUT)) != 2:
        raise LoginProblem("Windows blocked the typing")


def _type_into(hwnd, box, text: str) -> None:
    """Replace the box's text. Stops at once if the window or the box loses focus, so a login never lands elsewhere."""
    _click(hwnd, box)
    if not box.HasKeyboardFocus:
        box.SetFocus()
        time.sleep(0.15)

    def safe() -> bool:
        return winutils.user32.GetForegroundWindow() == hwnd and box.HasKeyboardFocus
    if not safe():
        raise LoginProblem("I couldn't click into the login box")
    winutils.send_combo("ctrl", "a")
    time.sleep(0.05)
    raw = text.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        turnctl.checkpoint()
        if not safe():
            raise LoginProblem("the login box lost focus while I was typing, so I stopped")
        _send_unit(int.from_bytes(raw[i:i + 2], "little"))
        time.sleep(0.012)
    time.sleep(0.15)


# ------------------------------------------------------------------ steps
def _sign_out(hwnd) -> None:
    ctrls = _open_profile_menu(hwnd)
    item = _sign_out_item(ctrls)
    if not item:
        raise LoginProblem("I couldn't find Sign Out in the Riot Client")
    print("[riot] signing out of the current account")
    _click(hwnd, item)
    end, relaunched = time.time() + 40, False
    while time.time() < end:
        _pause(1.0)
        hwnd = _window()
        if not hwnd:
            if not relaunched and time.time() > end - 32:
                _launch()
                relaunched = True
            continue
        ctrls = _controls(hwnd)
        if _login_boxes(ctrls):
            return
        confirm = _sign_out_confirm(ctrls)
        if confirm:
            _click(hwnd, confirm)
    raise LoginProblem("the sign-in page didn't appear after signing out")


@_page_read(False)
def _has_login_error(ctrls) -> bool:
    return any(_LOGIN_ERROR.search(c.Name or "") for c in ctrls)


@_page_read(None)
def _sign_out_confirm(ctrls):
    return next((c for c in ctrls if c.ControlTypeName == "ButtonControl" and not c.IsOffscreen
                 and re.fullmatch(r"(?i)sign out|log ?out", c.Name or "")), None)


def _sign_in(account: dict) -> None:
    hwnd = _window()
    boxes = _login_boxes(_controls(hwnd)) if hwnd else None
    if not boxes:
        raise LoginProblem("the Riot sign-in page isn't showing")
    try:
        username, password = riot_store.credentials(account)
    except Exception:
        raise LoginProblem(f"I can't read the saved login for {account['name']}; add it again on the Apps page") from None
    print(f"[riot] signing in to '{account['name']}'")
    _type_into(hwnd, boxes[0], username)
    _type_into(hwnd, boxes[1], password)
    del username, password
    if winutils.user32.GetForegroundWindow() != hwnd or not boxes[1].HasKeyboardFocus:
        raise LoginProblem("the login box lost focus, so I didn't submit it")
    winutils.send_combo("enter")  # once only
    start, told = time.time(), False
    while time.time() - start < 120:
        _pause(1.0)
        hwnd = _window()
        if not hwnd:
            continue
        ctrls = _controls(hwnd)
        if _login_boxes(ctrls):
            if _has_login_error(ctrls):
                raise LoginProblem(f"Riot rejected the login for {account['name']}. Check it on the Apps page")
        elif _profile_buttons(hwnd, ctrls) and _open_profile_menu(hwnd):
            return
        if not told and time.time() - start > 8:
            told = True
            print("[riot] still on the sign-in step; a captcha or code may need the user")
            island.set_state("thinking", "Riot may need you: finish the captcha or code")
    raise LoginProblem("the sign-in didn't finish. If Riot is asking for a captcha or a code, do that and ask me again")


@_page_read((False, None))
def _valorant_play(ctrls):
    """(page is Valorant's, its Play button or None). Other games' pages have a 'Play' button too."""
    if not any((c.Name or "").lower() == "playvalorant.com" for c in ctrls):
        return False, None
    plays = [c for c in ctrls if c.ControlTypeName == "ButtonControl" and re.fullmatch(r"(?i)play", c.Name or "")]
    return True, next((c for c in plays if not c.IsOffscreen), plays[0] if plays else None)


@_page_read(())
def _game_icons(hwnd, ctrls) -> list:
    l, _, r, _ = winutils.window_rect(hwnd)
    return [c for c in ctrls if c.ControlTypeName == "ButtonControl" and c.BoundingRectangle.width() > 0
            and c.BoundingRectangle.right < l + (r - l) * 0.07]


def _wait_game_icons(timeout: float) -> tuple:
    """(hwnd, game icons) once the left bar has loaded. Right after a sign-in the page keeps redrawing and reads as
    empty for a few seconds, so wait until two reads in a row show the same number of icons."""
    end, last = time.time() + timeout, 0
    while time.time() < end:
        hwnd = _window()
        icons = _game_icons(hwnd, _controls(hwnd)) if hwnd else ()
        if icons and len(icons) == last:
            return hwnd, icons
        last = len(icons)
        _pause(0.5)
    return _window(), ()


def _find_play():
    """From any page of the client (Home after signing in): click the Valorant logo and return (hwnd, Play button)."""
    hwnd, icons = _wait_game_icons(30)
    if not hwnd:
        raise LoginProblem("the Riot Client closed")
    if not icons:
        raise LoginProblem("I'm signed in but the Riot Client's game list didn't load")
    ctrls = _controls(hwnd)
    if _sign_out_item(ctrls):  # the profile menu is open and would swallow the next click
        for btn in _profile_buttons(hwnd, ctrls)[:1]:
            _click(hwnd, btn)
            _pause(0.5)
    on_page, play = _valorant_play(_controls(hwnd))
    for i in range(0 if on_page else 2 * len(icons)):  # the logos have no names: open each until it's Valorant's page
        hwnd, icons = _wait_game_icons(10)  # read again: the last click redrew the page
        if not icons:
            break
        n = i % len(icons)
        print(f"[riot] opening game logo {n + 1} of {len(icons)}")
        try:
            _click(hwnd, icons[n])
        except COMError:
            continue  # redrawn under the mouse; the second round tries it again
        for _ in range(8):
            _pause(0.5)
            on_page, play = _valorant_play(_controls(hwnd))
            if on_page:
                break
        if on_page:
            break
    if not on_page:
        raise LoginProblem("I'm signed in but couldn't find Valorant in the Riot Client")
    for _ in range(12):  # the Play button can load after the rest of the page
        if play:
            return hwnd, play
        _pause(0.5)
        play = _valorant_play(_controls(hwnd))[1]
    raise LoginProblem("I'm signed in but there's no Play button; Valorant may need an update")


def _press_play() -> None:
    """Press Play and make sure the game really starts (one more press if the button is still there)."""
    for attempt in range(2):
        hwnd, play = _find_play()
        print("[riot] pressing Play" + (" again" if attempt else ""))
        _focus(hwnd)
        if play.IsOffscreen:
            play.GetInvokePattern().Invoke()
        else:
            _click(hwnd, play)
        end = time.time() + (15 if attempt == 0 else 40)
        while time.time() < end:
            _pause(1.5)
            if _game_running():
                return
        hwnd = _window()
        if attempt == 0 and not (hwnd and _valorant_play(_controls(hwnd))[1]):  # the button changed: it's starting
            end = time.time() + 40
            while time.time() < end:
                _pause(1.5)
                if _game_running():
                    return
            break
    raise LoginProblem("I'm signed in and pressed Play, but Valorant hasn't started. The Riot Client may be updating it")


def open_valorant(account: str) -> str:
    """Opens Valorant on one of the user's saved Riot accounts: signs in to the Riot Client and presses Play.
    Use for "open/launch/play Valorant (valo) on <account>". Never ask for or pass a username or password.

    Args:
        account: The saved account's name, e.g. 'account1'.
    """
    c = config.USER_CALLSIGN
    saved = riot_store.names()
    if not saved:
        return f"No Riot accounts are saved yet, {c}. Add one on the dashboard under Apps, Valorant."
    acc = riot_store.find(account)
    if not acc:
        return f"I'm not sure which account '{account}' is, {c}. Saved ones: {', '.join(saved)}."
    if not _client_path():
        return f"I couldn't find the Riot Client on this PC, {c}."
    if _game_running():
        return f"Valorant is already running, {c}. Close it first and I'll switch to {acc['name']}."
    try:
        if not _window():
            _launch()
        state = _wait_ready(75)
        if state == "home":
            hwnd = _window()
            current = _riot_id(_open_profile_menu(hwnd))
            if not (current and acc.get("riot_id") == current):
                _sign_out(hwnd)
                state = "login"
        if state == "login":
            _sign_in(acc)
            riot_store.remember_riot_id(acc["name"], _riot_id(_controls(_window())))
        _press_play()
    except LoginProblem as exc:
        return f"I couldn't finish opening Valorant on {acc['name']}, {c}: {exc}."
    except COMError:
        return f"I couldn't finish opening Valorant on {acc['name']}, {c}: the Riot Client changed while I was using it. Ask me again."
    return f"Signed in to {acc['name']} and started Valorant."
