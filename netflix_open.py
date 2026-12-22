"""open_netflix: open Netflix in Chrome on a saved profile, typing its PIN if the profile is locked.

Flow: switch to a Netflix tab (or open netflix.com/browse in Chrome) -> read the page through UI Automation ->
"Who's watching?" = click the profile; PIN page = type the 4 digits; another profile already open = account menu ->
that profile. Never signs in to the Netflix account itself (no password is stored): if Chrome isn't signed in it says so.
The PIN is never printed, logged, put on the clipboard or returned. Typing stops if Chrome loses focus.
"""
import re
import time

import turnctl
import winutils

WAIT = 30  # seconds for the whole thing


def _pause(s: float) -> None:
    end = time.time() + s
    while time.time() < end:
        turnctl.checkpoint()  # Esc cancels
        time.sleep(0.1)


def _netflix_window():
    for w in winutils.browser_windows():
        if w["exe"] == "chrome.exe" and "netflix" in (winutils.window_title(w["hwnd"]) or "").lower():
            return w["hwnd"]
    return None


def _page_doc(hwnd):
    """The web page of the tab in front: Chrome names its document after the tab title. Never the toolbar."""
    import uiautomation as auto
    title = re.sub(r"\s+-\s+Google Chrome$", "", winutils.window_title(hwnd) or "").strip()
    win = auto.ControlFromHandle(hwnd)
    for _ in range(3):
        try:
            for c, _d in auto.WalkControl(win, maxDepth=12):
                if c.ControlTypeName == "DocumentControl" and (c.Name or "").strip() == title and title:
                    return c
        except Exception:
            pass
        time.sleep(0.4)
    return None


def _controls(hwnd, limit: int = 2500) -> list:
    """[(type, name, ctrl)] of the page; Chrome redraws constantly, so read errors just mean 'try again'."""
    import uiautomation as auto
    out = []
    try:
        win = auto.ControlFromHandle(hwnd)
        win.GetChildren()  # wakes Chrome's accessibility tree
        # ONLY the web page, never Chrome's own address bar/toolbar (the PIN once went into the address bar)
        root = _page_doc(hwnd)
        if root is None:
            return out
        for c, _d in auto.WalkControl(root, maxDepth=40):
            try:
                out.append((c.ControlTypeName, (c.Name or "").strip(), c))
            except Exception:
                continue
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out


def _page(ctrls) -> str:
    texts = " | ".join(n for _t, n, _c in ctrls if n)[:20000].lower()
    edits = sum(1 for t, _n, _c in ctrls if t == "EditControl")
    # The PIN page has the 4 digit boxes. The profile gate ALSO says "Profile Lock is currently on", so that line alone
    # never means the PIN page (it made Jarvis skip clicking the profile).
    if edits >= 4 and re.search(r"enter your pin|pin to access|profile lock", texts):
        return "pin"
    if "who's watching" in texts or "who’s watching" in texts or "manage profiles" in texts and "add profile" in texts:
        return "gate"
    if re.search(r"enter your pin|pin to access", texts):
        return "pin"
    if any(t == "EditControl" and c.IsPassword for t, _n, c in ctrls if t == "EditControl") and re.search(r"sign in", texts):
        return "login"
    if re.search(r"account (&|and) settings|sign out of netflix|switch profiles?", texts):
        return "browse"
    return ""


def _named(ctrls, name: str, types=("HyperlinkControl", "ButtonControl", "ListItemControl", "TextControl")):
    rx = re.compile(rf"^\s*{re.escape(name)}\b", re.I)
    hits = [c for t, n, c in ctrls if t in types and rx.match(n)]
    # prefer real links/buttons over plain text
    hits.sort(key=lambda c: c.ControlTypeName not in ("HyperlinkControl", "ButtonControl"))
    return hits[0] if hits else None


def _in_front(hwnd) -> bool:
    import system_tools
    u = system_tools._user32()
    return system_tools._top_level(u.GetForegroundWindow()) == system_tools._top_level(hwnd)


def _type_pin(hwnd, ctrls, pin: str) -> str:
    import uiautomation as auto
    import system_tools
    boxes = [c for t, _n, c in ctrls if t == "EditControl" and c.BoundingRectangle.width() > 0]
    if not boxes:
        return "no PIN boxes"
    boxes.sort(key=lambda c: (c.BoundingRectangle.top, c.BoundingRectangle.left))
    if not system_tools._force_foreground(hwnd):
        return "Chrome wouldn't come to the front"
    page = _page_doc(hwnd)
    if page is None:
        return "couldn't find the Netflix page"
    pr = page.BoundingRectangle
    try:
        boxes[0].SetFocus()  # direct focus works even when a mouse click lands on an overlay
    except Exception:
        pass
    _pause(0.3)
    try:
        if auto.GetFocusedControl().ControlTypeName != "EditControl":
            boxes[0].Click(simulateMove=False)
            _pause(0.3)
    except Exception:
        pass
    for d in pin:
        if not _in_front(hwnd):
            return "Chrome lost focus while typing the PIN"
        try:  # the focused box must be a text box INSIDE the page, never the address bar or anything else
            f = auto.GetFocusedControl()
            fr = f.BoundingRectangle
            cx, cy = (fr.left + fr.right) // 2, (fr.top + fr.bottom) // 2
            safe = f.ControlTypeName == "EditControl" and pr.left <= cx <= pr.right and pr.top <= cy <= pr.bottom \
                and not re.search(r"address|search", f.Name or "", re.I)
        except Exception:
            safe = False
        if not safe:
            return "the PIN box didn't have the keyboard focus, so I stopped typing"
        auto.SendKeys(d, interval=0, waitTime=0.08)  # one digit per box; Netflix moves to the next box itself
    return ""


