"""Read and edit what Jarvis remembers (used by the dashboard's Memories page).

Jarvis re-reads these files before every reply, so edits take effect on the next command, no restart needed.
"""
import os
import re
from datetime import datetime
from pathlib import Path

import config
import memory

FILES = {"memories": memory.MEMORIES_FILE, "habits": memory.HABITS_FILE}
_STAMP = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\]\s*")
# Older writes sometimes glued two bullets onto one line ("...closed.- [2026-..." / "...goodnight.- User ...").
_GLUED = re.compile(r"(?<=[.!?)])\s*- (?=\[\d{4}-|[A-Z])")


def _entries(path: Path) -> list[dict]:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in raw.splitlines():
        for part in _GLUED.split(line.strip()):
            part = part.strip()
            if part.startswith("- "):
                part = part[2:].strip()
            if not part:
                continue
            m = _STAMP.match(part)
            out.append({"text": part[m.end():] if m else part, "when": m.group(1) if m else ""})
    return out


def _write(path: Path, entries: list[dict]) -> None:
    lines = [f"- [{e['when']}] {e['text']}" if e.get("when") else f"- {e['text']}" for e in entries]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with memory._file_lock:
        tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        os.replace(tmp, path)


def _history() -> list[dict]:
    try:
        raw = memory.HISTORY_FILE.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    items = []
    for line in raw.splitlines():
        line = line.strip().removeprefix("- ")
        if not line:
            continue
        m = _STAMP.match(line)
        when = m.group(1) if m else ""
        body = (line[m.end():] if m else line).replace("**", "")
        user, _, reply = body.partition(" | Jarvis:")
        items.append({"when": when, "user": user.removeprefix("User:").strip(), "jarvis": reply.strip()})
    return list(reversed(items))


def _notes() -> list[dict]:
    notes = []
    for folder in (config.NOTES_DIR, config.PROJECTS_DIR):
        if not folder.is_dir():
            continue
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix.lower() in (".md", ".txt", ".json"):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                notes.append({"file": path.relative_to(config.BASE_DIR).as_posix(), "name": path.stem,
                              "folder": folder.name, "mtime": path.stat().st_mtime, "text": text[:4000]})
    return sorted(notes, key=lambda n: -n["mtime"])


def overview() -> dict:
    kb = memory.load_knowledge_base()
    return {
        "memories": _entries(FILES["memories"]),
        "habits": _entries(FILES["habits"]),
        "history": _history(),
        "notes": _notes(),
        "prompt_chars": len(kb),
        "prompt_limit": 30000,
        "folder": str(config.MEMORIES_DIR),
    }


def change(action: str, kind: str = "", index: int = -1, text: str = "", file: str = "") -> dict:
    text = re.sub(r"\s+", " ", text or "").strip()
    if action == "clear_history":
        with memory._file_lock:
            memory.HISTORY_FILE.write_text("", encoding="utf-8")
        return {"ok": True, "message": "Recent conversations cleared."}
    if action == "open_note":
        path = (config.BASE_DIR / file).resolve()
        if not any(path.is_relative_to(d.resolve()) for d in (config.NOTES_DIR, config.PROJECTS_DIR)) or not path.is_file():
            return {"ok": False, "message": "That note doesn't exist."}
        os.startfile(str(path))
        return {"ok": True, "message": f"Opened {path.name}."}
    if action == "open_folder":
        os.startfile(str(config.MEMORIES_DIR))
        return {"ok": True, "message": "Opened the memories folder."}
    if kind not in FILES:
        return {"ok": False, "message": "Unknown memory list."}
    path, entries = FILES[kind], _entries(FILES[kind])
    if action == "add":
        if not text:
            return {"ok": False, "message": "Type something to remember."}
        entries.append({"text": text, "when": datetime.now().strftime("%Y-%m-%d %H:%M") if kind == "memories" else ""})
        msg = "Saved. Jarvis will use it from the next command."
    elif action in ("edit", "delete"):
        if not 0 <= index < len(entries):
            return {"ok": False, "message": "That memory changed meanwhile. Refresh and try again."}
        if action == "delete":
            entries.pop(index)
            msg = "Forgotten."
        else:
            if not text:
                return {"ok": False, "message": "A memory can't be empty. Delete it instead."}
            entries[index]["text"] = text
            msg = "Updated."
    elif action == "dedupe":
        seen, kept = set(), []
        for e in entries:
            key = re.sub(r"\W+", " ", e["text"].lower()).strip()
            if key not in seen:
                seen.add(key)
                kept.append(e)
        removed = len(entries) - len(kept)
        entries = kept
        msg = f"Removed {removed} duplicate{'s' if removed != 1 else ''}." if removed else "No exact duplicates found."
    else:
        return {"ok": False, "message": "Unknown action."}
    _write(path, entries)
    return {"ok": True, "message": msg}
