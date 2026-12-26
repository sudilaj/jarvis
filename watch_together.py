"""Watch together: "unpause the video at 10:30 for both of us".

Both PCs ask internet time servers for the real time, and press play at the same moment. Messages go through ntfy.sh, each signed
(HMAC-SHA256) with a secret only the two of you have; old, repeated or unsigned ones are ignored. The other PC can only play, pause, seek
and report. Set it up once with "set up watch together": it makes a small folder to give to the other person (companion for their PC).
The two can use different sites: any player in a browser works. If the versions differ (another intro), pause both at the same scene and say
"we're at the same scene"; the difference is remembered until this PC's video changes. "Sync us up" brings both back after one had to load.
Settings: WATCH_TOPIC (the shared channel) and WATCH_PARTNER (their name). The secret is in the user environment variable WATCH_SECRET.
Run by itself on the other PC:  python watch_together.py companion.json
"""
import asyncio
import hashlib
import hmac
import json
import re
import secrets
import socket
import statistics
import struct
import sys
import threading
import time
import urllib.request

NTFY = "https://ntfy.sh/"
LEAD = 4.0        # seconds between asking and pressing play, so the message arrives in time
SYNC_LEAD = 10.0  # longer, so a slow connection can load the new spot first
REPLY_WAIT = 10.0
SETTLE = 1.2      # players need a moment before they report the right position
SERVERS = ("time.cloudflare.com", "time.google.com", "pool.ntp.org", "time.windows.com")
_clock = {"offset": 0.0, "t": 0.0}
_seen: dict = {}
_answers: dict = {}
_last = {"t": 0.0}     # the newest play or pause: an older one that arrives late is dropped
_lead = {"s": LEAD}   # grows when the other PC's internet is slow


