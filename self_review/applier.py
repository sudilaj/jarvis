"""The approval gate. PROTECTED: automated patching can never change this file.

This is the only code that writes to live Jarvis modules, and it only runs when the user approves one proposal by
number: the dashboard's Approve & Apply button, or the spoken words "approve proposal 3" (voice.py). There is no tool
the AI could call to get here, and the auditor process can't write live files at all (sandbox.lockdown).

approve():  kill switch -> path guard -> protected list -> Monitor's rules again -> backup -> patch -> syntax + import
            check in C:\\Jarvis\\venv -> automatic rollback if anything is wrong
"""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from self_review import monitor, patching, sandbox, store

LOCK_SECONDS = 300
PYTHON = r"C:\Jarvis\venv\Scripts\python.exe"
_thread_lock = threading.Lock()
_NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                       "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
_SPOKEN = re.compile(r"^(?:(?:hey|ok|okay|yes|please|jarvis|ultron)[\s,.!]+)*"
                     r"(?P<verb>approve|apply|approve and apply|accept|reject|decline|dismiss|roll ?back|undo)\s+"
                     r"(?:the\s+)?proposal\s+(?:number\s+|no\.?\s+|#\s*)?(?P<n>\d+|[a-z]+)"
                     r"(?:[\s,]+(?:please|now|sir|jarvis|ultron))*[.!]*$", re.I)


class NotApproved(PermissionError):
    pass


def parse_spoken(text: str) -> tuple[str, int] | None:
    """("approve" | "reject" | "rollback", number) only if the whole sentence is exactly that order."""
    m = _SPOKEN.match((text or "").strip())
    if not m:
        return None
    n = m.group("n").lower()
    number = int(n) if n.isdigit() else _NUMBERS.get(n, 0)
    verb = m.group("verb").lower().replace(" ", "")
    action = "approve" if verb in ("approve", "apply", "approveandapply", "accept") else \
        "rollback" if verb in ("rollback", "undo") else "reject"
    return (action, number) if number else None


def _check_approval(m: dict, approval: dict, action: str) -> str:
    """Who said yes, and to what. Raises NotApproved unless it names exactly this proposal."""
    via = (approval or {}).get("via")
    if via == "dashboard":  # the page sends back the fingerprint of the diff it showed
        if action == "approve" and approval.get("diff_sha256") != m["diff_sha256"]:
            raise NotApproved("The diff on your screen isn't the current one. Reload the page and look again.")
        return "dashboard button"
    if via in ("voice", "typed"):
        if parse_spoken(approval.get("text", "")) != (action, m["id"]):
            raise NotApproved(f"I need to hear the number: \"{action} proposal {m['id']}\".")
        return f"{via}: {approval['text']!r}"
    raise NotApproved("Only you can approve a proposal, on the dashboard or by voice.")


# ---------------------------------------------------------------------------
# One change at a time, across the dashboard and Jarvis (two processes)
# ---------------------------------------------------------------------------
def _lock_file() -> Path:
    return store.base() / "apply.lock"


def locked() -> bool:
    """True while a proposal is being applied. The supervisor's file watcher waits for this before restarting Jarvis."""
    try:
        return time.time() - _lock_file().stat().st_mtime < LOCK_SECONDS
    except OSError:
        return False


