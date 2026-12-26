"""Jarvis Dashboard + supervisor.

One background process that:
  * starts/stops/restarts Jarvis and restarts it if it crashes,
  * watches the code and auto-restarts Jarvis when a .py / settings file changes (after an import check),
  * installs drag-and-dropped features (plugins) or core-file updates with backup + automatic rollback,
  * runs the nightly self-review and the approval queue (self_review/),
  * serves the dashboard UI at http://127.0.0.1:47821 (opened as an Edge app window).

  pythonw dashboard.py              open the dashboard (starts the supervisor if needed)
  pythonw dashboard.py --background start the supervisor only (used for autostart)
"""
import ctypes
import os
import sys
from pathlib import Path

# Own log file under pythonw (must happen before config, which would otherwise pick jarvis.log).
if sys.stdout is None or sys.stderr is None:
    _logdir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Jarvis"
    _logdir.mkdir(parents=True, exist_ok=True)
    _log = open(_logdir / "dashboard.log", "a", encoding="utf-8", buffering=1, errors="replace")
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

import ast
import base64
import json
import re
import secrets
import shutil
import subprocess
import threading
import time
import traceback
import urllib.request
import winreg
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import activity
import config
import packages
from self_review import applier, patching, sandbox, store as review

VERSION = "2.1.0"
BASE = config.BASE_DIR
PYTHONW = BASE / "venv" / "Scripts" / "pythonw.exe"
PYTHON = BASE / "venv" / "Scripts" / "python.exe"
JARVIS = BASE / "jarvis.py"
UI_FILE = BASE / "dashboard_ui" / "index.html"
APP_FILE = BASE / "app.py"
ICON_FILE = BASE / "assets" / "jarvis.ico"
STATE_FILE = config.APPDATA_DIR / "dashboard_state.json"
CORE_FILES = {
    "config.py", "island.py", "winutils.py", "audio.py", "memory.py", "browser_tools.py",
    "system_tools.py", "vision.py", "tools.py", "brain.py", "jarvis.py", "activity.py", "voice_profile.py",
    "web_search.py", "govee_tools.py", "turnctl.py", "file_tools.py", "agent.py", "spotify_api.py", "spotify_extras.py", "learning.py",
    "group_chat.py", "chat_reply.py", "discord_live.py", "hud_feed.py", "hud_show.py", "gemini_quota.py", "riot_login.py", "netflix_open.py", "telegram_bot.py", "stats.py", "cloud.py", "announce.py", "mcp_client.py", "research.py",
    "bargein.py", "choices.py", "claude_tools.py", "desktop.py", "documents.py", "games.py", "gemini_models.py", "grid_overlay.py", "headsup.py", "inbox.py", "journal.py",
    "livenotes.py", "local_api.py", "modes.py", "own_commands.py", "people.py", "planner.py", "recall.py", "schedules.py", "screenlog.py", "suggest.py", "timeparse.py",
    "toolkit.py", "everyday.py", "guard.py", "holdtype.py", "quiz.py", "selection.py", "showme.py", "wa_unread.py", "watch_together.py", "webagent.py", "whatsapp.py", "about_me.py", "dropped.py", "focus_guard.py", "morning.py", "pointer.py", "projects.py", "red_pen.py", "openai_brain.py", "redact.py", "voice_id.py",
    "persona_switch.py", "monitors.py", "product_watch.py", "page_api.py", "semindex.py", "google_api.py", "briefing.py", "coach.py",
}
SELF_FILES = {"dashboard.py", "jarvisctl.py", "app.py", "voice_training.py", "memory_admin.py", "discord_store.py", "riot_store.py", "netflix_store.py", "packages.py", "home_data.py", "music_feel.py"}
NO_WINDOW = subprocess.CREATE_NO_WINDOW
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "JarvisDashboard"


def log(msg: str) -> None:
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def load_state() -> dict:
    try:
        return {"want_running": True, "auto_restart": True, **json.loads(STATE_FILE.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return {"want_running": True, "auto_restart": True}


def save_state(state: dict) -> None:
    activity.write_json_atomic(STATE_FILE, state)


def tail(path: Path, lines: int = 40) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 200_000))
            data = f.read().decode("utf-8", errors="replace")
        return "\n".join(data.splitlines()[-lines:])
    except OSError:
        return ""


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Supervisor
# ---------------------------------------------------------------------------
class Supervisor:
    def __init__(self):
        self.lock = threading.RLock()
        self.state = load_state()
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self.last_exit: dict | None = None
        self.crashes: list[float] = []
        self.crash_loop = False
        self.next_restart_at = 0.0
        self._log_handle = None

    # -- process control ----------------------------------------------------
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @staticmethod
    def _stray_pids() -> list[int]:
        cmd = ("Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' OR Name='python.exe'\" | "
               "Where-Object { $_.CommandLine -match 'jarvis\\.py' } | ForEach-Object { $_.ProcessId }")
        res = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                             creationflags=NO_WINDOW, check=False, timeout=30)
        return [int(p) for p in res.stdout.split() if p.isdigit() and int(p) != os.getpid()]

    @staticmethod
    def _kill_tree(pid: int) -> None:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW, check=False)

    def _rotate_log(self) -> None:
        try:
            if config.LOG_FILE.exists() and config.LOG_FILE.stat().st_size > 5_000_000:
                old = config.LOG_FILE.with_suffix(".log.1")
                if old.exists():
                    old.unlink()
                config.LOG_FILE.rename(old)
        except OSError:
            pass

    def start(self, reason: str = "Started") -> dict:
        with self.lock:
            self.state["want_running"] = True
            save_state(self.state)
            self.crash_loop = False
            if self.running():
                return {"ok": True, "message": "Jarvis is already running."}
            for pid in self._stray_pids():  # e.g. one launched by the old restart.bat
                log(f"killing stray Jarvis process {pid}")
                self._kill_tree(pid)
            self._rotate_log()
            if self._log_handle:
                self._log_handle.close()
            self._log_handle = open(config.LOG_FILE, "a", encoding="utf-8", errors="replace")
            env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
            self.proc = subprocess.Popen([str(PYTHONW), str(JARVIS)], cwd=str(BASE), env=env,
                                         stdin=subprocess.DEVNULL, stdout=self._log_handle, stderr=self._log_handle,
                                         creationflags=NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
            self.started_at = time.time()
            self.next_restart_at = 0.0
            activity.record_event("start", reason, pid=self.proc.pid)
            log(f"Jarvis started (pid {self.proc.pid}): {reason}")
            return {"ok": True, "message": reason}

    def stop(self, reason: str = "Stopped from the dashboard", remember: bool = True) -> dict:
        with self.lock:
            if remember:
                self.state["want_running"] = False
                save_state(self.state)
            if self.proc is not None:
                self._kill_tree(self.proc.pid)
                try:
                    self.proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                self.proc = None
            for pid in self._stray_pids():
                self._kill_tree(pid)
            try:  # Jarvis was killed mid-sentence: put the island back to idle
                activity.write_json_atomic(config.STATE_FILE, {"status": "idle", "text": ""})
            except OSError:
                pass
            activity.record_event("stop", reason)
            log(f"Jarvis stopped: {reason}")
            return {"ok": True, "message": reason}

    def restart(self, reason: str = "Restarted") -> dict:
        with self.lock:
            self.stop(reason, remember=False)
            return self.start(reason)

    def online(self) -> bool:
        hb = read_json(config.HEARTBEAT_FILE, {}) or {}
        return self.running() and hb.get("pid") is not None and hb.get("ts", 0) >= self.started_at \
            and time.time() - hb.get("ts", 0) < 15

    def wait_online(self, timeout: float = 60, settle: float = 6) -> tuple[bool, str]:
        """Wait for a fresh heartbeat, then make sure the process stays alive a few more seconds."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.running():
                return False, "Jarvis exited during startup."
            if self.online():
                end = time.time() + settle
                while time.time() < end:
                    if not self.running():
                        return False, "Jarvis crashed right after starting."
                    time.sleep(0.5)
                return True, ""
            time.sleep(0.5)
        return False, "Jarvis didn't come online in time."

    def monitor_forever(self) -> None:
        while True:
            time.sleep(1)
            try:
                with self.lock:
                    if self.proc is not None and self.proc.poll() is not None:
                        code = self.proc.returncode
                        self.proc = None
                        self.last_exit = {"code": code, "ts": time.time(), "log": tail(config.LOG_FILE, 25)}
                        if self.state.get("want_running"):
                            now = time.time()
                            self.crashes = [t for t in self.crashes if now - t < 300] + [now]
                            activity.record_event("crash", f"Jarvis exited unexpectedly (code {code}).",
                                                  log=self.last_exit["log"][-3000:])
                            if len(self.crashes) >= 5:
                                self.crash_loop = True
                                activity.record_event("error", "Jarvis crashed 5 times in 5 minutes - auto-restart paused. "
                                                               "Check Logs or roll back the last update.")
                            else:
                                delay = [2, 5, 15, 30][min(len(self.crashes) - 1, 3)]
                                self.next_restart_at = now + delay
                    if (self.proc is None and self.next_restart_at and time.time() >= self.next_restart_at
                            and self.state.get("want_running") and not self.crash_loop):
                        self.next_restart_at = 0.0
                        self.start("Restarted automatically after a crash")
            except Exception:
                traceback.print_exc()


SUP = Supervisor()


# ---------------------------------------------------------------------------
# Changes: validate -> backup -> apply -> restart -> health check -> rollback on failure
# ---------------------------------------------------------------------------
CHANGE_LOCK = threading.Lock()


_CHECK_CODE = (
    "import json, tools, jarvis\n"
    "bad = [p for p in tools.PLUGIN_STATUS if not p['ok']]\n"
    "print('JARVIS_CHECK' + json.dumps({'tools': len(tools.TOOLS), 'bad': bad}))\n"
)


def validate_import() -> tuple[bool, str]:
    """Import every Jarvis module and plugin in a separate interpreter; never touches the running Jarvis."""
    try:
        res = subprocess.run([str(PYTHON), "-c", _CHECK_CODE], cwd=str(BASE), capture_output=True, text=True,
                             encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=120, check=False,
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        return False, "Import check timed out."
    for line in res.stdout.splitlines():
        if line.startswith("JARVIS_CHECK"):
            info = json.loads(line[len("JARVIS_CHECK"):])
            if info["bad"]:
                return False, "\n".join(f"{p['file']}: {p['error']}" for p in info["bad"])
            return True, f"{info['tools']} tools loaded"
    err = (res.stderr or res.stdout).strip().splitlines()
    return False, "\n".join(err[-12:]) or f"exit code {res.returncode}"


def _backup(label: str, paths: list[Path]) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-")[:40]
    folder = config.BACKUPS_DIR / f"{stamp}-{slug}"
    n = 1
    while folder.exists():
        n += 1
        folder = config.BACKUPS_DIR / f"{stamp}-{slug}-{n}"
    folder.mkdir(parents=True)
    files = []
    for p in paths:
        rel = p.relative_to(BASE).as_posix()
        files.append({"path": rel, "existed": p.exists()})
        if p.exists():
            dest = folder / "files" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
    (folder / "meta.json").write_text(json.dumps({"label": label, "ts": time.time(), "files": files}, indent=1),
                                      encoding="utf-8")
    return folder


def _restore(folder: Path) -> None:
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    for f in meta["files"]:
        target = BASE / f["path"]
        if f["existed"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / "files" / f["path"], target)
        elif target.exists():
            target.unlink()


def apply_change(label: str, changes: list[tuple[Path, bytes | None]], kind: str = "install") -> dict:
    """changes: [(path, new_bytes or None to delete)]. Fully transactional from the user's point of view."""
    if not CHANGE_LOCK.acquire(timeout=1):
        return {"ok": False, "message": "Another update is still being applied. Try again in a moment."}
    try:
        WATCHER.pause()
        backup = _backup(label, [p for p, _ in changes])
        for path, data in changes:
            if data is None:
                if path.exists():
                    path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

        ok, detail = validate_import()
        if not ok:
            _restore(backup)
            activity.record_event("error", f"{label}: rejected, nothing changed.", detail=detail)
            return {"ok": False, "message": "Nothing was changed: the new code has an error. Jarvis is still running the "
                                            "previous version.", "detail": detail}

        if not SUP.state.get("want_running", True):
            activity.record_event(kind, f"{label} (Jarvis is stopped; it will be used next start).", backup=backup.name)
            return {"ok": True, "backup": backup.name,
                    "message": f"{label}. Jarvis is stopped, so it'll be used the next time he starts."}

        SUP.restart(label)
        healthy, why = SUP.wait_online()
        if healthy:
            activity.record_event(kind, f"{label}. Jarvis restarted and is healthy.", backup=backup.name)
            return {"ok": True, "backup": backup.name, "message": f"{label}. Jarvis restarted and is running."}

        crash_log = tail(config.LOG_FILE, 20)
        _restore(backup)
        SUP.restart(f"Rolled back: {label}")
        activity.record_event("rollback", f"{label}: {why} Rolled back automatically.", detail=crash_log[-3000:])
        return {"ok": False, "message": f"{why} I rolled it back, so Jarvis is running the previous version.",
                "detail": crash_log}
    except Exception as exc:
        traceback.print_exc()
        return {"ok": False, "message": f"Update failed: {exc}"}
    finally:
        WATCHER.resume()
        CHANGE_LOCK.release()


def reload_supervisor(reason: str) -> None:
    """Restart the dashboard itself (after an update replaced its own code): a detached helper starts a fresh
    supervisor once this one has exited; the fresh one starts Jarvis again."""
    log(f"Reloading the dashboard: {reason}")
    activity.record_event("info", f"{reason}; the dashboard restarted itself to load it.")
    helper = ("import subprocess, sys, time\n"
              "time.sleep(3)\n"
              f"subprocess.Popen([sys.executable, r'{BASE / 'jarvisctl.py'}', 'start'], cwd=r'{BASE}')\n")
    pyw = BASE / "venv" / "Scripts" / "pythonw.exe"
    subprocess.Popen([str(pyw if pyw.exists() else PYTHON), "-c", helper], cwd=str(BASE),
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW)

    def _bye():
        time.sleep(1.0)
        SUP.stop(reason, remember=False)
        os._exit(0)
    threading.Thread(target=_bye, daemon=True).start()


SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,60}\.py$")


