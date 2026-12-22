"""Saved Netflix profiles for "open Netflix" / "open Netflix on <profile>".

%LOCALAPPDATA%\\Jarvis\\netflix_profiles.json holds [{name, pin, default}]. `pin` is the profile's PIN encrypted with
Windows DPAPI (empty when the profile has no lock), so it only decrypts for this Windows user on this PC.
Only netflix_open.py may call pin_for(); nothing here ever prints, logs or returns a PIN to the dashboard.
"""
import base64
import ctypes
import difflib
import json
import os
import re
import tempfile
from ctypes import wintypes

import config

PROFILES_FILE = config.APPDATA_DIR / "netflix_profiles.json"
_ENTROPY = b"Jarvis netflix pins v1"


class _Blob(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(func, data: bytes) -> bytes:
    def blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return _Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf
    src, _k1 = blob(data)
    ent, _k2 = blob(_ENTROPY)
    out = _Blob()
    if not func(ctypes.byref(src), None, ctypes.byref(ent), None, None, 1, ctypes.byref(out)):
        raise OSError("Windows couldn't encrypt or decrypt the saved PIN")
    try:
        return ctypes.string_at(out.data, out.cb)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


def _seal(pin: str) -> str:
    return base64.b64encode(_dpapi(ctypes.windll.crypt32.CryptProtectData, pin.encode())).decode("ascii")


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", (s or "").lower())


def _load() -> list[dict]:
    try:
        data = json.loads(PROFILES_FILE.read_text(encoding="utf-8"))
        return [p for p in data if isinstance(p, dict) and p.get("name")]
    except FileNotFoundError:
        return []


def _save(profiles: list[dict]) -> None:
    PROFILES_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=PROFILES_FILE.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(profiles, f, indent=2)
    os.replace(tmp, PROFILES_FILE)


def public_list() -> list[dict]:
    """What the dashboard may see: never the PIN, only whether there is one."""
    return [{"name": p["name"], "has_pin": bool(p.get("pin")), "default": bool(p.get("default"))} for p in _load()]


def names() -> list[str]:
    return [p["name"] for p in _load()]


def save_profile(name: str, pin: str = "", default: bool = False, clear_pin: bool = False) -> dict:
    """Add or update a profile. A blank PIN keeps the saved one (clear_pin removes it)."""
    name, pin = " ".join((name or "").split()), (pin or "").strip()
    if not _norm(name) or len(name) > 40:
        return {"ok": False, "message": "Type the profile's name exactly as Netflix shows it."}
    if pin and not re.fullmatch(r"\d{4}", pin):
        return {"ok": False, "message": "A Netflix PIN is 4 digits."}
    profiles = _load()
    old = next((p for p in profiles if _norm(p["name"]) == _norm(name)), None)
    entry = {"name": name, "pin": _seal(pin) if pin else ("" if clear_pin or not old else old.get("pin", "")),
             "default": bool(default) or (bool(old.get("default")) if old else not profiles)}
    if entry["default"]:
        for p in profiles:
            p["default"] = False
    if old:
        profiles[profiles.index(old)] = entry
    else:
        profiles.append(entry)
    _save(profiles)
    return {"ok": True, "message": f"Saved {name}. Say \"Hey Jarvis, open Netflix\"" +
            ("" if entry["default"] else f" on {name}") + ".", "profiles": public_list()}


def delete_profile(name: str) -> dict:
    profiles = _load()
    keep = [p for p in profiles if p["name"] != name]
    if len(keep) == len(profiles):
        return {"ok": False, "message": f"No saved profile called '{name}'."}
    if keep and not any(p.get("default") for p in keep):
        keep[0]["default"] = True
    _save(keep)
    return {"ok": True, "message": f"Deleted {name}.", "profiles": public_list()}


def find(spoken: str = ""):
    """The profile meant by a spoken name; empty = the default profile. None when unknown."""
    profiles = _load()
    q = _norm(spoken)
    if not q:
        return next((p for p in profiles if p.get("default")), profiles[0] if profiles else None)
    for p in profiles:
        if _norm(p["name"]) == q:
            return p
    best = difflib.get_close_matches(q, [_norm(p["name"]) for p in profiles], n=1, cutoff=0.7)
    return next((p for p in profiles if _norm(p["name"]) == best[0]), None) if best else None


def pin_for(profile: dict) -> str:
    return _dpapi(ctypes.windll.crypt32.CryptUnprotectData, base64.b64decode(profile["pin"])).decode() \
        if profile.get("pin") else ""
