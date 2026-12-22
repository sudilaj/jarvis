"""The proposal queue on disk, the audit log, run status and the live settings (kill switch, schedule, limits).

proposals\\<status>\\0003.json + 0003.diff   one manifest per proposal; status = pending | applied | rejected | failed |
                                           rolled_back | blocked (stopped by the monitor, never offered)
proposals\\run.json           progress of the current/last run        proposals\\last_audit.json  the last finished audit
proposals\\audits\\*.json      every finished audit                    proposals\\state.json       module rotation, log position
"""
import ctypes
import hashlib
import json
import os
import re
import time
from ctypes import wintypes
from datetime import datetime

import config
from self_review import sandbox

STATUSES = ("pending", "applied", "rejected", "failed", "rolled_back", "blocked")
SETTING_KEYS = ("SELF_REVIEW_ENABLED", "SELF_REVIEW_TIME", "SELF_REVIEW_MAX_FILES", "SELF_REVIEW_MAX_PROPOSALS",
                "SELF_REVIEW_MAX_CALLS", "FILE_TOOLS_OUTSIDE_JARVIS")


def base():
    return sandbox.ROOT / "proposals"


def audit_log_file():
    return sandbox.ROOT / "self_review" / "audit.log"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, data) -> None:
    for attempt in range(5):  # another process may be reading it at this very moment
        try:
            sandbox.agent_write(path, json.dumps(data, ensure_ascii=False, indent=1))
            return
        except sandbox.SandboxViolation:
            raise
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


def log(message: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {' '.join(str(message).split())}"
    try:
        sandbox.agent_write(audit_log_file(), line + "\n", append=True)
    except OSError as exc:
        print(f"[self-review] audit log write failed: {exc}")


# ---------------------------------------------------------------------------
# Live settings: read from disk every time, so the kill switch works at once and without a restart
# ---------------------------------------------------------------------------
def setting(name: str):
    saved = read_json(config.SETTINGS_FILE, {}) or {}
    default = config.DEFAULTS[name]
    try:
        return config.EDITABLE_SETTINGS[name](saved.get(name, default))
    except (TypeError, ValueError):
        return default


def enabled() -> bool:
    return bool(setting("SELF_REVIEW_ENABLED"))


def save_settings(values: dict) -> dict:
    """The user changed something on the Self-Review page."""
    clean = {}
    for k, v in values.items():
        if k not in SETTING_KEYS:
            return {"ok": False, "message": f"{k} can't be changed here."}
        if k == "SELF_REVIEW_TIME":
            m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(v).strip())
            if not m:
                return {"ok": False, "message": "Use a time like 03:00."}
            v = f"{int(m.group(1)):02d}:{m.group(2)}"
        elif k.startswith("SELF_REVIEW_MAX"):
            low, high = {"SELF_REVIEW_MAX_FILES": (0, 8), "SELF_REVIEW_MAX_PROPOSALS": (1, 10),
                         "SELF_REVIEW_MAX_CALLS": (3, 40)}[k]
            try:
                v = max(low, min(high, int(v)))
            except (TypeError, ValueError):
                return {"ok": False, "message": "That needs to be a whole number."}
        else:
            v = bool(v)
        clean[k] = v
    data = read_json(config.SETTINGS_FILE, None)
    if data is None:
        if config.SETTINGS_FILE.exists():
            return {"ok": False, "message": "settings.json can't be read, so nothing was changed."}
        data = {}
    for k, v in clean.items():
        if v == config.DEFAULTS[k]:
            data.pop(k, None)
        else:
            data[k] = v
    tmp = str(config.SETTINGS_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, config.SETTINGS_FILE)
    return {"ok": True, "message": "Saved."}


# ---------------------------------------------------------------------------
# Manifests
# ---------------------------------------------------------------------------
def manifest_path(status: str, pid: int):
    if status not in STATUSES:
        raise ValueError(f"unknown status {status}")
    return base() / status / f"{int(pid):04d}.json"


def list_manifests(status: str) -> list[dict]:
    folder = base() / status
    out = [read_json(p) for p in sorted(folder.glob("[0-9]*.json"))] if folder.is_dir() else []
    return [m for m in out if isinstance(m, dict) and "id" in m]


def find(pid: int) -> dict | None:
    for status in STATUSES:
        m = read_json(manifest_path(status, pid))
        if m:
            return m
    return None


def next_id() -> int:
    ids = [int(p.stem) for s in STATUSES for p in (base() / s).glob("[0-9]*.json") if p.stem.isdigit()]
    return max(ids, default=0) + 1


def save_manifest(m: dict) -> None:
    path = manifest_path(m["status"], m["id"])
    sandbox.agent_write(path.with_suffix(".diff"), m["diff"])
    write_json(path, m)


def move_manifest(m: dict, status: str, **changes) -> dict:
    """Write it under its new status first, then remove the old copy, so it can never be lost in between."""
    old = manifest_path(m["status"], m["id"])
    m = {**m, **changes, "status": status, "updated_at": time.time()}
    save_manifest(m)
    if old != manifest_path(status, m["id"]):
        for p in (old, old.with_suffix(".diff")):
            p.unlink(missing_ok=True)
    return m


# ---------------------------------------------------------------------------
# Run status
# ---------------------------------------------------------------------------
def _pid_alive(pid) -> bool:
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    h = k.OpenProcess(0x1000, False, int(pid or 0))
    if not h:
        return False
    code = wintypes.DWORD()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259  # STILL_ACTIVE


def run_status() -> dict:
    r = read_json(base() / "run.json", {}) or {}
    if r.get("running") and not _pid_alive(r.get("pid")):
        r["running"] = False
        r["stage"] = "stopped unexpectedly"
    return r


def set_run(**changes) -> None:
    write_json(base() / "run.json", {**(read_json(base() / "run.json", {}) or {}), **changes, "t": time.time()})


def last_audit() -> dict:
    return read_json(base() / "last_audit.json", {}) or {}


def state() -> dict:
    return read_json(base() / "state.json", {}) or {}


def save_state(**changes) -> None:
    write_json(base() / "state.json", {**state(), **changes})