def install_file(filename: str, data: bytes) -> dict:
    name = os.path.basename(filename or "")
    if not SAFE_NAME.match(name):
        return {"ok": False, "message": "Drop a single .py file with a simple name (letters, numbers, - and _)."}
    if name in SELF_FILES:
        return {"ok": False, "message": f"{name} is the dashboard itself; replace it by hand and reopen the dashboard."}
    try:
        source = data.decode("utf-8-sig")
        tree = ast.parse(source, filename=name)
    except (UnicodeDecodeError, SyntaxError) as exc:
        return {"ok": False, "message": f"{name} has a syntax error, so nothing was installed.", "detail": str(exc)}

    if name in CORE_FILES:
        return apply_change(f"Updated {name}", [(BASE / name, source.encode("utf-8"))], kind="install")

    defines_tools = any(isinstance(node, (ast.Assign, ast.AnnAssign)) and any(
        isinstance(t, ast.Name) and t.id == "TOOLS" for t in (node.targets if isinstance(node, ast.Assign) else [node.target]))
        for node in tree.body)
    if not defines_tools:
        return {"ok": False, "message": f"{name} isn't a Jarvis feature: it must define TOOLS = [your_function, ...]. "
                                        "See plugins\\README.md."}
    dest = config.PLUGINS_DIR / name
    verb = "Updated" if dest.exists() else "Installed"
    changes = [(dest, source.encode("utf-8"))]
    disabled = dest.with_suffix(".py.disabled")
    if disabled.exists():
        changes.append((disabled, None))
    return apply_change(f"{verb} feature {name}", changes, kind="install")


def plugin_action(action: str, file: str) -> dict:
    name = os.path.basename(file or "")
    if not SAFE_NAME.match(name):
        return {"ok": False, "message": "Unknown feature."}
    enabled = config.PLUGINS_DIR / name
    disabled = enabled.with_suffix(".py.disabled")
    if action == "disable" and enabled.exists():
        return apply_change(f"Disabled {name}", [(disabled, enabled.read_bytes()), (enabled, None)], kind="install")
    if action == "enable" and disabled.exists():
        return apply_change(f"Enabled {name}", [(enabled, disabled.read_bytes()), (disabled, None)], kind="install")
    if action == "remove":
        targets = [p for p in (enabled, disabled) if p.exists()]
        if targets:
            return apply_change(f"Removed {name}", [(p, None) for p in targets], kind="install")
    return {"ok": False, "message": f"Can't {action} {name}."}


def list_backups() -> list[dict]:
    out = []
    if config.BACKUPS_DIR.is_dir():
        for folder in sorted(config.BACKUPS_DIR.iterdir(), reverse=True):
            meta = read_json(folder / "meta.json")
            if meta:
                out.append({"id": folder.name, "label": meta.get("label", folder.name), "ts": meta.get("ts", 0),
                            "files": [f["path"] for f in meta.get("files", [])]})
    return out[:40]


def rollback(backup_id: str) -> dict:
    folder = config.BACKUPS_DIR / os.path.basename(backup_id or "")
    meta = read_json(folder / "meta.json")
    if not meta:
        return {"ok": False, "message": "Backup not found."}
    changes = []
    for f in meta["files"]:
        target = BASE / f["path"]
        changes.append((target, (folder / "files" / f["path"]).read_bytes() if f["existed"] else None))
    return apply_change(f"Undid \"{meta.get('label', backup_id)}\"", changes, kind="rollback")


# ---------------------------------------------------------------------------
# Watcher: code edited by hand / by Claude -> validate -> restart
# ---------------------------------------------------------------------------
class Watcher:
    def __init__(self):
        self._paused = 0
        self._lock = threading.Lock()
        self.snapshot = self._snap()
        self.pending: list[str] = []  # changed files waiting for a manual restart (auto-restart off / failed check)
        self.last_error = ""

    @staticmethod
    def _snap() -> dict:
        files = [BASE / n for n in CORE_FILES] + [config.SETTINGS_FILE]
        if config.PLUGINS_DIR.is_dir():
            files += list(config.PLUGINS_DIR.glob("*.py"))
        snap = {}
        for p in files:
            try:
                snap[str(p)] = p.stat().st_mtime_ns
            except OSError:
                pass
        return snap

    def pause(self):
        with self._lock:
            self._paused += 1

    def resume(self):
        with self._lock:
            self._paused -= 1
            self.snapshot = self._snap()
            self.pending = []
            self.last_error = ""

    def absorb(self, write):
        """Run write() (a settings.json change Jarvis reads live) without restarting him for it."""
        with self._lock:
            self._paused += 1
        try:
            return write()
        finally:
            try:
                self.snapshot[str(config.SETTINGS_FILE)] = config.SETTINGS_FILE.stat().st_mtime_ns
            except OSError:
                pass
            with self._lock:
                self._paused -= 1

    def run_forever(self):
        changed_at = 0.0
        changed: set[str] = set()
        while True:
            time.sleep(1.0)
            try:
                if self._paused or applier.locked():  # a spoken "approve proposal 3" is being checked right now
                    continue
                snap = self._snap()
                if snap != self.snapshot:
                    keys = set(snap) | set(self.snapshot)
                    changed |= {Path(k).name for k in keys if snap.get(k) != self.snapshot.get(k)}
                    self.snapshot = snap
                    changed_at = time.time()
                    continue
                if changed and time.time() - changed_at >= 1.5:  # editor finished writing
                    files = sorted(changed)
                    changed = set()
                    self._handle(files)
            except Exception:
                traceback.print_exc()

    def _handle(self, files: list[str]) -> None:
        names = ", ".join(files)
        if not SUP.state.get("auto_restart", True):
            self.pending = sorted(set(self.pending) | set(files))
            activity.record_event("info", f"Code changed ({names}). Auto-restart is off - restart to apply.")
            return
        ok, detail = validate_import()
        if not ok:
            self.pending = sorted(set(self.pending) | set(files))
            self.last_error = detail
            activity.record_event("error", f"Code changed ({names}) but it has an error, so Jarvis kept running the "
                                           "previous version.", detail=detail)
            return
        self.pending, self.last_error = [], ""
        if SUP.state.get("want_running", True):
            for _ in range(40):  # let him finish his sentence first (up to 40 s)
                if not (SUP.online() and (read_json(config.HEARTBEAT_FILE, {}) or {}).get("in_turn")):
                    break
                time.sleep(1)
            SUP.restart(f"Code changed: {names}")
            for m in applier.awaiting_health():  # approved by voice: make sure he really came back with it
                check_applied(m)


