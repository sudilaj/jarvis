"""Optional Spotify Web API connection: exact songs, your playlists, artists, queue and Spotify's own volume.

Setup (dashboard -> Settings -> Spotify): make a free app at developer.spotify.com/dashboard, add the redirect URI
http://127.0.0.1:47821/spotify/callback, paste its Client ID, press Connect. Spotify only allows playback control
for Premium accounts. Login is PKCE, so no client secret is stored. Token: %LOCALAPPDATA%\\Jarvis\\spotify_token.json.
When it isn't connected (or fails) Jarvis falls back to clicking in the Spotify app.
"""
import base64
import difflib
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.parse

import requests

import config

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
REDIRECT_URI = f"http://127.0.0.1:{getattr(config, 'DASHBOARD_PORT', 47821)}/spotify/callback"
SCOPES = "user-read-playback-state user-modify-playback-state user-read-currently-playing playlist-read-private user-library-read"
TOKEN_PATH = config.APPDATA_DIR / "spotify_token.json"
_lock = threading.Lock()


class SpotifyError(Exception):
    pass


def client_id() -> str:
    return (getattr(config, "SPOTIFY_CLIENT_ID", "") or "").strip()


def connected() -> bool:
    return bool(client_id()) and TOKEN_PATH.exists()


def login_url(cid: str) -> tuple[str, str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    q = {"client_id": cid, "response_type": "code", "redirect_uri": REDIRECT_URI, "scope": SCOPES,
         "code_challenge_method": "S256", "code_challenge": challenge, "state": state}
    return f"{AUTH_URL}?{urllib.parse.urlencode(q)}", state, verifier


def finish_login(cid: str, code: str, verifier: str) -> None:
    r = requests.post(TOKEN_URL, data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
                                       "client_id": cid, "code_verifier": verifier}, timeout=10)
    if r.status_code != 200:
        raise SpotifyError(f"Spotify refused the login ({r.status_code}): {r.text[:200]}")
    _save(r.json())


def disconnect() -> None:
    TOKEN_PATH.unlink(missing_ok=True)


def _save(tok: dict, old: dict | None = None) -> None:
    data = {"access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token") or (old or {}).get("refresh_token"),
            "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60}
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = TOKEN_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(TOKEN_PATH)


def _token(force_refresh: bool = False) -> str:
    with _lock:
        try:
            tok = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise SpotifyError("Spotify isn't connected.")
        if not force_refresh and time.time() < tok.get("expires_at", 0):
            return tok["access_token"]
        r = requests.post(TOKEN_URL, data={"grant_type": "refresh_token", "refresh_token": tok.get("refresh_token"),
                                           "client_id": client_id()}, timeout=10)
        if r.status_code != 200:
            raise SpotifyError("Spotify logged me out. Reconnect it in the dashboard's Settings.")
        new = r.json()
        _save(new, tok)
        return new["access_token"]


def _call(method: str, path: str, **kw):
    r = requests.request(method, API + path, headers={"Authorization": f"Bearer {_token()}"}, timeout=10, **kw)
    if r.status_code == 401:
        r = requests.request(method, API + path, headers={"Authorization": f"Bearer {_token(True)}"}, timeout=10, **kw)
    if r.status_code == 204 or not r.content:
        if r.status_code >= 400:
            raise SpotifyError(f"Spotify said {r.status_code}")
        return None
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 400:
        err = (data.get("error") or {}) if isinstance(data, dict) else {}
        reason = err.get("reason") or ""
        raise SpotifyError({"PREMIUM_REQUIRED": "Spotify says that needs Premium.",
                            "NO_ACTIVE_DEVICE": "Spotify isn't open anywhere."}.get(reason)
                           or f"Spotify said {r.status_code}: {err.get('message') or r.text[:120]}")
    return data


def _norm(s: str) -> str:
    s = re.sub(r"\(.*?\)|\[.*?\]|-\s*(?:remaster(?:ed)?|live|radio edit|single version).*$", "", (s or "").lower())
    return " ".join(re.findall(r"[a-z0-9']+", s))


def _ratio(a: str, b: str) -> float:
    return 100 * difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def split_query(q: str) -> tuple[str, str]:
    m = re.match(r"^(?P<song>.+?)\s+by\s+(?P<artist>.+)$", q.strip(), re.I)
    return (m.group("song"), m.group("artist")) if m else (q.strip(), "")


def find_track(query: str) -> dict | None:
    song, artist = split_query(query)
    searches = [f'track:"{song}" artist:"{artist}"', query] if artist else [query]
    best, best_s = None, -1.0
    for s in searches:
        items = ((_call("GET", "/search", params={"q": s, "type": "track", "limit": 10}) or {})
                 .get("tracks") or {}).get("items") or []
        for it in items:
            sc = _ratio(song, it.get("name", ""))
            if artist:
                sc += 0.6 * max((_ratio(artist, a.get("name", "")) for a in it.get("artists", [])), default=0)
            sc += it.get("popularity", 0) * 0.05
            if sc > best_s:
                best, best_s = it, sc
        if best is not None and best_s >= 90:
            break
    return best


