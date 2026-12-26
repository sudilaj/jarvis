"""File tools: create files/folders, find a file by what's inside it, sort or gather files, undo, delete safely.

Safety:
- Never overwrites, never hard-deletes (delete_file uses the Recycle Bin and is confirmed by voice in tools.py).
- Write scope: only C:\\Jarvis\\Notes and C:\\Jarvis\\Projects, unless you switch on FILE_TOOLS_OUTSIDE_JARVIS (Self-Review page).
- With that on: Desktop/Documents/Downloads/Pictures/Music/Videos are allowed and any other folder is asked about once
  (stored in %LOCALAPPDATA%\\Jarvis\\approved_folders.json). System folders and drive roots are never allowed.
- The rest of C:\\Jarvis (his own code, memories, backups) is off limits either way. Finding and opening files is unaffected.
"""
import json
import os
import re
import shutil
import time
import zipfile
from pathlib import Path

import config

HOME = Path.home()
KNOWN = {
    "desktop": HOME / "Desktop", "documents": HOME / "Documents", "document": HOME / "Documents",
    "my documents": HOME / "Documents", "downloads": HOME / "Downloads", "download": HOME / "Downloads",
    "pictures": HOME / "Pictures", "photos": HOME / "Pictures", "music": HOME / "Music",
    "videos": HOME / "Videos", "home": HOME, "notes": config.NOTES_DIR, "projects": config.PROJECTS_DIR,
}
for _k, _p in list(KNOWN.items()):  # OneDrive-redirected Desktop/Documents
    if _k in ("notes", "projects"):
        continue
    od = HOME / "OneDrive" / _p.name
    if not _p.exists() and od.exists():
        KNOWN[_k] = od
APPROVED_FILE = config.APPDATA_DIR / "approved_folders.json"
UNDO_FILE = config.APPDATA_DIR / "last_file_move.json"
_BANNED_ROOTS = [Path(os.environ.get(v, "")) for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData",
                                                       "LOCALAPPDATA", "APPDATA") if os.environ.get(v)]

TYPE_GROUPS = {
    "PDFs": {".pdf"}, "Documents": {".doc", ".docx", ".odt", ".rtf"}, "Spreadsheets": {".xls", ".xlsx", ".csv", ".ods"},
    "Slides": {".ppt", ".pptx", ".odp"}, "Text": {".txt", ".md", ".log"},
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".svg", ".ico"},
    "Videos": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv"}, "Audio": {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"}, "Installers": {".exe", ".msi", ".msix", ".appx"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".cpp", ".c", ".java", ".cs", ".bat", ".ps1"},
    "Fonts": {".ttf", ".otf", ".woff", ".woff2"}, "Ebooks": {".epub", ".mobi"}, "Torrents": {".torrent"},
}
KIND_WORDS = {
    "pdf": {".pdf"}, "word": {".doc", ".docx"}, "document": {".doc", ".docx", ".odt", ".rtf", ".pdf"},
    "excel": {".xls", ".xlsx", ".csv"}, "spreadsheet": {".xls", ".xlsx", ".csv", ".ods"},
    "powerpoint": {".ppt", ".pptx"}, "slide": {".ppt", ".pptx"}, "presentation": {".ppt", ".pptx"},
    "image": TYPE_GROUPS["Images"], "picture": TYPE_GROUPS["Images"], "photo": TYPE_GROUPS["Images"],
    "screenshot": {".png", ".jpg"}, "video": TYPE_GROUPS["Videos"], "audio": TYPE_GROUPS["Audio"],
    "song": TYPE_GROUPS["Audio"], "music": TYPE_GROUPS["Audio"], "zip": {".zip"}, "archive": TYPE_GROUPS["Archives"],
    "installer": TYPE_GROUPS["Installers"], "setup": TYPE_GROUPS["Installers"], "text": {".txt"},
    "font": TYPE_GROUPS["Fonts"], "ebook": TYPE_GROUPS["Ebooks"], "torrent": {".torrent"}, "code": TYPE_GROUPS["Code"],
}
_SKIP_SUFFIX = {".crdownload", ".part", ".tmp", ".partial"}