# ---------------------------------------------------------------- the real time
def sntp(host: str, timeout: float = 1.5) -> tuple[float, float]:
    """(how far this PC's clock is behind, round trip)"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        t0 = time.time()
        s.sendto(b"\x1b" + 47 * b"\0", (host, 123))
        d = s.recv(48)
        t3 = time.time()
    sec = lambda i: struct.unpack("!I", d[i:i + 4])[0] - 2208988800 + struct.unpack("!I", d[i + 4:i + 8])[0] / 2 ** 32
    t1, t2 = sec(32), sec(40)
    return ((t1 - t0) + (t2 - t3)) / 2, (t3 - t0) - (t2 - t1)


def sync_clock(ask=sntp) -> float:
    got = []

    def one(h):
        try:
            got.append(ask(h))
        except (OSError, struct.error):
            pass
    ts = [threading.Thread(target=one, args=(h,), daemon=True) for h in SERVERS * 2]
    for t in ts:
        t.start()
    for t in ts:
        t.join(2)
    if not got:
        raise RuntimeError("no time server answered")
    best = sorted(got, key=lambda x: x[1])[:3]
    _clock.update(offset=statistics.median(o for o, _ in best), t=time.time())
    return _clock["offset"]


def now() -> float:
    return time.time() + _clock["offset"]


def wait_until(t: float) -> float:
    """Sleep, then spin for the last 20 ms. Returns how late it was (seconds)."""
    while (left := t - now()) > 0.02:
        time.sleep(min(left - 0.02, 0.25))
    while now() < t:
        pass
    return now() - t


# ---------------------------------------------------------------- the player on this PC
async def _session():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
    m = await M.request_async()
    ss = list(m.get_sessions())
    vids = [s for s in ss if re.search(r"chrome|edge|firefox|brave|opera|vlc|netflix|video|media", s.source_app_user_model_id, re.I)]
    return m.get_current_session() if not vids else next((s for s in vids if int(s.get_playback_info().playback_status) == 4), vids[0])


async def _do(what: str, at: float | None):
    s = await _session()
    if s is None:
        return "no player"
    if at is not None:
        if not await s.try_change_playback_position_async(int(at * 1e7)):
            return "no jump"
    ok = await (s.try_play_async() if what == "play" else s.try_pause_async()) if what in ("play", "pause") else True
    return "ok" if ok else "refused"


async def _where():
    s = await _session()
    if s is None:
        return None
    tl, info = s.get_timeline_properties(), s.get_playback_info()
    pos = tl.position.total_seconds()
    playing = int(info.playback_status) == 4
    rate = 1.0 if info.playback_rate is None else float(info.playback_rate)  # Chrome says "playing" at rate 0 while the video is loading
    if playing and tl.last_updated_time.timestamp() > 1e9:
        pos += (time.time() - tl.last_updated_time.timestamp()) * rate
    return {"pos": round(pos, 2), "playing": playing, "rate": rate if playing else 0.0, "stuck": playing and rate == 0, "at": now()}


def player(what: str, at: float | None = None):
    """'play' | 'pause' | 'seek' | 'where': separate calls, never a toggle."""
    return asyncio.run(_where() if what == "where" else _do(what, at))


# ---------------------------------------------------------------- signed messages
def sign(msg: dict, secret: str) -> str:
    body = json.dumps(msg, separators=(",", ":"), sort_keys=True)
    return json.dumps({"b": body, "s": hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()})


def verify(raw: str, secret: str, me: str) -> dict | None:
    try:
        d = json.loads(raw)
        good = hmac.new(secret.encode(), d["b"].encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(good, d["s"]):
            return None
        m = json.loads(d["b"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    for k in [k for k, t in _seen.items() if time.time() - t > 120]:
        del _seen[k]
    if m.get("from") == me or m.get("id") in _seen or abs(now() - float(m.get("t", 0))) > 20 or m.get("do") not in ("play", "pause", "seek", "where", "report"):
        return None
    _seen[m["id"]] = time.time()
    return m


def send(topic: str, secret: str, me: str, **msg) -> str:
    m = {"id": secrets.token_hex(8), "t": now(), "from": me, **msg}
    req = urllib.request.Request(NTFY + topic, data=sign(m, secret).encode(), headers={"Cache": "no", "Firebase": "no"})
    urllib.request.urlopen(req, timeout=6).close()
    return m["id"]


def carry_out(m: dict, reply, play=player) -> None:
    """What the other PC may ask of this one: play, pause, seek, report. Nothing else exists here."""
    if m["do"] == "report":
        _answers[m.get("re")] = m
        return
    extra = {}
    if m["do"] in ("play", "pause", "seek"):
        at = float(m["at"]) if m.get("at") is not None else None
        when = float(m.get("when") or 0)
        if when - now() > 15 or m.get("t", 0) < _last["t"]:
            return
        _last["t"] = m.get("t", 0)
        lag = max(0.0, now() - when) if when else 0.0  # the message itself came too late (bad internet)
        if m["do"] == "play" and at is not None:
            play("pause")  # wait there, loading, until the shared moment
            extra["seek"] = play("seek", at + (lag + 0.3 if lag else 0))  # late: jump to where the other one is by now
        late = wait_until(when) if when else 0.0
        if m.get("t", 0) < _last["t"]:  # a newer pause or play came in while waiting
            return
        res = play(m["do"], at if m["do"] == "seek" else None)
        print(f"[watch] {m['do']} ({res}), {late * 1000:.0f} ms late")
        extra["late"] = round(lag, 1)
        time.sleep(SETTLE)
    w = play("where")
    reply(do="report", re=m["id"], **extra, **({k: w[k] for k in ("pos", "playing", "at", "rate", "stuck") if k in w} if w else {"pos": None}))


def listen(topic: str, secret: str, me: str, stop=None) -> None:
    fails = 0
    while not (stop and stop.is_set()):
        try:
            if time.time() - _clock["t"] > 1800:
                sync_clock()
            # since: what came in while the internet was down (each message still counts once). A line comes at least every 45 s, else reconnect.
            with urllib.request.urlopen(NTFY + topic + f"/json?since={15 if fails < 3 else 60}s", timeout=55) as r:
                if fails >= 3:
                    print("[watch] connected again")
                fails = 0
                for line in r:
                    d = json.loads(line)
                    m = verify(d.get("message", ""), secret, me) if d.get("event") == "message" else None
                    if m:
                        threading.Thread(target=carry_out, args=(m, lambda **k: send(topic, secret, me, **k)), daemon=True).start()
        except Exception as exc:
            if "timed out" not in str(exc):
                fails += 1
                if fails == 3:  # once per outage: it had written the same line hundreds of times
                    print(f"[watch] no connection ({type(exc).__name__}), trying again quietly")
            time.sleep(min(30, 3 * max(1, fails)))


def gap(a: dict, b: dict) -> float:
    """Seconds one side is ahead of the other, compared at the same moment."""
    bring = lambda w: w["pos"] + (max(a["at"], b["at"]) - w["at"]) * w.get("rate", 1.0 if w["playing"] else 0.0)
    return bring(a) - bring(b)


# ---------------------------------------------------------------- the assistant's side
def _setup():
    import config
    return getattr(config, "WATCH_TOPIC", ""), config._env("WATCH_SECRET"), getattr(config, "WATCH_PARTNER", "") or "the other PC"


def parse_time(s: str) -> float | None:
    s = s.strip().lower()
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,3}):(\d{2})", s)
    if m:
        return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    import timeparse
    return timeparse.duration(s)[0] or None


def _title() -> str:
    """The name of the video on this PC. It stays here: only used to know which video a remembered difference belongs to."""
    async def go():
        s = await _session()
        return (await s.try_get_media_properties_async()).title if s else ""
    try:
        return asyncio.run(go()) or ""
    except Exception:
        return ""


def _shift_file():
    import config
    return config.APPDATA_DIR / "watch_offset.json"


def _shift() -> float:
    """How many seconds this PC's version of the video is ahead of theirs at the same scene (another site can have another intro)."""
    try:
        d = json.loads(_shift_file().read_text(encoding="utf-8"))
        return float(d["shift"]) if d["title"] == _title() and time.time() - d["t"] < 43200 else 0.0
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


