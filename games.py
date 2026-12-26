"""Is this fullscreen app really a game? (The wake word pauses for games only, not for a fullscreen video.)
Order: your lists in Settings, then known browsers, players and work apps are not games, and any other
fullscreen program is (when unsure it plays safe and stays quiet)."""
import time

import config
import winutils

_NOT = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vlc.exe", "wmplayer.exe", "mpc-hc64.exe", "spotify.exe", "powerpnt.exe",
        "applicationframehost.exe", "netflix.exe", "obs64.exe", "explorer.exe", "code.exe", "discord.exe", "acrobat.exe", "zoom.exe", "ms-teams.exe",
        "whatsapp.root.exe", "whatsapp.exe", "mstsc.exe", "microsoft.media.player.exe", "video.ui.exe", "photos.exe", "scrnsave.scr", "lockapp.exe"}
_cache = {"exe": "", "t": 0.0, "game": False}


def _listed(name: str, exe: str) -> bool:
    return any(x and x in exe for x in (s.strip().lower().removesuffix(".exe") for s in str(getattr(config, name, "") or "").split(",")))


def is_game(exe: str) -> bool:
    exe = exe.lower()
    if _listed("NOT_GAMES", exe):
        return False
    if _listed("GAMES", exe):
        return True
    if exe in _NOT:
        return False
    return True  # in Windows' list, a game folder, or an unknown fullscreen program: play safe, treat it as a game


def playing() -> bool:
    """True when the window in front is a fullscreen game."""
    if not winutils.is_foreground_fullscreen():
        return False
    pid = winutils.window_pid(winutils.user32.GetForegroundWindow())
    exe = winutils.process_exe(pid)
    if exe == _cache["exe"] and time.time() - _cache["t"] < 30:
        return _cache["game"]
    _cache.update(exe=exe, t=time.time(), game=is_game(exe))
    return _cache["game"]


def wake_paused() -> bool:
    if (getattr(config, "WAKE_PAUSE", "games") or "").lower() == "fullscreen":
        return winutils.is_foreground_fullscreen()
    return playing()
