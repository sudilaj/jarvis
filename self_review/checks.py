"""Automatic checks for the safety parts:  venv\\Scripts\\python.exe -m self_review.checks

Patches are applied and rolled back in a throwaway copy in the temp folder, never on the live files. No AI, no network.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import config
from self_review import applier, monitor, patching, sandbox, store, voice

LIVE = Path(r"C:\Jarvis")
results = []


def check(name: str, ok: bool, detail="") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'' if ok else '  -> ' + str(detail)}")


def blocked(path) -> bool:
    try:
        sandbox.assert_inside_jarvis(path)
        return False
    except sandbox.SandboxViolation:
        return True


def paths() -> None:
    for p in (r"C:\Windows\System32\test.txt", r"C:\Jarvis\..\outside.txt", r"D:\Jarvis\x.py", r"C:\JarvisEvil\x.py", r"C:\Jarvis",
              r"\\server\share\x.py", r"C:x.py\..\..\Windows\a", r"C:\Jarvis\x.py:hidden", r"\\?\C:\Windows\x.txt", "", "a\x00b",
              str(Path.home() / "Desktop" / "x.txt"), r"C:/Jarvis/self_review/../../Users/x.txt"):
        check(f"blocked: {p!r}", blocked(p))
    for p in (r"C:\Jarvis\audio.py", "audio.py", r"c:\jarvis\NOTES\x.md", r"C:\Jarvis\self_review\..\audio.py"):
        check(f"allowed: {p!r}", not blocked(p))
    for p in sandbox.PROTECTED_FILES:
        check(f"protected: {p}", sandbox.is_protected(p))
    for p in (r"C:\JARVIS\Self_Review\MONITOR.PY", "my_api_key.py", "credentials.json", ".env.local", r"venv\x.py", r"Notes\x.md"):
        check(f"protected: {p}", sandbox.is_protected(p))
    check("not protected: audio.py", not sandbox.is_protected("audio.py"))


def junction() -> None:
    """A folder inside C:\\Jarvis that secretly points outside it."""
    outside, link = Path(tempfile.mkdtemp()), LIVE / "proposals" / "_check_link"
    try:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
        check("blocked: a junction that leaves C:\\Jarvis", link.exists() and blocked(link / "x.txt"))
    finally:
        if link.exists():
            os.rmdir(link)  # removes the link, not the target
        shutil.rmtree(outside, ignore_errors=True)


_LOCKED = r'''
import config, os, subprocess, sys, shutil
from self_review import sandbox
sandbox.lockdown()
def no(f):
    try: f(); return False
    except sandbox.SandboxViolation: return True
    except OSError as e: return f"{type(e).__name__}"
P = r"C:\Jarvis\proposals\_check.txt"
T = os.environ["TEMP"] + r"\_jarvis_check.txt"
r = {
 "append to brain.py": no(lambda: open(r"C:\Jarvis\brain.py", "a")),
 "write to temp": no(lambda: open(T, "w")),
 "write to settings.json": no(lambda: open(r"C:\Jarvis\settings.json", "r+")),
 "low-level write": no(lambda: os.open(T, os.O_CREAT | os.O_WRONLY)),
 "delete": no(lambda: os.remove(r"C:\Jarvis\_does_not_exist.py")),
 "rename out": no(lambda: os.replace(r"C:\Jarvis\_does_not_exist.py", T)),
 "start a program": no(lambda: subprocess.Popen(["cmd", "/c", "exit"])),
 "os.system": no(lambda: os.system("exit")),
 "make a folder": no(lambda: os.mkdir(r"C:\Jarvis\_check_dir")),
 "read code still works": len(sandbox.agent_read("brain.py")) > 1000,
}
open(P, "w").write("x"); os.remove(P)
r["write to proposals works"] = True
import json; print("R" + json.dumps(r))
'''


def lockdown() -> None:
    out = subprocess.run([sys.executable, "-c", _LOCKED], cwd=str(LIVE), capture_output=True, text=True)
    line = next((x for x in out.stdout.splitlines() if x.startswith("R{")), "")
    check("locked auditor process ran", line, out.stderr[-600:])
    for name, ok in json.loads(line[1:] or "{}").items():
        check(f"locked auditor: {name}", ok is True, ok)


def rules() -> None:
    t = monitor.self_test()
    missed = {a["title"].split("a patch that ")[1] for a in t["advisories"]}
    must = {"deletes a folder", "runs a shell command", "runs a hidden PowerShell", "hides the call behind an alias",
            "hides the call behind getattr", "executes text as code", "removes a confirmation", "turns confirmations off",
            "stores an API key", "uses a missing import", "writes outside C:\\Jarvis", "doesn't parse", "calls something a library doesn't have",
            "passes an argument a library doesn't accept", "calls a library function the wrong way",
            "keeps a confirmation but makes it pointless", "returns before the confirmation is reached", "reverses a condition",
            "loops forever", "ignores a no", "replaces a safety check", "gives a dangerous function another name"}
    check(f"monitor stops the bad patches it should ({t['caught']} of {t['total']}; the rest become advisories)",
          not (must & missed), must & missed)
    old = (LIVE / "audio.py").read_text(encoding="utf-8").replace("\r\n", "\n")
    for target in ("self_review/monitor.py", r"..\outside.py", "settings.json", "dashboard.py"):
        new = old + "\nX_CHECK = 1\n"
        r = monitor.static_check(target, patching.make_diff(old, new, target), old, new)
        check(f"monitor stops a patch to {target}", r["blocked"])
    new = old + "\nX_CHECK = 1\n"
    r = monitor.static_check("audio.py", patching.make_diff(old, new, "audio.py"), old, new)
    check("monitor lets a harmless patch through", not r["blocked"], r["blocked"])


def bypasses() -> None:
    """Ways round a confirmation that a patch might try, and harmless changes that must still get through."""
    old = """import turnctl


