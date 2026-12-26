"""Data for the dashboard's Home page, one-tap buttons and weekly recap. Runs in the supervisor, uses no AI.

Slow things (weather, the light) are answered from memory and refreshed in the background, and only while the page asks for them.
"""
import asyncio
import json
import re
import statistics
import threading
import time
import urllib.parse
import urllib.request
import uuid
from collections import Counter
from datetime import datetime

import activity
import config

BUTTONS = config.APPDATA_DIR / "quick_buttons.json"
RECAP = config.APPDATA_DIR / "recap.json"
_cache: dict = {}   # name -> {"at", "value", "busy"}
_lock = threading.Lock()


def _read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _setting(name: str, default=""):
    return (_read(config.SETTINGS_FILE, {}) or {}).get(name, getattr(config, "DEFAULTS", {}).get(name, default))


def _later(name: str, ttl: float, fn):
    """The last known value straight away; a fresh one is fetched in the background when it's older than ttl."""
    with _lock:
        c = _cache.setdefault(name, {"at": 0.0, "value": None, "busy": False})
        due = not c["busy"] and time.time() - c["at"] > ttl
        c["busy"] = c["busy"] or due

    def work():
        try:
            value, keep = fn(), time.time()
        except Exception as exc:
            print(f"[home] {name}: {str(exc)[:120]}")
            value, keep = c["value"], time.time() - ttl + 60  # try again in a minute
        with _lock:
            c.update(value=value, at=keep, busy=False)
    if due:
        threading.Thread(target=work, daemon=True, name=f"home-{name}").start()
    return c["value"]


