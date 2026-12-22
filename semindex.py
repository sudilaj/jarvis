"""File search by meaning: "find the doc about my servo project", "what did the lease say about pets?".

- A local embedding model in Ollama (nomic-embed-text, ~270 MB) turns text into vectors, ON THE CPU (2 threads,
  0 VRAM) and unloaded 30 s after use. Nothing is sent to the cloud while indexing.
- Indexes Desktop, Documents, Downloads and any folder you approved for file tools: txt/md/csv/docx/pptx/xlsx/pdf
  (first ~8 chunks of ~1100 characters per file). SQLite at %LOCALAPPDATA%\\Jarvis\\semindex.sqlite.
- A background pass runs 90 s after start, then every 20 minutes, newest files first, at most 150 files a pass.
  It pauses during a voice command or a fullscreen game, and its thread runs at the lowest priority.
- search() is instant (numpy over the stored vectors). ask_files() sends only the few best passages to Gemini
  to answer a question.
"""
import ctypes
import json
import os
import sqlite3
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

import config

DB = config.APPDATA_DIR / "semindex.sqlite"
STATE = config.APPDATA_DIR / "semindex.json"
MODEL = "nomic-embed-text"
OLLAMA = "http://127.0.0.1:11434"
EXTS = {".txt", ".md", ".csv", ".docx", ".pptx", ".xlsx", ".pdf"}
SKIP_DIRS = {"node_modules", ".git", "venv", ".venv", "__pycache__", "AppData", "$RECYCLE.BIN", "site-packages"}
CHUNK, MAX_CHUNKS, MAX_FILES_PER_PASS, MAX_BYTES = 1100, 8, 150, 30 * 2**20
FIRST_DELAY, EVERY = 90, 1200
_lock = threading.Lock()
_cache = {"vecs": None, "rows": None, "ver": -1}
_status = {"running": False, "last_pass": 0.0, "pending": 0, "error": "", "ver": 0}
LIVE = config.APPDATA_DIR / "semindex_status.json"  # so the dashboard (another process) sees progress


def _publish() -> None:
    try:
        import activity
        activity.write_json_atomic(LIVE, {**_status, "t": time.time()})
    except Exception:
        pass


def _state() -> dict:
    try:
        return {"enabled": True, **json.loads(STATE.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return {"enabled": True}


def set_enabled(on: bool) -> dict:
    import activity
    activity.write_json_atomic(STATE, {**_state(), "enabled": bool(on)})
    return {"ok": True, "message": "File indexing on." if on else "File indexing paused."}


def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10, check_same_thread=False)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, t REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS chunks(path TEXT, n INTEGER, text TEXT, vec BLOB)")
    c.execute("CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path)")
    return c


def folders() -> list[Path]:
    import file_tools
    out = [file_tools.KNOWN[k] for k in ("desktop", "documents", "downloads")]
    try:
        out += [Path(p) for p in file_tools._load_approved()]
    except Exception:
        pass
    seen, res = set(), []
    for p in out:
        k = str(p).lower()
        if p.exists() and k not in seen and not any(k.startswith(s + os.sep) for s in seen):
            seen.add(k)
            res.append(p)
    return res


def embed(texts: list[str]) -> np.ndarray:
    body = {"model": MODEL, "input": texts, "keep_alive": "30s", "truncate": True,
            "options": {"num_gpu": 0, "num_thread": 2}}  # CPU only: never takes VRAM from a game
    req = urllib.request.Request(f"{OLLAMA}/api/embed", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        v = np.array(json.loads(r.read())["embeddings"], dtype=np.float32)
    return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)


def model_ready() -> bool:
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=3) as r:
            return any(m["name"].split(":")[0] == MODEL for m in json.loads(r.read()).get("models", []))
    except Exception:
        return False


def _chunks(text: str) -> list[str]:
    text = " ".join(text.split())
    out, i = [], 0
    while i < len(text) and len(out) < MAX_CHUNKS:
        j = min(len(text), i + CHUNK)
        if j < len(text):
            k = text.rfind(". ", i + CHUNK // 2, j)
            j = k + 1 if k > 0 else j
        out.append(text[i:j].strip())
        i = j
    return [c for c in out if len(c) > 40]


def _scan() -> dict:
    found = {}
    for root in folders():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                if os.path.splitext(fn)[1].lower() in EXTS and not fn.startswith("~$"):
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    if st.st_size <= MAX_BYTES:
                        found[p] = (st.st_mtime, st.st_size)
            if len(found) > 20000:
                return found
    return found


def _wait_free(abort_after: float = 600) -> bool:
    """Pause while Jarvis is busy or a fullscreen game is in front. False = give up this pass."""
    import turnctl
    import winutils
    start = time.time()
    while turnctl.busy() or winutils.is_foreground_fullscreen():
        if time.time() - start > abort_after:
            return False
        time.sleep(5)
    return True


def index_pass(limit: int = MAX_FILES_PER_PASS, wait=_wait_free) -> int:
    import file_tools
    if not model_ready():
        _status["error"] = "the embedding model isn't installed yet"
        return 0
    _status.update(running=True, error="")
    done = 0
    try:
        c = _db()
        known = {p: (m, s) for p, m, s in c.execute("SELECT path, mtime, size FROM files")}
        found = _scan()
        for p in set(known) - set(found):
            c.execute("DELETE FROM files WHERE path=?", (p,))
            c.execute("DELETE FROM chunks WHERE path=?", (p,))
        c.commit()
        todo = sorted((p for p, ms in found.items() if known.get(p) != ms), key=lambda p: -found[p][0])
        _status["pending"] = len(todo)
        for p in todo[:limit]:
            if not wait():
                break
            text = file_tools._read_text(Path(p))
            parts = _chunks(f"{Path(p).stem}. {text}") if text.strip() else []
            vecs = embed(["search_document: " + x for x in parts]) if parts else np.zeros((0, 1), np.float32)
            c.execute("DELETE FROM chunks WHERE path=?", (p,))
            c.executemany("INSERT INTO chunks VALUES (?,?,?,?)",
                          [(p, i, t, v.astype(np.float16).tobytes()) for i, (t, v) in enumerate(zip(parts, vecs))])
            c.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (p, *found[p], time.time()))
            c.commit()
            done += 1
            _status["pending"] = len(todo) - done
            _publish()
            time.sleep(0.2)  # gentle on the CPU
        c.close()
    except Exception as exc:
        _status["error"] = str(exc)[:200]
        print(f"[semindex] {exc}")
    finally:
        _status.update(running=False, last_pass=time.time(), ver=_status["ver"] + (1 if done else 0))
        _publish()
    if done:
        print(f"[semindex] indexed {done} files ({_status['pending']} left)")
    return done