def _current_profile_is(ctrls, name: str) -> bool:
    rx = re.compile(rf"^\s*{re.escape(name)}\s*[-–—]\s*account", re.I)
    return any(rx.match(n) for _t, n, _c in ctrls)


def _open_account_menu(ctrls) -> bool:
    menu = next((c for t, n, c in ctrls if t in ("ButtonControl", "HyperlinkControl", "MenuItemControl")
                 and re.search(r"account (&|and) settings", n, re.I)), None)
    if not menu:
        return False
    try:
        menu.Click(simulateMove=True)  # the menu opens on hover/click
    except Exception:
        return False
    return True


def open_netflix(profile: str = "") -> str:
    """Opens Netflix in Chrome on a saved profile and enters its PIN if the profile is locked.

    Args:
        profile: The Netflix profile name, e.g. "Owner". Empty = the default saved profile.
    """
    import browser_tools
    import netflix_store
    p = netflix_store.find(profile)
    if p is None:
        if not netflix_store.names():
            return "No Netflix profile is saved yet. Add yours on the dashboard: Apps, Netflix."
        return f"I don't have a Netflix profile called '{profile}'. Saved: {', '.join(netflix_store.names())}."
    name = p["name"]

    hwnd = None
    if browser_tools.focus_existing_tab("Netflix"):
        hwnd = _netflix_window()
    if not hwnd:
        browser_tools.launch_chrome("https://www.netflix.com/browse")
    end = time.time() + WAIT
    while not hwnd and time.time() < end:
        _pause(0.5)
        hwnd = _netflix_window()
    if not hwnd:
        return "Netflix didn't open in Chrome."

    pin_tries, clicked, menu_tries = 0, 0, 0
    while time.time() < end:
        ctrls = _controls(hwnd)
        page = _page(ctrls)
        if page == "login":
            return "Chrome isn't signed in to Netflix. Sign in there once, then ask me again."
        if page == "gate":
            target = _named(ctrls, name)
            if target is None:
                return f"Netflix doesn't show a profile called {name}. Check the name on Apps, Netflix."
            if clicked < 3:
                print(f"[netflix] choosing profile {name}")
                try:
                    target.Click(simulateMove=False)
                except Exception:
                    pass
                clicked += 1
                _pause(1.5)
                continue
        elif page == "pin":
            if "wrong" in " ".join(n.lower() for _t, n, _c in ctrls if n) or "incorrect" in \
                    " ".join(n.lower() for _t, n, _c in ctrls if n):
                return f"Netflix said the PIN for {name} is wrong. Update it on Apps, Netflix."
            if pin_tries >= 1:
                _pause(1)
                pin_tries += 1
                if pin_tries > 6:
                    return f"The PIN page for {name} didn't go away. Check the saved PIN on Apps, Netflix."
                continue
            pin = netflix_store.pin_for(p)
            if not pin:
                return f"{name} has a PIN on Netflix but none is saved. Add it on Apps, Netflix."
            print(f"[netflix] typing the PIN for {name}")
            problem = _type_pin(hwnd, ctrls, pin)
            pin = ""
            if problem == "no PIN boxes":  # the boxes animate in a moment after the profile click
                _pause(0.8)
                continue
            if problem:
                return f"I couldn't enter the PIN ({problem})."
            pin_tries = 1
            _pause(2)
            continue
        elif page == "browse":
            if _current_profile_is(ctrls, name) or (clicked and not menu_tries):
                return f"Netflix is open on {name}."
            if menu_tries < 2 and _open_account_menu(ctrls):
                menu_tries += 1
                _pause(1)
                target = _named(_controls(hwnd), name, ("HyperlinkControl", "MenuItemControl", "ButtonControl"))
                if target:
                    print(f"[netflix] switching to {name} from the account menu")
                    target.Click(simulateMove=False)
                    clicked += 1
                    _pause(2)
                continue
            return f"Netflix is open, but I couldn't switch it to {name}."
        _pause(0.8)
    return "Netflix took too long to load, so I stopped."