# ---------------------------------------------------------------- folders + permission

def _load_approved() -> list[str]:
    try:
        return json.loads(APPROVED_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _is_banned(p: Path) -> bool:
    p = p.resolve()
    if p == p.anchor or str(p) == p.anchor or p == HOME.resolve():
        return True
    return any(b and (p == b.resolve() or b.resolve() in p.parents) for b in _BANNED_ROOTS)


def resolve_folder(folder: str) -> Path:
    """'downloads' / 'my desktop' / 'Jarvis project' / a full path -> Path ('' means Desktop)."""
    f = re.sub(r"^(?:in\s+|on\s+|to\s+|the\s+|my\s+)+", "", (folder or "").strip().strip('"'), flags=re.I)
    f = re.sub(r"\s+folder$", "", f, flags=re.I).strip()
    if not f:
        return KNOWN["desktop"]
    if f.lower() in KNOWN:
        return KNOWN[f.lower()]
    p = Path(os.path.expandvars(f))
    if p.is_absolute():
        return p
    for base in (KNOWN["desktop"], KNOWN["documents"], KNOWN["downloads"], HOME):  # "Jarvis" -> Desktop\Jarvis etc.
        for cand in (base / f, *(c for c in base.glob("*") if c.is_dir() and c.name.lower() == f.lower())):
            if cand.is_dir():
                return cand
    return KNOWN["desktop"] / f


def _write_scope(p: Path) -> str | None:
    """The hard write boundary. '' = allowed, text = refused, None = outside C:\\Jarvis and you've switched that on."""
    from self_review import sandbox, store
    root = config.BASE_DIR.resolve()
    if p == root or root in p.parents:
        own = [config.NOTES_DIR.resolve(), config.PROJECTS_DIR.resolve()]
        if any(p == k or k in p.parents for k in own):
            return ""
        return "In my own folder I only work in Notes and Projects, Sir. The rest is my code."
    if store.setting("FILE_TOOLS_OUTSIDE_JARVIS"):
        return None
    try:
        sandbox.assert_inside_jarvis(p)
        return ""
    except sandbox.SandboxViolation:
        return (f"{REFUSED} I'm only allowed to change files in my Notes and Projects folders, not in {p.name or p}. "
                "You can switch that on: Self-Review page, let voice file tools also work in your own folders.")


REFUSED = "My own safety setting stops me."  # brain.py says this as it is: the AI had blamed "Windows security"


def ensure_folder(p: Path) -> str:
    """'' if Jarvis may work in p, else a reason. Asks once for folders outside your personal ones."""
    import turnctl
    p = p.resolve()
    scope = _write_scope(p)
    if scope is not None:
        return scope
    if _is_banned(p):
        return f"I'm not allowed to touch {p}, Sir."
    personal = [v.resolve() for k, v in KNOWN.items() if k != "home"]
    if any(p == k or k in p.parents for k in personal):
        return ""
    approved = [Path(a) for a in _load_approved()]
    if any(p == a or a in p.parents for a in approved):
        return ""
    if not turnctl.ask_yes_no(f"May I work in the folder {p.name}? I'll remember that."):
        return f"Okay, I left {p.name} alone."
    APPROVED_FILE.parent.mkdir(parents=True, exist_ok=True)
    APPROVED_FILE.write_text(json.dumps(sorted({*map(str, approved), str(p)}), indent=1), encoding="utf-8")
    return ""


def _spoken_name(name: str) -> str:
    """'friend3 dot txt' -> 'friend3.txt'; default extension .txt."""
    n = re.sub(r"\s+dot\s+", ".", name.strip().strip('"'), flags=re.I)
    n = re.sub(r'[<>:"/\\|?*]', "", n).strip(" .")
    return n


# ---------------------------------------------------------------- create

def create_file(name: str, folder: str = "desktop", content: str = "") -> str:
    """Create a new file (never overwrites). Opens Explorer on it afterwards.

    Args:
        name: File name, e.g. "shopping list.txt" or "notes dot md". .txt is added if there's no extension.
        folder: Where: desktop, documents, downloads, pictures, music, videos, a folder name or a full path.
        content: Optional text to put in the file.
    """
    n = _spoken_name(name)
    if not n:
        return "What should I call the file, Sir?"
    if not Path(n).suffix:
        n += ".txt"
    d = resolve_folder(folder)
    why = ensure_folder(d)
    if why:
        return why
    d.mkdir(parents=True, exist_ok=True)
    target = d / n
    i = 2
    while target.exists():
        target = d / f"{Path(n).stem} ({i}){Path(n).suffix}"
        i += 1
    target.write_text(content or "", encoding="utf-8")
    import subprocess
    subprocess.Popen(["explorer", "/select,", str(target)])
    return f"Created {target.name} in {d.name}."


def create_folder(name: str, folder: str = "desktop") -> str:
    """Create a new folder (never overwrites).

    Args:
        name: Folder name.
        folder: Where to make it: desktop, documents, downloads, a folder name or a full path.
    """
    n = _spoken_name(name)
    if not n:
        return "What should I call the folder, Sir?"
    d = resolve_folder(folder)
    why = ensure_folder(d)
    if why:
        return why
    target = d / n
    if target.exists():
        return f"There's already a {n} in {d.name}."
    target.mkdir(parents=True)
    import subprocess
    subprocess.Popen(["explorer", str(target)])
    return f"Created the folder {n} in {d.name}."


# ---------------------------------------------------------------- find by content

def _read_text(p: Path, limit: int = 60000) -> str:
    ext = p.suffix.lower()
    try:
        if ext in (".txt", ".md", ".csv", ".log", ".json", ".py", ".html"):
            return p.read_text(encoding="utf-8", errors="ignore")[:limit]
        if ext in (".docx", ".pptx", ".xlsx"):
            out = []
            with zipfile.ZipFile(p) as z:
                for zn in z.namelist():
                    if (ext == ".docx" and zn == "word/document.xml") or \
                       (ext == ".pptx" and zn.startswith("ppt/slides/slide")) or \
                       (ext == ".xlsx" and zn in ("xl/sharedStrings.xml",)):
                        out.append(re.sub(r"<[^>]+>", " ", z.read(zn).decode("utf-8", "ignore")))
                    if sum(map(len, out)) > limit:
                        break
            return " ".join(out)[:limit]
        if ext == ".pdf":
            from pypdf import PdfReader
            r = PdfReader(str(p))
            return " ".join((pg.extract_text() or "") for pg in r.pages[:6])[:limit]
    except Exception:
        return ""
    return ""


_STOP = {"the", "a", "an", "my", "file", "document", "that", "which", "with", "about", "of", "in", "on", "for", "and",
         "has", "is", "it", "from", "to", "find", "open", "where", "i", "me", "show", "one", "doc"}


def find_best(description: str):
    """The one file on Desktop, Documents or Downloads whose NAME clearly matches, else None. Newest wins between equals."""
    words = [w for w in re.findall(r"[a-z0-9]+", description.lower()) if w not in _STOP and len(w) > 1]
    exts = set()
    for w in list(words):
        if w.rstrip("s") in KIND_WORDS:
            exts |= KIND_WORDS[w.rstrip("s")]
            words.remove(w)
    if not words:
        return None
    hits, end = [], time.time() + 6
    for root in (KNOWN["desktop"], KNOWN["documents"], KNOWN["downloads"]):
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "venv", "__pycache__", "AppData")]
            if time.time() > end:
                break
            for fn in filenames:
                p = Path(dirpath) / fn
                if (not exts or p.suffix.lower() in exts) and all(w in p.stem.lower() for w in words):
                    hits.append(p)
    names = {p.stem.lower() for p in hits}
    if not hits or len(names) > 1 and not any(p.stem.lower() == " ".join(words) for p in hits):
        return None
    exact = [p for p in hits if p.stem.lower() == " ".join(words)] or hits
    return max(exact, key=lambda p: p.stat().st_mtime)