def _loop() -> None:
    try:
        ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), -15)  # idle priority
    except Exception:
        pass
    time.sleep(FIRST_DELAY)
    while True:
        if _state()["enabled"]:
            index_pass()
        time.sleep(EVERY if not _status["pending"] else 120)


def start_background() -> None:
    threading.Thread(target=_loop, daemon=True, name="semindex").start()


def _load_vectors():
    with _lock:
        if _cache["ver"] == _status["ver"] and _cache["vecs"] is not None:
            return _cache["vecs"], _cache["rows"]
        c = _db()
        rows, vecs = [], []
        for path, n, text, vec in c.execute("SELECT path, n, text, vec FROM chunks"):
            rows.append((path, text))
            vecs.append(np.frombuffer(vec, dtype=np.float16))
        c.close()
        m = np.vstack(vecs).astype(np.float32) if vecs else np.zeros((0, 768), np.float32)
        _cache.update(vecs=m, rows=rows, ver=_status["ver"])
        return m, rows


def relevance(cos: float) -> float:
    return float(min(1.0, max(0.0, (cos - 0.40) / (0.75 - 0.40))))


def search(query: str, k: int = 5) -> list[dict]:
    m, rows = _load_vectors()
    if not len(rows):
        return []
    q = embed(["search_query: " + query])[0]
    sims = m @ q
    best = {}
    for i in np.argsort(-sims)[:200]:
        path, text = rows[i]
        if path not in best:
            best[path] = {"path": path, "name": Path(path).name, "score": relevance(float(sims[i])), "text": text}
        if len(best) >= k:
            break
    return [b for b in best.values() if b["score"] > 0.2 and os.path.exists(b["path"])]


def status() -> dict:
    try:
        c = _db()
        files = c.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        chunks = c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        c.close()
    except Exception:
        files = chunks = 0
    live = dict(_status)
    try:
        d = json.loads(LIVE.read_text(encoding="utf-8"))
        if d.get("t", 0) > live.get("last_pass", 0):
            live.update({k: d[k] for k in ("running", "last_pass", "pending", "error") if k in d})
    except (OSError, ValueError):
        pass
    return {**live, "files": files, "chunks": chunks, "enabled": _state()["enabled"], "model": model_ready(),
            "folders": [str(p) for p in folders()]}


# ------------------------------------------------------------------ tools
def search_files_by_meaning(description: str) -> str:
    """Find the user's documents by what they're ABOUT, not their name (Desktop, Documents, Downloads, approved
    folders). Use when find_file can't find it by name, or for "find the doc about X", "which file had the notes on Y".
    Returns full paths: to open one, call open_file with that path.

    Args:
        description: What the file is about.
    """
    if not model_ready():
        return "File search by meaning isn't ready yet: the local embedding model is still being installed."
    hits = search(description)
    if not hits:
        return f"I couldn't find a document about {description} in the indexed folders."
    return "Best matches: " + "; ".join(f"{h['name']} ({round(h['score'] * 100)}% match) at {h['path']}" for h in hits[:4])


def ask_files(question: str) -> str:
    """Answer a question from the CONTENT of the user's own documents ("what did my lease say about pets?",
    "when is the deadline in the project brief?"). Sends only the few most relevant passages to the AI.

    Args:
        question: The question, in the user's words.
    """
    import cloud
    if not model_ready():
        return "File search by meaning isn't ready yet: the local embedding model is still being installed."
    hits = search(question, k=4)
    if not hits:
        return "I couldn't find anything about that in your documents."
    block = "\n\n".join(f"[{h['name']}]\n{h['text']}" for h in hits)
    try:
        ans = cloud.ask(f"Answer from these passages of the user's own files only. Question: {question}\n\n{block}\n\n"
                        "Reply in 1-3 spoken sentences and name the file it came from. If they don't answer it, say so.",
                        kind="semindex", background=False, offline=True)
    except cloud.Unavailable as exc:
        return f"The best match is {hits[0]['name']}, but I can't read it out right now: {exc}."
    return ans + f" (File: {hits[0]['path']})"