WATCHER = Watcher()


# ---------------------------------------------------------------------------
# Self-review: the nightly audit, the approval queue and the HUD (see self_review/)
# ---------------------------------------------------------------------------
_audit_lock = threading.Lock()
_audit_proc: subprocess.Popen | None = None
REVIEW_WINDOW = 6 * 3600  # how long after the scheduled time it may still start
LOW_BATTERY = 30


def audit_running() -> bool:
    return bool(_audit_proc is not None and _audit_proc.poll() is None) or bool(review.run_status().get("running"))


def start_audit(trigger: str = "manual") -> dict:
    """Start the auditor as its own below-normal-priority process. It can't write to live code (sandbox.lockdown)."""
    global _audit_proc
    with _audit_lock:
        if not review.enabled():
            return {"ok": False, "message": "Self-review is paused. Turn the kill switch off first."}
        if audit_running():
            return {"ok": False, "message": "An audit is already running."}
        if CHANGE_LOCK.locked() or applier.locked():
            return {"ok": False, "message": "A change is being applied. Try again in a moment."}
        review.set_run(stage="starting", reason="")
        _audit_proc = subprocess.Popen(
            [str(PYTHON), "-B", "-m", "self_review.auditor", "--trigger", trigger], cwd=str(BASE), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            creationflags=NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        threading.Thread(target=_audit_finished, args=(_audit_proc, trigger, time.time()), daemon=True).start()
    activity.record_event("info", "Self-review started." if trigger == "manual" else "Nightly self-review started.")
    return {"ok": True, "message": "The audit has started. It usually takes under a minute and changes nothing."}


def _audit_finished(proc, trigger: str, started: float) -> None:
    out = proc.communicate()[0].decode("utf-8", "replace").strip()
    r = review.run_status()
    if r.get("started_ts", 0) < started - 5 or (r.get("finished_ts") or 0) < started:
        log(f"self-review ended without a result (exit {proc.returncode}): {out[-1500:]}")
        review.set_run(running=False, stage="failed", reason="The audit process stopped before it finished. See dashboard.log.",
                       finished_ts=time.time())
        review.log(f"audit process ended early, exit {proc.returncode}")
    elif out:
        log(f"self-review: {out[-600:]}")
    calls = int(r.get("gemini_calls") or 0) if r.get("started_ts", 0) >= started - 5 else 0
    if calls:  # the auditor may not write the usage stats itself
        import stats
        u = r.get("usage") or {}
        stats.count_gemini("self_review", u.get("tokens_in", 0), u.get("tokens_out", 0), calls=calls)
    a = review.last_audit()
    if a.get("started_ts", 0) >= started - 5:
        activity.record_event("info" if a["status"] in ("ok", "partial") else "error",
                              f"Self-review {a['status']}: {len(a['weaknesses'])} weaknesses, {len(a['proposals'])} proposals waiting, "
                              f"{len(a['advisories'])} notes about the monitor itself.", detail=a.get("reason", ""))


def _last_due() -> float:
    """The most recent moment the nightly audit should have started."""
    h, m = map(int, review.setting("SELF_REVIEW_TIME").split(":"))
    due = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
    return (due if due <= datetime.now() else due - timedelta(days=1)).timestamp()


def _schedule(**values) -> None:
    review.write_json(review.base() / "schedule.json", {**values, "t": time.time()})


def _audit_blocker() -> str:
    import winutils
    if winutils.is_foreground_fullscreen():
        return "a fullscreen game or video was open"
    b = winutils.battery()
    if b["percent"] is not None and not b["plugged"] and b["percent"] < LOW_BATTERY:
        return f"the battery was at {b['percent']}% and not charging"
    return ""


def review_scheduler() -> None:
    while True:
        time.sleep(30)
        try:
            for m in applier.awaiting_health():  # applied while Jarvis was stopped: judge it once he has run with it
                if SUP.online() and time.time() - SUP.started_at > 90 and SUP.started_at > m.get("applied_at", 0) \
                        and not CHANGE_LOCK.locked() and not applier.locked():
                    applier.mark_healthy(m["id"])
            if not review.enabled() or audit_running():
                continue
            due = _last_due()
            s = review.read_json(review.base() / "schedule.json")
            if s is None:  # first start ever: begin tonight, not right now
                _schedule(due=due, status="done")
                continue
            if s.get("due") == due and s.get("status") in ("done", "skipped"):
                continue
            tries = s.get("tries", 0) if s.get("due") == due else 0
            if time.time() - due > REVIEW_WINDOW:
                _schedule(due=due, status="skipped", reason=s.get("reason", "") if s.get("due") == due and s.get("reason")
                          else "the PC was off or asleep")
                review.log("nightly audit skipped")
                continue
            if tries and time.time() - s["t"] < 1200:
                continue
            if tries and review.last_audit().get("status") != "failed":
                _schedule(due=due, status="done")
                continue
            why = _audit_blocker()
            if why:
                if s.get("reason") != why or s.get("due") != due:
                    _schedule(due=due, status="waiting", reason=why, tries=tries)
                continue
            if tries >= 2:
                _schedule(due=due, status="done")
            elif start_audit("schedule")["ok"]:
                _schedule(due=due, status="started", tries=tries + 1)
        except Exception:
            traceback.print_exc()


def check_applied(m: dict) -> tuple[bool, str]:
    """Jarvis was just restarted with an applied proposal: keep it only if he's healthy."""
    ok, why = SUP.wait_online()
    if ok:
        applier.mark_healthy(m["id"])
        activity.record_event("install", f"Proposal {m['id']} applied to {m['target_file']}: {m['title']}. Jarvis is healthy.",
                              backup=m.get("backup", ""))
        return True, ""
    r = applier.rollback(m["id"], reason=f"automatic: {why}")
    SUP.restart(f"Rolled back proposal {m['id']}")
    activity.record_event("rollback", f"Proposal {m['id']}: {why} " + ("Rolled back automatically." if r["ok"] else r["message"]),
                          detail=tail(config.LOG_FILE, 20)[-3000:])
    return False, why


def review_apply(action: str, pid: int, approval: dict) -> dict:
    """The Approve & Apply / Rollback buttons."""
    if not CHANGE_LOCK.acquire(timeout=1):
        return {"ok": False, "message": "Another update is still being applied. Try again in a moment."}
    try:
        WATCHER.pause()
        r = applier.approve(pid, approval) if action == "approve" else applier.rollback(pid, approval)
        if not r["ok"] or not SUP.state.get("want_running", True):
            return r
        SUP.restart(r["message"])
        if action == "approve":
            ok, why = check_applied(review.find(pid))
            if not ok:
                return {"ok": False, "message": f"{why} I rolled proposal {pid} back, so Jarvis runs the previous version."}
            return {**r, "message": r["message"] + " Jarvis restarted and is healthy."}
        activity.record_event("rollback", r["message"])
        ok, why = SUP.wait_online()
        return {**r, "message": r["message"] + (" Jarvis restarted." if ok else f" But: {why}")}
    finally:
        WATCHER.resume()
        CHANGE_LOCK.release()


def _fits(m: dict) -> bool:
    try:
        patching.apply_diff(sandbox.agent_read(sandbox.ROOT / m["target_file"]).replace("\r\n", "\n"), m["diff"])
        return True
    except (OSError, ValueError):
        return False


def review_get() -> dict:
    import cloud
    history = [m for s in ("applied", "rolled_back", "failed", "rejected") for m in review.list_manifests(s)]
    due = _last_due() + 86400
    return {"settings": {k: review.setting(k) for k in review.SETTING_KEYS}, "run": {**review.run_status(), "running": audit_running()},
            "last": review.last_audit(), "pending": [{**m, "fits": _fits(m)} for m in review.list_manifests("pending")],
            "blocked": review.list_manifests("blocked")[-15:][::-1],
            "history": sorted(history, key=lambda m: -m.get("updated_at", 0))[:40], "next_ts": due,
            "schedule": review.read_json(review.base() / "schedule.json", {}), "protected": list(sandbox.PROTECTED_FILES),
            "budget_left": cloud.budget_left(), "log": tail(review.audit_log_file(), 60)}


def review_post(body: dict) -> dict:
    action = body.get("action")
    if action == "run":
        return start_audit("manual")
    if action == "settings":
        values = body.get("values") or {}
        r = WATCHER.absorb(lambda: review.save_settings(values))
        if r["ok"]:
            review.log("settings changed on the dashboard: " + ", ".join(f"{k}={review.setting(k)}" for k in values))
            if {"SELF_REVIEW_TIME", "SELF_REVIEW_ENABLED"} & set(values):  # a time that has already passed starts tomorrow
                _schedule(due=_last_due(), status="done")
        return r
    if action in ("approve", "reject", "rollback"):
        approval = {"via": "dashboard", "diff_sha256": str(body.get("diff_sha256", ""))}
        pid = int(body.get("id", 0))
        return applier.reject(pid, approval) if action == "reject" else review_apply(action, pid, approval)
    return {"ok": False, "message": "unknown action"}


_hud_apps: dict = {"t": 0.0, "open": set()}


def hud_map() -> list[dict]:
    """The dots of the HUD's system map: what he is connected to and whether it's there right now."""
    import gemini_quota
    import home_data
    import hud_feed
    import winutils
    if time.time() - _hud_apps["t"] > 6:
        _hud_apps.update(open={w["exe"].lower() for w in winutils.list_top_windows() if w["exe"]}, t=time.time())
    apps, net = _hud_apps["open"], hud_feed.internet()
    light, tg = home_data.light() or {}, read_json(config.APPDATA_DIR / "telegram_status.json", {}) or {}
    return [{"id": "ai", "name": "Gemini", "on": net and not gemini_quota.blocked()}, {"id": "web", "name": "Web", "on": net},
            {"id": "discord", "name": "Discord", "on": "discord.exe" in apps}, {"id": "whatsapp", "name": "WhatsApp", "on": any(a.startswith("whatsapp") for a in apps)},
            {"id": "music", "name": "Spotify", "on": "spotify.exe" in apps}, {"id": "light", "name": "Light", "on": bool(light.get("on")) and not light.get("offline")},
            {"id": "phone", "name": "Telegram", "on": bool(tg.get("running")) and time.time() - tg.get("last_poll", 0) < 180}, {"id": "screen", "name": "Screen", "on": SUP.running()}]


def hud_alert(battery: dict) -> dict | None:
    """Something about the PC itself that needs you, worst first."""
    import hud_feed
    if not hud_feed.internet():
        return {"kind": "offline", "text": "No internet. The offline brain takes over."}
    if battery.get("percent") is not None and not battery["plugged"] and battery["percent"] <= 20:
        return {"kind": "battery", "text": f"Battery at {battery['percent']}%. Plug in."}
    return None


def ultron_since(up: float) -> float:
    """When Ultron took over, for the veins that grow while he's in charge."""
    fx = read_json(config.APPDATA_DIR / "persona_fx.json", {}) or {}
    return fx.get("t", 0) if fx.get("to") == "ultron" and fx.get("t") else time.time() - (up or 0)


def hud_state(known_voice: str = "") -> dict:
    """Just the live state and caption; the HUD asks for this several times a second."""
    fx = read_json(config.APPDATA_DIR / "persona_fx.json", {}) or {}  # a character switch in progress (persona_switch.py)
    fx = fx if time.time() - fx.get("t", 0) < 40 else None
    if not SUP.running():
        return {"state": "off", "text": "", "fx": fx}
    import hud_feed
    s = read_json(config.STATE_FILE, {}) or {}
    state = s.get("hud_status") or s.get("status", "idle")
    return {"state": "auditing" if state == "idle" and audit_running() else state, "text": s.get("hud_text") or s.get("text", ""), "fx": fx, **hud_feed.for_page(known_voice)}


def hud() -> dict:
    import stats
    import winutils
    st, hb = status(), read_json(config.HEARTBEAT_FILE, {}) or {}
    run = review.run_status()
    a = review.last_audit()
    auditing = audit_running()
    state = st["island"]
    if auditing and state in ("idle", "off"):
        state = "auditing"
    hist = activity.read(config.HISTORY_FILE, limit=400)
    today = datetime.now().date()
    battery = winutils.battery()
    import planner
    import research
    return {"state": state, "text": st["island_text"], "online": st["online"], "game": st["wake_paused"], "uptime_s": st["uptime_s"],
            "system": winutils.system_load(), "jarvis": _cpu_ram(hb.get("pid")) if st["running"] else None,
            "battery": battery, "map": hud_map(), "pc_alert": hud_alert(battery), "since": ultron_since(st["uptime_s"]) if st["persona"] == "ultron" else 0,
            "waiting": hb.get("waiting", []) if st["running"] else [], "unread": st["unread"], "live": bool(hb.get("live")),
            "soon": [{"kind": i["kind"], "label": str(i.get("label", ""))[:40], "at": i["at"], "made": i.get("made", 0)} for i in planner.upcoming() if i["at"] - time.time() < 86400][:8],
            "week": [{"kind": i["kind"], "label": str(i.get("label", ""))[:60], "at": i["at"], "all_day": bool(i.get("all_day"))}
                     for i in planner.upcoming(("alarm", "reminder", "event", "yearly")) if i["at"] - time.time() < 7 * 86400][:40],
            "research": research.status(),
            "boot": {"version": st["version"], "tools": len((read_json(config.MANIFEST_FILE, {}) or {}).get("tools", [])) or None, "model": config.GEMINI_MODEL, "wake": st["persona"] == "ultron" and "Hey Ultron" or "Hey Jarvis"},
            "commands_today": sum(1 for h in hist if h.get("heard") and datetime.fromtimestamp(h.get("ts", 0)).date() == today),
            "gemini_today": stats.calls_today(),
            "recent": [{"ts": h.get("ts", 0), "heard": str(h.get("heard", ""))[:70], "outcome": h.get("outcome", ""),
                        "ms": h.get("latency_ms", 0)} for h in hist if h.get("heard")][-5:][::-1],
            "replies": [h.get("latency_ms", 0) for h in hist if h.get("outcome") == "done" and h.get("latency_ms")][-44:],
            # when you talk to him: [hour of the day, days ago] for the last 14 days
            "calls": [[round(d.hour + d.minute / 60, 2), (today - d.date()).days] for d in
                      (datetime.fromtimestamp(h.get("ts", 0)) for h in hist if h.get("heard")) if (today - d.date()).days < 14],
            "audit": {"running": auditing, "stage": run.get("stage", ""), "finished_ts": a.get("finished_ts"), "status": a.get("status"),
                      "weaknesses": len(a.get("weaknesses", [])), "advisories": len(a.get("advisories", [])),
                      "blocked": len(a.get("blocked", []))},
            "pending": len(review.list_manifests("pending")), "enabled": review.enabled(), "next_ts": _last_due() + 86400,
            "outside": review.setting("FILE_TOOLS_OUTSIDE_JARVIS")}


# ---------------------------------------------------------------------------
# Data for the UI
# ---------------------------------------------------------------------------
def overview() -> dict:
    hist = activity.read(config.HISTORY_FILE, limit=5000)
    now = datetime.now()
    today = now.date()
    days = [(today - timedelta(days=i)) for i in range(13, -1, -1)]
    buckets = {d: {"done": 0, "failed": 0} for d in days}
    real = [h for h in hist if h.get("outcome") != "no_speech"]
    for h in hist:
        d = datetime.fromtimestamp(h.get("ts", 0)).date()
        if d in buckets:
            if h.get("outcome") == "done":
                buckets[d]["done"] += 1
            else:
                buckets[d]["failed"] += 1
    today_cmds = [h for h in real if datetime.fromtimestamp(h.get("ts", 0)).date() == today]
    window = [h for h in real if h.get("ts", 0) >= time.time() - 14 * 86400]
    done = [h for h in window if h.get("outcome") == "done"]
    lat = sorted(h.get("latency_ms", 0) for h in done if h.get("source") != "typed")
    # "understood first time": done, and you didn't have to try again within 25 s (voice commands only)
    voice = [h for h in window if h.get("source") in ("wake", "hotkey")]
    first_time = 0
    for i, h in enumerate(voice):
        retried = i + 1 < len(voice) and voice[i + 1].get("ts", 0) - h.get("ts", 0) < 25
        if h.get("outcome") == "done" and not retried:
            first_time += 1
    import voice_training
    training = voice_training.summary()
    return {
        "stats": {
            "today": len(today_cmds),
            "success_rate": round(100 * len(done) / len(window)) if window else None,
            "first_time": round(100 * first_time / len(voice)) if voice else None,
            "median_latency_ms": lat[len(lat) // 2] if lat else None,
            "total_14d": len(window),
            "sessions": training["sessions"],
            "trained": training["trained"],
            "phrases_total": training["total"],
        },
        "training": {k: training[k] for k in ("trained", "total", "recordings", "minutes", "verifier")}
                    | {"grid": [("ok" if p["result"].get("match") else "miss") if "result" in p else "" for p in training["phrases"]]},
        "chart": [{"date": d.isoformat(), **buckets[d]} for d in days],
        "recent": list(reversed(hist[-8:])),
        "health": health(),
    }


_health_cache: dict = {"ts": 0, "mic": None}


def _ollama_status() -> tuple[bool, bool]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=0.8) as r:
            models = [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
        return True, any(m.startswith(config.OLLAMA_MODEL) for m in models)
    except Exception:
        return False, False


def _mic_name() -> str | None:
    if time.time() - _health_cache["ts"] > 60:
        try:
            import sounddevice as sd
            _health_cache["mic"] = sd.query_devices(kind="input")["name"]
        except Exception:
            _health_cache["mic"] = ""
        _health_cache["ts"] = time.time()
    return _health_cache["mic"]


def health() -> list[dict]:
    items = []

    def add(level, title, detail):
        items.append({"level": level, "title": title, "detail": detail})

    if not config._env("GEMINI_API_KEY"):
        add("error", "Gemini API key missing", "Set GEMINI_API_KEY in your user environment variables, then restart Jarvis.")
    if not config._env("GROQ_API_KEY"):
        add("error", "Groq API key missing", "Speech-to-text needs GROQ_API_KEY in your user environment variables.")

    if SUP.crash_loop:
        add("error", "Jarvis keeps crashing", "Auto-restart is paused. Check Logs, or undo the last update on the Updates page.")
    elif SUP.state.get("want_running") and SUP.running() and not SUP.online() and time.time() - SUP.started_at > 60:
        add("warning", "Jarvis isn't responding", "The process is alive but hasn't checked in for a while.")

    manifest = read_json(config.MANIFEST_FILE, {}) or {}
    for p in manifest.get("plugins", []):
        if not p.get("ok"):
            add("error", f"Feature {p['file']} failed to load", p.get("error", ""))
    if WATCHER.last_error:
        add("error", "Your latest code change has an error", "Jarvis is still running the previous version. "
                                                             "See the Updates page for details.")

    mic = _mic_name()
    if mic == "":
        add("error", "No microphone found", "Plug in or enable a microphone.")

    running, has_model = _ollama_status()
    if not running:
        add("warning", "Ollama isn't running", "Only needed as the offline fallback brain. Start the Ollama app to enable it.")
    elif not has_model:
        add("warning", f"Ollama model {config.OLLAMA_MODEL} not downloaded", f"Run: ollama pull {config.OLLAMA_MODEL}")

    recent = activity.read(config.HISTORY_FILE, limit=10)
    if any(h.get("brain") == "ollama" for h in recent[-3:]):
        add("warning", "Gemini failed recently", "Recent commands fell back to Ollama. Check your internet or API quota.")

    import voice_training
    t = voice_training.summary()
    if t["trained"] == 0:
        add("warning", "Not trained on your voice yet", "Takes about 10 minutes and noticeably cuts mishearings.")
    elif t["dirty"]:
        add("warning", "Voice training not applied yet", "Open Voice training and press Apply so Jarvis uses it.")
    if not t["verifier"]:
        add("warning", "Wake word uses the generic model",
            "Fine to use. Training adds a personal 'Hey Jarvis' check, so games and videos trigger it less.")
    hb = read_json(config.HEARTBEAT_FILE, {}) or {}
    if SUP.running() and hb.get("hotkey_mode") == "hook":
        add("warning", f"{config.HOTKEY} is taken by another app",
            "Jarvis fell back to a keyboard hook, which can add input lag in games. Pick another hotkey in Settings.")

    if not autostart_enabled():
        add("info", "Autostart is off", "Turn it on in Settings so Jarvis starts when you log in.")

    import govee_tools
    g = govee_tools.cached_summary()  # no network call: health refreshes every few seconds
    if not g["key"]:
        add("info", "Govee: key not set", "Add your Govee API key in Settings to control your smart light by voice.")
    elif g["devices"] is None:
        add("info", "Govee: key set, not tested yet", "Press Test Govee in Settings to find your lights.")
    elif not g["devices"]:
        add("warning", "Govee: no devices found", "The key works but no devices are linked to it in the Govee Home app.")
    else:
        n = len(g["devices"])
        add("ok", f"Govee: connected ({n} device{'s' if n != 1 else ''})", ", ".join(g["devices"]))
    if not any(i["level"] in ("error", "warning") for i in items):
        add("ok", "Everything looks good", f"Microphone: {mic or 'unknown'}. Gemini + Groq keys set.")
    order = {"error": 0, "warning": 1, "info": 2, "ok": 3}
    return sorted(items, key=lambda i: order[i["level"]])


def status() -> dict:
    hb = read_json(config.HEARTBEAT_FILE, {}) or {}
    island = read_json(config.STATE_FILE, {}) or {}
    running = SUP.running()
    return {
        "version": packages.current_version(),
        "persona": (read_json(config.SETTINGS_FILE, {}) or {}).get("PERSONALITY", config.DEFAULTS["PERSONALITY"]),
        "running": running,
        "online": SUP.online(),
        "pid": SUP.proc.pid if running else None,
        "uptime_s": int(time.time() - SUP.started_at) if running else 0,
        "want_running": SUP.state.get("want_running", True),
        "auto_restart": SUP.state.get("auto_restart", True),
        # hud_*: the real state while the pill is kept closed because the HUD is on screen (see island.py)
        "island": island.get("hud_status") or island.get("status", "idle") if running else "off",
        "island_text": island.get("hud_text") or island.get("text", "") if running else "",
        "wake_paused": hb.get("wake_paused", False),
        "unread": hb.get("unread", 0) if running else 0,
        "crash_loop": SUP.crash_loop,
        "restarting_in": max(0, int(SUP.next_restart_at - time.time())) if SUP.next_restart_at else 0,
        "pending_changes": WATCHER.pending,
        "busy": CHANGE_LOCK.locked(),
        "proposals": len(review.list_manifests("pending")),
        "hotkey": config.HOTKEY,
    }


def updates() -> dict:
    manifest = read_json(config.MANIFEST_FILE, {}) or {}
    loaded = {p["file"]: p for p in manifest.get("plugins", [])}
    plugins = []
    if config.PLUGINS_DIR.is_dir():
        for p in sorted(config.PLUGINS_DIR.iterdir()):
            if p.name.endswith(".py") and not p.name.startswith("_"):
                info = loaded.get(p.name, {})
                plugins.append({"file": p.name, "enabled": True, "ok": info.get("ok"), "tools": info.get("tools", []),
                                "error": info.get("error", ""), "description": info.get("description", ""),
                                "modified": p.stat().st_mtime})
            elif p.name.endswith(".py.disabled"):
                plugins.append({"file": p.name[: -len(".disabled")], "enabled": False, "ok": None, "tools": [],
                                "error": "", "description": "", "modified": p.stat().st_mtime})
    events = list(reversed(activity.read(config.EVENTS_FILE, limit=60)))
    return {"plugins": plugins, "backups": list_backups(), "events": events,
            "pending": WATCHER.pending, "pending_error": WATCHER.last_error,
            "auto_restart": SUP.state.get("auto_restart", True)}


def plans_get() -> dict:
    """What's coming up (planner.py), your schedules, the to-do list, and an open "which one?" list."""
    import choices
    import planner
    import schedules
    d = planner.load()
    return {"items": [{"id": i["id"], "kind": i["kind"], "label": i.get("label", ""), "at": i["at"], "all_day": bool(i.get("all_day"))} for i in planner.upcoming()[:12]],
            "schedules": [{"command": s["command"], "next": s["next"]} for s in schedules.load()[:12]],
            "todo": planner.todo_lines("to-do", d)[:12], "choice": choices.shown()}


def plans_cancel(item_id) -> dict:
    import planner
    with planner._lock:
        d = planner.load()
        n = len(d["items"])
        d["items"] = [i for i in d["items"] if str(i["id"]) != str(item_id)]
        planner.save(d)
    return {"ok": len(d["items"]) < n, "message": "Cancelled." if len(d["items"]) < n else "That one is already gone."}


def get_settings() -> dict:
    current = read_json(config.SETTINGS_FILE, {}) or {}
    values = {k: current.get(k, config.DEFAULTS[k]) for k in config.EDITABLE_SETTINGS}
    try:
        import audio
        mics = audio.list_microphones()
    except Exception:
        mics = []
    import spotify_api
    return {"values": values, "defaults": config.DEFAULTS, "autostart": autostart_enabled(), "mics": mics,
            "spotify": spotify_api.TOKEN_PATH.exists()}


# Spotify login (PKCE): the browser comes back to /spotify/callback with ?code=&state=
_SPOTIFY_LOGIN: dict = {}


def spotify_action(body: dict) -> dict:
    import spotify_api
    action = body.get("action")
    if action == "disconnect":
        spotify_api.disconnect()
        return {"ok": True, "message": "Spotify disconnected."}
    cid = (read_json(config.SETTINGS_FILE, {}) or {}).get("SPOTIFY_CLIENT_ID", "").strip()
    if not cid:
        return {"ok": False, "message": "Paste your Spotify Client ID and press Save first."}
    url, state, verifier = spotify_api.login_url(cid)
    _SPOTIFY_LOGIN.clear()
    _SPOTIFY_LOGIN.update(state=state, verifier=verifier, cid=cid, t=time.time())
    import webbrowser
    webbrowser.open(url)
    return {"ok": True, "message": "Log in to Spotify in your browser, then come back here."}


# ---------------------------------------------------------------------------- Lab page
_GOOGLE_LOGIN: dict = {}


def lab_get() -> dict:
    import bench
    import coach
    import mcp_client
    import monitors
    import research
    import semindex
    import stats
    import google_api
    out = {}
    for key, fn in (("stats", stats.summary), ("bench", bench.last_summary), ("proposals", coach.proposals),
                    ("fixes", coach.fixes), ("reports", research.reports), ("research", research.status),
                    ("watches", lambda: [w for w in monitors.load() if not w.get("done")][-30:]),
                    ("index", semindex.status), ("mcp", mcp_client.public_list)):
        try:
            out[key] = fn()
        except Exception as exc:
            out[key] = {"error": str(exc)[:200]}
    out["google"] = {"connected": google_api.connected(), "account": google_api.account(),
                     "client_id": bool(google_api.client_id()), "secret": bool(google_api.client_secret())}
    try:
        import cloud
        out["budget_left"] = cloud.budget_left()
    except Exception:
        out["budget_left"] = None
    out["background_cap"] = getattr(config, "BACKGROUND_GEMINI_PER_DAY", 60)
    return out


def lab_post(body: dict) -> dict:
    import stats
    stats.install()
    a = body.get("action", "")
    if a == "bench_run":
        r = subprocess.run([sys.executable, str(config.BASE_DIR / "bench.py"), "run", "--json"], capture_output=True, text=True,
                           timeout=600, creationflags=NO_WINDOW, cwd=str(config.BASE_DIR), encoding="utf-8", errors="replace")
        import bench
        s = bench.last_summary()
        if r.returncode != 0 or not s:
            return {"ok": False, "message": "The bench crashed: " + (r.stderr or r.stdout)[-400:]}
        return {"ok": True, "message": f"{s['total']} sentences checked: {len(s['changed'])} changed.", "bench": s}
    if a == "bench_accept":
        import bench
        return bench.accept()
    if a == "coach_review":
        import coach
        return coach.review()
    if a in ("coach_approve", "coach_reject"):
        import coach
        return coach.decide(str(body.get("id", "")), a == "coach_approve", str(body.get("tool", "")), body.get("args"))
    if a == "fix_delete":
        import coach
        return coach.remove_fix(str(body.get("said", "")))
    if a == "research_start":
        r = jarvis_post("/command", {"text": f"research {str(body.get('topic', ''))[:300]}", "speak": False}, timeout=60)
        return {"ok": True, "message": r.get("reply") or r.get("message", "Sent to Jarvis.")}
    if a == "report_open":
        import research
        p = research.DIR / f"{re.sub(r'[^\w.-]', '', str(body.get('id', '')))}.html"
        if not p.exists():
            return {"ok": False, "message": "That report isn't there any more."}
        os.startfile(str(p))
        return {"ok": True, "message": "Opened in your browser."}
    if a == "report_delete":
        import research
        return research.delete_report(str(body.get("id", "")))
    if a == "watch_add":
        import monitors
        return monitors.add(str(body.get("what", "")), float(body.get("every", 6) or 6), str(body.get("notify", "condition")))
    if a == "watch_delete":
        import monitors
        return monitors.remove(str(body.get("id", "")))
    if a == "index_toggle":
        import semindex
        return semindex.set_enabled(bool(body.get("enabled")))
    if a == "mcp_save":
        import mcp_client
        return mcp_client.save_server(str(body.get("name", "")), str(body.get("target", "")), str(body.get("confirm", "auto")),
                                      str(body.get("headers", "")))
    if a == "mcp_delete":
        import mcp_client
        return mcp_client.delete_server(str(body.get("name", "")))
    if a == "mcp_test":
        import mcp_client
        return mcp_client.test_server(str(body.get("name", "")))
    if a == "google_connect":
        import google_api
        cid = (read_json(config.SETTINGS_FILE, {}) or {}).get("GOOGLE_CLIENT_ID", "").strip()
        if not cid or not google_api.client_secret():
            return {"ok": False, "message": "Save the Google Client ID (Settings) and Client secret (API keys) first."}
        url, state, verifier = google_api.login_url(cid)
        _GOOGLE_LOGIN.clear()
        _GOOGLE_LOGIN.update(state=state, verifier=verifier, cid=cid, t=time.time())
        import webbrowser
        webbrowser.open(url)
        return {"ok": True, "message": "Sign in to Google in your browser, then come back here."}
    if a == "google_disconnect":
        import google_api
        google_api.disconnect()
        return {"ok": True, "message": "Google disconnected."}
    if a == "google_test":
        import google_api
        return {"ok": google_api.connected(), "message": google_api.check_calendar("today") + " " + google_api.check_email()}
    return {"ok": False, "message": "unknown action"}


def google_callback(query: dict) -> str:
    import google_api
    state = (query.get("state") or [""])[0]
    code = (query.get("code") or [""])[0]
    if not _GOOGLE_LOGIN or state != _GOOGLE_LOGIN.get("state") or time.time() - _GOOGLE_LOGIN.get("t", 0) > 600:
        return "That Google sign-in link is out of date. Press Connect on the Lab page again."
    if not code:
        return "Google didn't approve the sign-in: " + (query.get("error") or ["unknown"])[0]
    try:
        google_api.finish_login(_GOOGLE_LOGIN["cid"], code, _GOOGLE_LOGIN["verifier"])
    except Exception as exc:
        return f"Google sign-in failed: {exc}"
    finally:
        _GOOGLE_LOGIN.clear()
    activity.record_event("info", "Google connected.")
    return "Google is connected to Jarvis (read-only Gmail and Calendar). You can close this tab."


def spotify_callback(query: dict) -> str:
    import spotify_api
    state = (query.get("state") or [""])[0]
    code = (query.get("code") or [""])[0]
    if not _SPOTIFY_LOGIN or state != _SPOTIFY_LOGIN.get("state") or time.time() - _SPOTIFY_LOGIN.get("t", 0) > 600:
        return "That Spotify login link is out of date. Press Connect in Jarvis's Settings again."
    if not code:
        return "Spotify didn't approve the login: " + (query.get("error") or ["unknown"])[0]
    try:
        spotify_api.finish_login(_SPOTIFY_LOGIN["cid"], code, _SPOTIFY_LOGIN["verifier"])
    except Exception as exc:
        return f"Spotify login failed: {exc}"
    finally:
        _SPOTIFY_LOGIN.clear()
    activity.record_event("info", "Spotify connected.")
    return "Spotify is connected to Jarvis. You can close this tab."


def save_settings(values: dict) -> dict:
    current = read_json(config.SETTINGS_FILE, {}) or {}
    for key, cast in config.EDITABLE_SETTINGS.items():
        if key in values and key not in review.SETTING_KEYS:  # the kill switch is only changed on the Self-Review page
            try:
                v = cast(values[key])
            except (TypeError, ValueError):
                return {"ok": False, "message": f"{key} has an invalid value."}
            if v == config.DEFAULTS[key]:
                current.pop(key, None)
            else:
                current[key] = v
    data = (json.dumps(current, indent=2) + "\n").encode("utf-8")
    return apply_change("Settings changed", [(config.SETTINGS_FILE, data)], kind="install")


def mic_measure(seconds: float) -> dict:
    import numpy as np
    import sounddevice as sd
    seconds = max(1.0, min(float(seconds), 8.0))
    frames = int(seconds * config.SAMPLE_RATE / config.CHUNK_SIZE)
    values = []
    import audio  # the mic chosen in Settings (read fresh: Settings may have changed since the supervisor started)
    config.MIC_DEVICE = (read_json(config.SETTINGS_FILE, {}) or {}).get("MIC_DEVICE", "")
    with sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16", blocksize=config.CHUNK_SIZE,
                        device=audio.input_device()) as st:
        for _ in range(frames):
            chunk, _ = st.read(config.CHUNK_SIZE)
            s = chunk.astype(np.float32)
            values.append(float(np.sqrt(np.mean(s * s))))
    arr = np.array(values)
    return {"median": float(np.median(arr)), "p90": float(np.percentile(arr, 90)), "max": float(arr.max()),
            "levels": [round(v) for v in values]}


# ---------------------------------------------------------------------------
# Autostart (HKCU Run key)
# ---------------------------------------------------------------------------
def autostart_command() -> str:
    return f'"{PYTHONW}" "{BASE / "dashboard.py"}" --background'


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, RUN_VALUE)[0])
    except OSError:
        return False