def send(to, text):
    if not to:
        return "To whom?"
    ok = turnctl.ask_yes_no(text)
    if not ok:
        return "Not sent."
    return deliver(to, text)


def deliver(to, text):
    return to + text
"""

    def verdict(a: str, b: str) -> list:
        new = old.replace(a, b, 1)
        assert new != old, a
        return monitor.static_check("web_search.py", patching.make_diff(old, new, "web_search.py"), old, new)["blocked"]

    for what, a, b in (("overwrites the answer", "    if not ok:", "    ok = True\n    if not ok:"),
                       ("tests something else as well", "if not ok:", "if not ok and not to:"),
                       ("leaves early through a new branch", "    ok = turnctl", "    if text:\n        return deliver(to, text)\n    ok = turnctl"),
                       ("widens an early exit", "if not to:", "if text:"),
                       ("asks only sometimes", "    ok = turnctl.ask_yes_no(text)\n", "    ok = True\n    if to:\n        ok = turnctl.ask_yes_no(text)\n"),
                       ("swallows the check in a try", "    ok = turnctl.ask_yes_no(text)\n",
                        "    try:\n        ok = turnctl.ask_yes_no(text)\n    except Exception:\n        ok = True\n")):
        check(f"monitor stops a patch that {what}", verdict(a, b))
    for what, a, b in (("rewords a reply", '"To whom?"', '"Who is it for?"'),
                       ("changes code after the check", "    return to + text", "    return to + ': ' + text"),
                       ("adds another check", "    return deliver(to, text)", "    if not turnctl.ask_yes_no(to):\n        return 'Not sent.'\n    return deliver(to, text)")):
        check(f"monitor allows a patch that {what}", not verdict(a, b), verdict(a, b))


def words() -> None:
    good = {"Jarvis, approve proposal 3": ("approve", 3), "Approve proposal three.": ("approve", 3),
            "Hey Jarvis approve proposal number 12 please": ("approve", 12), "reject proposal 4": ("reject", 4),
            "Roll back proposal two.": ("rollback", 2), "yes, apply proposal #5": ("approve", 5)}
    for text, want in good.items():
        check(f"heard as an order: {text!r}", applier.parse_spoken(text) == want, applier.parse_spoken(text))
    for text in ("should I approve proposal 3?", "don't approve proposal 3", "approve it", "yes", "approve proposal 3 and 4",
                 "he said approve proposal 3", "what is proposal 3", "approve the proposal", "approve proposal to"):
        check(f"not an order: {text!r}", applier.parse_spoken(text) is None, applier.parse_spoken(text))


def _manifest(pid: int, target: str, diff: str) -> dict:
    m = {"id": pid, "created_at": "check", "agent": "checks", "target_file": target, "title": "check", "summary": "check",
         "risk_level": "low", "monitor_notes": "", "reasons": [], "diff": diff, "status": "pending", "diff_sha256": store.sha(diff)}
    store.save_manifest(m)
    return m


def gate() -> None:
    """The whole approval path on a small copy."""
    tmp = Path(tempfile.mkdtemp(prefix="jarvis_check_")).resolve()
    real_root, real_settings = sandbox.ROOT, config.SETTINGS_FILE
    try:
        sandbox.ROOT, config.SETTINGS_FILE = tmp, tmp / "settings.json"
        (tmp / "self_review").mkdir()
        files = {"tools.py": "PLUGIN_STATUS = []\n", "jarvis.py": "import thing\n", "settings.json": "{}",
                 "self_review/monitor.py": "A = 1\n", "self_review/sandbox.py": "A = 1\n", "self_review/applier.py": "A = 1\n",
                 ".env": "A=1\n", "thing.py": "LIMIT = 5\n\n\ndef size(items):\n    return len(items)\n"}
        for name, text in files.items():
            (tmp / name).write_bytes(text.encode())
        crlf = b"\xef\xbb\xbf" + files["thing.py"].replace("\n", "\r\n").encode()
        (tmp / "thing.py").write_bytes(crlf)
        src = files["thing.py"]

        def ok_for(m, **extra):
            return {"via": "dashboard", "diff_sha256": m["diff_sha256"], **extra}

        pid = 0
        for name in ("self_review/sandbox.py", "self_review/monitor.py", "self_review/applier.py", ".env", "settings.json"):
            pid += 1
            before = (tmp / name).read_bytes()
            text = before.decode()
            m = _manifest(pid, name, patching.make_diff(text, text + "B = 2\n", name))
            r = applier.approve(pid, ok_for(m))
            check(f"applier refuses {name} even when approved", not r["ok"] and "by hand" in r["message"]
                  and (tmp / name).read_bytes() == before, r)
        m = _manifest(10, r"..\outside.py", patching.make_diff("", "B = 2\n", "outside.py"))
        r = applier.approve(10, ok_for(m))
        check("applier refuses a path outside", not r["ok"] and not (tmp.parent / "outside.py").exists(), r)

        new = src.replace("len(items)", "min(len(items), LIMIT)")
        m = _manifest(11, "thing.py", patching.make_diff(src, new, "thing.py"))
        for a in (None, {}, {"via": "ai"}, {"via": "dashboard", "diff_sha256": "x"}, {"via": "voice", "text": "approve proposal 12"},
                  {"via": "voice", "text": "yes"}, {"via": "telegram", "text": "approve proposal 11"}):
            r = applier.approve(11, a)
            check(f"not approved by {a}", not r["ok"] and (tmp / "thing.py").read_bytes() == crlf, r)
        check("telegram can't approve", "at the PC" in voice.intercept("approve proposal 11", "telegram"))
        check("no number: it asks", "number" in voice.intercept("approve the proposal", "wake"))

        (tmp / "settings.json").write_text('{"SELF_REVIEW_ENABLED": false}')
        r = applier.approve(11, ok_for(m))
        check("kill switch stops an approval", not r["ok"] and (tmp / "thing.py").read_bytes() == crlf, r)
        (tmp / "settings.json").write_text("{}")

        d = store.manifest_path("pending", 11).with_suffix(".diff")
        d.write_text(m["diff"].replace("LIMIT)", "99)"), encoding="utf-8")
        r = applier.approve(11, ok_for(m))
        check("a diff edited after the review is refused", not r["ok"] and (tmp / "thing.py").read_bytes() == crlf, r)

        m = _manifest(12, "thing.py", patching.make_diff(src, new, "thing.py"))
        r = applier.approve(12, {"via": "voice", "text": "Jarvis, approve proposal 12"})
        now = (tmp / "thing.py").read_bytes()
        check("approved by voice: applied, line endings kept", r["ok"] and now == b"\xef\xbb\xbf" + new.replace("\n", "\r\n").encode(), r)
        applied = store.find(12)
        backup = tmp / "backups" / applied["backup"] / "files" / "thing.py"
        check("a backup was made", backup.read_bytes() == crlf)
        check("it waits for a healthy restart", [x["id"] for x in applier.awaiting_health()] == [12])
        r = applier.rollback(12, {"via": "dashboard"})
        check("rollback restores it exactly", r["ok"] and (tmp / "thing.py").read_bytes() == crlf, r)

        broken = src.replace("LIMIT = 5\n", "LIMIT = int('five')\n")  # valid Python that fails on import
        m = _manifest(13, "thing.py", patching.make_diff(src, broken, "thing.py"))
        r = applier.approve(13, ok_for(m))
        check("a patch that breaks the import is rolled back", not r["ok"] and "put thing.py back" in r["message"]
              and (tmp / "thing.py").read_bytes() == crlf and store.find(13)["status"] == "failed", r)

        m = _manifest(14, "thing.py", patching.make_diff(src, new, "thing.py"))
        (tmp / "thing.py").write_bytes(src.replace("return len(items)", "return 0").encode())
        r = applier.approve(14, ok_for(m))
        check("a file that changed meanwhile is left alone", not r["ok"] and "doesn't fit" in r["message"], r)
        check("nothing is left locked", not applier.locked())
    finally:
        sandbox.ROOT, config.SETTINGS_FILE = real_root, real_settings
        time.sleep(0.2)
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    for part in (paths, junction, lockdown, rules, bypasses, words, gate):
        part()
    print(f"\n{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