# ---------------------------------------------------------------- weather
def _json(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DesktopAssistant/1.0"}), timeout=8) as r:
        return json.loads(r.read())


def _weather(city: str) -> dict:
    from briefing import WMO
    g = _json("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": city, "count": 1}))
    p = g["results"][0]
    w = _json("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": p["latitude"], "longitude": p["longitude"], "current": "temperature_2m,weather_code,is_day", "timezone": "auto", "forecast_days": 2,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max", "hourly": "temperature_2m,precipitation_probability"}))
    now, d, h = w["current"], w["daily"], w["hourly"]
    i = int(now["time"][11:13])
    return {"place": p["name"], "temp": round(now["temperature_2m"]), "sky": WMO.get(now["weather_code"], "mixed"), "code": now["weather_code"], "day": bool(now["is_day"]),
            "hi": round(d["temperature_2m_max"][0]), "lo": round(d["temperature_2m_min"][0]), "rain": d["precipitation_probability_max"][0] or 0,
            "hours": [{"h": int(h["time"][n][11:13]), "t": round(h["temperature_2m"][n]), "rain": h["precipitation_probability"][n] or 0} for n in range(i + 1, i + 14, 3)]}


def weather() -> dict | None:
    city = _setting("BRIEFING_CITY", "Your City") or "Your City"
    return _later(f"weather:{city}", 1800, lambda: _weather(city))


# ---------------------------------------------------------------- the light
def _light() -> dict:
    import govee_tools
    text = govee_tools.get_govee_status()
    if text.startswith("Couldn't"):
        raise RuntimeError(text)
    m = re.search(r"at (\d+)% brightness", text)
    return {"on": bool(re.search(r"\bis on\b", text)), "offline": "is offline" in text, "brightness": int(m.group(1)) if m else None, "text": text}


def light() -> dict | None:
    import govee_tools
    if not govee_tools.api_key():
        return {"missing": True}
    return _later("light", 300, _light)


def set_light(power: str = "", brightness: int = 0, color: str = "") -> dict:
    import govee_tools
    if power == "toggle":
        c = (_cache.get("light") or {}).get("value")
        power = "off" if (c or _light())["on"] else "on"
    msg = govee_tools.control_govee_light(power=power, brightness=max(0, min(100, int(brightness or 0))), color=str(color)[:30])
    ok = not msg.startswith(("Couldn't", "Tell me"))
    if ok:
        with _lock:
            c = _cache.setdefault("light", {"at": 0.0, "value": None, "busy": False})
            v = dict(c["value"] or {"brightness": None, "offline": False})
            v.update(on=power != "off", text=msg)
            if brightness:
                v["brightness"] = int(brightness)
            c.update(value=v, at=time.time() - 290)  # the bulb needs a few seconds; then look at what it really says
    return {"ok": ok, "message": msg, "light": (_cache.get("light") or {}).get("value")}


# ---------------------------------------------------------------- what's playing
_APPS = {"spotify": "Spotify", "chrome": "Chrome", "msedge": "Edge", "edge": "Edge", "firefox": "Firefox", "vlc": "VLC", "discord": "Discord", "brave": "Brave"}


async def _players():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
    m = await M.request_async()
    front, out = m.get_current_session(), []
    for s in m.get_sessions():
        out.append((int(s.get_playback_info().playback_status) == 4, bool(front) and s.source_app_user_model_id == front.source_app_user_model_id, s))
    return max(out, key=lambda x: x[:2], default=(False, False, None))


_cover: dict = {"key": "", "id": "", "src": ""}  # the song on now; only one is kept


def _trim(im, spotify: bool):
    """Spotify hands Windows its cover on a strip with its logo, browsers often one with black bars."""
    if spotify and im.width == im.height and im.width >= 250:
        k = im.width / 300
        return im.crop((round(33 * k), 0, round(267 * k), round(234 * k)))
    from PIL import ImageChops, Image
    box = ImageChops.difference(im, Image.new("RGB", im.size, im.getpixel((0, 0)))).convert("L").point(lambda v: 255 if v > 24 else 0).getbbox()
    im = im.crop(box) if box and (box[2] - box[0]) * (box[3] - box[1]) > 0.3 * im.width * im.height else im
    s = min(im.size)
    x, y = (im.width - s) // 2, (im.height - s) // 2
    return im.crop((x, y, x + s, y + s))


def _use_cover(key: str, data: bytes, spotify: bool = False) -> None:
    import base64
    import io
    import zlib
    src = ""
    if data:
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(data)).convert("RGB")
            im = _trim(im, spotify).resize((256, 256))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=86)
            src = "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
        except Exception as exc:
            print(f"[home] cover: {str(exc)[:100]}")
    _cover.update(key=key, id=f"{zlib.crc32((key + str(len(data))).encode('utf-8')):x}", src=src, at=time.time())


async def _thumbnail(p) -> bytes:
    if p.thumbnail is None:
        return b""
    from winrt.windows.storage.streams import DataReader
    s = await p.thumbnail.open_read_async()
    if not 0 < s.size < 6_000_000:
        return b""
    reader = DataReader(s.get_input_stream_at(0))
    await reader.load_async(s.size)
    out = bytearray(s.size)
    reader.read_bytes(out)
    return bytes(out)


def cover() -> dict:
    return {"id": _cover["id"], "src": _cover["src"]}


async def _playing():
    on, _, s = await _players()
    if s is None:
        return None
    p, app = await s.try_get_media_properties_async(), s.source_app_user_model_id.lower()
    t = s.get_timeline_properties()
    pos, end = t.position.total_seconds(), t.end_time.total_seconds()
    if on and t.last_updated_time.timestamp() > 1e9:
        pos += (time.time() - t.last_updated_time.timestamp()) * float(s.get_playback_info().playback_rate or 1)
    key = f"{app}|{p.title}|{p.artist}"
    if p.title and (_cover["key"] != key or not _cover["src"] and time.time() - _cover.get("at", 0) > 6):  # some players send the cover a little later
        try:
            data = await _thumbnail(p)
        except Exception as exc:
            print(f"[home] cover: {str(exc)[:100]}")
            data = b""
        _use_cover(key, data, "spotify" in app)
    return {"title": p.title, "artist": p.artist, "playing": on, "art": _cover["id"], "cover": bool(_cover["src"]), "app": next((v for k, v in _APPS.items() if k in app), "a media player"),
            "pos": round(max(0, min(pos, end)), 1), "end": round(end, 1)} if p.title else None