def set_autostart(enabled: bool) -> dict:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_VALUE)
            except OSError:
                pass
    activity.record_event("info", f"Autostart {'enabled' if enabled else 'disabled'}.")
    return {"ok": True, "enabled": autostart_enabled()}


# ---------------------------------------------------------------------------
# API keys (stored as user environment variables, where config._env reads them)
# ---------------------------------------------------------------------------
API_KEYS = {"GEMINI_API_KEY": "Gemini", "GROQ_API_KEY": "Groq", "GOVEE_API_KEY": "Govee", "TELEGRAM_BOT_TOKEN": "Telegram bot", "GOOGLE_CLIENT_SECRET": "Google client secret", "NVIDIA_API_KEY": "NVIDIA (backup brain)", "OPENROUTER_API_KEY": "OpenRouter (backup brain)"}


def _mask(value: str) -> str:
    return "" if not value else ("•" * 8 + value[-4:] if len(value) > 8 else "•" * len(value))


def get_keys() -> dict:
    return {"keys": [{"name": k, "label": v, "set": bool(config._env(k)), "masked": _mask(config._env(k))}
                     for k, v in API_KEYS.items()]}


def save_key(name: str, value: str) -> dict:
    if name not in API_KEYS:
        return {"ok": False, "message": "Unknown key."}
    value = (value or "").strip()
    if any(c.isspace() for c in value) or len(value) > 300:
        return {"ok": False, "message": "That doesn't look like an API key."}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        if value:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        else:
            try:
                winreg.DeleteValue(k, name)
            except OSError:
                pass
    if value:
        os.environ[name] = value  # Jarvis inherits the supervisor's environment on restart
    else:
        os.environ.pop(name, None)
    try:  # tell other programs the user environment changed
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, None)
    except Exception:
        pass
    label = API_KEYS[name]
    if name == "GOVEE_API_KEY":
        import govee_tools
        try:
            govee_tools.CACHE_FILE.unlink()  # devices belong to the old key
        except OSError:
            pass
        govee_tools._devices = []
    activity.record_event("info", f"{label} API key {'updated' if value else 'removed'}.")
    if SUP.state.get("want_running", True) and SUP.running():
        SUP.restart(f"{label} API key changed")
        ok, why = SUP.wait_online(timeout=45, settle=0)
        if not ok:
            return {"ok": False, "message": f"Key saved, but Jarvis didn't restart cleanly: {why}"}
    return {"ok": True, "message": f"{label} key {'saved' if value else 'removed'}. Jarvis restarted with it."}


