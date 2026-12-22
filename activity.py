"""Append-only JSONL activity/event logs shared by Jarvis and the dashboard."""
import json
import os
import threading
import time
from pathlib import Path

import config

_lock = threading.Lock()
MAX_LINES = 5000  # history.jsonl / events.jsonl are trimmed to this many lines


def _append(path: Path, record: dict) -> None:
    record.setdefault("ts", time.time())
    line = json.dumps(record, ensure_ascii=False)
    with _lock:
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            if path.stat().st_size > 4_000_000:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-MAX_LINES:]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"[activity] write failed: {exc}")


def read(path: Path, limit: int = 0) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if limit:
        lines = lines[-limit:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def record_command(**fields) -> None:
    """fields: source, heard, reply, tools, outcome (done|not_understood|no_speech|error), latency_ms, brain."""
    _append(config.HISTORY_FILE, fields)


def record_event(kind: str, message: str, **extra) -> None:
    """kind: start|stop|restart|crash|install|rollback|error|info"""
    _append(config.EVENTS_FILE, {"kind": kind, "message": message, **extra})


def write_json_atomic(path: Path, data) -> None:
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
