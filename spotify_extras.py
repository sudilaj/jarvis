"""Spotify Jam (start one + send the invite link) and "what's this song?".

Jam: Spotify's Web API can't start Jams, so this works the desktop app through UI Automation:
  a Jam already running -> Invite; else right-click the song in the player bar -> "Start a Jam";
  else the "Connect to a device" picker -> "Start a Jam"; then Invite (Spotify copies the link) and read the clipboard.
  If Spotify moved things, the on-screen agent is asked to do it. Needs Spotify Premium.
Song ID: Spotify's window title first, then a YouTube tab title, then ~8 s of what the PC is playing (WASAPI loopback,
  SoundCard) sent to Shazam (shazamio).
"""
import re
import time

import winutils

LINK_RX = re.compile(r"https?://\S*spotify\S*", re.I)
START_RX = re.compile(r"^start (?:a )?jam\b", re.I)
INVITE_RX = re.compile(r"^invite(?: friends| people| others)?\b", re.I)
COPY_RX = re.compile(r"^copy(?: jam| invite)? link\b", re.I)


def _spotify_hwnd(open_if_needed=True):
    import os
    from system_tools import _spotify_window
    w = _spotify_window()
    if w or not open_if_needed:
        return w["hwnd"] if w else None
    os.startfile("spotify:")
    for _ in range(40):
        time.sleep(0.5)
        w = _spotify_window()
        if w:
            time.sleep(2.0)
            return w["hwnd"]
    return None


def _elements(hwnd):
    import uiautomation as auto
    out = []
    root = auto.ControlFromHandle(hwnd)
    deadline = time.time() + 2.0
    for c, _d in auto.WalkControl(root, maxDepth=35):
        if time.time() > deadline:
            break
        try:
            n = (c.Name or "").strip()
            if n:
                out.append((c.ControlTypeName, n, c.BoundingRectangle, c))
        except Exception:
            continue
    return out


def _find(hwnd, rx, kinds=("ButtonControl", "MenuItemControl", "HyperlinkControl", "ListItemControl"), wait=0.0):
    end = time.time() + wait
    while True:
        hits = [e for e in _elements(hwnd) if e[0] in kinds and rx.search(e[1]) and e[2].width() > 0]
        if hits or time.time() >= end:
            return min(hits, key=lambda e: (e[2].top, e[2].left)) if hits else None
        time.sleep(0.35)


def _click(hwnd, e, right=False):
    winutils.focus_window(hwnd)
    time.sleep(0.15)
    (e[3].RightClick if right else e[3].Click)(simulateMove=False)


def _esc():
    import uiautomation as auto
    import turnctl
    with turnctl.own_esc():
        auto.SendKeys("{Esc}")
    time.sleep(0.2)


def _start(hwnd) -> bool:
    b = _find(hwnd, START_RX, kinds=("ButtonControl",))
    if b:
        _click(hwnd, b)
        return True
    l, t, r, btm = winutils.window_rect(hwnd)
    bar_top = btm - int((btm - t) * 0.16)

    def song_in_bar():
        c = [e for e in _elements(hwnd) if e[0] in ("HyperlinkControl", "TextControl") and e[2].top >= bar_top
             and e[2].left < l + (r - l) * 0.4 and len(e[1]) > 1
             and not re.search(r"^(?:now playing|connect|like|add to|save|hide|show|\d+:\d+)", e[1], re.I)]
        return min(c, key=lambda e: (e[2].top, e[2].left)) if c else None

    for label, opener in (("the song in the player bar", lambda: song_in_bar()),
                          ("the device picker", lambda: _find(hwnd, re.compile(r"connect to a device|devices? available|^connect$", re.I),
                                                              kinds=("ButtonControl",)))):
        e = opener()
        if not e:
            continue
        _click(hwnd, e, right=label.startswith("the song"))
        item = _find(hwnd, START_RX, wait=1.8)
        if item:
            print(f"[jam] starting via {label}")
            _click(hwnd, item)
            return True
        _esc()
    return False


def _invite_link(hwnd, wait=6.0):
    import uiautomation as auto
    inv = _find(hwnd, INVITE_RX, kinds=("ButtonControl",), wait=wait)
    if not inv:
        return None
    auto.SetClipboardText("")
    _click(hwnd, inv)
    for _ in range(10):
        time.sleep(0.4)
        m = LINK_RX.search(auto.GetClipboardText() or "")
        if m:
            return m.group(0)
        cp = _find(hwnd, COPY_RX, kinds=("ButtonControl", "MenuItemControl"))
        if cp:
            _click(hwnd, cp)
    return None


