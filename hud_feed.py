"""What the HUD draws live: the steps of a turn, the sound of both voices, cards and alerts.

Jarvis writes, the dashboard reads, through a small block of shared memory: no file is written, nothing leaves the PC and it's gone when
both programs close. Sound is never stored, only how loud 16 bands of it were. The bands are worked out only while the HUD is on a screen.
Nothing here may ever break a turn, so every call swallows its own errors.
"""
import functools
import hashlib
import itertools
import json
import mmap
import re
import struct
import threading
import time
import urllib.parse

import config
import redact

SIZE = 96 * 1024
BANDS = 16
STEP = 1 / 30     # seconds between two pictures of his voice
_TAG = "Local\\AssistantHud-" + hashlib.sha1(str(config.APPDATA_DIR).encode()).hexdigest()[:12]  # tests with their own data folder get their own block
_lock = threading.RLock()
_mem = None
_live: dict = {}
_seen = {"t": 0.0, "on": False}


def _safe(fn):
    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as exc:
            print(f"[hud] {fn.__name__}: {str(exc)[:100]}")
            return None
    return run


def _block():
    global _mem
    if _mem is None:
        _mem = mmap.mmap(-1, SIZE, tagname=_TAG)
    return _mem


def _write() -> None:
    data = json.dumps(_live, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > SIZE - 8:
        _live.pop("voice", None)
        data = json.dumps(_live, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    m = _block()
    m[8:8 + len(data)] = data
    m[0:8] = struct.pack("<II", len(data), sum(data[::97]) & 0xFFFFFFFF)


_last: dict = {}


def read() -> dict:
    """For the dashboard. If Jarvis is writing at this very moment, the previous picture."""
    global _last
    try:
        m = _block()
        n, check = struct.unpack("<II", m[0:8])
        if 0 < n <= SIZE - 8:
            data = m[8:8 + n]
            if sum(data[::97]) & 0xFFFFFFFF == check:
                _last = json.loads(data)
    except (OSError, ValueError):
        pass
    return _last


def showing() -> bool:
    """Is the HUD on a screen? Looked up at most every 2 s."""
    if time.time() - _seen["t"] > 2:
        _seen["t"] = time.time()
        try:
            import winutils
            _seen["on"] = winutils.hud_showing()
        except Exception:
            _seen["on"] = False
    return _seen["on"]


# ------------------------------------------------------------------ the steps of a turn
NAMES = {"search_web": "Searching the web", "reply_in_chat": "Reading the chat", "do_on_screen": "Working on screen", "read_screen": "Looking at the screen",
         "read_entire_page": "Reading the page", "control_govee_light": "Setting the light", "get_weather": "Checking the weather", "play_spotify": "Finding the song",
         "play_music": "Choosing music", "ask_claude": "Asking Claude", "use_connection": "Using a connection", "make_document": "Writing the document",
         "show_on_hud": "Putting it on the HUD", "show_where": "Finding it on your screen", "walk_me_through": "Working out the next step",
         "explain_here": "Looking at what you point at", "check_my_work": "Checking your work twice", "ask_dropped_file": "Reading your file", "left_off": "Looking back"}


@_safe
def turn(heard: str) -> None:
    """A new request: its steps start here."""
    with _lock:
        now = time.time()
        _live["turn"] = {"id": round(now, 2), "t": now, "end": 0, "ok": True, "steps": [{"k": "heard", "label": redact.clean(" ".join(str(heard).split()))[:80], "t": now, "end": now}]}
        _live.pop("mic", None)
        _write()


class step:
    """with hud_feed.step("ai", "Gemini"): ...   One dot in the chain; lit until the block ends."""

    def __init__(self, kind: str, name: str):
        self.item = {"k": kind, "n": name, "label": NAMES.get(name) or str(name).replace("_", " ").capitalize()[:40], "t": time.time(), "end": 0}

    @_safe
    def _put(self, end: bool) -> None:
        with _lock:
            t = _live.get("turn")
            if not t or t["end"]:
                return  # something running in the background, not part of a request
            if end:
                self.item["end"] = time.time()
            elif len(t["steps"]) < 24:
                t["steps"].append(self.item)
            _write()

    def __enter__(self):
        self._put(False)
        return self

    def __exit__(self, kind, *rest):
        if kind is not None:
            self.item["bad"] = True
        self._put(True)
        return False


@_safe
def done(ok: bool = True) -> None:
    with _lock:
        t = _live.get("turn")
        if t and not t["end"]:
            t.update(end=time.time(), ok=bool(ok))
            _write()


# ------------------------------------------------------------------ the two voices
def bands(samples, rate: int, floor: float = 0.0):
    """How strong 16 bands from 90 Hz to 6 kHz are, each 0-15. samples: floats between -1 and 1."""
    import numpy as np
    n = len(samples)
    spec = np.abs(np.fft.rfft(samples * np.hanning(n))) / n
    edges = np.geomspace(90, min(6000, rate / 2), BANDS + 1) * n / rate
    out = []
    for i in range(BANDS):
        a = int(edges[i])
        v = float(spec[a:max(a + 1, int(np.ceil(edges[i + 1])))].max()) * (1 + i * 0.55)  # high sounds carry less energy
        out.append(max(0, min(15, int(round(15 * max(0.0, (20 * np.log10(v + 1e-7) + 72 - floor) / 46))))))
    return out


def _hex(v) -> str:
    return "".join("0123456789abcdef"[x] for x in v)


def mic(chunk) -> None:
    """One block of you talking (int16, 16 kHz)."""
    if showing():
        _mic(chunk)


@_safe
def _mic(chunk) -> None:
    import numpy as np
    x = np.asarray(chunk).reshape(-1).astype(np.float32) / 32768
    with _lock:
        _live.pop("voice", None)
        _live["mic"] = {"t": round(time.time(), 3), "b": _hex(bands(x, config.SAMPLE_RATE, 4))}
        _write()


def picture(data: bytes) -> str:
    """His whole sentence as bands, STEP seconds apart: 16 characters a picture."""
    import io

    import av
    import numpy as np
    parts = []
    with av.open(io.BytesIO(data)) as box:
        to = av.AudioResampler(format="flt", layout="mono", rate=16000)
        for frame in box.decode(audio=0):
            parts += [f.to_ndarray().reshape(-1) for f in to.resample(frame)]
    x = np.concatenate(parts) if parts else np.zeros(1, np.float32)
    hop, size = int(16000 * STEP), 1024
    x = np.concatenate([x, np.zeros(size, np.float32)])
    return "".join(_hex(bands(x[i:i + size], 16000, 13)) for i in range(0, min(len(x) - size, 16000 * 60), hop))


def voice(path: str) -> None:
    """He starts saying this sound file now. The picture is made on the side, so he isn't held up."""
    began = time.time()
    if not showing():
        return
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return

    @_safe
    def work():
        env = picture(data)
        with _lock:
            _live.pop("mic", None)
            _live["voice"] = {"id": round(began, 2), "t": began, "step": STEP, "env": env}
            _write()
    threading.Thread(target=work, daemon=True, name="hud-voice").start()


# ------------------------------------------------------------------ cards and alerts
_TIMES = {"set_timer", "set_alarm", "set_reminder", "add_event", "whats_planned", "remember_birthday", "when_is_birthday"}
_CARDS = {"get_weather": "weather", "control_govee_light": "light", "search_web": "web", "play_spotify": "music", "play_music": "music", "identify_song": "music",
          "play_youtube": "music", "check_calendar": "plan", "read_messages": "message", "read_messages_from": "message", "read_whatsapp": "message",
          "find_places": "place", "check_email": "message", "pc_status": "pc", **{n: "plan" for n in _TIMES}}


@_safe
def card(kind: str, title: str, body: str = "") -> None:
    with _lock:
        now = time.time()
        body = re.sub(r"\s+", " ", re.sub(r"https?://\S+|\[\d+\]|[*_#`]+", "", str(body or ""))).strip()
        _live["cards"] = [c for c in _live.get("cards", []) if now - c["t"] < 20 and c["title"] != title][-2:] + \
            [{"id": round(now, 3), "t": now, "kind": kind, "title": redact.clean(str(title))[:60], "body": redact.clean(body)[:260]}]
        _write()


@_safe
def tool_done(name: str, args: dict, result: str) -> None:
    """A card for the results worth seeing."""
    kind = _CARDS.get(name)
    if not kind or re.match(r"(?:Couldn't|Could not|I couldn't|Error|Cancelled|Not sent|Nothing|Tell me|I need)", result or ""):
        return
    first = next((str(v) for v in args.values() if isinstance(v, str) and v.strip()), "")
    title = {"weather": "Weather", "light": "Light", "web": first or "From the web", "music": first or "Music", "plan": "Your plans", "message": first or "Messages",
             "place": first or "Places nearby", "pc": "This PC"}[kind]
    card(kind, title[:1].upper() + title[1:], str(result).split("Tell the user")[0])


@_safe
def alert(kind: str, text: str, seconds: float = 14) -> None:
    """Something is going off right now (a timer, an alarm)."""
    with _lock:
        now = time.time()
        _live["alert"] = {"kind": kind, "text": str(text)[:90], "t": now, "until": now + seconds}
        _write()


_count = itertools.count(1)


@_safe
def source(url: str) -> None:
    """A website he has just read. Only its name goes on the HUD, never the address or what was searched."""
    name = (urllib.parse.urlparse(url).netloc if "//" in url else url).split("@")[-1].split(":")[0].lower().removeprefix("www.").strip()[:32]
    if not name:
        return
    with _lock:
        now = time.time()
        old = [s for s in _live.get("sources", []) if now - s["t"] < 8]
        if any(s["name"] == name and now - s["t"] < 1.5 for s in old):
            return
        _live["sources"] = old[-23:] + [{"id": f"{now:.0f}-{next(_count)}", "t": now, "name": name}]
        _write()


@_safe
def view(kind: str) -> None:
    """Open this panel on the HUD; "" closes the one that's open."""
    with _lock:
        now = time.time()
        _live["view"] = {"id": round(now, 3), "t": now, "kind": kind}
        _write()


def view_open() -> bool:
    """Did he put a panel up a moment ago?"""
    v = _live.get("view") or {}
    return bool(v.get("kind")) and time.time() - v["t"] < 40


def for_page(known_voice: str = "") -> dict:
    """The dashboard's answer to the page: only what still matters, and his voice only once."""
    now, d = time.time(), read()
    out = {}
    t = d.get("turn")
    if t and (not t["end"] and now - t["t"] < 180 or now - t["end"] < 9):
        out["turn"] = t
    m = d.get("mic")
    if m and now - m["t"] < 0.6:
        out["mic"] = m
    v = d.get("voice")
    if v and now - v["t"] < len(v["env"]) / BANDS * v["step"] + 0.5:
        out["voice"] = {"id": v["id"], "t": v["t"]} if str(v["id"]) == known_voice else v
    cards = [c for c in d.get("cards", []) if now - c["t"] < 14]
    if cards:
        out["cards"] = cards
    new = [s for s in d.get("sources", []) if now - s["t"] < 5]
    if new:
        out["sources"] = new
    w = d.get("view")
    if w and now - w["t"] < 9:  # long enough for the window to come up first
        out["view"] = {"id": w["id"], "kind": w["kind"]}
    a = d.get("alert")
    if a and now < a["until"]:
        out["alert"] = a
    return out


# ------------------------------------------------------------------ is the PC online?
def internet() -> bool:
    """Windows' own opinion; nothing is sent."""
    import ctypes

    class Hint(ctypes.Structure):
        _fields_ = [("level", ctypes.c_int), ("cost", ctypes.c_int), ("a", ctypes.c_ubyte), ("b", ctypes.c_ubyte), ("c", ctypes.c_ubyte)]
    h = Hint()
    try:
        return ctypes.windll.iphlpapi.GetNetworkConnectivityHint(ctypes.byref(h)) != 0 or h.level not in (1, 2)
    except Exception:
        return True
