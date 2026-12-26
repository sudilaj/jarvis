"""Runs every test at once, on throwaway data: no real messages, clicks, files or settings. About half a minute.

    venv\\Scripts\\python.exe tests\\run.py            all of them
    venv\\Scripts\\python.exe tests\\run.py voice fix  only these
Your real %LOCALAPPDATA%\\Jarvis is never written (REAL_LA is only read, for your voice print)."""
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
OK = {"fix": "FIX BAD 0", "voice": "VOICE BAD 0", "time": "BAD 0", "people": "ALL OK", "desk": "BAD 0", "docs": "DOCS OK", "web": "closed True", "dev": "BAD 0", "barge": "false stops 0", "watch": "WATCH OK", "new": "NEW BAD 0", "live": "LIVE BAD 0", "dash": "DASH BAD 0", "reply": "REPLY BAD 0", "hud": "HUD BAD 0", "show": "SHOW BAD 0"}


def one(name: str):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        env = {**os.environ, "REAL_LA": os.environ["LOCALAPPDATA"], "LOCALAPPDATA": d, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(HERE.parent)}
        t = time.time()
        try:
            r = subprocess.run([sys.executable, str(HERE / f"t_{name}.py")], cwd=HERE.parent, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                               creationflags=0x4000)
            out, code = r.stdout + r.stderr, r.returncode
        except subprocess.TimeoutExpired:
            out, code = "took longer than 2 minutes", 1
    return name, code == 0 and OK[name] in out, time.time() - t, out


if __name__ == "__main__":
    names = [n for n in sys.argv[1:] if n in OK] or list(OK)
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, names))
    for n, ok, s, out in res:
        print(f"{'PASS' if ok else 'FAIL'}  {n}  ({s:.0f} s)")
        if not ok:
            print("\n".join("      " + x for x in [y for y in out.splitlines()[:-25] if re.match(r"\s*(?:BAD|FAIL)\b", y)] + out.splitlines()[-25:]))
    sys.exit(0 if all(r[1] for r in res) else 1)