def make_jam() -> str:
    """Start (or reuse) a Jam and return the invite link. Raises RuntimeError with a sentence to say."""
    import uiautomation as auto
    try:
        import spotify_api
        if spotify_api.connected() and not spotify_api.now_playing():
            spotify_api.play()  # a Jam starts from the current song
            time.sleep(1.0)
    except Exception:
        pass
    hwnd = _spotify_hwnd()
    if not hwnd:
        raise RuntimeError("Spotify didn't open.")
    with auto.UIAutomationInitializerInThread():
        winutils.focus_window(hwnd)
        time.sleep(0.4)
        link = _invite_link(hwnd, wait=0.5)
        if not link and _start(hwnd):
            link = _invite_link(hwnd, wait=6.0)
        if not link:
            print("[jam] fixed paths failed; asking the on-screen agent")
            auto.SetClipboardText("")
            import agent
            agent.do_on_screen("in the Spotify app, start a Jam (right-click the playing song and choose Start a Jam), "
                               "then press Invite to copy the Jam link", "spotify")
            m = LINK_RX.search(auto.GetClipboardText() or "")
            link = m.group(0) if m else None
    if not link:
        raise RuntimeError("I couldn't start a Jam. Is a song playing, and are you on Premium?")
    print(f"[jam] link {link}")
    return link


def start_spotify_jam(send_to: str = "", app: str = "discord") -> str:
    """Start a Spotify Jam (listening party), copy its invite link, and optionally send it to friends.

    Args:
        send_to: Who to send the link to, e.g. "Friend3" or "Friend1 and Friend5" (empty = just copy the link).
        app: "discord" (default) or "whatsapp".
    """
    try:
        link = make_jam()
    except RuntimeError as exc:
        return str(exc)
    people = [p.strip() for p in re.split(r",|\band\b|&", send_to or "") if p.strip()]
    if not people:
        return "Jam started and the invite link is copied, Sir."
    import tools
    import turnctl
    sent, failed = [], []
    for p in people:
        msg = f"Join my Spotify Jam: {link}"
        turnctl.PREAPPROVED["text"] = msg if not app.lower().startswith("whats") else link  # you asked to send it
        try:
            if app.lower().startswith("whats"):
                res = tools.TOOL_MAP["do_on_screen"](f"send a message to {p} on WhatsApp saying {link}", "whatsapp")
            else:
                res = tools.TOOL_MAP["send_discord_message"](p, msg)
        finally:
            turnctl.PREAPPROVED["text"] = ""
        (failed if re.search(r"couldn't|could not|cancel|not sent|error", res, re.I) else sent).append(p)
    out = "Jam started"
    if sent:
        out += f" and sent to {', '.join(sent)}"
    if failed:
        out += f". I didn't send it to {', '.join(failed)}"
    return out + ". The link is on your clipboard too, Sir."


# ---------------------------------------------------------------- what's this song

def _loopback(seconds: float = 8.0, rate: int = 44100):
    import numpy as np
    import soundcard as sc
    spk = sc.default_speaker()
    mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
    chunks, got, end = [], 0, time.time() + seconds + 4
    with mic.recorder(samplerate=rate, channels=2) as rec:  # 2 channels: mono WASAPI loopback gives garbage
        while got < seconds * rate and time.time() < end:
            d = rec.record(numframes=rate // 4)
            chunks.append(d.mean(axis=1))
            got += len(d)
    return np.concatenate(chunks).astype("float32") if chunks else None


def _wav(audio, rate=44100) -> bytes:
    import io
    import wave
    import numpy as np
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _shazam(wav: bytes):
    import asyncio
    from shazamio import Shazam

    async def go():
        return await Shazam().recognize(wav)
    out = asyncio.run(go())
    track = (out or {}).get("track") or {}
    title = str(track.get("title") or "").strip()
    return (title, str(track.get("subtitle") or "").strip()) if title else None


def identify_song() -> str:
    """Name the song that's playing right now ("what's this song", "who sings this", "shazam this")."""
    from system_tools import _SPOTIFY_IDLE_TITLES, _spotify_title_to_words, _spotify_window
    w = _spotify_window()
    t = winutils.window_title(w["hwnd"]) if w else ""
    if t and t.lower() not in _SPOTIFY_IDLE_TITLES and " - " in t:
        return f"That's {_spotify_title_to_words(t)}, Sir."
    fg = winutils.user32.GetForegroundWindow()
    for win in sorted(winutils.list_top_windows(), key=lambda x: x["hwnd"] != fg):
        m = re.match(r"^(?:\(\d+\)\s*)?(?P<v>.+?)\s+[-–—]\s+YouTube(?:\s+[-–—].*)?$", win["title"])
        if m and "YouTube Music" not in win["title"]:
            v = re.sub(r"\s*[\(\[][^\)\]]*(?:official|video|lyrics?|audio|visualizer)[^\)\]]*[\)\]]", "", m.group("v"), flags=re.I)
            mm = re.match(r"^(?P<a>[^-–—|]{1,60}?)\s+[-–—]\s+(?P<s>.+)$", v)
            if mm:
                return f"Going by the YouTube video, that's {mm.group('s').strip()} by {mm.group('a').strip()}, Sir."
            break  # a YouTube video without "Artist - Song": listen instead
    try:
        audio = _loopback(8.0)
    except Exception as exc:
        return f"I couldn't listen to what's playing ({exc}), Sir."
    import numpy as np
    if audio is None or float(np.sqrt(np.mean(audio ** 2))) < 0.003:
        return "Nothing seems to be playing, Sir."
    try:
        found = _shazam(_wav(audio))
    except Exception as exc:
        return f"Shazam didn't answer ({exc}), Sir."
    if not found:
        return "I listened, but I couldn't place that one, Sir."
    return f"That's {found[0]}" + (f" by {found[1]}" if found[1] else "") + ", Sir."
