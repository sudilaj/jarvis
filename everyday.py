"""Small everyday things: the PC's exact volume, "play me some music", places to eat, and what is slowing the PC down.

- Volume: Windows' own volume for the speakers in use, set to an exact number.
- Music: your liked songs or one of your own playlists, whichever you tend to keep playing at this time of day.
- Places: OpenStreetMap (free, no key). Only the kind of place and the town are sent. It has no ratings, and hours only where someone wrote them down.
"""
import json
import random
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime

import config

C = config.USER_CALLSIGN
MUSIC = config.APPDATA_DIR / "music_taste.json"
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?:just\s+)?"
_E = r"(?:\s+(?:please|for\s+me|thanks|jarvis|now))*[.!?]*$"


# ---------------------------------------------------------------- volume
def _endpoint():
    """Windows' master volume control for the default speakers."""
    import ctypes
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
    from ctypes import POINTER, c_float, c_int, c_uint, c_void_p
    import system_tools
    try:
        comtypes.CoInitialize()
    except OSError:
        pass

    class IAudioEndpointVolume(IUnknown):
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [
            COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], c_void_p, "n")),
            COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], c_void_p, "n")),
            COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(c_uint), "n")),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], c_float, "db"), (["in"], c_void_p, "ctx")),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float, "v"), (["in"], c_void_p, "ctx")),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float), "db")),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float), "v")),
            COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], c_uint, "c"), (["in"], c_float, "db"), (["in"], c_void_p, "ctx")),
            COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], c_uint, "c"), (["in"], c_float, "v"), (["in"], c_void_p, "ctx")),
            COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], c_uint, "c"), (["out"], POINTER(c_float), "db")),
            COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], c_uint, "c"), (["out"], POINTER(c_float), "v")),
            COMMETHOD([], HRESULT, "SetMute", (["in"], c_int, "m"), (["in"], c_void_p, "ctx")),
            COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(c_int), "m")),
        ]
    _, _, _, IMMDeviceEnumerator, _ = system_tools._audio_com()
    enum = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), IMMDeviceEnumerator, comtypes.CLSCTX_ALL)
    dev = enum.GetDefaultAudioEndpoint(0, 1)
    return ctypes.cast(dev.Activate(ctypes.byref(IAudioEndpointVolume._iid_), comtypes.CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))


def set_volume(percent: int = -1, change: str = "") -> str:
    """Set the PC's own volume (everything, not one app): "volume 50", "increase the volume to 80", "turn it down a bit", "mute".

    Args:
        percent: 0-100 to set exactly, or -1 when using change.
        change: "up", "down", "mute" or "unmute" when no exact number was given.
    """
    v = _endpoint()
    cur = round(v.GetMasterVolumeLevelScalar() * 100)
    ch = (change or "").lower()
    if percent < 0 and ch in ("mute", "unmute"):
        v.SetMute(1 if ch == "mute" else 0, None)
        return "Muted." if ch == "mute" else f"Sound's back on, at {cur} percent."
    if percent < 0:
        if ch not in ("up", "down"):
            return f"The volume is at {cur} percent."
        percent = cur + (10 if ch == "up" else -10)
    percent = max(0, min(100, int(percent)))
    v.SetMasterVolumeLevelScalar(percent / 100.0, None)
    if percent and v.GetMute():
        v.SetMute(0, None)
    return f"Volume {round(v.GetMasterVolumeLevelScalar() * 100)} percent."


# ---------------------------------------------------------------- "play me some music"
def _bucket(now: datetime | None = None) -> str:
    n = now or datetime.now()
    return ("weekend " if n.weekday() >= 5 else "") + ("morning" if 5 <= n.hour < 12 else "afternoon" if n.hour < 18 and n.hour >= 12 else "evening" if 18 <= n.hour < 23 else "night")


def _taste() -> dict:
    try:
        return json.loads(MUSIC.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"score": {}, "last": {}}


def _save_taste(d: dict) -> None:
    import activity
    activity.write_json_atomic(MUSIC, d)


def _judge_last(d: dict, changed: bool) -> None:
    """The last pick was changed within 3 minutes = it didn't fit; still on after 10 = it did."""
    last = d.get("last") or {}
    age = time.time() - last.get("t", 0)
    if not last or last.get("judged"):
        return
    s = d["score"].setdefault(last["bucket"], {})
    if changed and age < 180:
        s[last["uri"]] = max(-5, s.get(last["uri"], 0) - 1)
    elif age > 600:
        s[last["uri"]] = min(5, s.get(last["uri"], 0) + 1)
    else:
        return
    last["judged"] = True


