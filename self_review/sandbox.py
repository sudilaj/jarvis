"""The hard write boundary for self-review. PROTECTED: automated patching can never change this file.

- assert_inside_jarvis(path): the one path guard. Resolves "..", symlinks, junctions, short names and drive changes,
  and raises SandboxViolation unless the real target is inside C:\\Jarvis.
- is_protected(path): files a proposal may never touch, even after the user approves it.
- agent_write(path, text): the only way the analysis agents write. proposals\\ and self_review\\audit.log, nothing else.
- lockdown(): called first thing in the auditor process. From then on Python itself refuses every write, delete,
  rename or program launch outside those two places, whatever the code asks for.

Edit this file by hand only.
"""
import os
import sys
from pathlib import Path

ROOT = Path(r"C:\Jarvis").resolve()

# The user's list, plus everything the approval gate itself depends on.
PROTECTED_FILES = (
    r"C:\Jarvis\self_review\sandbox.py",
    r"C:\Jarvis\self_review\monitor.py",
    r"C:\Jarvis\self_review\applier.py",
    r"C:\Jarvis\.env",
    r"C:\Jarvis\settings.json",                # holds the kill switch
    r"C:\Jarvis\dashboard.py",                 # holds the Approve button's endpoint
    r"C:\Jarvis\dashboard_ui\index.html",      # shows you the diff you approve
    r"C:\Jarvis\jarvisctl.py",
    r"C:\Jarvis\app.py",
    r"C:\Jarvis\turnctl.py",                   # yes/no confirmations
    r"C:\Jarvis\redact.py",                    # keeps secrets out of prompts
    r"C:\Jarvis\voice_id.py",                  # only your voice counts
    r"C:\Jarvis\dynamic-island-jarvis.wh.cpp",
)
PROTECTED_DIRS = ("self_review", "proposals", "chat_memories", "notes", "projects", "venv", "backups", "backup_v1",
                  "update_packages", "voice_samples", "voice_training", ".git", ".claude")
_CREDENTIAL_SUFFIXES = (".env", ".pem", ".key", ".pfx", ".p12", ".crt", ".jks", ".kdbx")
_CREDENTIAL_WORDS = ("credential", "secret", "token", "apikey", "api_key", "password", "id_rsa", "id_ed25519")


class SandboxViolation(PermissionError):
    """Something tried to reach outside its allowed area."""


def _rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix().lower()


def assert_inside_jarvis(target_path) -> Path:
    """The real, fully resolved path if it is inside C:\\Jarvis, else SandboxViolation. Never touches the file."""
    raw = os.fspath(target_path)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise SandboxViolation(f"blocked: not a usable path: {raw!r}")
    if ":" in os.path.splitdrive(raw)[1]:
        raise SandboxViolation(f"blocked: alternate data streams aren't allowed: {raw}")
    p = Path(raw)
    if not p.is_absolute():
        p = ROOT / p  # "notes.txt" means C:\Jarvis\notes.txt; "\Windows" and "D:x" keep their own root and fail below
    for part in p.parts[1:]:
        if part not in (".", "..") and part != part.rstrip(". "):
            raise SandboxViolation(f"blocked: Windows would silently rename {part!r}")
    try:
        real = p.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise SandboxViolation(f"blocked: can't resolve {raw} ({exc})") from exc
    if real == ROOT or not real.is_relative_to(ROOT):
        raise SandboxViolation(f"blocked: {raw} is outside {ROOT}")
    return real


def _protected_rel() -> set[str]:
    return {f[len(r"C:\Jarvis") + 1:].replace("\\", "/").lower() for f in PROTECTED_FILES}


def looks_like_credentials(path) -> bool:
    name = Path(path).name.lower()
    return name.startswith(".env") or name.endswith(_CREDENTIAL_SUFFIXES) or any(w in name for w in _CREDENTIAL_WORDS)


def is_protected(target_path) -> bool:
    """True if automated patching may not change this file. Also true for a hard link to a protected file."""
    real = assert_inside_jarvis(target_path)
    rel = _rel(real)
    if rel in _protected_rel() or rel.split("/")[0] in PROTECTED_DIRS or looks_like_credentials(real):
        return True
    for f in _protected_rel():
        other = ROOT / f
        try:
            if real.exists() and other.exists() and os.path.samefile(real, other):
                return True
        except OSError:
            return True  # can't tell: treat as protected
    return False


def manual_edit_message(target_path) -> str:
    return (f"{Path(target_path).name} is protected: it's part of what keeps me under control, so I can never change it, "
            "even with your approval. If you want this change, edit the file by hand.")


# ---------------------------------------------------------------------------
# What the analysis agents may do
# ---------------------------------------------------------------------------
def _agent_may_write(target) -> bool:
    try:
        real = assert_inside_jarvis(target)
    except SandboxViolation:
        return False
    rel = _rel(real)
    return rel.startswith("proposals/") or rel in ("proposals", "self_review/audit.log")


def agent_read(path) -> str:
    """Live code for analysis. Read only, inside C:\\Jarvis, never a credential file."""
    real = assert_inside_jarvis(path)
    if looks_like_credentials(real):
        raise SandboxViolation(f"blocked: agents may not read {real.name}")
    return real.read_text(encoding="utf-8-sig", errors="replace")


def agent_write(path, text: str, append: bool = False) -> Path:
    real = assert_inside_jarvis(path)
    if not _agent_may_write(real):
        raise SandboxViolation(f"blocked: self-review may only write to proposals\\ and audit.log, not {real}")
    if append:
        with open(real, "a", encoding="utf-8") as f:
            f.write(text)
        return real
    real.parent.mkdir(parents=True, exist_ok=True)
    tmp = real.with_name(real.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    os.replace(tmp, real)
    return real


_locked = False


def lockdown() -> None:
    """Make this whole process read-only apart from proposals\\ and audit.log. Can't be undone once on."""
    global _locked
    if _locked:
        return
    _locked = True
    sys.dont_write_bytecode = True
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    never = {"subprocess.Popen", "os.system", "os.startfile", "os.exec", "os.spawn", "os.posix_spawn", "os.link",
             "os.symlink", "winreg.SetValue", "winreg.DeleteKey", "winreg.DeleteValue", "winreg.CreateKey"}
    one_path = {"os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.utime", "shutil.rmtree",
                "shutil.chown"}
    two_paths = {"os.rename", "shutil.move", "shutil.copyfile", "shutil.copytree"}

    def check(path, what):
        if isinstance(path, int):
            return
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        if str(path).lower() in ("nul", os.devnull):
            return
        if not _agent_may_write(path):
            raise SandboxViolation(f"blocked: the auditor is read-only here ({what} {path})")

    def hook(event, args):
        if event == "open":
            path, mode, flags = (tuple(args) + (None, None, None))[:3]
            writing = any(c in mode for c in "wax+") if isinstance(mode, str) else bool((flags or 0) & write_flags)
            if writing and path is not None:
                check(path, "write")
        elif event in never:
            raise SandboxViolation(f"blocked: the auditor can't do {event}")
        elif event in one_path:
            check(args[0], event)
        elif event in two_paths:
            if event in ("os.rename", "shutil.move"):
                check(args[0], event)
            check(args[1], event)

    sys.addaudithook(hook)