# ---------------------------------------------------------------------------
# Talking to the running Jarvis (typed commands, pause listening during training)
# ---------------------------------------------------------------------------
def jarvis_post(path: str, body: dict, timeout: float = 180) -> dict:
    if not SUP.running():
        return {"ok": False, "message": "Start Jarvis first."}
    try:
        token = (config.APPDATA_DIR / "command_token").read_text(encoding="utf-8").strip()
    except OSError:
        return {"ok": False, "message": "Jarvis is still starting up."}
    req = urllib.request.Request(f"http://127.0.0.1:{config.COMMAND_PORT}{path}", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "X-Jarvis-Token": token}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"ok": True, **json.loads(r.read())}
    except Exception as exc:
        return {"ok": False, "message": f"Jarvis didn't answer: {exc}"}


def page(do: str, timeout: float = 20, **kw) -> dict:
    """Ask the running Jarvis (page_api.py): his inbox is in his memory, not on disk."""
    return jarvis_post("/page", {"do": do, **kw}, timeout)


def send_command(text: str) -> dict:
    return jarvis_post("/command", {"text": text, "speak": True})


def pause_listening(seconds: int) -> None:
    jarvis_post("/listen", {"paused": seconds > 0, "seconds": seconds}, timeout=3)


def training_apply() -> dict:
    import voice_training
    result = voice_training.apply()
    activity.record_event("install", "Voice training applied. " + result["message"])
    if SUP.state.get("want_running", True):
        SUP.restart("Voice training applied")
        ok, why = SUP.wait_online(timeout=60, settle=2)
        if not ok:
            return {"ok": False, "message": f"Training saved, but Jarvis didn't restart cleanly: {why}"}
    return result


