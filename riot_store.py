"""Saved Riot accounts for "open Valorant on <name>".

%LOCALAPPDATA%\\Jarvis\\riot_accounts.json holds [{name, secret, riot_id}]. `secret` is the login username + password
encrypted with Windows DPAPI, so it only decrypts for this Windows user on this PC. The file is re-read on every call.
Only riot_login.py may call credentials(); nothing here ever prints, logs or returns a password to the dashboard.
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

ACCOUNTS_FILE = config.APPDATA_DIR / "riot_accounts.json"
_ENTROPY = b"Jarvis riot accounts v1"


class _Blob(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(func, data: bytes) -> bytes:
    def blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return _Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf
    src, _keep1 = blob(data)
    ent, _keep2 = blob(_ENTROPY)
    out = _Blob()
    if not func(ctypes.byref(src), None, ctypes.byref(ent), None, None, 1, ctypes.byref(out)):  # 1 = never show UI
        raise OSError("Windows couldn't encrypt or decrypt the saved login")
    try:
        return ctypes.string_at(out.data, out.cb)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


def _seal(username: str, password: str) -> str:
    raw = json.dumps({"u": username, "p": password}).encode("utf-8")
    return base64.b64encode(_dpapi(ctypes.windll.crypt32.CryptProtectData, raw)).decode("ascii")


def _open(secret: str) -> tuple[str, str]:
    d = json.loads(_dpapi(ctypes.windll.crypt32.CryptUnprotectData, base64.b64decode(secret)))
    return d["u"], d["p"]


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", (s or "").lower())


def _load() -> list[dict]:
    try:
        data = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
        return [a for a in data if isinstance(a, dict) and a.get("name") and a.get("secret")]
    except FileNotFoundError:
        return []  # any other problem is raised, so a damaged file is never overwritten with an empty list


def _save(accounts: list[dict]) -> None:
    ACCOUNTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ACCOUNTS_FILE.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(accounts, f, indent=2)
    os.replace(tmp, ACCOUNTS_FILE)


def public_list() -> list[dict]:
    """What the dashboard may see: no passwords, and only the first letters of the username."""
    out = []
    for a in _load():
        try:
            user = _open(a["secret"])[0]
            shown = user[:2] + "•" * 6
        except Exception:
            shown = "can't be read on this PC - add it again"
        out.append({"name": a["name"], "username": shown, "riot_id": a.get("riot_id", "")})
    return out


def names() -> list[str]:
    return [a["name"] for a in _load()]


def save_account(name: str, username: str, password: str) -> dict:
    """Add an account, or replace the one with the same name. A blank username/password keeps the saved one."""
    name, username = " ".join((name or "").split()), (username or "").strip()
    if not _norm(name) or len(name) > 40:
        return {"ok": False, "message": "Give the account a name you can say out loud."}
    accounts = _load()
    old = next((a for a in accounts if _norm(a["name"]) == _norm(name)), None)
    if old and (not username or not password):
        try:
            u, p = _open(old["secret"])
        except Exception:
            u, p = "", ""
        username, password = username or u, password or p
    if not username or not password:
        return {"ok": False, "message": "Fill in the login username and password."}
    if any(ord(ch) < 32 for ch in username + password) or len(username) > 200 or len(password) > 200:
        return {"ok": False, "message": "The username or password contains something that can't be typed."}
    same_login = False
    if old:
        try:
            same_login = _open(old["secret"])[0].lower() == username.lower()
        except Exception:
            pass
    entry = {"name": name, "secret": _seal(username, password), "riot_id": old.get("riot_id", "") if same_login else ""}
    if old:
        accounts[accounts.index(old)] = entry
    else:
        accounts.append(entry)
    _save(accounts)
    return {"ok": True, "message": f"Saved {name}. Say \"Hey Jarvis, open Valorant on {name}\".", "accounts": public_list()}


def delete_account(name: str) -> dict:
    accounts = _load()
    keep = [a for a in accounts if a["name"] != name]
    if len(keep) == len(accounts):
        return {"ok": False, "message": f"No saved account called '{name}'."}
    _save(keep)
    return {"ok": True, "message": f"Deleted {name}.", "accounts": public_list()}


def find(spoken: str):
    """The account meant by a spoken name, or None when it's unknown or could be two of them."""
    q, accounts = _norm(spoken), _load()
    if not q:
        return None
    for a in accounts:
        if _norm(a["name"]) == q:
            return a
    part = [a for a in accounts if len(q) >= 4 and (q in _norm(a["name"]) or (len(_norm(a["name"])) >= 4 and _norm(a["name"]) in q))]
    if len(part) == 1:
        return part[0]
    if part:
        return None
    scored = sorted(((difflib.SequenceMatcher(None, q, _norm(a["name"])).ratio(), i) for i, a in enumerate(accounts)), reverse=True)
    if scored and scored[0][0] >= 0.65 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.12):
        return accounts[scored[0][1]]
    return None


def credentials(account: dict) -> tuple[str, str]:
    return _open(account["secret"])


def remember_riot_id(name: str, riot_id: str) -> None:
    """Learned after a successful sign-in, so the next "open Valorant on X" can skip signing in again."""
    accounts = _load()
    for a in accounts:
        if a["name"] == name and riot_id and a.get("riot_id") != riot_id:
            a["riot_id"] = riot_id
            _save(accounts)
            return
