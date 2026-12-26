"""The people you message: one name, their name in each app, nicknames, and the ways speech-to-text has misheard them.

%LOCALAPPDATA%\\Jarvis\\people.json, plus everyone saved under Apps -> Discord -> Friends (read live, never copied).
Matching: exact, then by sound, then fuzzy (84 % or more).
"""
import difflib
import json
import re

import config

FILE = config.APPDATA_DIR / "people.json"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def sound(s: str) -> str:
    s = _norm(s)
    for a, b in (("dh", "d"), ("th", "t"), ("ph", "f"), ("ck", "k"), ("x", "ks"), ("ee", "i"), ("ea", "i"), ("oo", "u"), ("ou", "u"), ("w", "v"), ("z", "s"),
                 ("c", "k"), ("q", "k"), ("y", "i")):
        s = s.replace(a, b)
    s = re.sub(r"(.)\1+", r"\1", s)
    return s[:1] + re.sub(r"h", "", s[1:])


def _own() -> list[dict]:
    try:
        return [p for p in json.loads(FILE.read_text(encoding="utf-8")) if p.get("name")]
    except (OSError, ValueError):
        return []


def _save(items) -> None:
    import activity
    activity.write_json_atomic(FILE, items)


def load() -> list[dict]:
    """Everyone: {"name", "discord", "whatsapp", "nicknames", "heard"}"""
    out = [{"discord": "", "whatsapp": "", "nicknames": [], "heard": [], **p} for p in _own()]
    try:
        import discord_store
        for c in discord_store.load_discord_contacts():
            known = next((p for p in out if _norm(c["username"]) == _norm(p["discord"]) or _norm(c["nickname"]) == _norm(p["name"])), None)
            if known:
                known["discord"] = known["discord"] or c["username"]
                if _norm(c["nickname"]) != _norm(known["name"]):
                    known["nicknames"] = [*known["nicknames"], c["nickname"]]
            else:
                out.append({"name": c["nickname"], "discord": c["username"], "whatsapp": "", "nicknames": [], "heard": []})
    except Exception:
        pass
    return out


def _names(p: dict) -> list[str]:
    return [n for n in (p["name"], p["discord"], p["whatsapp"], *p["nicknames"], *p["heard"]) if n]


def find(spoken: str):
    """(person, how sure: "exact" | "sound" | "fuzzy") or (None, '')."""
    q = _norm(re.sub(r"^(?:my\s+(?:friend|mate|brother|sister)\s+)", "", spoken or "", flags=re.I))
    if not q:
        return None, ""
    everyone = load()
    for p in everyone:
        if q in map(_norm, _names(p)):
            return p, "exact"
    hits = [p for p in everyone if len(q) >= 3 and sound(q) in {sound(n) for n in _names(p)}]
    if len(hits) == 1:
        return hits[0], "sound"
    best = sorted(((max(difflib.SequenceMatcher(None, q, _norm(n)).ratio() for n in _names(p)), i) for i, p in enumerate(everyone)), reverse=True)
    if best and best[0][0] >= 0.84 and (len(best) == 1 or best[0][0] - best[1][0] >= 0.05):
        return everyone[best[0][1]], "fuzzy"
    return None, ""


def same(a: str, b: str) -> bool:
    x, y = find(a)[0], find(b)[0]
    return bool(x and y and x["name"] == y["name"])


def by_app(app: str, shown: str):
    """The person whose name in this app is exactly `shown`, or None. Used for incoming messages: no guessing."""
    key = "discord" if app == "discord" else "whatsapp"
    q = _norm(shown)
    for p in load():
        if q and q in {_norm(x) for x in (p[key], p["name"], *p["nicknames"]) if x}:
            return p
    return None


def _edit(name: str) -> tuple[list, dict]:
    items = _own()
    p = next((x for x in items if _norm(x["name"]) == _norm(name)), None)
    if p is None:
        full = find(name)[0]
        p = {"name": full["name"] if full else name.strip(), "discord": (full or {}).get("discord", ""), "whatsapp": "", "nicknames": [], "heard": []}
        items.append(p)
    return items, p


def heard_as(name: str, spoken: str) -> None:
    """A guess was confirmed: remember this spelling for next time."""
    if _norm(spoken) in ("", _norm(name)):
        return
    items, p = _edit(name)
    if _norm(spoken) not in map(_norm, p.setdefault("heard", [])):
        p["heard"] = (p["heard"] + [spoken.strip()])[-8:]
        _save(items)


def save_person(name: str, whatsapp: str = "", discord: str = "", nickname: str = "") -> str:
    """Save or update someone the user messages, so their name always reaches the right chat.

    Args:
        name: What the user calls them.
        whatsapp: Their exact name in WhatsApp, if given.
        discord: Their exact Discord username, if given.
        nickname: Another name for them, if given.
    """
    if not name.strip():
        return "Who should I save?"
    items, p = _edit(name)
    if whatsapp:
        p["whatsapp"] = whatsapp.strip()
    if discord:
        p["discord"] = discord.strip().lstrip("@")
    if nickname and _norm(nickname) not in map(_norm, p["nicknames"]):
        p["nicknames"].append(nickname.strip())
    _save(items)
    apps = [a for a, v in (("WhatsApp", p["whatsapp"]), ("Discord", p["discord"])) if v]
    return f"Saved {p['name']}" + (f" for {' and '.join(apps)}." if apps else ".")


def hint_names() -> list[str]:
    """Names for speech-to-text, the WhatsApp ones too ("Sunny Day" came back as "sunnyday"), without emojis."""
    out = []
    for p in load():
        for n in (p["name"], re.sub(r"[^\w\s'.-]", "", p["whatsapp"]).strip()):
            if n and _norm(n) not in map(_norm, out):
                out.append(n)
    return out[:24]


TOOLS = [save_person]