# ---------------------------------------------------------------------------
# Resource use (CPU / RAM / VRAM) - shown on the overview so you can see it's game-friendly
# ---------------------------------------------------------------------------
_samples: dict[int, tuple[float, float]] = {}


def _cpu_ram(pid: int | None) -> dict | None:
    import winutils
    if not pid:
        return None
    t = winutils.process_times(pid)
    if not t:
        return None
    cpu_s, ws = t
    now = time.time()
    prev = _samples.get(pid)
    _samples[pid] = (now, cpu_s)
    pct = None
    if prev and now - prev[0] > 0.5:
        pct = max(0.0, (cpu_s - prev[1]) / (now - prev[0]) / (os.cpu_count() or 1) * 100)
    return {"cpu_pct": None if pct is None else round(pct, 2), "ram_mb": round(ws / 1048576)}


def resources() -> dict:
    config._apply_overrides()  # pick up settings saved since the supervisor started
    hb = read_json(config.HEARTBEAT_FILE, {}) or {}
    ollama = {"running": False, "loaded": False, "vram_mb": 0, "ram_mb": 0}
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=0.8) as r:
            models = json.loads(r.read()).get("models", [])
        ollama["running"] = True
        for m in models:
            ollama["loaded"] = True
            ollama["vram_mb"] += round(m.get("size_vram", 0) / 1048576)
            ollama["ram_mb"] += round((m.get("size", 0) - m.get("size_vram", 0)) / 1048576)
    except Exception:
        pass
    return {
        "jarvis": _cpu_ram(hb.get("pid")) if SUP.running() else None,
        "supervisor": _cpu_ram(os.getpid()),
        "ollama": ollama,
        "game_mode": bool(hb.get("wake_paused")) if SUP.running() else False,
        "hotkey_mode": hb.get("hotkey_mode", ""),
        "verifier": bool(hb.get("verifier")),
        "ollama_gpu_mode": config.OLLAMA_GPU_MODE,
    }


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------
TOKEN = secrets.token_urlsafe(24)
ALLOWED_HOSTS = {f"127.0.0.1:{config.DASHBOARD_PORT}", f"localhost:{config.DASHBOARD_PORT}"}
SERVER: ThreadingHTTPServer | None = None


