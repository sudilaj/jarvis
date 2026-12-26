"""Persistent memory: knowledge loading, save_memory, create_note, background learning."""
import os
import re
import threading
from datetime import datetime
from pathlib import Path

import config

_file_lock = threading.Lock()

MEMORIES_FILE = config.MEMORIES_DIR / "memories.md"
HISTORY_FILE = config.MEMORIES_DIR / "interaction_history.md"
HABITS_FILE = config.MEMORIES_DIR / "learned_habits.md"
HISTORY_LIMIT = 30
_TEXT_EXTS = (".md", ".txt", ".json")


def _append_line(path: Path, line: str) -> None:
    """Append one line, guaranteeing it starts on a fresh line (fixes glued bullets)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock:
        needs_newline = False
        if path.exists() and path.stat().st_size > 0:
            with open(path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                needs_newline = f.read(1) not in (b"\n", b"\r")
        with open(path, "a", encoding="utf-8") as f:
            if needs_newline:
                f.write("\n")
            f.write(line.rstrip("\n") + "\n")


def _read(path: Path, limit: int = 6000) -> str:
    try:
        data = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return data[-limit:] if len(data) > limit else data


def persona() -> str:
    """Which of the two characters is talking now (dry/sarcastic/off are all Jarvis)."""
    return "Ultron" if (getattr(config, "PERSONALITY", "") or "").lower() == "ultron" else "Jarvis"


def _own_voice_only(history: str) -> str:
    """Keep what the user said, but drop replies written by the other character (or from before replies were
    tagged): the model copies them, which had Jarvis greeting people with Ultron's lines."""
    tag = f" [as {persona()}]"
    return "\n".join(l[:-len(tag)] if l.endswith(tag) else l.split(" | Jarvis:", 1)[0] for l in history.splitlines())


def load_knowledge_base(max_chars: int = 30000) -> str:
    """Collects Chat_Memories, Notes and Projects text for the system prompt (fresh each turn)."""
    sections: list[str] = []
    priority = [MEMORIES_FILE, HABITS_FILE]
    for p in priority:
        text = _read(p)
        if text:
            sections.append(f"[Chat_Memories/{p.name}]\n{text}")
    hist = _own_voice_only(_read(HISTORY_FILE, limit=20000))[-2500:]
    if hist:
        sections.append(f"[Chat_Memories/{HISTORY_FILE.name} (most recent)]\n{hist}")

    for folder in (config.MEMORIES_DIR, config.NOTES_DIR, config.PROJECTS_DIR):
        if not folder.is_dir():
            continue
        for root, _dirs, files in os.walk(folder):
            for name in sorted(files):
                path = Path(root) / name
                if path in (MEMORIES_FILE, HABITS_FILE, HISTORY_FILE):
                    continue
                if not name.lower().endswith(_TEXT_EXTS):
                    continue
                text = _read(path, limit=4000)
                if text:
                    rel = path.relative_to(config.BASE_DIR).as_posix()
                    sections.append(f"[{rel}]\n{text}")

    blob = "\n\n".join(sections)
    return blob[:max_chars]


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
def save_memory(fact: str) -> str:
    """Saves an important long-term fact, preference or rule about the user to memories.md.

    Args:
        fact: The information to remember in future conversations, written as one clear sentence.
    """
    fact = re.sub(r"\s+", " ", (fact or "")).strip()
    if not fact:
        return "Nothing to save."
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    _append_line(MEMORIES_FILE, f"- [{stamp}] {fact}")
    return f"Saved to memory: {fact}"


def create_note(title: str, content: str) -> str:
    """Creates a new markdown note in the Notes folder. Never overwrites: a title that exists gets a number.

    Args:
        title: Short title for the note; used as the file name.
        content: The body text of the note.
    """
    config.NOTES_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c for c in (title or "") if c.isalnum() or c in " -_").strip() or "note"
    with _file_lock:
        path, n = config.NOTES_DIR / f"{safe}.md", 2
        while path.exists():
            path = config.NOTES_DIR / f"{safe} ({n}).md"
            n += 1
        path.write_text(f"# {title.strip()}\n\n{(content or '').strip()}\n", encoding="utf-8")
    return f"Saved note '{path.name}'"


# ---------------------------------------------------------------------------
# Background learning
# ---------------------------------------------------------------------------
def _record_history(user_text: str, reply: str) -> None:
    one_line = lambda s: re.sub(r"\s+", " ", s).strip()[:500]
    entry = f"- [{datetime.now():%Y-%m-%d %H:%M}] User: {one_line(user_text)} | Jarvis: {one_line(reply)} [as {persona()}]"
    with _file_lock:
        lines: list[str] = []
        if HISTORY_FILE.exists():
            lines = [l for l in HISTORY_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
        lines = (lines + [entry])[-HISTORY_LIMIT:]
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        HISTORY_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


# This used to cost one Gemini request after EVERY turn (a big share of the 500/day free quota). Now it only
# runs when the user says something that sounds like a lasting preference, alias or correction.
_HABIT_HINT = re.compile(
    r"\b(always|never|from now on|every time|whenever|remember|don'?t ever|stop (?:doing|saying)|i (?:like|prefer|"
    r"want you to|hate)|call me|when i say|by .{1,20} i mean|i meant|means|you should|instead of|nickname)\b", re.I)


def _extract_habit(user_text: str, reply: str) -> None:
    if not config.GEMINI_API_KEY or not _HABIT_HINT.search(user_text or ""):
        return
    import gemini_quota
    if gemini_quota.blocked():
        return
    from google import genai

    current = _read(HABITS_FILE, limit=8000)
    prompt = (
        "You maintain a list of durable rules and preferences for a voice assistant called Jarvis.\n"
        f"User said: {user_text}\nJarvis replied: {reply}\n\n"
        f"Already known:\n{current or '(none)'}\n\n"
        "Only if the user stated or clearly implied a NEW lasting preference, instruction, correction, "
        "nickname, app alias (including mis-heard names like 'cloud' meaning Claude) or routine that is not "
        "already covered above, output exactly ONE concise bullet starting with '- '. "
        "Do NOT record one-off commands (e.g. 'opened YouTube'). Otherwise output exactly: NONE"
    )
    client = genai.Client(api_key=config.GEMINI_API_KEY)
    res = client.models.generate_content(model=config.GEMINI_MODEL, contents=prompt)
    note = (res.text or "").strip().splitlines()[0].strip() if (res.text or "").strip() else ""
    if note.startswith("- ") and note.lower() not in current.lower():
        _append_line(HABITS_FILE, note)
        print(f"[learn] {note}")


def learn_from_interaction(user_text: str, reply: str) -> None:
    """Runs in a daemon thread after replying; never raises."""
    try:
        _record_history(user_text, reply)
    except Exception as exc:
        print(f"[learn] history write failed: {exc}")
    try:
        _extract_habit(user_text, reply)
    except Exception as exc:
        import gemini_quota
        if not gemini_quota.note_error(exc):
            print(f"[learn] habit extraction failed: {str(exc)[:200]}")


def learn_in_background(user_text: str, reply: str) -> None:
    threading.Thread(target=learn_from_interaction, args=(user_text, reply), daemon=True).start()