def _clock_text(s: float) -> str:
    s = max(0, round(s))
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def _answer(mid: str, seconds: float) -> dict | None:
    end = time.time() + seconds
    while mid not in _answers and time.time() < end:
        time.sleep(0.1)
    r = _answers.pop(mid, None)
    return r if r and r.get("pos") is not None else None


def watch_together(action: str, position: str = "") -> str:
    """Control the video on this PC and the partner's PC at the same moment ("unpause it at 10:30 for both of us").

    Args:
        action: "play", "pause", "check" (are we in step?), "sync" (one of them fell behind, for example after loading: bring both back to the same moment)
            or "match" (both videos show the same scene right now: remember the difference between two sites or versions).
        position: Optional place in the video on the user's PC, like "10:30". Only for play.
    """
    topic, secret, name = _setup()
    if not topic or not secret:
        return "Watching together isn't set up yet. Say set up watch together."
    at, w = parse_time(position) if position else None, action.lower()
    a = "match" if "match" in w else "sync" if "sync" in w else "where" if "check" in w else "pause" if "pause" in w and "un" not in w else "play"
    lost = f"I didn't hear back from {name if name == 'the other PC' else name + chr(39) + 's PC'}. Is Start.bat open there, and is their internet up?"

    def ask():  # twice: one message can get lost on a bad connection
        return next((r for _ in range(2) if (r := _answer(send(topic, secret, "me", do="where"), REPLY_WAIT / 2 + 1))), None)
    try:
        if time.time() - _clock["t"] > 1800:
            sync_clock()
        mine = player("where")
        if not mine:
            return "I couldn't find a video here. Play it for a second first, then ask me again."
        shift = 0.0 if a in ("match", "pause") else _shift()
        if a in ("match", "sync"):
            r, mine = ask(), player("where")
            if not r or not mine:
                return lost
            if a == "match":
                d = gap(mine, r)
                _shift_file().write_text(json.dumps({"title": _title(), "shift": round(d, 2), "t": time.time()}), encoding="utf-8")
                return "Got it, your two videos line up exactly." if abs(d) < 0.5 else \
                    f"Got it. Theirs is {abs(d):.0f} seconds {'behind' if d > 0 else 'ahead of'} yours at the same scene. I'll allow for that until you change video."
            at = min(mine["pos"], r["pos"] + shift)  # back to whoever is behind, so nobody misses anything
        if a == "play" and at is None:
            at = mine["pos"]
        do = "play" if a == "sync" else a
        if do == "play":
            at = max(at, shift, 0.0)  # their version can't start before its own beginning
        lead = max(SYNC_LEAD, _lead["s"]) if a == "sync" else _lead["s"] if do == "play" else 1.5
        when = now() + lead if do != "where" else 0
        mid = send(topic, secret, "me", do=do, when=when, at=round(at - shift, 2) if do == "play" else None) if do != "where" else ""
        if do != "where":
            jumped = "ok"
            if do == "play":
                player("pause")  # wait there, loading, until the shared moment
                jumped = player("seek", at)
            wait_until(when)
            if player(do) != "ok":
                return "I couldn't control the video here."
            if jumped != "ok":
                return f"This site won't let me jump. Go to {_clock_text(at)} by hand, then say check if we're in sync."
            time.sleep(SETTLE)
        r, mine = _answer(mid, REPLY_WAIT) if mid else ask(), player("where")
        if not r or not mine:
            return lost if do == "where" else "Done here, but " + lost
        if do == "play" and r.get("late", 0) > 0:
            _lead["s"] = min(12.0, LEAD + r["late"] + 2)  # their internet is slow: leave more time from now on
        if do == "pause":
            return "Paused for both of you."
        if r.get("seek") not in (None, "ok"):
            return f"Their site won't let me jump, so they need to go to {_clock_text(at - shift)} by hand."
        if r.get("stuck") or mine.get("stuck"):
            return f"{'Your' if mine.get('stuck') else 'Their'} video is still loading. Give it a moment, then say sync us up."
        if mine["playing"] != r["playing"]:
            return f"{'Yours' if mine['playing'] else 'Theirs'} is playing but {'theirs' if mine['playing'] else 'yours'} is paused. Say sync us up."
        g = gap(mine, r) - shift
        return "You're in step." if abs(g) <= 0.7 else f"{'You are' if g > 0 else name[0].upper() + name[1:] + ' is'} {abs(g):.1f} seconds ahead. Say sync us up to fix it."
    except Exception as exc:
        return f"That didn't work: {str(exc)[:100]}."