class _QuietServer(ThreadingHTTPServer):
    """The desktop window drops requests when it reloads or closes; that's normal, don't log a traceback for it."""
    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "JarvisDashboard"

    def log_message(self, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _beat(self) -> None:
        """The music's bands, line after line, until the page has enough."""
        import music_feel
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for line in music_feel.frames():
                self.wfile.write(line.encode())
                self.wfile.flush()
        except OSError:
            pass  # the page closed it

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))

    def _guard(self, api: bool) -> bool:
        if self.headers.get("Host", "") not in ALLOWED_HOSTS:  # blocks DNS-rebinding
            self._send(403, b"forbidden", "text/plain")
            return False
        if api and self.headers.get("X-Jarvis-Token") != TOKEN:  # blocks other web pages (CSRF)
            self._json({"ok": False, "message": "bad token"}, 403)
            return False
        return True

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/ping":
            self._json({"app": "jarvis-dashboard", "version": packages.current_version()})
            return
        if url.path in ("/", "/index.html"):
            if not self._guard(api=False):
                return
            try:
                html = UI_FILE.read_text(encoding="utf-8").replace("__JARVIS_TOKEN__", TOKEN)
            except OSError:
                html = "<h1>dashboard_ui/index.html is missing</h1>"
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if url.path in ("/spotify/callback", "/google/callback"):  # sign-ins come back here; checked by the login state
            msg = (spotify_callback if url.path.startswith("/spotify") else google_callback)(parse_qs(url.query))
            from html import escape
            self._send(200, f"<html><body style='font:16px system-ui;padding:40px'>{escape(msg)}</body></html>".encode(),
                       "text/html; charset=utf-8")
            return
        if not url.path.startswith("/api/") or not self._guard(api=True):
            if not url.path.startswith("/api/"):
                self._send(404, b"not found", "text/plain")
            return
        q = parse_qs(url.query)
        try:
            if url.path == "/api/status":
                self._json(status())
            elif url.path == "/api/overview":
                self._json(overview())
            elif url.path == "/api/activity":
                self._json({"items": list(reversed(activity.read(config.HISTORY_FILE, limit=int(q.get("limit", ["300"])[0]))))})
            elif url.path == "/api/commands":
                self._json(read_json(config.MANIFEST_FILE, {"tools": [], "plugins": []}))
            elif url.path == "/api/updates":
                self._json(updates())
            elif url.path == "/api/logs":
                which = config.DASHBOARD_LOG_FILE if q.get("which", ["jarvis"])[0] == "dashboard" else config.LOG_FILE
                self._json({"text": tail(which, int(q.get("lines", ["400"])[0]))})
            elif url.path == "/api/settings":
                self._json(get_settings())
            elif url.path == "/api/training":
                import voice_training
                self._json(voice_training.summary())
            elif url.path == "/api/resources":
                self._json(resources())
            elif url.path == "/api/memories":
                import memory_admin
                self._json(memory_admin.overview())
            elif url.path == "/api/keys":
                self._json(get_keys())
            elif url.path == "/api/packages":
                self._json(packages.list_installed())
            elif url.path == "/api/package-download":
                got = packages.package_bytes(int((parse_qs(url.query).get("id") or ["-1"])[0]))
                self._json({"ok": True, "name": got[0], "content_b64": base64.b64encode(got[1]).decode()} if got
                           else {"ok": False, "message": "That package file isn't kept any more."})
            elif url.path == "/api/group":
                import group_chat
                s = group_chat.load()
                self._json({**s, "status": group_chat.status_text(s)})
            elif url.path == "/api/review":
                self._json(review_get())
            elif url.path == "/api/hudstate":
                self._json(hud_state((q.get("voice") or [""])[0]))
            elif url.path == "/api/hud":
                self._json(hud())
            elif url.path == "/api/home":
                import home_data
                self._json(home_data.home())
            elif url.path == "/api/music":
                import home_data
                self._json({"music": home_data.music(), "weather": home_data.weather()})
            elif url.path == "/api/cover":
                import home_data
                self._json(home_data.cover())
            elif url.path == "/api/beat":
                self._beat()
            elif url.path == "/api/messages":
                self._json(page("messages"))
            elif url.path == "/api/recap":
                import home_data
                self._json(home_data.recap())
            elif url.path == "/api/meanings":
                import coach
                self._json({"items": list(reversed(coach.meanings()))})
            elif url.path == "/api/plans":
                self._json(plans_get())
            elif url.path == "/api/lab":
                self._json(lab_get())
            elif url.path == "/api/telegram":
                import telegram_bot
                self._json(telegram_bot.public_status())
            elif url.path == "/api/netflix":
                import netflix_store
                self._json({"profiles": netflix_store.public_list()})  # never includes PINs
            elif url.path == "/api/valorant":
                import riot_store
                self._json({"accounts": riot_store.public_list()})  # never includes passwords
            elif url.path == "/api/discord":
                import discord_store
                self._json({"channels": discord_store.load_discord_channels(),
                            "contacts": discord_store.load_discord_contacts()})
            else:
                self._json({"ok": False, "message": "unknown endpoint"}, 404)
        except Exception as exc:
            traceback.print_exc()
            self._json({"ok": False, "message": str(exc)}, 500)

    def do_POST(self):
        url = urlparse(self.path)
        if not self._guard(api=True):
            return
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length > (29_000_000 if url.path == "/api/ask-file" else 5_000_000):
                self._json({"ok": False, "message": "File too large."}, 413)
                return
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json({"ok": False, "message": "bad json"}, 400)
            return
        try:
            p = url.path
            if p == "/api/start":
                result = SUP.start("Started from the dashboard")
                ok, why = SUP.wait_online(timeout=45, settle=0)
                self._json({**result, "ok": ok, "message": "Jarvis is running." if ok else why})
            elif p == "/api/stop":
                self._json(SUP.stop())
            elif p == "/api/restart":
                SUP.crash_loop = False
                SUP.restart("Restarted from the dashboard")
                ok, why = SUP.wait_online(timeout=45, settle=0)
                self._json({"ok": ok, "message": "Jarvis restarted." if ok else why})
            elif p == "/api/install":
                data = base64.b64decode(body.get("content_b64", ""))
                self._json(install_file(body.get("filename", ""), data))
            elif p == "/api/plugin":
                self._json(plugin_action(body.get("action", ""), body.get("file", "")))
            elif p == "/api/rollback":
                self._json(rollback(body.get("id", "")))
            elif p == "/api/package-install":
                res = packages.install(base64.b64decode(body.get("content_b64", "")), str(body.get("filename", "")),
                                       apply_change, SELF_FILES)
                self._json(res)
                if res.get("reload_dashboard"):
                    reload_supervisor("Update changed the dashboard")
            elif p == "/api/package-rollback":
                res = packages.roll_back(int(body.get("id", -1)), rollback, SELF_FILES)
                self._json(res)
                if res.get("reload_dashboard"):
                    reload_supervisor("Rollback changed the dashboard")
            elif p == "/api/apply-pending":
                ok, detail = validate_import()
                if not ok:
                    self._json({"ok": False, "message": "The code still has an error.", "detail": detail})
                else:
                    WATCHER.pending, WATCHER.last_error = [], ""
                    SUP.restart("Applied code changes")
                    healthy, why = SUP.wait_online()
                    self._json({"ok": healthy, "message": "Jarvis restarted with your changes." if healthy else why})
            elif p == "/api/auto-restart":
                SUP.state["auto_restart"] = bool(body.get("enabled"))
                save_state(SUP.state)
                self._json({"ok": True})
            elif p == "/api/settings":
                self._json(save_settings(body.get("values", {})))
            elif p == "/api/spotify":
                self._json(spotify_action(body))
            elif p == "/api/autostart":
                self._json(set_autostart(bool(body.get("enabled"))))
            elif p == "/api/mic":
                self._json(mic_measure(body.get("seconds", 3)))
            elif p == "/api/home":
                import home_data
                if body.get("action") == "light":
                    self._json(home_data.set_light(str(body.get("power", "")), int(body.get("brightness") or 0), str(body.get("color", ""))))
                else:
                    self._json(home_data.control(str(body.get("what", ""))))
            elif p == "/api/quick":
                import home_data
                if body.get("action") == "run":
                    self._json(home_data.run_button(str(body.get("id", "")), send_command))
                elif body.get("action") == "suggest":
                    self._json({"ok": True, "items": home_data.suggestions()})
                else:
                    self._json(home_data.save_buttons(body.get("buttons")))
            elif p == "/api/messages":
                do = body.get("action")
                if do not in ("seen", "draft", "send"):
                    self._json({"ok": False, "message": "unknown action"}, 400)
                else:
                    self._json(page(do, 170, key=body.get("key"), text=body.get("text"), drafted=body.get("drafted"), avoid=body.get("avoid")))
            elif p == "/api/ask-file":  # a file dropped on the page, then questions about it
                if body.get("content_b64") is not None:
                    import dropped
                    where, why = dropped.save(body.get("name", ""), base64.b64decode(body["content_b64"]))
                    self._json(page("file", path=str(where)) if where else {"ok": False, "message": why})
                else:
                    self._json(page("ask_file", 150, question=body.get("question", "")))
            elif p == "/api/wrong":
                import coach
                self._json(coach.remove_meaning(str(body["forget"])) if body.get("forget") else
                           page("wrong", heard=body.get("heard"), ts=body.get("ts"), meant=body.get("meant")))
            elif p == "/api/recap":
                import home_data
                self._json(home_data.funny(lambda items: page("funny", 90, items=items)))
            elif p == "/api/plans":
                self._json(plans_cancel(body.get("cancel")))
            elif p == "/api/command":
                text = str(body.get("text", "")).strip()
                self._json(send_command(text) if text else {"ok": False, "message": "Type something first."})
            elif p.startswith("/api/training/"):
                import voice_training
                action = p.rsplit("/", 1)[1]
                if action == "start":
                    voice_training.start_session()
                    pause_listening(900)
                    self._json({"ok": True})
                elif action == "record":
                    config._apply_overrides()
                    pause_listening(120)
                    self._json(voice_training.record_phrase(int(body.get("index", -1))))
                elif action == "stop":
                    pause_listening(0)
                    self._json({"ok": True})
                elif action == "apply":
                    self._json(training_apply())
                elif action == "correction":
                    self._json(voice_training.set_correction(body.get("heard", ""), body.get("meant", ""),
                                                             bool(body.get("enabled"))))
                elif action == "reset":
                    self._json(voice_training.reset())
                else:
                    self._json({"ok": False, "message": "unknown training action"}, 404)
            elif p == "/api/memories":
                import memory_admin
                self._json(memory_admin.change(str(body.get("action", "")), str(body.get("kind", "")),
                                               int(body.get("index", -1)), str(body.get("text", "")),
                                               str(body.get("file", ""))))
            elif p == "/api/keys":
                self._json(save_key(str(body.get("name", "")), str(body.get("value", ""))))
            elif p == "/api/group":
                import group_chat
                if body.get("action") == "start":
                    chat = str(body.get("chat", "")).strip()
                    if not chat:
                        self._json({"ok": False, "message": "Type the group's name first."})
                        return
                    msg = group_chat.start_group_chat(chat, "whatsapp",
                                                      int(body.get("every", 30) or 30), int(body.get("for", 0) or 0),
                                                      bool(body.get("away", True)))
                elif body.get("action") == "settings":
                    group_chat.change_settings(str(body.get("chat", "")), int(body.get("every", 30) or 30),
                                               int(body.get("for", 0) or 0), bool(body.get("away", True)))
                    msg = "Saved."
                else:
                    msg = group_chat.stop_group_chat()
                s = group_chat.load()
                self._json({"ok": True, "message": msg, **s, "status": group_chat.status_text(s)})
            elif p == "/api/review":
                self._json(review_post(body))
            elif p == "/api/lab":
                self._json(lab_post(body))
            elif p == "/api/telegram":
                import telegram_bot
                action = body.get("action")
                if action == "pair":
                    r = telegram_bot.start_pairing()
                elif action == "unpair":
                    r = telegram_bot.unpair()
                elif action == "settings":
                    r = telegram_bot.change_settings(body.get("enabled"), body.get("speak"))
                else:
                    r = {"ok": False, "message": "unknown action"}
                self._json({**r, **telegram_bot.public_status()})
            elif p == "/api/netflix":
                import netflix_store
                action = body.get("action")
                if action == "save":
                    self._json(netflix_store.save_profile(str(body.get("name", "")), str(body.get("pin", "")),
                                                          bool(body.get("default")), bool(body.get("clear_pin"))))
                elif action == "delete":
                    self._json(netflix_store.delete_profile(str(body.get("name", ""))))
                elif action == "open":
                    r = jarvis_post("/command", {"text": f"open netflix on {body.get('name', '')}", "speak": False}, timeout=120)
                    reply = r.get("reply") or r.get("message", "No answer from Jarvis.")
                    self._json({"ok": reply.startswith("Netflix is open"), "message": reply})
                else:
                    self._json({"ok": False, "message": "unknown action"}, 400)
            elif p == "/api/valorant":
                import riot_store
                action = body.get("action")
                if action == "save":
                    self._json(riot_store.save_account(str(body.get("name", "")), str(body.get("username", "")),
                                                       str(body.get("password", ""))))
                elif action == "delete":
                    self._json(riot_store.delete_account(str(body.get("name", ""))))
                elif action == "open":
                    r = jarvis_post("/command", {"text": f"open valorant on {body.get('name', '')}", "speak": False}, timeout=300)
                    reply = r.get("reply") or r.get("message", "No answer from Jarvis.")
                    self._json({"ok": reply.startswith("Signed in"), "message": reply})
                else:
                    self._json({"ok": False, "message": "unknown action"}, 400)
            elif p == "/api/discord":
                import discord_store
                action = body.get("action")
                if action == "add":
                    self._json(discord_store.add_channel(str(body.get("name", "")), str(body.get("server_id", "")),
                                                         str(body.get("channel_id", ""))))
                elif action == "delete":
                    self._json(discord_store.delete_channel(str(body.get("name", ""))))
                elif action == "add_contact":
                    self._json(discord_store.add_contact(str(body.get("nickname", "")), str(body.get("username", ""))))
                elif action == "delete_contact":
                    self._json(discord_store.delete_contact(str(body.get("nickname", ""))))
                elif action == "test":
                    r = jarvis_post("/command", {"text": f"join {body.get('name', '')}", "speak": False}, timeout=60)
                    self._json({"ok": r.get("ok", False) and bool(r.get("reply")),
                                "message": r.get("reply") or r.get("message", "No answer from Jarvis.")})
                else:
                    self._json({"ok": False, "message": "unknown action"}, 400)
            elif p == "/api/govee/test":
                import govee_tools
                self._json(govee_tools.test_connection())
            elif p == "/api/quit":
                SUP.stop("Dashboard quit", remember=False)
                self._json({"ok": True})
                threading.Thread(target=lambda: (time.sleep(0.5), os._exit(0)), daemon=True).start()
            else:
                self._json({"ok": False, "message": "unknown endpoint"}, 404)
        except Exception as exc:
            traceback.print_exc()
            self._json({"ok": False, "message": str(exc)}, 500)


