"""Update packages: one .zip that changes several Jarvis files at once, installed from the dashboard's Updates page.

Package layout (built by make_update.py):
    update.json   {"format": 1, "version": "2.2.0", "title": "...", "notes": ["..."], "date": "...",
                   "files": ["brain.py", "dashboard_ui/index.html"], "delete": ["old_module.py"]}
    files/<path>  the new copy of every file listed in "files"

Installing goes through dashboard.apply_change: everything it touches is backed up first, the new code is import-
checked, Jarvis restarts, and it rolls back on its own if he doesn't come back healthy. Every installed package is
kept (for Download) and listed with a Roll back button. Protected folders can never be touched by a package.
"""
import ast
import io
import json
import os
import re
import time
import zipfile
from pathlib import Path

import config

BASE = Path(__file__).resolve().parent
PACKAGES_DIR = config.APPDATA_DIR / "packages"
LEDGER = PACKAGES_DIR / "installed.json"
VERSION_FILE = BASE / "VERSION"

PROTECTED_DIRS = ("chat_memories/", "notes/", "projects/", "venv/", "backups/", "backup_v1/", ".git/", "update_packages/")
PROTECTED_FILES = {"dynamic-island-jarvis.wh.cpp", "settings.json", "version"}
ALLOWED_EXT = {".py", ".html", ".js", ".css", ".json", ".md", ".txt", ".bat", ".png", ".ico", ".svg", ".wav"}
MAX_BYTES = 25 * 1024 * 1024


def current_version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip() or "2.1.0"
    except OSError:
        return "2.1.0"


def _ledger() -> list[dict]:
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save_ledger(items: list[dict]) -> None:
    PACKAGES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    tmp.replace(LEDGER)


def _safe_path(rel: str) -> str:
    """Normalised relative path, or raises ValueError when a package may not touch it."""
    rel = (rel or "").replace("\\", "/").strip()
    if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or any(p in ("", ".", "..") for p in rel.split("/")):
        raise ValueError(f"bad path '{rel}'")
    low = rel.lower()
    if low.startswith(PROTECTED_DIRS) or low in PROTECTED_FILES:
        raise ValueError(f"'{rel}' is protected and can't be changed by an update")
    if Path(low).suffix not in ALLOWED_EXT:
        raise ValueError(f"'{rel}': {Path(low).suffix or 'no extension'} files aren't allowed in updates")
    return rel


def read_package(data: bytes) -> tuple[dict, dict[str, bytes]]:
    """(manifest, {path: bytes}) after checking everything; raises ValueError with a readable reason."""
    if len(data) > MAX_BYTES:
        raise ValueError("That package is too big (over 25 MB).")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("That isn't a Jarvis update package (not a .zip).")
    with z:
        try:
            man = json.loads(z.read("update.json").decode("utf-8-sig"))
        except KeyError:
            raise ValueError("That .zip has no update.json, so it isn't a Jarvis update package.")
        if not isinstance(man, dict) or not re.fullmatch(r"\d+(\.\d+){1,3}[a-z0-9.-]*", str(man.get("version", ""))):
            raise ValueError("update.json needs a version like 2.2.0.")
        files = {}
        for rel in man.get("files", []):
            rel = _safe_path(rel)
            try:
                files[rel] = z.read("files/" + rel)
            except KeyError:
                raise ValueError(f"update.json lists {rel}, but the package doesn't contain it.")
        deletes = [_safe_path(r) for r in man.get("delete", [])]
    if not files and not deletes:
        raise ValueError("That package doesn't change anything.")
    for rel, blob in files.items():
        if rel.endswith(".py"):
            try:
                ast.parse(blob.decode("utf-8-sig"), filename=rel)
            except (UnicodeDecodeError, SyntaxError) as exc:
                raise ValueError(f"{rel} in the package has an error, so nothing was installed: {exc}")
    man["files"], man["delete"] = list(files), deletes
    man["notes"] = [str(n) for n in (man.get("notes") or [])][:50]
    man["title"] = str(man.get("title") or f"Update {man['version']}")[:120]
    return man, files


def needs_supervisor_restart(paths, self_files) -> bool:
    return any(p in self_files or p == "packages.py" for p in paths)


def install(data: bytes, filename: str, apply_change, self_files) -> dict:
    try:
        man, files = read_package(data)
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}
    before = current_version()
    changes = [(BASE / rel, blob) for rel, blob in files.items()]
    changes += [(BASE / rel, None) for rel in man["delete"]]
    changes.append((VERSION_FILE, (man["version"] + "\n").encode("utf-8")))
    label = f"Update {man['version']}: {man['title']}"
    res = apply_change(label, changes, kind="install")
    if not res.get("ok"):
        return res
    PACKAGES_DIR.mkdir(parents=True, exist_ok=True)
    stored = f"jarvis-update-{man['version']}-{int(time.time())}.zip"
    (PACKAGES_DIR / stored).write_bytes(data)
    items = _ledger()
    items.append({"version": man["version"], "title": man["title"], "notes": man["notes"], "date": man.get("date", ""),
                  "files": man["files"], "delete": man["delete"], "installed": time.time(), "from_version": before,
                  "backup": res.get("backup", ""), "zip": stored, "original_name": os.path.basename(filename or ""),
                  "rolled_back": False})
    _save_ledger(items)
    res["message"] = f"Installed {man['version']}: {man['title']}. " + res.get("message", "")
    res["reload_dashboard"] = needs_supervisor_restart(man["files"] + man["delete"], self_files)
    return res


def list_installed() -> dict:
    items = _ledger()
    for i, it in enumerate(items):
        it["id"] = i
        it["available"] = bool(it.get("zip")) and (PACKAGES_DIR / it["zip"]).exists()
    return {"version": current_version(), "packages": list(reversed(items))}


def package_bytes(pkg_id: int) -> tuple[str, bytes] | None:
    items = _ledger()
    if not (0 <= pkg_id < len(items)) or not items[pkg_id].get("zip"):
        return None
    path = PACKAGES_DIR / os.path.basename(items[pkg_id]["zip"])
    return (path.name, path.read_bytes()) if path.exists() else None


def roll_back(pkg_id: int, rollback, self_files) -> dict:
    """Undo this package and every package installed after it (newest first)."""
    items = _ledger()
    if not (0 <= pkg_id < len(items)) or items[pkg_id].get("rolled_back"):
        return {"ok": False, "message": "That update isn't installed."}
    todo = [i for i in range(len(items) - 1, pkg_id - 1, -1) if not items[i].get("rolled_back")]
    touched, undone = [], []
    for i in todo:
        it = items[i]
        if not it.get("backup"):
            return {"ok": False, "message": f"No backup was kept for {it['version']}, so it can't be rolled back."}
        res = rollback(it["backup"])
        if not res.get("ok"):
            _save_ledger(items)
            return {**res, "message": f"Rolling back {it['version']} failed: {res.get('message', '')}"
                                      + (f" (already undone: {', '.join(undone)})" if undone else "")}
        it["rolled_back"], it["rolled_back_at"] = True, time.time()
        touched += it["files"] + it["delete"]
        undone.append(it["version"])
        _save_ledger(items)
    return {"ok": True, "message": f"Rolled back {', '.join(undone)}. Jarvis is on {current_version()} now.",
            "reload_dashboard": needs_supervisor_restart(touched, self_files)}