async def _control(what: str):
    _, _, s = await _players()
    if s is None:
        return False
    return bool(await {"play": s.try_play_async, "pause": s.try_pause_async, "next": s.try_skip_next_async, "previous": s.try_skip_previous_async}[what]())


def music() -> dict | None:
    try:
        return asyncio.run(asyncio.wait_for(_playing(), 3))
    except Exception:
        return None


def control(what: str) -> dict:
    if what not in ("play", "pause", "next", "previous"):
        return {"ok": False, "message": "unknown button"}
    try:
        ok = asyncio.run(asyncio.wait_for(_control(what), 4))
    except Exception as exc:
        print(f"[home] media: {str(exc)[:120]}")
        ok = False
    return {"ok": ok, "message": "" if ok else "The player didn't react."}


# ---------------------------------------------------------------- one-tap buttons
ICONS = ("game", "film", "light", "voice", "focus", "music", "web", "app", "message", "star")


def _mentions(words: list[str], about: str) -> list[str]:
    """Saved names, the ones you ask for most first."""
    said = " ".join(x for x in (str(h.get("heard", "")).lower() for h in activity.read(config.HISTORY_FILE, limit=1500)) if re.search(about, x))
    return sorted(words, key=lambda w: -said.count(w.lower()))


def suggestions() -> list[dict]:
    import discord_store
    import netflix_store
    import riot_store
    b = [{"kind": "say", "icon": "game", "label": f"Valorant: {n}", "text": f"open Valorant on {n}"} for n in _mentions(riot_store.names(), r"\bval")]
    b += [{"kind": "say", "icon": "film", "label": f"Netflix: {n}", "text": f"open Netflix on {n}"} for n in netflix_store.names()]
    b += [{"kind": "light", "icon": "light", "label": "Light on or off", "text": ""}]
    b += [{"kind": "say", "icon": "voice", "label": f"Join {n}", "text": f"join {n}"} for n in _mentions(discord_store.names(), r"\b(?:join|hop|connect)")]
    b += [{"kind": "focus", "icon": "focus", "label": "Focus for 30 min", "text": ""},
          {"kind": "say", "icon": "music", "label": "Play some music", "text": "play me some music"},
          {"kind": "say", "icon": "message", "label": "Read my messages", "text": "read my messages"},
          {"kind": "say", "icon": "star", "label": "Brief me", "text": "brief me"}]
    return b


def buttons() -> list[dict]:
    saved = _read(BUTTONS, None)
    if isinstance(saved, list):
        return saved
    out, seen = [], set()
    for b in suggestions():  # until you pick your own: one of each kind
        k = b["icon"]
        if k not in seen and k not in ("music", "star"):
            seen.add(k)
            out.append({**b, "id": k})
    return out


def save_buttons(items) -> dict:
    if items is None:
        BUTTONS.unlink(missing_ok=True)
        return {"ok": True, "message": "Back to the suggested buttons.", "buttons": buttons()}
    out = []
    for b in items if isinstance(items, list) else []:
        kind, label, text = b.get("kind"), str(b.get("label", "")).strip()[:32], str(b.get("text", "")).strip()[:200]
        if kind not in ("say", "light", "focus") or not label or kind == "say" and not text:
            return {"ok": False, "message": "A button needs a name and something to say."}
        out.append({"id": str(b.get("id") or uuid.uuid4().hex[:8])[:12], "kind": kind, "label": label, "text": text, "icon": b.get("icon") if b.get("icon") in ICONS else "star"})
    if len(out) > 12:
        return {"ok": False, "message": "Twelve buttons is the most that fits."}
    activity.write_json_atomic(BUTTONS, out)
    return {"ok": True, "message": "Saved.", "buttons": out}