def pick_music(options: list[dict], d: dict, bucket: str, avoid: str = "", rnd=random.random) -> dict:
    """The option kept most often at this time of day; now and then another one, so it doesn't always play the same."""
    s = d["score"].get(bucket, {})
    left = [o for o in options if o["uri"] != avoid and s.get(o["uri"], 0) > -2] or [o for o in options if o["uri"] != avoid] or options
    return max(left, key=lambda o: s.get(o["uri"], 0) + (0.5 if o["uri"] == "liked" else 0) + rnd() * 1.2)


def play_music(something_else: bool = False) -> str:
    """Just play music when the user names nothing: "play me some music", "put something on", "play something on Spotify".

    Args:
        something_else: True when they don't like what is on and want another pick.
    """
    import spotify_api as sp
    if not sp.connected():
        import system_tools
        return system_tools.play_spotify("liked songs")
    d, b = _taste(), _bucket()
    last = d.get("last") or {}
    recent = time.time() - last.get("t", 0) < 3 * 3600
    _judge_last(d, changed=something_else or recent)
    options = [{"uri": "liked", "name": "your liked songs"}]
    try:
        for p in (sp._call("GET", "/me/playlists", params={"limit": 50}) or {}).get("items") or []:
            if p and p.get("uri") and ((p.get("tracks") or p.get("items") or {}).get("total", 1) or 0) >= 5:
                options.append({"uri": p["uri"], "name": f"your {p['name']} playlist"})
    except sp.SpotifyError as exc:
        print(f"[music] playlists: {exc}")
    for _ in range(3):
        o = pick_music(options, d, b, last.get("uri", "") if something_else or recent else "")
        try:
            if o["uri"] == "liked":
                sp.play_liked()
            else:
                dev = sp._device()
                if dev:
                    try:
                        sp._call("PUT", "/me/player/shuffle", params={"state": "true", "device_id": dev})
                    except sp.SpotifyError:
                        pass
                sp.play({"context_uri": o["uri"]})
            break
        except sp.SpotifyError as exc:
            options = [x for x in options if x is not o]
            if not options or "Premium" in str(exc) or "find Spotify" in str(exc):
                return f"{str(exc).rstrip('.')}."
    else:
        return "Spotify wouldn't play any of them."
    d["last"] = {"uri": o["uri"], "bucket": b, "t": time.time()}
    _save_taste(d)
    return f"Playing {o['name']}."


# ---------------------------------------------------------------- places
_KINDS = [(r"coffee|caf[eé]|cafes", "amenity", "cafe", "cafes"), (r"\bbars?\b|pub|drinks", "amenity", "bar|pub", "bars"),
          (r"pharmac|chemist|medicine", "amenity", "pharmacy", "pharmacies"), (r"\batms?\b|cash machine", "amenity", "atm", "cash machines"),
          (r"petrol|fuel|gas station", "amenity", "fuel", "petrol stations"), (r"hospital|clinic", "amenity", "hospital|clinic", "hospitals"),
          (r"supermarket|grocer", "shop", "supermarket|convenience", "supermarkets"), (r"\bgyms?\b", "leisure", "fitness_centre", "gyms"),
          (r"cinema|movie", "amenity", "cinema", "cinemas"), (r"", "amenity", "restaurant|fast_food|cafe", "places to eat")]
_FOODS = ("pizza", "burger", "indian", "chinese", "sushi", "japanese", "italian", "thai", "korean", "mexican", "chicken", "seafood", "vegetarian", "vegan", "kebab", "noodle",
          "sri lankan", "breakfast", "dessert", "ice cream", "steak", "arab", "biryani", "rice")
_UA = {"User-Agent": "desktop-assistant/1.0"}
_DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]


def _get(url: str, data: bytes | None = None, timeout: float = 9):
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, data=data, headers=_UA), timeout=timeout).read())


