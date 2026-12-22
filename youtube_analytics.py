"""YouTube channel analytics for Jarvis (read-only), using Google's official APIs.

Setup (once): put a Google Cloud "Desktop app" OAuth client JSON on the dashboard's YouTube page, then press
"Connect a channel" and sign in for each channel. Tokens are saved per channel in
%LOCALAPPDATA%\\Jarvis\\youtube\\ and only allow READING channel data.
"""
import difflib
import json
import re
from datetime import date, timedelta

import config

DIR = config.APPDATA_DIR / "youtube"
CLIENT_FILE = DIR / "client_secret.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]


# ---------------------------------------------------------------------------
# Setup / accounts
# ---------------------------------------------------------------------------
def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "channel"


def save_client_secret(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError:
        return {"ok": False, "message": "That isn't valid JSON. Paste the whole downloaded client_secret file."}
    if "installed" not in data:
        kind = next(iter(data), "?")
        return {"ok": False, "message": f"This is a '{kind}' client. Create the OAuth client as type 'Desktop app'."}
    DIR.mkdir(parents=True, exist_ok=True)
    CLIENT_FILE.write_text(json.dumps(data), encoding="utf-8")
    return {"ok": True, "message": "Google client saved. Now press Connect a channel."}


def channels() -> list[dict]:
    out = []
    for p in sorted(DIR.glob("token_*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({"id": d.get("channel_id", ""), "title": d.get("channel_title", p.stem), "file": p.name})
        except (OSError, ValueError):
            pass
    return out


def status() -> dict:
    return {"client": CLIENT_FILE.exists(), "channels": channels()}


def connect_channel() -> dict:
    """Opens Google sign-in in the browser; the user picks the channel (brand account) to connect."""
    if not CLIENT_FILE.exists():
        return {"ok": False, "message": "Add your Google client JSON first."}
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=300, prompt="consent select_account",
                                  success_message="Jarvis is connected to your channel. You can close this tab.")
    yt = _build("youtube", "v3", creds)
    items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
    if not items:
        return {"ok": False, "message": "That Google account has no YouTube channel. Pick the channel's account when signing in."}
    ch = items[0]
    data = json.loads(creds.to_json())
    data.update(channel_id=ch["id"], channel_title=ch["snippet"]["title"])
    (DIR / f"token_{_slug(ch['snippet']['title'])}.json").write_text(json.dumps(data), encoding="utf-8")
    return {"ok": True, "message": f"Connected {ch['snippet']['title']}.", **status()}


def remove_channel(file: str) -> dict:
    p = DIR / file
    if p.parent != DIR or not p.name.startswith("token_") or not p.exists():
        return {"ok": False, "message": "No such channel."}
    p.unlink()
    return {"ok": True, "message": "Channel disconnected.", **status()}


def _build(api, version, creds):
    from googleapiclient.discovery import build
    return build(api, version, credentials=creds, cache_discovery=False)


def _creds(entry: dict):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    path = DIR / entry["file"]
    data = json.loads(path.read_text(encoding="utf-8"))
    creds = Credentials.from_authorized_user_info(data, SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        data.update(json.loads(creds.to_json()))
        path.write_text(json.dumps(data), encoding="utf-8")
    return creds


def _find(name: str):
    chans = channels()
    if not chans:
        return None, "No YouTube channels are connected yet. Connect one on the dashboard's YouTube page."
    if not name.strip():
        if len(chans) == 1:
            return chans[0], ""
        return None, "Which channel? Connected: " + ", ".join(c["title"] for c in chans) + "."
    q = re.sub(r"[^a-z0-9]", "", name.lower())
    norm = {re.sub(r"[^a-z0-9]", "", c["title"].lower()): c for c in chans}
    for n, c in norm.items():
        if q and (q == n or q in n or n in q):
            return c, ""
    best = difflib.get_close_matches(q, list(norm), n=1, cutoff=0.6)
    if best:
        return norm[best[0]], ""
    return None, f"I don't have a channel called '{name}' connected. Connected: " + ", ".join(c["title"] for c in chans) + "."


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
_METRICS = "views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost,likes,comments,shares"


def _totals(ya, start: date, end: date) -> dict:
    r = ya.reports().query(ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(),
                           metrics=_METRICS).execute()
    names = [h["name"] for h in r.get("columnHeaders", [])]
    row = (r.get("rows") or [[0] * len(names)])[0]
    return dict(zip(names, row))


def breakdown(channel: str = "", days: int = 28) -> dict:
    entry, err = _find(channel)
    if not entry:
        return {"ok": False, "message": err}
    days = max(1, min(int(days or 28), 365))
    creds = _creds(entry)
    yt, ya = _build("youtube", "v3", creds), _build("youtubeAnalytics", "v2", creds)

    ch = yt.channels().list(part="statistics,contentDetails,snippet", id=entry["id"]).execute()["items"][0]
    st = ch["statistics"]
    end = date.today()
    start = end - timedelta(days=days - 1)
    cur = _totals(ya, start, end)
    prev = _totals(ya, start - timedelta(days=days), start - timedelta(days=1))

    top = ya.reports().query(ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(),
                             metrics="views,averageViewDuration", dimensions="video", sort="-views",
                             maxResults=5).execute().get("rows") or []
    titles = {}
    if top:
        vids = yt.videos().list(part="snippet", id=",".join(r[0] for r in top)).execute().get("items", [])
        titles = {v["id"]: v["snippet"]["title"] for v in vids}
    top_videos = [{"title": titles.get(r[0], r[0]), "views": int(r[1]), "avg_view_s": int(r[2])} for r in top]

    # Newest uploads with live counts (analytics lag ~2 days, these don't).
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    pl = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=6).execute().get("items", [])
    recent = []
    if pl:
        vids = yt.videos().list(part="snippet,statistics,status", id=",".join(i["contentDetails"]["videoId"] for i in pl)).execute()
        for v in vids.get("items", []):
            if v["status"].get("privacyStatus") != "public":
                continue
            recent.append({"title": v["snippet"]["title"], "published": v["snippet"]["publishedAt"][:10],
                           "views": int(v["statistics"].get("viewCount", 0)), "likes": int(v["statistics"].get("likeCount", 0))})

    demo = ya.reports().query(ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(),
                              metrics="viewerPercentage", dimensions="ageGroup,gender", sort="-viewerPercentage",
                              maxResults=3).execute().get("rows") or []
    audience = [{"age": r[0].replace("age", "").replace("-", " to "), "gender": r[1], "pct": round(float(r[2]))} for r in demo]

    report = {
        "ok": True, "channel": ch["snippet"]["title"], "days": days, "start": start.isoformat(), "end": end.isoformat(),
        "subscribers": int(st.get("subscriberCount", 0)), "total_views": int(st.get("viewCount", 0)),
        "videos": int(st.get("videoCount", 0)), "period": cur, "previous": prev,
        "top_videos": top_videos, "recent": recent, "audience": audience,
    }
    report["summary"] = _speak(report)
    return report


def _pct(a, b) -> str:
    if not b:
        return ""
    ch = round((a - b) / b * 100)
    return f", {'up' if ch >= 0 else 'down'} {abs(ch)} percent on the {''}period before"


def _n(x) -> str:
    x = int(x)
    return f"{x / 1000:.1f}K".replace(".0K", "K") if x >= 1000 else str(x)


def _speak(r: dict) -> str:
    c, p = r["period"], r["previous"]
    views = int(c.get("views", 0))
    parts = [f"{r['channel']}, last {r['days']} days: {_n(views)} views{_pct(views, int(p.get('views', 0)))}."]
    gained, lost = int(c.get("subscribersGained", 0)), int(c.get("subscribersLost", 0))
    parts.append(f"{gained} new subscribers and {lost} lost, {_n(r['subscribers'])} in total.")
    avd = int(c.get("averageViewDuration", 0))
    hours = int(c.get("estimatedMinutesWatched", 0)) / 60
    parts.append(f"Average view {avd} seconds, {hours:.0f} hours watched, {int(c.get('likes', 0))} likes.")
    if r["top_videos"]:
        best = "; ".join(f"{v['title']} with {_n(v['views'])}" for v in r["top_videos"][:3])
        parts.append(f"Top videos: {best}.")
    if len(r["top_videos"]) >= 4:
        w = r["top_videos"][-1]
        parts.append(f"Lowest of the top five: {w['title']} at {_n(w['views'])}.")
    if r["recent"]:
        n = r["recent"][0]
        parts.append(f"Newest upload, {n['title']}, has {_n(n['views'])} views so far.")
    if r["audience"]:
        a = r["audience"][0]
        parts.append(f"Biggest audience: {a['gender']} aged {a['age']}, {a['pct']} percent.")
    parts.append("Detailed numbers run about two days behind.")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Jarvis tool
# ---------------------------------------------------------------------------
def get_youtube_analytics(channel: str = "", days: int = 28) -> str:
    """Gets a YouTube channel's analytics breakdown: views, subscribers gained/lost, watch time, top videos,
    newest uploads and audience. Read-only.

    Args:
        channel: The channel's name, e.g. 'Caught On Stream'. Leave empty if only one channel is connected.
        days: How many days to cover, e.g. 7 for "this week", 28 (default) for "this month", 1 for "yesterday".
    """
    try:
        r = breakdown(channel, days)
    except Exception as exc:
        msg = str(exc)
        if "invalid_grant" in msg or "expired" in msg.lower():
            return "My access to that channel has expired; reconnect it on the dashboard's YouTube page."
        return f"Error while running get_youtube_analytics: {msg[:200]}"
    return r["summary"] if r.get("ok") else r["message"]
