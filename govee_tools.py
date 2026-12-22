"""Govee smart-light control through the Govee Cloud Open API.

Works from anywhere with internet (e.g. a bulb in another country controlled from Your Country): commands go
PC -> Govee cloud -> bulb, so it doesn't matter which Wi-Fi either side is on.
Key: GOVEE_API_KEY (user environment variable; the dashboard's Settings page can set it).
"""
import difflib
import json
import re
import time
import urllib.error
import urllib.request
import uuid

import config

BASE = "https://openapi.api.govee.com/router/api/v1"
CACHE_FILE = config.APPDATA_DIR / "govee_devices.json"
CACHE_MAX_AGE = 24 * 3600  # device list rarely changes; also respects the 30 req/min device-list limit

_devices: list[dict] = []
_devices_at = 0.0

NAMED_COLORS = {
    "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255), "purple": (128, 0, 255),
    "violet": (148, 0, 211), "cyan": (0, 255, 255), "teal": (0, 128, 128), "orange": (255, 120, 0),
    "yellow": (255, 210, 0), "pink": (255, 80, 160), "magenta": (255, 0, 255), "white": (255, 255, 255),
    "gold": (255, 180, 0), "lime": (120, 255, 0), "indigo": (75, 0, 130), "turquoise": (64, 224, 208),
}
WHITE_TEMPS = {
    "warm white": 2700, "warm": 2700, "soft white": 3000, "soft": 3000, "neutral white": 4000, "neutral": 4000,
    "daylight": 5000, "day light": 5000, "cool white": 6500, "cool": 6500, "cold white": 6500,
}


class GoveeError(Exception):
    pass


def api_key() -> str:
    return config._env("GOVEE_API_KEY")


