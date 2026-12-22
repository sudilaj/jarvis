"""Google: Gmail (read only) and Calendar (read only), for "any new email?", "what's on today?" and the briefing.

Setup (one time, on the dashboard's Lab -> Connections):
1. console.cloud.google.com -> new project -> enable "Gmail API" and "Google Calendar API".
2. OAuth consent screen: External, add yourself as a test user.
3. Credentials -> Create OAuth client ID -> "Desktop app". Paste the Client ID and Client secret on the dashboard.
4. Press Connect and sign in. In Google's "testing" mode the sign-in lasts 7 days, then press Connect again.

The client secret is kept only in the user environment variable GOOGLE_CLIENT_SECRET (Google calls it a secret,
but for desktop apps it isn't really one). The sign-in token is in %LOCALAPPDATA%\\Jarvis\\google_token.json.
Read-only scopes: Jarvis can never send, delete or change mail or events.
"""
import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import requests

import config

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REDIRECT_URI = f"http://127.0.0.1:{getattr(config, 'DASHBOARD_PORT', 47821)}/google/callback"
SCOPES = ("https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/calendar.readonly "
          "https://www.googleapis.com/auth/userinfo.email openid")
TOKEN_PATH = config.APPDATA_DIR / "google_token.json"
_lock = threading.Lock()


class GoogleError(Exception):
    pass


def client_id() -> str:
    return (getattr(config, "GOOGLE_CLIENT_ID", "") or "").strip()


def client_secret() -> str:
    return config._env("GOOGLE_CLIENT_SECRET")


def connected() -> bool:
    return TOKEN_PATH.exists()


def account() -> str:
    try:
        return json.loads(TOKEN_PATH.read_text(encoding="utf-8")).get("email", "")
    except (OSError, ValueError):
        return ""


def login_url(cid: str) -> tuple[str, str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    q = {"client_id": cid, "response_type": "code", "redirect_uri": REDIRECT_URI, "scope": SCOPES, "access_type": "offline",
         "prompt": "consent", "code_challenge_method": "S256", "code_challenge": challenge, "state": state}
    return f"{AUTH_URL}?{urllib.parse.urlencode(q)}", state, verifier


def finish_login(cid: str, code: str, verifier: str) -> None:
    r = requests.post(TOKEN_URL, data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
                                       "client_id": cid, "client_secret": client_secret(), "code_verifier": verifier}, timeout=15)
    if r.status_code != 200:
        raise GoogleError(f"Google refused the sign-in ({r.status_code}): {r.text[:200]}")
    tok = r.json()
    email = ""
    try:
        email = requests.get("https://www.googleapis.com/oauth2/v3/userinfo",
                             headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=10).json().get("email", "")
    except Exception:
        pass
    _save(tok, {"email": email})


def disconnect() -> None:
    TOKEN_PATH.unlink(missing_ok=True)


def _save(tok: dict, old: dict | None = None) -> None:
    old = old or {}
    data = {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token") or old.get("refresh_token"),
            "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60, "email": old.get("email", "")}
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = TOKEN_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(TOKEN_PATH)


def _token(force: bool = False) -> str:
    with _lock:
        try:
            tok = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise GoogleError("Google isn't connected. Connect it on the dashboard: Lab, Connections.")
        if not force and time.time() < tok.get("expires_at", 0):
            return tok["access_token"]
        r = requests.post(TOKEN_URL, data={"grant_type": "refresh_token", "refresh_token": tok.get("refresh_token"),
                                           "client_id": client_id(), "client_secret": client_secret()}, timeout=15)
        if r.status_code != 200:
            raise GoogleError("Google signed me out (test-mode sign-ins last 7 days). Press Connect on the dashboard again.")
        _save(r.json(), tok)
        return r.json()["access_token"]


def _get(url: str, **params):
    r = requests.get(url, params=params, headers={"Authorization": f"Bearer {_token()}"}, timeout=15)
    if r.status_code == 401:
        r = requests.get(url, params=params, headers={"Authorization": f"Bearer {_token(True)}"}, timeout=15)
    if r.status_code >= 400:
        raise GoogleError(f"Google said {r.status_code}: {r.text[:150]}")
    return r.json()


# ------------------------------------------------------------------ data
def unread(n: int = 5) -> tuple[int, list[dict]]:
    base = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
    lst = _get(base, q="is:unread in:inbox newer_than:2d", maxResults=n)
    ids = [m["id"] for m in lst.get("messages", [])]
    total = lst.get("resultSizeEstimate", len(ids))

    def meta(mid):
        m = _get(f"{base}/{mid}", format="metadata", metadataHeaders=["From", "Subject"])
        h = {x["name"]: x["value"] for x in m.get("payload", {}).get("headers", [])}
        sender = h.get("From", "").split("<")[0].strip().strip('"') or h.get("From", "")
        return {"from": sender, "subject": h.get("Subject", "(no subject)"), "snippet": m.get("snippet", "")[:160]}
    with ThreadPoolExecutor(5) as pool:  # one at a time took ~10 s
        return total, list(pool.map(meta, ids))


def events(day: str = "today") -> list[dict]:
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if day == "tomorrow":
        start += timedelta(days=1)
    end = start + timedelta(days=1)
    tz = datetime.now().astimezone().tzinfo
    r = _get("https://www.googleapis.com/calendar/v3/calendars/primary/events", singleEvents="true", orderBy="startTime",
             timeMin=start.replace(tzinfo=tz).isoformat(), timeMax=end.replace(tzinfo=tz).isoformat(), maxResults=15)
    out = []
    for e in r.get("items", []):
        s = e.get("start", {})
        when = "all day" if "date" in s else datetime.fromisoformat(s["dateTime"]).strftime("%I:%M %p").lstrip("0")
        out.append({"when": when, "title": e.get("summary", "(busy)"), "where": e.get("location", "")})
    return out


# ------------------------------------------------------------------ tools
def check_email() -> str:
    """Say how many unread emails there are (last 2 days) and who they're from, with subjects. Read only."""
    try:
        total, msgs = unread()
    except GoogleError as exc:
        return str(exc)
    if not msgs:
        return "No unread email in the last two days."
    return f"{total} unread. " + " ".join(f"{m['from']}: {m['subject']}." for m in msgs)


def check_calendar(day: str = "today") -> str:
    """What's on the user's Google Calendar today or tomorrow. Read only.

    Args:
        day: "today" or "tomorrow".
    """
    try:
        ev = events("tomorrow" if "tomorrow" in (day or "").lower() else "today")
    except GoogleError as exc:
        return str(exc)
    if not ev:
        return f"Nothing on the calendar {day}."
    return " ".join(f"{e['when']}: {e['title']}{' at ' + e['where'] if e['where'] else ''}." for e in ev)