def find_artist(name: str) -> dict | None:
    items = ((_call("GET", "/search", params={"q": name, "type": "artist", "limit": 5}) or {})
             .get("artists") or {}).get("items") or []
    items = [a for a in items if _ratio(name, a.get("name", "")) >= 80]
    return max(items, key=lambda a: a.get("popularity", 0)) if items else None


def find_playlist(name: str) -> dict | None:
    best, best_s = None, 0.0
    for off in (0, 50):
        items = (_call("GET", "/me/playlists", params={"limit": 50, "offset": off}) or {}).get("items") or []
        for p in items:
            if not p:
                continue
            s = _ratio(name, p.get("name", ""))
            if _norm(name) and _norm(name) in _norm(p.get("name", "")):
                s = max(s, 90)
            if s > best_s:
                best, best_s = p, s
        if len(items) < 50:
            break
    return best if best_s >= 75 else None


def describe(track: dict) -> str:
    artists = [a.get("name", "") for a in track.get("artists", [])][:2]
    return f"{track.get('name', '')} by {' and '.join(artists)}" if artists else track.get("name", "")


def _device() -> str | None:
    def pick():
        devs = (_call("GET", "/me/player/devices") or {}).get("devices") or []
        act = [d for d in devs if d.get("is_active")]
        if act:
            return act[0]["id"]
        host = os.environ.get("COMPUTERNAME", "").lower()
        comp = sorted([d for d in devs if d.get("type") == "Computer"], key=lambda d: host not in d.get("name", "").lower())
        return (comp or devs or [{}])[0].get("id")
    dev = pick()
    if dev:
        return dev
    os.startfile("spotify:")  # Spotify only shows up as a device once its app runs
    for _ in range(20):
        time.sleep(0.75)
        dev = pick()
        if dev:
            return dev
    return None


def play(body: dict | None = None) -> None:
    dev = _device()
    if not dev:
        raise SpotifyError("I couldn't find Spotify running anywhere to play on.")
    _call("PUT", "/me/player/play", params={"device_id": dev}, json=body or {})


def queue(uri: str) -> None:
    dev = _device()
    _call("POST", "/me/player/queue", params={"uri": uri, **({"device_id": dev} if dev else {})})


def now_playing() -> tuple[str, str] | None:
    d = _call("GET", "/me/player/currently-playing") or {}
    it = d.get("item") or {}
    if not d.get("is_playing") or not it.get("name"):
        return None
    return it["name"], ", ".join(a.get("name", "") for a in it.get("artists", [])[:2])


def get_volume() -> int | None:
    return ((_call("GET", "/me/player") or {}).get("device") or {}).get("volume_percent")


def set_volume(pct: int) -> int:
    pct = max(0, min(100, int(pct)))
    dev = _device()
    if not dev:
        raise SpotifyError("Spotify isn't open anywhere.")
    _call("PUT", "/me/player/volume", params={"volume_percent": pct, "device_id": dev})
    return pct


def play_liked() -> str:
    """Liked Songs, shuffled (newest 200)."""
    import random
    uris = []
    for off in range(0, 200, 50):
        try:
            items = (_call("GET", "/me/tracks", params={"limit": 50, "offset": off}) or {}).get("items", [])
        except SpotifyError:
            if off:
                break
            raise SpotifyError("I'm not allowed to read your liked songs yet. Press Connect again under Settings, Spotify")
        uris += [i["track"]["uri"] for i in items if (i.get("track") or {}).get("uri")]
        if len(items) < 50:
            break
    if not uris:
        raise SpotifyError("You have no liked songs yet.")
    random.shuffle(uris)
    play({"uris": uris[:100]})
    return "Playing your liked songs"


def play_request(query: str, kind: str = "auto") -> str:
    """Play a song / playlist / artist by name through the API. Returns a reply. Raises SpotifyError."""
    q = query.strip()
    if re.fullmatch(r"(?:my\s+)?(?:liked|saved|favou?rite)\s+(?:songs?|tracks?|music)", q, re.I):
        return play_liked()
    if kind in ("playlist", "auto") and (kind == "playlist" or re.search(r"\bplaylist\b", q, re.I)):
        name = re.sub(r"\b(?:my|the)\b|\bplaylist\b", "", q, flags=re.I).strip()
        pl = find_playlist(name)
        if pl:
            play({"context_uri": pl["uri"]})
            return f"Playing your {pl['name']} playlist"
        if kind == "playlist":
            raise SpotifyError(f"I couldn't find a playlist called {name}.")
    if kind == "artist":
        a = find_artist(q)
        if not a:
            raise SpotifyError(f"I couldn't find the artist {q}.")
        play({"context_uri": a["uri"]})
        return f"Playing {a['name']}"
    t = find_track(q)
    if not t:
        if kind == "auto":
            a = find_artist(q)
            if a:
                play({"context_uri": a["uri"]})
                return f"Playing {a['name']}"
        raise SpotifyError(f"Spotify found nothing for {q}.")
    play({"uris": [t["uri"]]})
    return f"Playing {describe(t)}"