def find_file(description: str, folder: str = "", open_it: bool = True) -> str:
    """Find a file by its name OR by what's written inside it (Word, Excel, PowerPoint, PDF, text). Opens a clear winner.

    Args:
        description: What the file is about or contains, e.g. "the excel with the tea prices" or "my CV".
        folder: Optional folder to search (downloads, documents, desktop, a path). Default: Desktop, Documents, Downloads.
        open_it: Open the best match if it's a clear winner.
    """
    words = [w for w in re.findall(r"[a-z0-9]+", description.lower()) if w not in _STOP and len(w) > 1]
    exts = set()
    for w in list(words):
        if w.rstrip("s") in KIND_WORDS:
            exts |= KIND_WORDS[w.rstrip("s")]
            words.remove(w)
    if not words and not exts:
        return "What should the file contain or be called, Sir?"
    roots = [resolve_folder(folder)] if folder else [KNOWN["desktop"], KNOWN["documents"], KNOWN["downloads"]]
    scored, seen, deadline = [], 0, time.time() + 12
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "venv", ".venv",
                                                                                      "__pycache__", "AppData")]
            if dirpath.count(os.sep) - str(root).count(os.sep) >= 5:
                dirnames[:] = []
            for fn in filenames:
                seen += 1
                if seen > 6000 or time.time() > deadline:
                    break
                p = Path(dirpath) / fn
                if exts and p.suffix.lower() not in exts:
                    continue
                name = p.stem.lower()
                name_hits = sum(1 for w in words if w in name) / max(1, len(words))
                content_hits = 0.0
                if words and p.suffix.lower() in (".txt", ".md", ".csv", ".docx", ".pptx", ".xlsx", ".pdf") \
                        and p.stat().st_size < 30_000_000:
                    body = _read_text(p).lower()
                    content_hits = sum(1 for w in words if w in body) / len(words)
                age_days = (time.time() - p.stat().st_mtime) / 86400
                score = 0.45 * name_hits + 0.55 * content_hits + 0.05 / (1 + age_days / 30) + (0.1 if exts and not words else 0)
                if score > 0.2:
                    scored.append((score, p))
    if not scored:
        return f"I couldn't find a file matching '{description}', Sir."
    scored.sort(key=lambda s: -s[0])
    best = scored[0]
    clear = best[0] >= 0.45 and (len(scored) == 1 or best[0] - scored[1][0] >= 0.15)
    if clear and open_it:
        os.startfile(str(best[1]))
        return f"Opened {best[1].name} from {best[1].parent.name}."
    top = "; ".join(f"{i + 1}. {p.name} in {p.parent.name}" for i, (_, p) in enumerate(scored[:3]))
    return f"I found a few candidates: {top}. Which one?"