def open_now(hours: str, now: datetime | None = None):
    """True / False from OpenStreetMap opening hours, None when they can't be read with certainty."""
    now = now or datetime.now()
    h = (hours or "").strip()
    if not h:
        return None
    if h.replace(" ", "") == "24/7":
        return True
    mins, state = now.hour * 60 + now.minute, None
    for rule in re.split(r"\s*;\s*", h):
        if not rule:
            continue
        m = re.fullmatch(r"(?:((?:Mo|Tu|We|Th|Fr|Sa|Su)(?:\s*[-,]\s*(?:Mo|Tu|We|Th|Fr|Sa|Su))*)\s+)?((?:\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}(?:\s*,\s*)?)+|off|closed)", rule.strip())
        if not m:
            return None
        days = set(range(7))
        if m.group(1):
            days = set()
            for part in re.split(r"\s*,\s*", m.group(1)):
                a, _, b = [x.strip() for x in part.partition("-")]
                i, j = _DAYS.index(a), _DAYS.index(b or a)
                days |= {(i + k) % 7 for k in range((j - i) % 7 + 1)}
        spans = [(int(a) * 60 + int(b), int(c) * 60 + int(d)) for a, b, c, d in re.findall(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", m.group(2))]
        if any(b < a for a, b in spans[:-1]):
            return None  # "12:00-2:30, 18:00-22:00": someone meant 14:30, so don't trust it
        if now.weekday() in days:
            state = any(a <= mins < b if b > a else mins >= a for a, b in spans)
        if (now.weekday() - 1) % 7 in days and any(b <= a and mins < b for a, b in spans):
            return True  # still open from last night
    return state


def _km(a, b, c, d) -> float:
    from math import asin, cos, radians, sin, sqrt
    a, b, c, d = map(radians, (a, b, c, d))
    return 12742 * asin(sqrt(sin((c - a) / 2) ** 2 + cos(a) * cos(c) * sin((d - b) / 2) ** 2))


def _overpass(tag, val, lat, lon) -> list[dict]:
    q = f'[out:json][timeout:6];(nwr["{tag}"~"^({val})$"]["name"](around:3000,{lat:.3f},{lon:.3f}););out center tags 300;'
    els = _get("https://overpass-api.de/api/interpreter", urllib.parse.urlencode({"data": q}).encode(), 7)["elements"]
    return [{"lat": e.get("lat") or e["center"]["lat"], "lon": e.get("lon") or e["center"]["lon"], **e["tags"]} for e in els if e.get("lat") or e.get("center")]


def _osm(**q) -> list[dict]:
    return _get("https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({"format": "jsonv2", "extratags": 1, **q}))


def _where_is(town: str) -> tuple[float, float] | None:
    r = _osm(q=town, limit=1)
    return (float(r[0]["lat"]), float(r[0]["lon"])) if r else None


def _nominatim(tag, val, town, lat=0.0, lon=0.0) -> list[dict]:
    out = []
    for i, v in enumerate(val.split("|")[:3]):
        time.sleep(1.1 if i else 0.6)  # their rule: one request a second
        out += [{"lat": float(x["lat"]), "lon": float(x["lon"]), "name": x.get("name", ""), **(x.get("extratags") or {})}
                for x in _osm(q=v.replace("_", " "), limit=40, bounded=1, viewbox=f"{lon - .035},{lat + .035},{lon + .035},{lat - .035}") if x.get("name")]
    if not out:  # nothing within about 4 km: anywhere the map calls that town
        time.sleep(1.1)
        v = val.split("|")[0].replace("_", " ")
        out = [{"lat": float(x["lat"]), "lon": float(x["lon"]), "name": x.get("name", ""), **(x.get("extratags") or {})} for x in _osm(q=f"{v} in {town}", limit=30) if x.get("name")]
    return out


def _search(tag: str, val: str, lat: float, lon: float, town: str) -> list[dict]:
    """Both free sources at once: the fuller one if it answers, else the other. The first is often busy."""
    from concurrent.futures import ThreadPoolExecutor
    ex = ThreadPoolExecutor(2)
    jobs = [ex.submit(_overpass, tag, val, lat, lon), ex.submit(_nominatim, tag, val, town, lat, lon)]
    ex.shutdown(wait=False)
    errors = []
    for j in jobs:
        try:
            r = j.result(timeout=12)
            if r:
                return r
        except Exception as exc:
            errors.append(str(exc)[:60])
    if len(errors) == 2:
        raise RuntimeError("; ".join(errors))
    return []


def find_places(what: str, near: str = "") -> str:
    """Find real places nearby: somewhere to eat, a cafe, pharmacy, cash machine, petrol, supermarket, cinema.

    Args:
        what: What they want, e.g. "places to eat", "pizza", "pharmacy".
        near: Town or area if they said one. Empty = their own town from Settings.
    """
    town = near.strip() or getattr(config, "BRIEFING_CITY", "Your City")
    try:
        g = _where_is(town)
        if not g:
            return f"I couldn't find {town} on the map."
        lat, lon = g
        _, tag, val, label = next(k for k in _KINDS if re.search(k[0], what, re.I))
        found = _search(tag, val, lat, lon, town)
    except Exception as exc:
        print(f"[places] {str(exc)[:120]}")
        return "The map service isn't answering right now. Try again in a minute."
    food = next((f for f in _FOODS if f in what.lower()), "")
    if food:
        k = food.replace(" ", "_")
        found = [p for p in found if k in (p.get("cuisine", "") + " " + p["name"]).lower().replace(" ", "_")]
        label = f"{food} places"
    seen, good = set(), []
    for p in found:
        n = p["name"].strip()
        if n.lower() in seen:
            continue
        seen.add(n.lower())
        p["open"], p["km"] = open_now(p.get("opening_hours", "")), _km(lat, lon, p["lat"], p["lon"])
        if p["open"] is not False:
            good.append(p)
    if not good:
        return f"I couldn't find any {label} {'open ' if found else ''}near {town} on the map."
    good.sort(key=lambda p: (p["open"] is not True, p["km"]))
    say = []
    for p in good[:4]:
        kind = (p.get("cuisine") or "").split(";")[0].replace("_", " ")
        bits = [x for x in (kind if kind and label in ("places to eat",) else "", "open now" if p["open"] else "", f"{p['km']:.1f} km from the centre") if x]
        say.append(f"{p['name']} ({', '.join(bits)})")
    note = "" if all(p["open"] for p in good[:4]) else " I don't know the opening hours of the others, so check first." if any(p["open"] for p in good[:4]) else " The map doesn't list their opening hours, so check first."
    return f"Some {label} in {town}: " + "; ".join(say) + "." + note


# ---------------------------------------------------------------- "why is my laptop slow?"
def whats_slowing_me_down() -> str:
    """Why the PC feels slow or loud: the programs using the most processor and memory right now, and how full memory and the disk are."""
    import os
    import shutil
    import system_tools
    raw = system_tools._ps("$c=(Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors; $o=Get-CimInstance Win32_OperatingSystem; "
                           "$p=Get-CimInstance Win32_PerfFormattedData_PerfProc_Process | ? {$_.IDProcess -gt 4} | % {[pscustomobject]@{n=$_.Name;id=$_.IDProcess;c=$_.PercentProcessorTime;m=$_.WorkingSetPrivate}}; "
                           "@{cores=$c;total=$o.TotalVisibleMemorySize;free=$o.FreePhysicalMemory;p=$p} | ConvertTo-Json -Compress -Depth 3", timeout=20)
    try:
        d = json.loads(raw)
    except ValueError:
        return "Windows wouldn't tell me what's running just now."
    me, cpu, ram = {os.getpid(), os.getppid()}, {}, {}
    for p in d["p"]:
        n = "Jarvis" if p["id"] in me else re.sub(r"#\d+$", "", p["n"])
        if n.lower() in ("powershell", "wmiprvse"):  # this check itself
            continue
        cpu[n] = cpu.get(n, 0) + (p["c"] or 0) / (d["cores"] or 1)
        ram[n] = ram.get(n, 0) + int(p["m"] or 0) / 2 ** 30
    total, used, free = min(100, sum(cpu.values())), 100 * (1 - d["free"] / d["total"]), shutil.disk_usage("C:\\").free / 2 ** 30
    busy = [f"{n} {v:.0f} percent" for n, v in sorted(cpu.items(), key=lambda x: -x[1])[:3] if v >= 3]
    big = [f"{n} {v:.1f} gigabytes" for n, v in sorted(ram.items(), key=lambda x: -x[1])[:3] if v >= 0.5]
    out = []
    if total >= 60:
        out.append(f"The processor is busy, {total:.0f} percent")
    if used >= 85:
        out.append(f"memory is nearly full, {used:.0f} percent")
    if free < 15:
        out.append(f"only {free:.0f} gigabytes are free on C")
    head = (", and ".join(out) if out else f"Nothing looks overloaded: processor {total:.0f} percent, memory {used:.0f} percent") + "."
    return (head[:1].upper() + head[1:] + (f" Busiest: {', '.join(busy)}." if busy else "") + (f" Most memory: {', '.join(big)}." if big else ""))


TOOLS = [set_volume, play_music, find_places, whats_slowing_me_down]


def _tool(name: str, *a, **k) -> str:
    import tools
    return str(tools.TOOL_MAP[name](*a, **k))


def fast(text: str) -> str:
    import timeparse as tp
    t = re.sub(r"\s+", " ", tp.digits(text.strip()))
    if len(t.split()) > 14:
        return ""
    is_ = lambda rx: re.match(_L + rx + _E, t, re.I)
    n = r"(?P<n>\d{1,3})\s*(?:%|percent)?"
    m = is_(rf"(?:(?:set|turn|put|change|make|increase|decrease|raise|lower|reduce|bring|crank)\s+)?(?:up\s+|down\s+)?(?:the\s+|my\s+)?(?:pc(?:'s)?\s+|laptop(?:'s)?\s+|master\s+|system\s+)?(?:volume|sound)\s+(?:up\s+|down\s+)?(?:to\s+|at\s+|by\s+(?!))?{n}")
    if m and int(m.group("n")) <= 100 and not re.search(r"\bby\s+\d", t):
        return _tool("set_volume", int(m.group("n")))
    if is_(r"(?:(?:set|turn|put)\s+)?(?:the\s+)?(?:volume|sound)\s+(?:to\s+)?(?:full|max(?:imum)?|all\s+the\s+way\s+up)"):
        return _tool("set_volume", 100)
    m = is_(r"(?:turn\s+(?:the\s+)?(?:volume|sound)\s+(?P<a>up|down)|turn\s+(?P<b>up|down)\s+the\s+(?:volume|sound)|(?:volume|sound)\s+(?P<c>up|down)|(?P<d>increase|raise|decrease|lower|reduce)\s+the\s+(?:volume|sound))(?:\s+a\s+(?:bit|little))?")
    if m:
        w = next(x for x in m.groups() if x).lower()
        return _tool("set_volume", -1, "up" if w in ("up", "increase", "raise") else "down")
    if is_(r"mute(?:\s+(?:the\s+)?(?:pc|laptop|computer|sound|volume|everything))?"):
        return _tool("set_volume", -1, "mute")
    if is_(r"unmute(?:\s+(?:the\s+)?(?:pc|laptop|computer|sound|volume|everything))?"):
        return _tool("set_volume", -1, "unmute")
    if is_(r"what(?:'?s|\s+is)\s+the\s+volume(?:\s+at)?"):
        return _tool("set_volume")
    if is_(r"(?:play|put)\s+(?:me\s+|us\s+)?(?:on\s+)?(?:some\s+|a\s+bit\s+of\s+)?(?:music|tunes|songs|something(?:\s+(?:nice|good))?)(?:\s+on)?(?:\s+(?:on|from|in|using)\s+spotify)?"):
        return _tool("play_music")
    if is_(r"(?:play|put\s+on)\s+(?:something|anything)\s+(?:else|different)(?:\s+on\s+spotify)?") and time.time() - (_taste().get("last") or {}).get("t", 0) < 3 * 3600:
        return _tool("play_music", something_else=True)
    if is_(r"why\s+is\s+(?:my|the|this)\s+(?:laptop|pc|computer)\s+(?:so\s+|being\s+|running\s+)*(?:slow|laggy|lagging|loud|hot)") or is_(r"what(?:'?s|\s+is)\s+(?:slowing|lagging)\s+(?:down\s+)?my\s+(?:laptop|pc|computer)(?:\s+down)?"):
        return _tool("whats_slowing_me_down")
    m = is_(r"(?:find|show|get|give)\s+(?:me\s+)?(?:some\s+|a\s+|any\s+)?(?:good\s+|nice\s+)?(?P<w>places?\s+to\s+eat|somewhere\s+to\s+eat|restaurants?|cafes?|coffee\s+shops?|pharmac(?:y|ies)|atms?|supermarkets?|petrol\s+stations?)(?:\s+(?:near\s*by|near\s+me|around\s+here|close\s+by))?(?:\s+(?:in|near|around)\s+(?P<p>[A-Za-z ]{3,30}?))?")
    if m:
        p = (m.group("p") or "").strip()
        return _tool("find_places", m.group("w"), "" if p.lower() in ("me", "here", "town") else p)
    return ""
