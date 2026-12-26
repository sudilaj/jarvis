"""\"Show me my week\": opens a panel in the middle of the HUD and says the main thing in one line.

The page draws the panel (VIEW in dashboard_ui/index.html); this only says which one, through hud_feed. If the HUD isn't on a screen the
dashboard window is brought up first, but never while a game is in front, and never for a request that came from the phone.
"""
import re
import subprocess
import time
from datetime import datetime

import config
import hud_feed

C = config.USER_CALLSIGN
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?:just\s+)?"
_E = r"(?:\s+(?:please|for\s+me|thanks|jarvis|ultron|now|again|on\s+(?:the|your|my)\s+(?:hud|screen|display|dashboard)|on\s+screen))*[.!?]*$"
_MY = r"(?:(?:the|my|your|today's|this)\s+)?(?:whole\s+|current\s+|latest\s+|new\s+)?"
KINDS = {
    "weather": r"weather(?:\s+(?:today|forecast))?|forecast",
    "plans": r"week|plans?(?:\s+(?:for\s+)?(?:the|this)\s+week)?|calendar|schedule|agenda|day|upcoming\s+(?:plans|events)",
    "messages": r"messages|texts|unread(?:\s+messages)?",
    "music": r"song|music|now\s+playing|what(?:'s|\s+is)\s+playing|what\s+song\s+(?:this\s+is|is\s+(?:this|playing))",
    "system": r"system(?:\s+(?:status|stats))?|(?:pc|computer|laptop)(?:'s)?(?:\s+(?:stats|status|usage|performance))?|how\s+(?:my|the)\s+(?:pc|computer|laptop)\s+is\s+doing",
    "links": r"connections|what\s+you(?:'re|\s+are)\s+connected\s+to",
    "activity": r"recent\s+commands|activity|reply\s+times|what\s+i(?:'ve)?\s+(?:asked|said)(?:\s+(?:you|today))*",
}
_SHOW = re.compile(_L + r"(?:show|pull\s+up|bring\s+up|put\s+up|display)\s+(?:me\s+)?(?:up\s+)?(?P<x>.+?)" + _E, re.I)
_HIDE = re.compile(_L + r"(?:close|hide|dismiss|clear|remove|get\s+rid\s+of|take\s+away)\s+(?:that|it|this|the\s+(?:panel|weather|week|calendar|messages|song|music))(?:\s+(?:panel|away))?" + _E, re.I)


def _kind(what: str) -> str:
    w = re.sub(r"\s+", " ", (what or "").strip().lower()).strip(" .!?")
    return w if w in KINDS else next((k for k, rx in KINDS.items() if re.fullmatch(_MY + "(?:" + rx + ")", w, re.I)), "")


def _line(kind: str) -> str:
    """The main thing in one sentence. Nothing here may take long or fail."""
    try:
        if kind == "weather":
            import toolkit
            return str(toolkit.get_weather())
        if kind == "plans":
            import planner
            import timeparse as tp
            week = [i for i in planner.upcoming(("alarm", "reminder", "event", "yearly")) if i["at"] < time.time() + 7 * 86400]
            if not week:
                return f"Nothing planned this week, {C}."
            n = week[0]
            return f"{len(week)} thing{'s' if len(week) > 1 else ''} this week. Next is {n.get('label') or n['kind']}, {tp.spoken(datetime.fromtimestamp(n['at']))}."
        if kind == "messages":
            import page_api
            who = page_api.waiting()
            return f"{sum(w['n'] for w in who)} unread, from {', '.join(w['person'] for w in who[:3])}." if who else f"No unread messages, {C}."
    except Exception as exc:
        print(f"[hud] {kind} line: {str(exc)[:100]}")
    return {"weather": "Here's the weather.", "plans": "Here's your week.", "messages": "Here are your messages.", "music": "Here's what's playing.", "system": "Here's how the PC is doing.",
            "links": "Here's what I'm connected to.", "activity": "Here's what you've asked me lately."}[kind]


def _open_window() -> None:
    subprocess.Popen([str(config.BASE_DIR / "venv" / "Scripts" / "pythonw.exe"), str(config.BASE_DIR / "app.py")], cwd=str(config.BASE_DIR))


def show_on_hud(what: str) -> str:
    """Show something large on the HUD (the dashboard's main screen) for a few seconds: "show me my week",
    "pull up the weather", "show me my messages", "put what's playing on screen".

    Args:
        what: One of: weather, plans (the week), messages, music (what's playing), system (this PC), links (connections), activity (recent commands).
    """
    import turnctl
    kind = _kind(what)
    if not kind:
        return "I can show the weather, your week, your messages, what's playing, this PC, my connections or your recent commands on the HUD."
    if turnctl._state["source"] in ("telegram", "api", "schedule"):  # nobody is looking at the screen
        return _line(kind) if kind in ("weather", "plans", "messages") else "That one only shows on the PC's screen."
    if not hud_feed.showing():
        import games
        if games.wake_paused():
            return _line(kind)
        _open_window()
    hud_feed.view(kind)
    return _line(kind)


def hide_hud_panel() -> str:
    """Close the panel that is open on the HUD."""
    hud_feed.view("")
    return "Closed."


TOOLS = [show_on_hud, hide_hud_panel]


def fast(text: str) -> str:
    t = re.sub(r"\s+", " ", text.strip())
    if len(t.split()) > 12:
        return ""
    m = _SHOW.match(t)
    if m and _kind(m.group("x")):
        return show_on_hud(_kind(m.group("x")))  # noqa: tools.py swaps in the logged one
    if _HIDE.match(t) and hud_feed.view_open():
        return hide_hud_panel()
    return ""