# ---------------------------------------------------------------- sort / gather / undo

def _save_undo(moves: list[tuple[str, str]], made: list[str]) -> None:
    UNDO_FILE.parent.mkdir(parents=True, exist_ok=True)
    UNDO_FILE.write_text(json.dumps({"ts": time.time(), "moves": moves, "made": made}), encoding="utf-8")


def _move(src: Path, dest_dir: Path) -> Path:
    dest = dest_dir / src.name
    i = 2
    while dest.exists():
        dest = dest_dir / f"{src.stem} ({i}){src.suffix}"
        i += 1
    shutil.move(str(src), str(dest))
    return dest


def _loose_files(d: Path) -> list[Path]:
    now = time.time()
    return [p for p in d.iterdir() if p.is_file() and not p.name.startswith(".") and p.name.lower() != "desktop.ini"
            and p.suffix.lower() not in _SKIP_SUFFIX and now - p.stat().st_mtime > 30]


def sort_folder_by_type(folder: str = "downloads") -> str:
    """Tidy a folder: move its loose files into sub-folders by type (PDFs, Images, Videos, Installers...). 'undo that' reverts.

    Args:
        folder: The folder to sort, e.g. downloads, desktop, documents or a path.
    """
    import turnctl
    d = resolve_folder(folder)
    if not d.is_dir():
        return f"I can't find the folder {folder}, Sir."
    why = ensure_folder(d)
    if why:
        return why
    plan: dict[str, list[Path]] = {}
    for p in _loose_files(d):
        group = next((g for g, exts in TYPE_GROUPS.items() if p.suffix.lower() in exts), None)
        if group:
            plan.setdefault(group, []).append(p)
    total = sum(map(len, plan.values()))
    if not total:
        return f"{d.name} has no loose files to sort."
    summary = ", ".join(f"{len(v)} {k}" for k, v in sorted(plan.items(), key=lambda kv: -len(kv[1]))[:4])
    if not turnctl.ask_yes_no(f"Sort {total} files in {d.name} into folders: {summary}?"):
        return "Okay, I left it as it is."
    moves, made = [], []
    for group, files in plan.items():
        target = d / group
        if not target.exists():
            target.mkdir()
            made.append(str(target))
        for p in files:
            moves.append((str(_move(p, target)), str(p)))
    _save_undo(moves, made)
    return f"Sorted {total} files in {d.name} into {len(plan)} folders. Say 'undo that' to put them back."