def _request(method: str, path: str, body: dict | None = None, timeout: float = 10) -> dict:
    key = api_key()
    if not key:
        raise GoveeError("no Govee API key is set. Add it on the dashboard's Settings page")
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode("utf-8") if body is not None else None,
                                 headers={"Govee-API-Key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        if exc.code == 401:
            raise GoveeError("Govee rejected the API key") from exc
        if exc.code == 429:
            raise GoveeError("Govee's rate limit was hit, try again in a minute") from exc
        raise GoveeError(f"Govee returned HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise GoveeError(f"couldn't reach Govee's servers ({getattr(exc, 'reason', exc)})") from exc
    if data.get("code") not in (200, None):
        raise GoveeError(f"Govee said: {data.get('msg') or data.get('message') or data}")
    return data


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------
def _get_govee_devices(refresh: bool = False) -> list[dict]:
    """Cached device list: [{device, sku, deviceName, type, capabilities}]."""
    global _devices, _devices_at
    if not refresh and _devices and time.time() - _devices_at < CACHE_MAX_AGE:
        return _devices
    if not refresh:
        try:
            cached = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if time.time() - cached.get("at", 0) < CACHE_MAX_AGE and cached.get("devices"):
                _devices, _devices_at = cached["devices"], cached["at"]
                return _devices
        except (OSError, ValueError):
            pass
    data = _request("GET", "/user/devices")
    devices = [{"device": d.get("device"), "sku": d.get("sku"), "deviceName": d.get("deviceName") or d.get("sku"),
                "type": d.get("type", ""), "capabilities": d.get("capabilities", [])}
               for d in data.get("data", []) if d.get("device") and d.get("sku")]
    _devices, _devices_at = devices, time.time()
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps({"at": _devices_at, "devices": devices}, indent=1), encoding="utf-8")
    except OSError:
        pass
    return devices


def cached_summary() -> dict:
    """For the dashboard's health card: no network call."""
    try:
        cached = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return {"key": bool(api_key()), "devices": [d["deviceName"] for d in cached.get("devices", [])],
                "at": cached.get("at", 0)}
    except (OSError, ValueError):
        return {"key": bool(api_key()), "devices": None, "at": 0}


def _is_light(d: dict) -> bool:
    return "light" in (d.get("type") or "").lower() or any(
        c.get("instance") in ("colorRgb", "brightness") for c in d.get("capabilities", []))


def _find_device(name: str) -> dict:
    def pick(devices):
        lights = [d for d in devices if _is_light(d)] or devices
        q = (name or "").strip().lower()
        for generic in ("my ", "the ", "light", "lights", "bulb", "lamp", "govee", "in another country", "another country"):
            q = q.replace(generic, " ")
        q = re.sub(r"\s+", " ", q).strip()
        if not q:
            return lights[0] if lights else None
        for d in lights:
            if q in d["deviceName"].lower() or d["deviceName"].lower() in q:
                return d
        names = [d["deviceName"].lower() for d in lights]
        close = difflib.get_close_matches(q, names, n=1, cutoff=0.5)
        if close:
            return lights[names.index(close[0])]
        return lights[0] if len(lights) == 1 else None

    devices = _get_govee_devices()
    found = pick(devices) if devices else None
    if found is None:  # maybe a new or renamed device: refresh once
        devices = _get_govee_devices(refresh=True)
        found = pick(devices) if devices else None
    if found is None:
        if not devices:
            raise GoveeError("no Govee devices are linked to this API key")
        raise GoveeError(f"I couldn't find a Govee light called '{name}'. "
                         f"Your devices are: {', '.join(d['deviceName'] for d in devices)}")
    return found


def _capability(d: dict, instance: str) -> dict | None:
    return next((c for c in d.get("capabilities", []) if c.get("instance") == instance), None)


def _range(d: dict, instance: str, lo: int, hi: int) -> tuple[int, int]:
    rng = ((_capability(d, instance) or {}).get("parameters") or {}).get("range") or {}
    return int(rng.get("min", lo)), int(rng.get("max", hi))


def _control(d: dict, cap_type: str, instance: str, value) -> None:
    _request("POST", "/device/control", {"requestId": str(uuid.uuid4()), "payload": {
        "sku": d["sku"], "device": d["device"],
        "capability": {"type": cap_type, "instance": instance, "value": value}}})


def _parse_color(color: str, d: dict) -> tuple[str, int, str]:
    """-> (instance, value, description)."""
    c = color.strip().lower()
    m = re.fullmatch(r"#?([0-9a-f]{6})", c)
    if m:
        v = int(m.group(1), 16)
        return "colorRgb", v, f"#{m.group(1).upper()}"
    m = re.fullmatch(r"(\d{4})\s*k?(elvin)?", c)
    if m or c in WHITE_TEMPS:
        kelvin = int(m.group(1)) if m else WHITE_TEMPS[c]
        lo, hi = _range(d, "colorTemperatureK", 2000, 9000)
        kelvin = max(lo, min(hi, kelvin))
        return "colorTemperatureK", kelvin, (c if c in WHITE_TEMPS else f"{kelvin} K")
    name = c.replace("light ", "").replace("dark ", "").strip()
    if name not in NAMED_COLORS:
        close = difflib.get_close_matches(name, NAMED_COLORS, n=1, cutoff=0.7)
        if not close:
            raise GoveeError(f"I don't know the colour '{color}'. Try a name like purple, a hex code, or warm white")
        name = close[0]
    r, g, b = NAMED_COLORS[name]
    return "colorRgb", (r << 16) + (g << 8) + b, name


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
def control_govee_light(power: str = "", brightness: int = 0, color: str = "", device_name: str = "") -> str:
    """Controls the user's Govee smart light (works remotely, e.g. the bulb in another country). Any combination of power,
    brightness and colour can be set in one call.

    Args:
        power: "on" or "off". Leave empty to not change power. Setting brightness or colour also turns the light on.
        brightness: 1 to 100 percent. 0 means don't change brightness.
        color: A colour name (red, blue, purple, cyan, green, orange, pink...), a hex code like #FF8800, or a white
            temperature: warm white, soft white, daylight, cool white, or a Kelvin value like 4000. Empty = no change.
        device_name: Which light, if the user named one. Empty = their only/first Govee light.
    """
    try:
        d = _find_device(device_name)
        p = (power or "").strip().lower()
        if p not in ("", "on", "off"):
            p = "on" if p in ("true", "1", "yes") else "off" if p in ("false", "0", "no") else ""
        done = []
        parsed_color = _parse_color(color, d) if color else None  # validate before switching anything
        if p == "off":
            _control(d, "devices.capabilities.on_off", "powerSwitch", 0)
            return f"Turned off {d['deviceName']}."
        if p == "on" or brightness or color:
            _control(d, "devices.capabilities.on_off", "powerSwitch", 1)
            done.append("turned on")
        if brightness:
            lo, hi = _range(d, "brightness", 1, 100)
            value = max(lo, min(hi, int(brightness)))
            _control(d, "devices.capabilities.range", "brightness", value)
            done.append(f"brightness {value}%")
        if parsed_color:
            instance, value, desc = parsed_color
            _control(d, "devices.capabilities.color_setting", instance, value)
            done.append(f"colour {desc}")
        if not done:
            return "Tell me what to change: on, off, a brightness or a colour."
        if len(done) > 1 and done[0] == "turned on":
            done = done[1:]
            return f"{d['deviceName']} is on, set to " + " and ".join(done) + "."
        return f"{d['deviceName']}: " + ", ".join(done) + "."
    except GoveeError as exc:
        return f"Couldn't control the light: {exc}."


def get_govee_status(device_name: str = "") -> str:
    """Checks the user's Govee smart light: whether it is online, on or off, its brightness and colour.

    Args:
        device_name: Which light, if the user named one. Empty = their only/first Govee light.
    """
    try:
        d = _find_device(device_name)
        data = _request("POST", "/device/state",
                        {"requestId": str(uuid.uuid4()), "payload": {"sku": d["sku"], "device": d["device"]}})
        caps = {c.get("instance"): (c.get("state") or {}).get("value")
                for c in (data.get("payload") or {}).get("capabilities", [])}
        name = d["deviceName"]
        if caps.get("online") is False:
            return f"{name} is offline: it isn't connected to Wi-Fi or has no power."
        if not caps.get("powerSwitch"):
            return f"{name} is off."
        details = []
        if caps.get("brightness") not in (None, ""):
            details.append(f"at {caps['brightness']}% brightness")
        kelvin, rgb = caps.get("colorTemperatureK"), caps.get("colorRgb")
        if kelvin:
            details.append(f"white at {kelvin} K")
        elif isinstance(rgb, int):
            r, g, b = rgb >> 16 & 255, rgb >> 8 & 255, rgb & 255
            nearest = min(NAMED_COLORS, key=lambda n: sum((x - y) ** 2 for x, y in zip(NAMED_COLORS[n], (r, g, b))))
            details.append(f"roughly {nearest} (#{rgb:06X})")
        return f"{name} is on" + (", " + ", ".join(details) if details else "") + "."
    except GoveeError as exc:
        return f"Couldn't check the light: {exc}."


def test_connection() -> dict:
    """Dashboard 'Test Govee' button: fresh device list."""
    try:
        devices = _get_govee_devices(refresh=True)
        return {"ok": True, "devices": [{"name": d["deviceName"], "sku": d["sku"], "light": _is_light(d)} for d in devices],
                "message": f"Connected: {len(devices)} device{'s' if len(devices) != 1 else ''} found."}
    except GoveeError as exc:
        return {"ok": False, "devices": [], "message": str(exc)[:1].upper() + str(exc)[1:] + "."}
