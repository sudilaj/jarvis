"""Saved Discord voice channels (nickname -> server ID + channel ID).

Stored in %LOCALAPPDATA%\\Jarvis\\discord_channels.json and re-read on every call, so changes made in the
dashboard work in Jarvis straight away without a restart.
"""
import difflib
import json
import os
import re
import tempfile

import config

DISCORD_CHANNELS_FILE = config.APPDATA_DIR / "discord_channels.json"
_ID = re.compile(r"^\d{15,22}$")
_LINK = re.compile(r"discord://-/channels/(\d+)/(\d+)")


def _seed() -> list[dict]:
    """First run: migrate the hard-coded shortcuts from config.DISCORD_CHANNELS."""
    out = []
    for name, link in getattr(config, "DISCORD_CHANNELS", {}).items():
        m = _LINK.search(link)
        if m:
            out.append({"name": name, "server_id": m.group(1), "channel_id": m.group(2)})
    return out


def load_discord_channels() -> list[dict]:
    try:
        data = json.loads(DISCORD_CHANNELS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [c for c in data if isinstance(c, dict) and c.get("name") and c.get("server_id") and c.get("channel_id")]
    except FileNotFoundError:
        seeded = _seed()
        save_discord_channels(seeded)
        return seeded
    except (OSError, ValueError) as exc:
        print(f"[discord] couldn't read {DISCORD_CHANNELS_FILE}: {exc}")
    return []


def save_discord_channels(channels: list[dict]) -> None:
    DISCORD_CHANNELS_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DISCORD_CHANNELS_FILE.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(channels, f, indent=2)
    os.replace(tmp, DISCORD_CHANNELS_FILE)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def add_channel(name: str, server_id: str, channel_id: str) -> dict:
    name = " ".join((name or "").split())
    server_id, channel_id = (server_id or "").strip(), (channel_id or "").strip()
    if not name:
        return {"ok": False, "message": "Give the channel a nickname."}
    if not _ID.match(server_id):
        return {"ok": False, "message": "Server ID should be a long number (15-22 digits)."}
    if not _ID.match(channel_id):
        return {"ok": False, "message": "Voice Channel ID should be a long number (15-22 digits)."}
    chans = [c for c in load_discord_channels() if _norm(c["name"]) != _norm(name)]
    chans.append({"name": name, "server_id": server_id, "channel_id": channel_id})
    save_discord_channels(chans)
    return {"ok": True, "message": f"Saved '{name}'. Say \"Hey Jarvis, join {name}\".", "channels": chans}


def delete_channel(name: str) -> dict:
    chans = load_discord_channels()
    keep = [c for c in chans if c["name"] != name]
    if len(keep) == len(chans):
        return {"ok": False, "message": f"No saved channel called '{name}'."}
    save_discord_channels(keep)
    return {"ok": True, "message": f"Deleted '{name}'.", "channels": keep}


def find_channel(spoken: str):
    """Exact (ignoring case/spaces), then substring, then fuzzy match. Returns the entry or None."""
    chans = load_discord_channels()
    q = _norm(spoken)
    for word in ("voicechannel", "vc", "ondiscord", "discord", "channel", "server"):  # "sample channel vc"
        if q.endswith(word) and len(q) > len(word) + 2:
            q = q[: -len(word)]
    if not q:
        return None
    for c in chans:
        if _norm(c["name"]) == q:
            return c
    for c in chans:
        n = _norm(c["name"])
        if len(q) >= 4 and (q in n or n in q):
            return c
    names = {_norm(c["name"]): c for c in chans}
    best = difflib.get_close_matches(q, list(names), n=1, cutoff=0.72)
    return names[best[0]] if best else None


def names() -> list[str]:
    return [c["name"] for c in load_discord_channels()]


# ---------------------------------------------------------------------------
# Friends: spoken nickname -> exact Discord username (so gamer tags are never misspelled)
# ---------------------------------------------------------------------------
DISCORD_CONTACTS_FILE = config.APPDATA_DIR / "discord_contacts.json"


def load_discord_contacts() -> list[dict]:
    try:
        data = json.loads(DISCORD_CONTACTS_FILE.read_text(encoding="utf-8"))
        return [c for c in data if isinstance(c, dict) and c.get("nickname") and c.get("username")]
    except (OSError, ValueError):
        return []


def save_discord_contacts(contacts: list[dict]) -> None:
    DISCORD_CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DISCORD_CONTACTS_FILE.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(contacts, f, indent=2)
    os.replace(tmp, DISCORD_CONTACTS_FILE)


def add_contact(nickname: str, username: str) -> dict:
    nickname, username = " ".join((nickname or "").split()), (username or "").strip().lstrip("@")
    if not nickname or not username:
        return {"ok": False, "message": "Fill in both the spoken nickname and the exact Discord username."}
    if len(username) > 40 or any(ch in username for ch in "\r\n\t"):
        return {"ok": False, "message": "That doesn't look like a Discord username."}
    cs = [c for c in load_discord_contacts() if _norm(c["nickname"]) != _norm(nickname)]
    cs.append({"nickname": nickname, "username": username})
    save_discord_contacts(cs)
    return {"ok": True, "message": f"Saved: '{nickname}' -> {username}.", "contacts": cs}


def delete_contact(nickname: str) -> dict:
    cs = load_discord_contacts()
    keep = [c for c in cs if c["nickname"] != nickname]
    if len(keep) == len(cs):
        return {"ok": False, "message": f"No saved friend called '{nickname}'."}
    save_discord_contacts(keep)
    return {"ok": True, "message": f"Deleted '{nickname}'.", "contacts": keep}


def resolve_contact(spoken: str) -> tuple[str, bool]:
    """Returns (username, matched_saved). Exact, then fuzzy on nickname and username; else the spoken name as-is."""
    q = _norm(spoken)
    cs = load_discord_contacts()
    for c in cs:
        if q in (_norm(c["nickname"]), _norm(c["username"])):
            return c["username"], True
    keys = {}
    for c in cs:
        keys[_norm(c["nickname"])] = c
        keys[_norm(c["username"])] = c
    best = difflib.get_close_matches(q, list(keys), n=1, cutoff=0.7) if q else []
    if best:
        return keys[best[0]]["username"], True
    return (spoken or "").strip().lstrip("@"), False


def contact_names() -> list[str]:
    return [f"{c['nickname']} ({c['username']})" if _norm(c["nickname"]) != _norm(c["username"]) else c["username"]
            for c in load_discord_contacts()]
