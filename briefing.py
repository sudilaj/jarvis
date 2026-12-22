"""Morning briefing: "good morning" / "brief me" -> weather, calendar, unread mail, headlines, your watches.

- Weather: Open-Meteo (free, no key) for BRIEFING_CITY (Settings).
- Calendar + email: only if Google is connected (Lab -> Connections). Read only.
- Headlines: Google News RSS (BRIEFING_NEWS topic, default "Your Country" + world).
- Watches: anything monitors.py found since yesterday.
- One Gemini request turns it into a short spoken briefing (or a plain template if Gemini can't be used).
- Optional: BRIEFING_TIME (e.g. "08:00") = once a day, the first time you're at the PC after that time, Jarvis
  gives the briefing by himself (never during a game or a command).
"""
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime

import config

STATE = config.APPDATA_DIR / "briefing.json"
WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy", 51: "light drizzle",
       53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 71: "light snow", 73: "snow",
       75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "violent rain showers", 95: "thunderstorms",
       96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def _json(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DesktopAssistant/1.0"}), timeout=6) as r:
        return json.loads(r.read())


def weather(city: str = "") -> str:
    city = city or getattr(config, "BRIEFING_CITY", "Your City")
    g = _json("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": city, "count": 1}))
    if not g.get("results"):
        return f"no weather for {city}"
    p = g["results"][0]
    w = _json("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": p["latitude"], "longitude": p["longitude"], "current": "temperature_2m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
        "timezone": "auto", "forecast_days": 1}))
    cur, d = w["current"], w["daily"]
    return (f"{p['name']}: {round(cur['temperature_2m'])}°C and {WMO.get(cur['weather_code'], 'mixed')} now; "
            f"today {round(d['temperature_2m_min'][0])} to {round(d['temperature_2m_max'][0])}°C, "
            f"{d['precipitation_probability_max'][0]}% chance of rain, {WMO.get(d['weather_code'][0], 'mixed')}.")


def headlines(n: int = 5) -> list[str]:
    import web_search
    topic = getattr(config, "BRIEFING_NEWS", "Your Country")
    out = []
    for q in ([topic] if topic else []) + ["world news"]:
        try:
            out += [re.sub(r"\s*\(\w{3}, \d+ \w+ \d{4}.*?\)$", "", h) for h in web_search._google_news(q)[:3]]
        except Exception:
            pass
    return out[:n]


def gather() -> dict:
    parts = {}
    for key, fn in (("weather", weather), ("news", headlines)):
        try:
            parts[key] = fn()
        except Exception as exc:
            parts[key] = f"unavailable ({type(exc).__name__})"
    try:
        import google_api
        if google_api.connected():
            parts["calendar"] = google_api.check_calendar("today")
            parts["email"] = google_api.check_email()
    except Exception as exc:
        parts["google"] = f"unavailable ({exc})"
    try:
        import monitors
        since = time.time() - 86400
        found = [f"{w['what']}: {w['fact']}" for w in monitors.load() if w.get("fact") and
                 any(h["t"] > since for h in w.get("history", []))]
        if found:
            parts["watches"] = found
    except Exception:
        pass
    try:
        import research
        fresh = [r["topic"] for r in research.reports() if r["t"] > time.time() - 86400]
        if fresh:
            parts["new_reports"] = fresh
    except Exception:
        pass
    return parts


def compose(parts: dict) -> str:
    import cloud
    try:
        return cloud.ask(
            f"It's {datetime.now():%A %d %B, %H:%M}. Turn this into a short spoken morning briefing for "
            f"{getattr(config, 'OWNER_NAME', 'the user')} (call him {config.USER_CALLSIGN}), as his witty British assistant. "
            "Under 120 words, natural speech, no lists or markdown, most useful first (weather, then the day's plans, "
            f"email, then 2-3 headlines).\n\n{json.dumps(parts, ensure_ascii=False)}", kind="briefing", temperature=0.5)
    except cloud.Unavailable:
        news = "; ".join(parts.get("news", [])[:3]) if isinstance(parts.get("news"), list) else ""
        bits = [f"Good morning, {config.USER_CALLSIGN}.", str(parts.get("weather", ""))]
        for k in ("calendar", "email"):
            if parts.get(k):
                bits.append(str(parts[k]))
        if news:
            bits.append("Headlines: " + news + ".")
        return " ".join(b for b in bits if b)


def morning_briefing() -> str:
    """The daily briefing: weather, today's calendar and unread email (if Google is connected), top headlines, and
    anything Jarvis is watching. Use for "good morning", "brief me", "what's my day like", "morning briefing"."""
    _mark_done()
    text = compose(gather())
    try:  # last night's self-review, word for word from the audit's own numbers (no AI retells it)
        from self_review import report
        found = report.briefing_section()
    except Exception as exc:
        print(f"[briefing] self-review left out: {exc}")
        found = ""
    return f"{text} {found}".strip()


def _mark_done() -> None:
    import activity
    activity.write_json_atomic(STATE, {"last": date.today().isoformat()})


def _done_today() -> bool:
    try:
        return json.loads(STATE.read_text(encoding="utf-8")).get("last") == date.today().isoformat()
    except (OSError, ValueError):
        return False


def _loop() -> None:
    import announce
    import group_chat
    import turnctl
    import winutils
    while True:
        time.sleep(60)
        t = (getattr(config, "BRIEFING_TIME", "") or "").strip()
        if not re.fullmatch(r"\d{1,2}:\d{2}", t) or _done_today():
            continue
        h, m = map(int, t.split(":"))
        now = datetime.now()
        if (now.hour, now.minute) < (h, m) or now.hour >= max(14, h + 3):  # a morning briefing stops at 14:00; a later time gets 3 hours
            continue
        if turnctl.busy() or winutils.is_foreground_fullscreen() or group_chat._idle_seconds() > 60:
            continue  # wait until you're actually at the PC
        try:
            announce.say(morning_briefing(), phone=False)
        except Exception as exc:
            print(f"[briefing] {exc}")
            _mark_done()


def start_background() -> None:
    threading.Thread(target=_loop, daemon=True, name="briefing").start()
