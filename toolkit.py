"""Small everyday things, nearly all instant and offline: time, date, maths, conversions, coin, dice, spelling, battery,
storage, brightness, dark mode, screenshots, weather."""
import ast
import json
import math
import operator
import random
import re
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import datetime

import config
import timeparse as tp

C = config.USER_CALLSIGN
NO_WINDOW = subprocess.CREATE_NO_WINDOW

# ---------------------------------------------------------------- maths (a safe parser, never eval)
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow,
        ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}


def calc(expr: str) -> float:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > 100 or abs(a) > 1e6):
                raise ValueError("too big")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "sqrt" and len(n.args) == 1:
            return math.sqrt(ev(n.args[0]))
        raise ValueError("not maths")
    if len(expr) > 200:
        raise ValueError("too long")
    return ev(ast.parse(expr, mode="eval"))


def _num(x: float) -> str:
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x)):,}"
    return f"{x:,.4f}".rstrip("0").rstrip(".") if abs(x) < 100 else f"{x:,.2f}"


def maths(text: str) -> str:
    t = tp.digits(text.lower()).replace(",", "")
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(\d+(?:\.\d+)?)", r"(\1/100*\2)", t)
    for a, b in ((r"\bsquare root of\s+(\d+(?:\.\d+)?)", r"sqrt(\1)"), (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"),
                 (r"\bto the power of\b|\^", "**"), (r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\b(?:times|multiplied by)\b|×", "*"),
                 (r"(?<=\d)\s*x\s*(?=\d)", "*"), (r"\b(?:divided by|over)\b|÷", "/")):
        t = re.sub(a, b, t)
    t = re.sub(r"^(?:what'?s|what is|calculate|how much is|work out)\s+", "", t.strip()).strip(" ?.=!")
    if not re.fullmatch(r"[\d\s.+*/()sqrt-]+", t) or not re.search(r"[+*/(-]", t[1:]) and "sqrt" not in t:
        return ""
    try:
        return f"That's {_num(calc(t.strip()))}."
    except ZeroDivisionError:
        return "You can't divide by zero."
    except Exception:
        return ""


# ---------------------------------------------------------------- units and money
_UNIT = {  # name: (group, factor to the base unit)
    "km": ("len", 1000), "kilometre": ("len", 1000), "kilometer": ("len", 1000), "m": ("len", 1), "metre": ("len", 1), "meter": ("len", 1),
    "cm": ("len", .01), "centimetre": ("len", .01), "centimeter": ("len", .01), "mm": ("len", .001), "millimetre": ("len", .001), "millimeter": ("len", .001),
    "mile": ("len", 1609.344), "yard": ("len", .9144), "foot": ("len", .3048), "feet": ("len", .3048), "ft": ("len", .3048), "inch": ("len", .0254), "inches": ("len", .0254),
    "kg": ("mass", 1), "kilo": ("mass", 1), "kilogram": ("mass", 1), "g": ("mass", .001), "gram": ("mass", .001), "pound": ("mass", .45359237), "lb": ("mass", .45359237),
    "ounce": ("mass", .028349523), "oz": ("mass", .028349523), "stone": ("mass", 6.35029318), "litre": ("vol", 1), "liter": ("vol", 1), "ml": ("vol", .001), "millilitre": ("vol", .001),
    "milliliter": ("vol", .001), "gallon": ("vol", 3.785411784), "pint": ("vol", .473176473), "cup": ("vol", .2365882365), "kph": ("speed", 1), "kmh": ("speed", 1), "mph": ("speed", 1.609344),
    "second": ("time", 1), "minute": ("time", 60), "hour": ("time", 3600), "day": ("time", 86400), "week": ("time", 604800),
    "mb": ("data", 1), "megabyte": ("data", 1), "gb": ("data", 1024), "gigabyte": ("data", 1024), "tb": ("data", 1048576), "terabyte": ("data", 1048576)}
_MONEY = {"dollar": "USD", "us dollar": "USD", "usd": "USD", "buck": "USD", "euro": "EUR", "eur": "EUR", "pound sterling": "GBP", "british pound": "GBP", "quid": "GBP", "gbp": "GBP",
          "australian dollar": "AUD", "aussie dollar": "AUD", "aud": "AUD", "sri lankan rupee": "LKR", "rupee": "LKR", "lkr": "LKR", "indian rupee": "INR", "inr": "INR", "yen": "JPY",
          "jpy": "JPY", "canadian dollar": "CAD", "cad": "CAD", "singapore dollar": "SGD", "sgd": "SGD", "yuan": "CNY", "dirham": "AED", "aed": "AED", "new zealand dollar": "NZD", "nzd": "NZD"}
_rates = {"t": 0.0, "d": {}}


def _single(u: str) -> str:
    u = re.sub(r"\s+", " ", u.lower().strip(" .?!"))
    return u if u in _UNIT or u in _MONEY else u[:-1] if u.endswith("s") and (u[:-1] in _UNIT or u[:-1] in _MONEY) else u


def convert(n: float, a: str, b: str) -> str:
    a, b = _single(a), _single(b)
    deg = {"c": "c", "celsius": "c", "degrees celsius": "c", "f": "f", "fahrenheit": "f", "degrees fahrenheit": "f"}
    if a in deg and b in deg and deg[a] != deg[b]:
        r = n * 9 / 5 + 32 if deg[a] == "c" else (n - 32) * 5 / 9
        return f"{_num(n)} {'Celsius' if deg[a] == 'c' else 'Fahrenheit'} is {_num(round(r, 1))} {'Fahrenheit' if deg[a] == 'c' else 'Celsius'}."
    if a in _UNIT and b in _UNIT and _UNIT[a][0] == _UNIT[b][0]:
        r = n * _UNIT[a][1] / _UNIT[b][1]
        return f"That's {_num(round(r, 2 if abs(r) >= 1 else 4))} {b if len(b) <= 3 or b in ('feet', 'inches') or r == 1 else 'feet' if b == 'foot' else b + ('es' if b.endswith('ch') else 's')}."
    if a == "pound" and b in _MONEY:
        a = "gbp"
    if b == "pound" and a in _MONEY:
        b = "gbp"
    if a in _MONEY and b in _MONEY:
        if time.time() - _rates["t"] > 6 * 3600:
            d = _json("https://open.er-api.com/v6/latest/USD")
            _rates.update(t=time.time(), d=d.get("rates", {}))
        ra, rb = _rates["d"].get(_MONEY[a]), _rates["d"].get(_MONEY[b])
        if ra and rb:
            return f"About {_num(round(n / ra * rb, 2))} {_MONEY[b]}, at today's rate."
    return ""


def _json(url: str, timeout: float = 6):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DesktopAssistant/1.0"}), timeout=timeout) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------- the PC
def pc_status(what: str) -> str:
    """Battery, storage, memory, CPU, uptime or IP address of this PC.

    Args:
        what: "battery", "storage", "memory", "cpu", "uptime" or "ip".
    """
    import ctypes
    import shutil
    import winutils
    w = what.lower()
    if "batt" in w:
        class S(ctypes.Structure):
            _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("pct", ctypes.c_ubyte), ("r", ctypes.c_byte), ("left", ctypes.c_ulong), ("full", ctypes.c_ulong)]
        s = S()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)) or s.pct > 100:
            return "I can't read the battery."
        left = f", about {tp.spoken_length(s.left // 60 * 60)} left" if s.ac == 0 and s.left < 200000 else ""
        return f"{s.pct} percent{', plugged in' if s.ac == 1 else left}."
    if "stor" in w or "disk" in w or "space" in w or "drive" in w:
        u = shutil.disk_usage("C:\\")
        return f"{u.free / 2**30:.0f} gigabytes free of {u.total / 2**30:.0f} on C."
    if "uptime" in w or "how long" in w:
        ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        return f"The PC has been on for {tp.spoken_length(ctypes.windll.kernel32.GetTickCount64() // 60000 * 60)}."
    if re.search(r"\bip\b", w):
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))  # nothing is sent: this only picks the network card
            return f"Your local IP address is {s.getsockname()[0]}."
        finally:
            s.close()
    load = winutils.system_load()
    if not load.get("cpu"):
        time.sleep(0.4)
        load = winutils.system_load()
    print(f"[toolkit] {load}")

    class M(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(f"x{i}", ctypes.c_ulonglong) for i in range(7)]
    m = M()
    m.len = ctypes.sizeof(M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    mem = f"Memory is {m.load} percent full, {m.x1 / 2**30:.1f} gigabytes free."
    if "cpu" in w or "processor" in w:
        return f"The processor is at {float(load.get('cpu') or 0):.0f} percent. {mem}"
    return mem


def set_brightness(percent: int) -> str:
    """Screen brightness of the laptop's own display.

    Args:
        percent: 0 to 100.
    """
    p = max(5, min(100, int(percent)))
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop) | "
                        f"Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={p}}} | Out-Null"],
                       capture_output=True, text=True, creationflags=NO_WINDOW, timeout=15)
    return f"Brightness is at {p} percent." if r.returncode == 0 else "This screen doesn't let me change its brightness."