class _Lock:
    def __enter__(self):
        if not _thread_lock.acquire(blocking=False):
            raise RuntimeError("Another proposal is being applied right now.")
        try:
            if not locked():
                _lock_file().unlink(missing_ok=True)
            store.base().mkdir(parents=True, exist_ok=True)
            os.close(os.open(_lock_file(), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except OSError:
            _thread_lock.release()
            raise RuntimeError("Another proposal is being applied right now.")

    def __exit__(self, *exc):
        _lock_file().unlink(missing_ok=True)
        _thread_lock.release()


# ---------------------------------------------------------------------------
# Live files
# ---------------------------------------------------------------------------
def _guard(target) -> Path:
    real = sandbox.assert_inside_jarvis(target)
    if sandbox.is_protected(real):
        raise sandbox.SandboxViolation(sandbox.manual_edit_message(real))
    return real


def _read_live(real: Path) -> tuple[str, bytes]:
    raw = real.read_bytes()
    return raw.decode("utf-8-sig").replace("\r\n", "\n"), raw


def _write_live(target, data: bytes) -> None:
    real = _guard(target)
    tmp = real.with_name(real.name + ".selfreview.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, real)


def _encode_like(text: str, raw: bytes) -> bytes:
    """Keep the file's own line endings and byte-order mark."""
    if b"\r\n" in raw:
        text = text.replace("\n", "\r\n")
    return (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + text.encode("utf-8")


def _backup(real: Path, label: str) -> str:
    """C:\\Jarvis\\backups\\<timestamp>\\files\\<name> + meta.json (the format the Updates page can undo too)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder, n = sandbox.ROOT / "backups" / stamp, 1
    while folder.exists():
        n += 1
        folder = sandbox.ROOT / "backups" / f"{stamp}-{n}"
    folder = sandbox.assert_inside_jarvis(folder)
    (folder / "files").mkdir(parents=True)
    (folder / "files" / real.name).write_bytes(real.read_bytes())
    (folder / "meta.json").write_text(json.dumps({"label": label, "ts": time.time(),
                                                  "files": [{"path": real.name, "existed": True}]}, indent=1), encoding="utf-8")
    return folder.name


def _verify(real: Path) -> tuple[bool, str]:
    """Syntax, then a real import of the module and of all of Jarvis, in a separate venv process."""
    code = ("import ast, importlib, json, sys\n"
            f"ast.parse(open({str(real)!r}, encoding='utf-8-sig').read())\n"
            f"importlib.import_module({real.stem!r})\n"
            "import tools, jarvis\n"
            "bad = [p['file'] + ': ' + p['error'] for p in tools.PLUGIN_STATUS if not p['ok']]\n"
            "print('SELF_REVIEW_OK' if not bad else 'plugins failed: ' + '; '.join(bad))\n")
    try:
        r = subprocess.run([PYTHON, "-B", "-c", code], cwd=str(sandbox.ROOT),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                           creationflags=subprocess.CREATE_NO_WINDOW, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        return False, "the import check took too long"
    if r.returncode == 0 and "SELF_REVIEW_OK" in r.stdout:
        return True, ""
    return False, "\n".join((r.stderr or r.stdout).strip().splitlines()[-8:])[-1200:] or f"exit code {r.returncode}"


def _swap(real: Path, data: bytes) -> tuple[bool, str]:
    """Write, verify, and put the old bytes back if anything at all goes wrong."""
    before = real.read_bytes()
    try:
        _write_live(real, data)
        ok, why = _verify(real)
    except Exception as exc:
        ok, why = False, f"{type(exc).__name__}: {exc}"
    if ok:
        return True, ""
    if real.read_bytes() != before:
        _write_live(real, before)
    if real.read_bytes() != before:
        raise RuntimeError(f"{real.name} could not be restored; use the copy in backups")
    return False, why


# ---------------------------------------------------------------------------
# Public
# ---------------------------------------------------------------------------
def _refuse(message: str, detail: str = "") -> dict:
    store.log(f"REFUSED {message} {detail}")
    return {"ok": False, "message": message, "detail": detail}


def approve(pid: int, approval: dict) -> dict:
    """Apply one pending proposal. Returns {"ok", "message", "detail", "target"}."""
    if not store.enabled():
        return _refuse("Self-review is paused by the kill switch, so nothing can be applied.")
    if store.run_status().get("running"):
        return _refuse("An audit is running. Wait until it has finished, then approve.")
    try:
        with _Lock():
            m = store.read_json(store.manifest_path("pending", pid))
            if not m or m.get("status") != "pending" or m.get("id") != int(pid):
                return _refuse(f"There's no pending proposal {pid}.")
            try:
                who = _check_approval(m, approval, "approve")
            except NotApproved as exc:
                return _refuse(str(exc))
            try:
                real = _guard(m["target_file"])
            except sandbox.SandboxViolation as exc:
                store.move_manifest(m, "failed", result=str(exc))
                return _refuse(str(exc))
            on_disk = store.manifest_path("pending", pid).with_suffix(".diff")
            if store.sha(m["diff"]) != m["diff_sha256"] or on_disk.read_text(encoding="utf-8") != m["diff"]:
                store.move_manifest(m, "failed", result="The proposal was changed after the Monitor checked it.")
                return _refuse(f"Proposal {pid} was changed after the Monitor checked it, so I won't apply it.")
            old, raw = _read_live(real)
            try:
                new = patching.apply_diff(old, m["diff"])
            except patching.PatchError as exc:
                store.move_manifest(m, "failed", result=str(exc))
                return _refuse(f"Proposal {pid} doesn't fit any more: {exc}. Nothing was changed.")
            check = monitor.static_check(m["target_file"], m["diff"], old, new)
            if check["blocked"]:
                store.move_manifest(m, "failed", result="Monitor: " + "; ".join(check["blocked"]))
                return _refuse(f"The Monitor stopped proposal {pid}: {'; '.join(check['blocked'])}. Nothing was changed.")

            backup = _backup(real, f"Before proposal {pid}: {m['title']}")
            store.log(f"APPROVED proposal {pid} ({real.name}) via {who}; backup {backup}")
            ok, why = _swap(real, _encode_like(new, raw))
            if not ok:
                store.move_manifest(m, "failed", result=why, backup=backup)
                store.log(f"ROLLED BACK proposal {pid}: {why}")
                return {"ok": False, "detail": why, "message": f"Proposal {pid} failed its checks, so I put {real.name} back "
                                                               "exactly as it was."}
            store.move_manifest(m, "applied", applied_at=time.time(), approved_via=who, backup=backup, health="pending",
                                applied_sha256=store.sha(new))
            store.log(f"APPLIED proposal {pid} to {real.name}")
            return {"ok": True, "target": real.name, "message": f"Proposal {pid} is applied to {real.name}."}
    except RuntimeError as exc:
        return _refuse(str(exc))


def reject(pid: int, approval: dict) -> dict:
    m = store.read_json(store.manifest_path("pending", pid))
    if not m:
        return _refuse(f"There's no pending proposal {pid}.")
    try:
        who = _check_approval(m, approval, "reject")
    except NotApproved as exc:
        return _refuse(str(exc))
    store.move_manifest(m, "rejected", rejected_at=time.time())
    store.log(f"REJECTED proposal {pid} via {who}")
    return {"ok": True, "message": f"Proposal {pid} is rejected. Nothing was changed."}


def rollback(pid: int, approval: dict | None = None, reason: str = "") -> dict:
    """Undo an applied proposal. `reason` = automatic (Jarvis didn't start with it); otherwise the user asked."""
    try:
        with _Lock():
            m = store.read_json(store.manifest_path("applied", pid))
            if not m:
                return _refuse(f"Proposal {pid} isn't applied, so there's nothing to roll back.")
            if not reason:
                try:
                    reason = "asked via " + _check_approval(m, approval, "rollback")
                except NotApproved as exc:
                    return _refuse(str(exc))
            real = _guard(m["target_file"])
            now, raw = _read_live(real)
            if store.sha(now) == m.get("applied_sha256"):
                backup = sandbox.assert_inside_jarvis(sandbox.ROOT / "backups" / m["backup"] / "files" / real.name)
                data = backup.read_bytes()
            else:  # edited since: take out only this proposal's lines, keep the later edits
                try:
                    data = _encode_like(patching.apply_diff(now, m["diff"], reverse=True), raw)
                except patching.PatchError:
                    return _refuse(f"{real.name} has been edited in the same place since proposal {pid}, so I won't guess. "
                                   f"The original is in backups\\{m['backup']}.")
            _backup(real, f"Before rolling back proposal {pid}")
            ok, why = _swap(real, data)
            if not ok:
                store.log(f"ROLLBACK FAILED for proposal {pid}: {why}")
                return {"ok": False, "detail": why, "message": f"The version without proposal {pid} doesn't load, so I left "
                                                               f"{real.name} as it is."}
            store.move_manifest(m, "rolled_back", rolled_back_at=time.time(), result=reason)
            store.log(f"ROLLED BACK proposal {pid} ({real.name}): {reason}")
            return {"ok": True, "target": real.name, "message": f"Proposal {pid} is rolled back. {real.name} is as it was before."}
    except (RuntimeError, OSError) as exc:
        return _refuse(str(exc))


def awaiting_health() -> list[dict]:
    """Applied proposals that Jarvis hasn't been restarted with yet."""
    return [m for m in store.list_manifests("applied") if m.get("health") == "pending"]


def mark_healthy(pid: int) -> None:
    m = store.read_json(store.manifest_path("applied", pid))
    if m:
        store.move_manifest(m, "applied", health="ok")