def setup_watch_together(partner: str = "") -> str:
    """Set up watching together: makes a folder with a small program to give to the other person.

    Args:
        partner: The other person's name.
    """
    import os
    import shutil
    import subprocess
    from pathlib import Path
    import activity
    import config
    import file_tools
    import turnctl
    topic, secret, _ = _setup()
    if not turnctl.ask_yes_no("I'll make a folder on your desktop with a small program for the other person. Whoever has it can play and pause your videos. Go ahead?"):
        return "Okay, I didn't."
    topic, secret = topic or "watch-" + secrets.token_urlsafe(18).replace("_", "x"), secret or secrets.token_urlsafe(32)
    d = file_tools.KNOWN["desktop"] / "Watch together"
    d.mkdir(exist_ok=True)
    shutil.copy2(Path(__file__), d / "watch_together.py")
    (d / "companion.json").write_text(json.dumps({"topic": topic, "secret": secret}), encoding="utf-8")
    (d / "Start.bat").write_text("@echo off\r\npip install --quiet winrt-runtime winrt-Windows.Media.Control winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams\r\npython \"%~dp0watch_together.py\" \"%~dp0companion.json\"\r\npause\r\n", encoding="ascii")
    (d / "Read me.txt").write_text("1. Install Python from python.org (tick 'Add to PATH').\n2. Each time you watch: double-click Start.bat, leave the window open, then open the video in your browser and play it for a second.\n3. Slow internet? Pick a lower video quality, so it doesn't stop to load.\n\nIt can only play, pause, jump in and report the position of the video on this PC. Close the window to stop it.\nKeep this folder private: whoever has it can control the videos.\n", encoding="utf-8")
    subprocess.run(["setx", "WATCH_SECRET", secret], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    s = json.loads(config.SETTINGS_FILE.read_text(encoding="utf-8")) if config.SETTINGS_FILE.exists() else {}
    activity.write_json_atomic(config.SETTINGS_FILE, {**s, "WATCH_TOPIC": topic, "WATCH_PARTNER": partner or s.get("WATCH_PARTNER", "")})
    return "There's a folder called Watch together on your desktop. Give it to them, for example on a USB stick, and don't post it anywhere. You only set this up once. Each time you watch, they double-click Start dot bat and you both open the video."


def start_background() -> None:
    topic, secret, _ = _setup()
    if topic and secret:
        threading.Thread(target=listen, args=(topic, secret, "me"), daemon=True, name="watch").start()


TOOLS = [watch_together, setup_watch_together]


_START = r"^(?:(?:hey|ok|okay)\s+)?(?:(?:can|could)\s+you\s+)?(?:please\s+)?"
_SYNC = re.compile(_START + r"(?:re-?\s?)?(?:sync|sink)\s+us(?:\s+(?:up|again|back))*(?:,?\s+please)?$|" + _START + r"(?:get|put|bring)\s+us\s+(?:back\s+)?in(?:to)?\s+(?:sync|step)(?:\s+again)?(?:,?\s+please)?$", re.I)
_CHECK = re.compile(_START + r"(?:check\s+(?:if|whether)\s+)?(?:are\s+we|we(?:'re|\s+are))\s+(?:still\s+)?in\s+(?:sync|step)$", re.I)
_MATCH = re.compile(r"^(?:(?:ok|okay|now)[,\s]+)*we(?:'re|\s+are)\s+(?:both\s+|now\s+)*(?:at|on)\s+the\s+same\s+(?:scene|spot|part|moment|frame|bit|place)(?:\s+now)?$", re.I)


def fast(text: str) -> str:
    t = text.strip().rstrip(".!?")
    if _SYNC.match(t):
        return watch_together("sync")
    if _CHECK.match(t):
        return watch_together("check")
    if _MATCH.match(t):
        return watch_together("match")
    if not re.search(r"\b(?:both\s+of\s+us|for\s+both|for\s+us\s+both|together)\b", t, re.I) or len(t.split()) > 16:
        return ""
    if re.search(r"\bset\s*up\s+watch(?:ing)?\s+together\b", t, re.I):
        return setup_watch_together()
    m = re.search(r"\b(unpause|resume|play|start|pause|stop)\b", t, re.I)
    if not m or not re.search(r"\b(?:video|movie|film|show|episode|it)\b", t, re.I):
        return ""
    p = re.search(r"\b(?:at|from)\s+(\d+(?::\d{2}){1,2}|.+?(?:minutes?|hours?|seconds?).*?)(?:\s+for\b|$)", t, re.I)
    return watch_together("pause" if m.group(1).lower() in ("pause", "stop") else "play", p.group(1) if p else "")


if __name__ == "__main__":
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    print("Watch together is running. Leave this window open. Ctrl+C stops it.")
    print(f"Clock checked: this PC is {sync_clock() * 1000:+.0f} ms off.")
    try:
        listen(cfg["topic"], cfg["secret"], "partner")
    except KeyboardInterrupt:
        pass