def _brightness() -> int:
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness).CurrentBrightness"],
                       capture_output=True, text=True, creationflags=NO_WINDOW, timeout=15)
    return int(r.stdout.split()[0]) if r.stdout.split() else 50


def dark_mode(on: bool) -> str:
    """Switch Windows between dark and light mode.

    Args:
        on: True for dark.
    """
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", 0, winreg.KEY_SET_VALUE) as k:
        for n in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(k, n, 0, winreg.REG_DWORD, 0 if on else 1)
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 2, 200, None)
    return f"{'Dark' if on else 'Light'} mode is on."


def take_screenshot() -> str:
    """Save a picture of all screens in Pictures, Screenshots."""
    import file_tools
    from PIL import ImageGrab
    d = file_tools.KNOWN["pictures"] / "Screenshots"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"Screenshot {datetime.now():%Y-%m-%d %H%M%S}.png"
    ImageGrab.grab(all_screens=True).save(f)
    return f"Saved a screenshot in Pictures, Screenshots, {C}."


def get_weather(place: str = "", day: str = "today") -> str:
    """The weather now, today or tomorrow, anywhere. Free, no key.

    Args:
        place: Town or city; empty = the user's own.
        day: "today" or "tomorrow".
    """
    import briefing
    city = place.strip() or getattr(config, "BRIEFING_CITY", "Colombo")
    g = _json("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": city, "count": 1}))
    if not g.get("results"):
        return f"I couldn't find a place called {city}."
    p = g["results"][0]
    w = _json("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": p["latitude"], "longitude": p["longitude"], "current": "temperature_2m,weather_code", "timezone": "auto", "forecast_days": 2,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"}))
    i = 1 if "tomorrow" in (day or "").lower() else 0
    d = w["daily"]
    rain = d["precipitation_probability_max"][i] or 0
    sky = briefing.WMO.get(d["weather_code"][i], "mixed")
    hi, lo = round(d["temperature_2m_max"][i]), round(d["temperature_2m_min"][i])
    head = f"Tomorrow in {p['name']}: {sky}" if i else \
        f"It's {round(w['current']['temperature_2m'])} degrees and {briefing.WMO.get(w['current']['weather_code'], 'mixed')} in {p['name']}, {sky} today"
    return f"{head}, {lo} to {hi} degrees, {rain} percent chance of rain." + (" Take an umbrella." if rain >= 50 else "")


TOOLS = [get_weather, pc_status, set_brightness, dark_mode, take_screenshot]

_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?:tell\s+me\s+)?"
_E = r"(?:\s+(?:please|for\s+me|thanks|jarvis|right\s+now|now))*[.!?]*$"


