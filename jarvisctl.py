"""Command-line control for the Jarvis supervisor.

  python jarvisctl.py restart | start | stop | status | open
Starts the dashboard supervisor in the background first if it isn't running.
"""
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
PYTHONW = BASE / "venv" / "Scripts" / "pythonw.exe"
URL = "http://127.0.0.1:47821/"


def alive() -> bool:
    try:
        with urllib.request.urlopen(URL + "api/ping", timeout=1.5) as r:
            return json.loads(r.read()).get("app") == "jarvis-dashboard"
    except Exception:
        return False


def ensure_supervisor() -> bool:
    if alive():
        return False
    subprocess.Popen([str(PYTHONW), str(BASE / "dashboard.py"), "--background"], cwd=str(BASE),
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW)
    for _ in range(40):
        time.sleep(0.5)
        if alive():
            return True
    sys.exit("The dashboard supervisor didn't start. See %LOCALAPPDATA%\\Jarvis\\dashboard.log")


def token() -> str:
    # The API token is only handed to the dashboard page; read it from there like the UI does.
    req = urllib.request.Request(URL, headers={"Host": "127.0.0.1:47821"})
    with urllib.request.urlopen(req, timeout=5) as r:
        m = re.search(r'TOKEN = "([^"]+)"', r.read().decode("utf-8"))
    return m.group(1) if m else ""


def call(method: str, path: str, body=None, timeout=120) -> dict:
    data = json.dumps(body or {}).encode("utf-8") if method == "POST" else None
    req = urllib.request.Request(URL + path.lstrip("/"), data=data, method=method,
                                 headers={"X-Jarvis-Token": token(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def main() -> None:
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    just_started = ensure_supervisor()
    if cmd == "open":
        subprocess.Popen([str(PYTHONW), str(BASE / "app.py")], cwd=str(BASE))
        return
    if cmd in ("start", "restart") and just_started:
        # A fresh supervisor starts Jarvis by itself.
        print("Supervisor started; Jarvis is starting.")
        return
    if cmd in ("start", "stop", "restart"):
        print(call("POST", f"api/{cmd}").get("message", "done"))
    else:
        s = call("GET", "api/status")
        print(f"Jarvis {'running' if s['running'] else 'stopped'} | online={s['online']} | pid={s['pid']} | "
              f"uptime={s['uptime_s']}s | auto-restart={s['auto_restart']}")


if __name__ == "__main__":
    main()