_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_MONTH = r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DAY_FORMS = [re.compile(x, re.I) for x in (
    r"(?<!\d)(?P<y>20\d\d)[-_. ]?(?P<m>0[1-9]|1[0-2])[-_. ]?(?P<d>0[1-9]|[12]\d|3[01])(?!\d)",
    r"\b" + _MONTH + r"\.?\s+(?:the\s+)?(?P<d>\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y>20\d\d))?",
    r"\b(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"\b(?:,?\s+(?P<y>20\d\d))?")]


def day_in(text: str):
    """(date in the text or None, the text without it). "December 22nd", "22 Dec 2026", "2026-12-22", "20261222", "yesterday"."""
    from datetime import date, timedelta
    today = date.today()
    m = re.search(r"\b(today|yesterday)\b", text or "", re.I)
    if m:
        return today - timedelta(days=m.group(1).lower() == "yesterday"), text[:m.start()] + " " + text[m.end():]
    for form in _DAY_FORMS:
        m = form.search(text or "")
        if m:
            g = m.groupdict()
            try:
                month = int(g["m"]) if g.get("m") else _MONTHS[g["mon"].lower()[:3]]
                d = date(int(g["y"] or today.year), month, int(g["d"]))
                if not g["y"] and d > today:
                    d = d.replace(year=d.year - 1)
                return d, text[:m.start()] + " " + text[m.end():]
            except ValueError:
                continue
    return None, text


def _from_day(p: Path, day) -> bool:
    """The date in the file's name decides; without one, the day it was last saved."""
    from datetime import date
    named = day_in(p.stem)[0] if re.search(r"\d", p.stem) and not re.search(r"\b(?:today|yesterday)\b", p.stem, re.I) else None
    return named == day if named else date.fromtimestamp(p.stat().st_mtime) == day


def gather_files(kind: str, source: str = "downloads", destination: str = "", day: str = "") -> str:
    """Move all loose files of one kind (e.g. PDFs, screenshots, installers, or files whose name has a word) into one folder,
    if wanted only those from one day ("the videos I made on the 22nd of December").

    Args:
        kind: What to gather: "videos", "pdf", "images", "screenshots", "installers", "word documents", or a word in the file names. Never put a date here.
        source: Folder to gather from (default downloads). Only change it if the user named a folder.
        destination: Folder to move them into. Default: an existing folder matching the kind, else a new one named after it.
        day: Only files from this day, as the user said it: "22 December", "yesterday". It is checked against the file name and the date it was saved.
    """
    import turnctl
    src = resolve_folder(source)
    if not src.is_dir():
        return f"I can't find {source}, Sir."
    when, _ = day_in(day)
    if day.strip() and not when:
        return f"I didn't understand which day {day} is, so I moved nothing. Say it like 22 December."
    if not when:
        when, kind = day_in(kind)
    words = [w.rstrip("s") for w in re.findall(r"[a-z0-9]+", kind.lower())
             if w not in ("all", "the", "my", "loose", "random", "stray", "file", "files", "of")]
    exts = set().union(*(KIND_WORDS.get(w, set()) for w in words)) if words else set()
    name_words = [w for w in words if w not in KIND_WORDS]

    def wanted(folder: Path) -> list[Path]:
        out = []
        for p in _loose_files(folder):
            if when and not _from_day(p, when):
                continue
            if exts and p.suffix.lower() not in exts or name_words and not all(w in p.name.lower() for w in name_words):
                continue
            if exts or name_words or when:
                out.append(p)
        return out

    label = " ".join(kind.split()) or "files"
    on = f" from {when.day} {when:%B}" if when else ""
    files = wanted(src)
    if not files:  # "my videos" are often in Downloads: look in your other folders before saying there are none
        others = {}
        for k in ("downloads", "desktop", "videos", "pictures", "documents"):
            d = KNOWN[k]
            if d.is_dir() and d != src and d not in others and (hit := wanted(d)):
                others[d] = hit
        if len(others) > 1:
            return f"There are no {label}{on} in {src.name}, but there are in " + " and ".join(f"{d.name} ({len(f)})" for d, f in others.items()) + ". Which folder?"
        if not others:
            return f"I found no {label}{on} in {src.name}, or loose in your other folders."
        src, files = next(iter(others.items()))
    if destination:
        dest = resolve_folder(destination) if (os.sep in destination or destination.lower() in KNOWN) else src / _spoken_name(destination)
    else:
        guess = (words[0] if words else kind).lower()
        existing = [c for c in src.iterdir() if c.is_dir() and guess[:4] in c.name.lower()]
        dest = src / f"{label.title()}{on}" if when else existing[0] if existing else src / (kind.strip().title() or "Gathered")
    for d in (src, dest.parent):
        why = ensure_folder(d)
        if why:
            return why
    examples = " and ".join(p.stem[:25] for p in sorted(files, key=lambda p: len(p.stem))[:2])
    if not turnctl.ask_yes_no(f"Move {len(files)} {'files' if name_words or not exts else label}{on} from {src.name}, like {examples}, into {dest.name}?"):
        return "Okay, nothing moved."
    made = []
    if not dest.exists():
        dest.mkdir(parents=True)
        made.append(str(dest))
    moves = [(str(_move(p, dest)), str(p)) for p in files]
    _save_undo(moves, made)
    return f"Moved {len(files)} files into {dest.name}. Say 'undo that' to put them back."


def undo_file_move() -> str:
    """Undo the last sort/gather: move the files back where they were (folders it made are left in place)."""
    try:
        data = json.loads(UNDO_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "There's nothing to undo, Sir."
    back = 0
    for folder in {Path(x).parent for pair in data.get("moves", []) for x in pair}:
        why = ensure_folder(folder)
        if why:
            return why
    for now, was in data.get("moves", []):
        if Path(now).exists() and not Path(was).exists():
            shutil.move(now, was)
            back += 1
    UNDO_FILE.unlink(missing_ok=True)
    left = [Path(m).name for m in data.get("made", []) if Path(m).exists()]
    tail = f" I left the folders I made ({', '.join(left)}) in place." if left else ""
    return f"Put {back} files back.{tail}"


def delete_file(name: str, folder: str = "") -> str:
    """Move a file or folder to the Recycle Bin (never a permanent delete). Jarvis asks for confirmation first.

    Args:
        name: The file or folder name (or a full path).
        folder: Where it is (desktop, downloads, documents, a path). Default: searches Desktop, Documents, Downloads.
    """
    from send2trash import send2trash
    p = Path(name.strip().strip('"'))
    if not p.is_absolute():
        roots = [resolve_folder(folder)] if folder else [KNOWN["desktop"], KNOWN["downloads"], KNOWN["documents"]]
        target = _spoken_name(name).lower()
        hits = [c for r in roots if r.is_dir() for c in r.iterdir()
                if c.name.lower() == target or c.stem.lower() == target]
        if not hits:
            return f"I couldn't find {name}, Sir."
        if len(hits) > 1:
            return "There's more than one: " + "; ".join(f"{h.name} in {h.parent.name}" for h in hits[:3]) + ". Which one?"
        p = hits[0]
    if not p.exists():
        return f"{p.name} doesn't exist, Sir."
    why = ensure_folder(p.parent)
    if why:
        return why
    send2trash(str(p))
    return f"Moved {p.name} to the Recycle Bin."