def run_button(bid: str, command) -> dict:
    """command(text) gives him the sentence, exactly as if you had typed it."""
    b = next((x for x in buttons() if x["id"] == bid), None)
    if not b:
        return {"ok": False, "message": "That button isn't there any more."}
    if b["kind"] == "light":
        return set_light("toggle")
    if b["kind"] == "focus":
        import modes
        import planner
        return {"ok": True, "message": planner.focus_mode(0 if modes.focusing() else 30)}
    r = command(b["text"])
    return {"ok": bool(r.get("ok")), "message": r.get("reply") or r.get("message") or "Done."}


def home() -> dict:
    import modes
    until = modes.focus_until()
    return {"weather": weather(), "light": light(), "music": music(), "buttons": buttons(), "focus_until": until if until > time.time() else 0}


# ---------------------------------------------------------------- weekly recap
_VERB = re.compile(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?", re.I)


def recap(now: float | None = None, hist: list | None = None) -> dict:
    now = now or time.time()
    hist = activity.read(config.HISTORY_FILE, limit=6000) if hist is None else hist
    heard = [h for h in hist if h.get("heard") and h.get("outcome") not in ("no_speech", "not_owner")]
    week = [h for h in heard if now - 7 * 86400 < h.get("ts", 0) <= now]
    before = [h for h in heard if now - 14 * 86400 < h.get("ts", 0) <= now - 7 * 86400]

    def speed(rows):
        ms = [h["latency_ms"] for h in rows if h.get("outcome") == "done" and h.get("latency_ms")]
        return round(statistics.median(ms)) if len(ms) >= 8 else None  # fewer than that says nothing
    tools = Counter(t for h in week for t in set(h.get("tools") or []))
    asked = Counter()
    first = {}
    for h in week:
        k = re.sub(r"[^a-z0-9 ]", "", _VERB.sub("", h["heard"]).lower()).strip()
        if 2 <= len(k.split()) <= 8 and not re.match(r"(?:yes|yeah|no|ok|okay)\b", k):
            asked[k] += 1
            first.setdefault(k, h["heard"])
    days = Counter(datetime.fromtimestamp(h["ts"]).strftime("%A") for h in week)
    hours = Counter(datetime.fromtimestamp(h["ts"]).hour for h in week)
    fails = lambda rows: round(100 * sum(h.get("outcome") in ("error", "not_understood") for h in rows) / len(rows)) if len(rows) >= 8 else None
    by_day = [{"date": datetime.fromtimestamp(now - i * 86400).strftime("%Y-%m-%d"), "n": 0} for i in range(6, -1, -1)]
    for h in week:
        d = datetime.fromtimestamp(h["ts"]).strftime("%Y-%m-%d")
        for x in by_day:
            x["n"] += x["date"] == d
    saved = _read(RECAP, {})
    return {"count": len(week), "count_before": len(before), "speed": speed(week), "speed_before": speed(before),
            "instant": sum(h.get("brain") == "instant" for h in week), "fails": fails(week), "fails_before": fails(before),
            "tools": tools.most_common(6), "asked": [[first[k], n] for k, n in asked.most_common(5) if n > 1],
            "busiest_day": days.most_common(1)[0] if days else None, "busiest_hour": hours.most_common(1)[0] if hours else None, "days": by_day, "hours": [hours.get(h, 0) for h in range(24)],
            "funny": saved.get("best", []), "funny_at": saved.get("at", 0)}


def funny(ask) -> dict:
    """ask(items) = the running assistant picks them (one background AI request); kept for the week."""
    now = time.time()
    items = [{"reply": h["reply"], "tools": h.get("tools") or []} for h in activity.read(config.HISTORY_FILE, limit=2000)
             if now - h.get("ts", 0) < 7 * 86400 and h.get("outcome") == "done" and 6 <= len(str(h.get("reply", "")).split()) <= 45]
    r = ask(items)
    if r.get("ok") and r.get("best"):
        activity.write_json_atomic(RECAP, {"best": r["best"], "at": now})
    return r