# ---------------------------------------------------------------------------
# Window + entry point
# ---------------------------------------------------------------------------
def dashboard_url() -> str:
    return f"http://127.0.0.1:{config.DASHBOARD_PORT}/"


def _app_path(exe: str) -> str:
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                path = winreg.QueryValue(k, None)
                if path and os.path.exists(path):
                    return path
        except OSError:
            pass
    return ""


def open_window() -> None:
    """The native desktop window (app.py). It's its own short-lived process: closing it frees everything."""
    subprocess.Popen([str(PYTHONW), str(APP_FILE)], cwd=str(BASE), creationflags=subprocess.DETACHED_PROCESS)


# ---------------------------------------------------------------------------
# Tray icon (lives in the supervisor; ~0 CPU, just a Win32 message loop)
# ---------------------------------------------------------------------------
def start_tray() -> None:
    try:
        import pystray
        from PIL import Image
    except ImportError:
        log("pystray not installed; no tray icon")
        return

    def toggle(icon, item):
        if SUP.running():
            SUP.stop("Stopped from the tray")
        else:
            threading.Thread(target=SUP.start, args=("Started from the tray",), daemon=True).start()

    def restart(icon, item):
        threading.Thread(target=SUP.restart, args=("Restarted from the tray",), daemon=True).start()

    def quit_all(icon, item):
        SUP.stop("Quit from the tray", remember=False)
        icon.stop()
        os._exit(0)

    menu = pystray.Menu(
        pystray.MenuItem("Open Jarvis", lambda icon, item: open_window(), default=True),
        pystray.MenuItem(lambda item: "Stop Jarvis" if SUP.running() else "Start Jarvis", toggle),
        pystray.MenuItem("Restart Jarvis", restart),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit Jarvis", quit_all),
    )
    def is_ultron() -> bool:
        saved = read_json(BASE / "settings.json", {}) or {}
        return str(saved.get("PERSONALITY", "")).lower() == "ultron"

    images = {False: Image.open(ICON_FILE), True: Image.open(BASE / "assets" / "ultron.ico")}
    shown = [is_ultron()]
    icon = pystray.Icon("Jarvis", images[shown[0]], "Jarvis", menu)

    def tooltip_loop():
        while True:
            time.sleep(5)
            try:
                if SUP.crash_loop:
                    text = "Jarvis - keeps crashing (open for details)"
                elif SUP.online():
                    hb = read_json(config.HEARTBEAT_FILE, {}) or {}
                    text = "Jarvis - running" + (" (game mode)" if hb.get("wake_paused") else "")
                else:
                    text = "Jarvis - not running" if not SUP.running() else "Jarvis - starting"
                ultron = is_ultron()
                if ultron:
                    text = text.replace("Jarvis", "Ultron")
                if icon.title != text:
                    icon.title = text
                if ultron != shown[0]:
                    shown[0] = ultron
                    icon.icon = images[ultron]
            except Exception:
                pass

    threading.Thread(target=icon.run, daemon=True, name="tray").start()
    threading.Thread(target=tooltip_loop, daemon=True).start()


def server_alive() -> bool:
    try:
        with urllib.request.urlopen(dashboard_url() + "api/ping", timeout=1.5) as r:
            return json.loads(r.read()).get("app") == "jarvis-dashboard"
    except Exception:
        return False


def serve(open_ui: bool) -> None:
    global SERVER
    try:
        SERVER = _QuietServer(("127.0.0.1", config.DASHBOARD_PORT), Handler)
    except OSError:
        if server_alive():
            if open_ui:
                open_window()
            return
        raise
    import winutils
    winutils.run_in_background_mode()  # below-normal priority + EcoQoS
    log(f"Dashboard v{packages.current_version()} serving {dashboard_url()}")
    activity.record_event("info", "Dashboard started.")
    config.PLUGINS_DIR.mkdir(exist_ok=True)
    start_tray()
    threading.Thread(target=SUP.monitor_forever, daemon=True).start()
    threading.Thread(target=WATCHER.run_forever, daemon=True).start()
    threading.Thread(target=review_scheduler, daemon=True).start()
    if SUP.state.get("want_running", True):
        threading.Thread(target=SUP.start, args=("Started with the dashboard",), daemon=True).start()
    if open_ui:
        threading.Timer(0.4, open_window).start()
    SERVER.serve_forever()


def main() -> None:
    background = "--background" in sys.argv
    if server_alive():
        if not background:
            open_window()
        return
    serve(open_ui=not background)


if __name__ == "__main__":
    main()