def fast(text: str) -> str:
    """Instant answers for exact, everyday phrasings; '' for anything else."""
    t = re.sub(r"\s+", " ", text.strip())
    if len(t.split()) > 16:
        return ""
    now = datetime.now()
    is_ = lambda rx: re.match(_L + rx + _E, t, re.I)
    if is_(r"(?:what'?s\s+the\s+time|what\s+(?:is\s+the\s+)?time(?:\s+is\s+it)?|what\s+time\s+is\s+it|the\s+time)"):
        return f"It's {now.strftime('%I:%M %p').lstrip('0')}, {C}."
    if is_(r"(?:what'?s\s+(?:the\s+date|today'?s\s+date)|what\s+(?:day|date)\s+is\s+(?:it|today)(?:\s+today)?|what\s+is\s+(?:the|today'?s)\s+date|what'?s\s+today)"):
        return f"It's {now.strftime('%A')} the {_ordinal(now.day)} of {now.strftime('%B')}."
    if is_(r"(?:flip|toss)\s+a\s+coin"):
        return random.choice(("Heads.", "Tails."))
    m = is_(r"roll\s+(?:a|an|the|(?P<n>\d+|two|three|four|five|six))?\s*(?:(?P<s>\d+)[\s-]sided\s+)?(?:dice|die|d(?P<d>\d+))")
    if m:
        n = int(tp.digits(m.group("n") or "1"))
        s = int(m.group("s") or m.group("d") or 6)
        if 1 <= n <= 10 and 2 <= s <= 1000:
            r = [random.randint(1, s) for _ in range(n)]
            return f"{r[0]}." if n == 1 else f"{', '.join(map(str, r))}. That's {sum(r)}."
    m = is_(r"(?:pick|choose|give\s+me)\s+(?:a\s+)?(?:random\s+)?number\s+(?:between|from)\s+(?P<a>\S+)\s+(?:and|to)\s+(?P<b>\S+?)")
    if m:
        try:
            a, b = sorted((int(tp.digits(m.group("a"))), int(tp.digits(m.group("b")))))
            return f"{random.randint(a, b)}."
        except ValueError:
            return ""
    m = is_(r"(?:how\s+(?:do\s+you|to)\s+spell|spell)\s+(?:the\s+word\s+)?(?P<w>[A-Za-z'-]{2,30})")
    if m:
        return f"{m.group('w').capitalize()}: {', '.join(m.group('w').upper())}."
    m = is_(r"how\s+(?:many\s+days|long)\s+(?:is\s+it\s+)?(?:until|till|to)\s+(?P<d>.+?)")
    if m:
        d = {"christmas": "25/12", "new year": "1/1", "new year's": "1/1", "new years": "1/1", "halloween": "31/10", "valentine's day": "14/2"}.get(m.group("d").lower(), m.group("d"))
        at, rest, _ = tp.when(d)
        if at and not rest:
            n = (at.date() - now.date()).days
            return f"{n} day{'s' if n != 1 else ''}."
        return ""
    if is_(r"(?:what'?s|how'?s|how\s+is|what\s+is)\s+the\s+weather(?:\s+(?:like|today|outside|like\s+today|like\s+outside))?") or \
            is_(r"(?:is\s+it\s+going\s+to|will\s+it)\s+rain(?:\s+today)?"):
        return _try(get_weather)
    m = is_(r"(?:what'?s|how'?s|what\s+is|how\s+is)\s+the\s+weather\s+(?:like\s+)?(?:in\s+(?P<p>[A-Za-z .'-]+?))?\s*(?P<d>tomorrow)?")
    if m and (m.group("p") or m.group("d")):
        return _try(get_weather, m.group("p") or "", m.group("d") or "today")
    if is_(r"(?:what'?s|how'?s|how\s+much)\s+(?:the\s+|my\s+)?battery(?:\s+(?:level|percentage|do\s+i\s+have|left|is\s+left|like|at))*"):
        return pc_status("battery")
    if is_(r"how\s+much\s+(?:storage|disk\s+space|space)\s+(?:do\s+i\s+have|is\s+left|left|is\s+free)(?:\s+left)?"):
        return pc_status("storage")
    if is_(r"how\s+much\s+(?:memory|ram)\s+(?:do\s+i\s+have|is\s+left|left|is\s+free|am\s+i\s+using|is\s+being\s+used)(?:\s+left)?"):
        return pc_status("memory")
    if is_(r"(?:how\s+long\s+has\s+(?:the|my)\s+(?:pc|computer|laptop)\s+been\s+on|what'?s\s+(?:the|my)\s+uptime)"):
        return pc_status("uptime")
    if is_(r"what'?s\s+my\s+ip(?:\s+address)?"):
        return pc_status("ip")
    if is_(r"(?:take|grab|save)\s+a\s+screenshot"):
        return take_screenshot()
    m = is_(r"(?:turn\s+on|enable|switch\s+to|go\s+to)\s+(?P<m>dark|light)\s+mode") or is_(r"(?P<off>turn\s+off|disable)\s+dark\s+mode")
    if m:
        return dark_mode(not m.groupdict().get("off") and m.groupdict().get("m", "").lower() == "dark")
    m = is_(r"(?:set\s+|turn\s+|put\s+)?(?:the\s+|my\s+)?(?:screen\s+)?brightness\s+(?:to|at)\s+(?P<n>\d{1,3})\s*(?:%|percent)?")
    if m:
        return set_brightness(int(m.group("n")))
    m = is_(r"turn\s+(?P<a>up|down)?\s*(?:the\s+|my\s+)?(?:screen\s+)?brightness\s*(?P<b>up|down)?")
    if m and (m.group("a") or m.group("b")):
        return set_brightness(_brightness() + (20 if "up" in (m.group("a"), m.group("b")) else -20))
    m = is_(r"(?:convert\s+|what'?s\s+|what\s+is\s+|how\s+much\s+is\s+)?(?P<n>-?\d[\d,]*(?:\.\d+)?|an?)\s*(?P<a>[a-z]+(?:\s+[a-z]+){0,2}?)\s+(?:in|to|into)\s+(?P<b>[a-z]+(?:\s+[a-z]+){0,2}?)") or \
        re.match(_L + r"how\s+many\s+(?P<b>[a-z]+(?:\s+[a-z]+)?)\s+(?:are\s+)?(?:is\s+|in\s+)(?P<n>-?\d[\d,]*(?:\.\d+)?|an?)\s*(?P<a>[a-z]+(?:\s+[a-z]+){0,2}?)" + _E, tp.digits(t), re.I)
    if m:
        n = 1.0 if m.group("n").lower() in ("a", "an") else float(m.group("n").replace(",", ""))
        r = _try(convert, n, m.group("a"), m.group("b"))
        if r:
            return r
    return maths(re.sub(_L, "", t, flags=re.I))


def _try(fn, *a) -> str:
    try:
        return fn(*a)
    except Exception as exc:
        print(f"[toolkit] {fn.__name__}: {exc}")
        return ""


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
