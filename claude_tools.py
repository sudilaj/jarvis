"""Claude, projects and a very small terminal.

- "Ask Claude ..." opens Claude Desktop with the text filled in. You press Enter.
- "Have Claude Code ... in my X project" runs `claude -p` in that folder (needs Claude Code installed) and reads out a summary.
- The terminal runs allow-listed programs only, one at a time, never through a shell.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import urllib.parse
from pathlib import Path

import config
import turnctl

C = config.USER_CALLSIGN
NOWIN = subprocess.CREATE_NO_WINDOW
_job = {"name": ""}


def ask_claude(prompt: str) -> str:
    """Open Claude Desktop with a question or prompt typed in, ready for the user to press Enter.

    Args:
        prompt: What to ask Claude, in full.
    """
    if not prompt.strip():
        return "What should I ask Claude?"
    if len(prompt) > 2000:
        import uiautomation as auto
        auto.SetClipboardText(prompt)
    os.startfile("claude://claude.ai/new?q=" + urllib.parse.quote(prompt[:6000]))
    return "It's in Claude, press Enter when you're happy." + (" It's long, so I copied it too." if len(prompt) > 2000 else "")


# ---------------------------------------------------------------- projects
def project_dirs() -> list[Path]:
    roots = [config.PROJECTS_DIR, Path.home() / "Projects", Path.home() / "Documents" / "Projects", Path.home() / "source" / "repos",
             *[Path(p.strip()) for p in str(getattr(config, "PROJECT_FOLDERS", "")).split(";") if p.strip()]]
    return [d for r in roots if r.is_dir() for d in r.iterdir() if d.is_dir() and not d.name.startswith(".")]


def find_project(name: str):
    import difflib
    flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    q, ds = flat(re.sub(r"\b(?:my|the|project|folder)\b", "", name, flags=re.I)), project_dirs()
    if not q:
        return None
    hit = next((d for d in ds if flat(d.name) == q), None) or next((d for d in ds if q in flat(d.name)), None)
    if hit:
        return hit
    m = difflib.get_close_matches(q, [flat(d.name) for d in ds], 1, 0.75)
    return next((d for d in ds if m and flat(d.name) == m[0]), None)


def _vscode() -> str:
    p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code" / "Code.exe"
    return str(p) if p.is_file() else (shutil.which("code") or "")


def open_project(name: str) -> str:
    """Open one of the user's coding projects in VS Code (or its folder).

    Args:
        name: The project's name.
    """
    d = find_project(name)
    if not d:
        return f"I can't find a project called {name}."
    code = _vscode()
    if code:
        subprocess.Popen([code, str(d)], creationflags=subprocess.DETACHED_PROCESS)
    else:
        os.startfile(d)
    return f"Opened {d.name}, {C}."


_TEMPLATES = {"python": None, "empty": None, "website": None, "next.js": ["npx", "--yes", "create-next-app@latest", "{name}", "--ts", "--eslint", "--app", "--use-npm", "--yes"],
              "vite": ["npm", "create", "vite@latest", "{name}", "--", "--template", "react-ts"]}


def make_project(name: str, kind: str = "empty") -> str:
    """Make a new coding project folder and open it.

    Args:
        name: The project's name.
        kind: "python", "website", "next.js", "vite" or "empty".
    """
    safe = re.sub(r"[^\w-]+", "-", name.strip().lower()).strip("-")[:40]
    if not safe:
        return "What should the project be called?"
    k = next((x for x in _TEMPLATES if x.replace(".", "") in kind.lower().replace(".", "")), "empty")
    d = config.PROJECTS_DIR / safe
    if d.exists():
        return f"There's already a project called {safe}."
    cmd = _TEMPLATES[k]
    if cmd:
        if not shutil.which(cmd[0]):
            return "That needs Node.js, which isn't installed."
        if not turnctl.ask_yes_no(f"Make a {k} project called {safe}? That downloads packages from the internet."):
            return "Okay, I didn't."
        return _background(f"the {safe} project", [x.replace("{name}", safe) for x in cmd], config.PROJECTS_DIR, lambda r: f"Your {k} project {safe} is ready." if d.exists() else "The project couldn't be made.")
    d.mkdir(parents=True)
    if k == "python":
        (d / "main.py").write_text('def main():\n    print("Hello")\n\n\nif __name__ == "__main__":\n    main()\n', encoding="utf-8")
    if k == "website":
        (d / "index.html").write_text(f'<!doctype html>\n<html lang="en">\n<meta charset="utf-8">\n<title>{safe}</title>\n<link rel="stylesheet" href="style.css">\n<h1>{safe}</h1>\n<script src="main.js"></script>\n</html>\n', encoding="utf-8")
        (d / "style.css").write_text("body { font-family: system-ui; margin: 3rem auto; max-width: 50rem; }\n", encoding="utf-8")
        (d / "main.js").write_text("", encoding="utf-8")
    open_project(safe)
    return f"Made {safe} and opened it, {C}."


def _background(what: str, cmd: list[str], cwd: Path, done, env=None) -> str:
    if _job["name"]:
        return f"I'm still busy with {_job['name']}."
    _job["name"] = what

    def work():
        import announce
        try:
            exe = shutil.which(cmd[0]) or cmd[0]
            r = subprocess.run([exe, *cmd[1:]], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                               env=env, timeout=1800, creationflags=NOWIN | 0x4000)
            announce.say(done(r))
        except Exception as exc:
            announce.say(f"{what} didn't work: {str(exc)[:120]}")
        finally:
            _job["name"] = ""
    threading.Thread(target=work, daemon=True).start()
    return "On it. I'll tell you when it's done."


def claude_code(task: str, project: str) -> str:
    """Have Claude Code do a coding task in one of the user's projects, in the background.

    Args:
        task: What to do, in full.
        project: Which project.
    """
    d = find_project(project)
    if not d:
        return f"I can't find a project called {project}."
    if not shutil.which("claude"):
        return "Claude Code isn't installed on this PC."
    if not turnctl.ask_yes_no(f"Let Claude Code change files in {d.name}: {task[:120]}?"):
        return "Okay, I didn't."
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # your subscription, never an API bill

    def done(r):
        try:
            text = json.loads(r.stdout).get("result", "")
        except ValueError:
            text = (r.stdout or r.stderr).strip()
        return f"Claude Code is done in {d.name}. {re.sub(r'[*#`]', '', text)[:350]}"
    return _background(f"Claude Code in {d.name}", ["claude", "-p", task, "--output-format", "json", "--permission-mode", "acceptEdits"], d, done, env)


# ---------------------------------------------------------------- terminal
_ALLOWED = {"git": {"status", "log", "diff", "branch", "pull", "fetch", "stash", "checkout", "remote", "show"}, "pip": {"list", "show", "install", "--version", "check"},
            "python": {"--version", "-V"}, "node": {"--version", "-v"}, "npm": {"--version", "-v", "list", "ls", "outdated"}, "ipconfig": None, "ping": None, "hostname": None,
            "whoami": None, "systeminfo": None, "tasklist": None, "nvidia-smi": None, "ollama": {"list", "ps", "--version"}, "ffmpeg": {"-version"}, "where": None, "tree": None}
_NEVER = re.compile(r"\b(?:del|erase|rd|rmdir|rm|format|reg|regedit|powershell|pwsh|cmd|curl|wget|certutil|bitsadmin|mshta|rundll32|schtasks|sc|net|netsh|takeown|icacls|diskpart|shutdown|wscript|cscript)(?:\.exe)?\b", re.I)
_ASK = {("pip", "install"), ("git", "pull"), ("git", "checkout"), ("git", "stash")}
_FLAG = re.compile(r"^(?:--?(?:exec|exec-path|upload-pack|receive-pack|output|ext-diff|textconv|index-url|extra-index-url|find-links|target|prefix|editable|config-settings|release|renew|flushdns)\b.*|-[ceio]|/(?:release|renew|flushdns|registerdns).*)$", re.I)


def check_command(command: str) -> tuple[list[str], str]:
    """(arguments, '') when it may run, ([], why not) otherwise."""
    if re.search(r"[|&;<>`\n\r^%$]", command):
        return [], "I only run one plain command at a time."
    try:
        a = [x.strip('"') for x in shlex.split(command, posix=False)]
    except ValueError:
        return [], "I couldn't read that command."
    prog = re.sub(r"\.exe$", "", a[0].lower()) if a else ""
    if prog not in _ALLOWED or "\\" in prog or "/" in prog:
        return [], f"{prog or 'That'} isn't on the list of programs I may run."
    if any(_NEVER.search(x) for x in a[1:]) or any(_FLAG.match(x) for x in a[1:]):
        return [], "That has something in it I never run."
    sub = _ALLOWED[prog]
    if sub is not None and (len(a) < 2 or a[1].lower() not in {s.lower() for s in sub}):
        return [], f"With {prog} I may only do {', '.join(sorted(sub))}."
    if (prog, a[1].lower() if len(a) > 1 else "") == ("pip", "install") and any(re.search(r"://|git\+|[\\/]", x) for x in a[2:]):
        return [], "I only install packages by name."
    if prog == "ping" and any(x.lower() in ("-t", "-f", "-l") for x in a):
        return [], "Only a plain ping."
    return a, ""


def run_terminal(command: str, project: str = "") -> str:
    """Run one safe, allow-listed terminal command (git status, pip list, ipconfig, ping...). Never deletes or changes the system.

    Args:
        command: The command, exactly.
        project: Optional project folder to run it in.
    """
    a, why = check_command(command)
    if why:
        return why
    prog = re.sub(r"\.exe$", "", a[0].lower())
    if (prog, a[1].lower() if len(a) > 1 else "") in _ASK and (not turnctl.can_ask() and turnctl._state.get("source") not in ("typed", "text") or not turnctl.ask_yes_no(f"Run {' '.join(a)}?")):
        return "Okay, I didn't run it."
    d = find_project(project) if project else config.BASE_DIR
    if not d:
        return f"I can't find a project called {project}."
    exe = shutil.which(a[0], path=os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if p and p != "."))
    if not exe:
        return f"{prog} isn't installed."
    if prog in ("git", "pip") and not project and prog == "git":
        return "Which project?"
    print(f"[terminal] {' '.join(a)} in {d}")
    try:
        r = subprocess.run([exe, *a[1:]], cwd=d, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, stdin=subprocess.DEVNULL, creationflags=NOWIN,
                           env={**os.environ, "GIT_PAGER": "cat", "GIT_TERMINAL_PROMPT": "0"})
    except subprocess.TimeoutExpired:
        return "It took too long, so I stopped it."
    out = (r.stdout + r.stderr).strip()
    return (("" if r.returncode == 0 else "It reported a problem. ") + out[:1500]) or "Done, no output."


TOOLS = [ask_claude, open_project, make_project, claude_code, run_terminal]


def fast(text: str) -> str:
    t = re.sub(r"^(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+", "", text.strip(), flags=re.I)
    m = re.match(r"^(?:(?:can|could)\s+you\s+)?(?:please\s+)?ask\s+claude\s+(?!code\b)(?:to\s+|about\s+|if\s+|whether\s+)?(?P<q>.+)$", t, re.I)
    if m:
        return ask_claude(re.sub(r"^.*?ask\s+claude\s+(?:to\s+)?", "", t, flags=re.I))
    m = re.match(r"^(?:please\s+)?open\s+(?:up\s+)?my\s+(?P<n>.+?)\s+project[.!?]*$", t, re.I)
    if m and find_project(m.group("n")):
        return open_project(m.group("n"))
    return ""
