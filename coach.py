"""Learning review: Gemini looks at the commands that went wrong, suggests a fix for each, and you approve them.

- failures(): recent turns labelled bad (you corrected him, Esc, an error, a declined confirm) or not understood.
- review(): sends up to 25 of them (with the list of tool names) to Gemini in ONE request. Each gets a verdict:
    fix   = what he should have done: a tool + arguments ("open spotify" -> open_app(app_name="spotify"))
    fine  = it actually went right; noise = a mishearing/half sentence nobody can fix; skip = not sure.
  Saved in %LOCALAPPDATA%\\Jarvis\\coach_proposals.json. Nothing changes until you approve.
- approve(): the fix goes into coach_fixes.json. From then on that exact sentence (or a near-identical one, 93 %+)
  runs the approved tool instantly, with no AI (brain._fast_path checks exact() first). The bench shows these as
  instant routes, so you can see what changed.
"""
import difflib
import json
import re
import time

import config

PROPOSALS = config.APPDATA_DIR / "coach_proposals.json"
FIXES = config.APPDATA_DIR / "coach_fixes.json"
MATCH = 0.93


def _read(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(p, data) -> None:
    import activity
    activity.write_json_atomic(p, data)


def _norm(t: str) -> str:
    t = re.sub(r"^(?:hey\s+)?jarvis[,\s]+", "", (t or "").lower())
    return " ".join(re.findall(r"[a-z0-9']+", t))


def failures(n: int = 25) -> list[dict]:
    import learning
    reviewed = {p["id"] for p in _read(PROPOSALS, [])}
    out = []
    for r in reversed(learning.load(limit=2000)):
        bad = r.get("label") == "bad" or r.get("outcome") in ("not_understood", "error")
        if bad and r["id"] not in reviewed and len(r.get("user", "")) > 3:
            out.append(r)
        if len(out) >= n:
            break
    return out


def review(tool_names: list[str] | None = None) -> dict:
    import cloud
    rows = failures()
    if not rows:
        return {"ok": True, "message": "Nothing new to review: no recent mistakes.", "count": 0}
    if tool_names is None:
        try:
            tool_names = [t["name"] for t in json.loads(config.MANIFEST_FILE.read_text(encoding="utf-8")).get("tools", [])]
        except (OSError, ValueError, KeyError, TypeError):
            tool_names = []
    cases = [{"id": r["id"], "said": r["user"], "did": [f"{t['name']}({t['args']}) -> {t['result'][:120]}" for t in r.get("tools", [])][:4],
              "replied": r.get("reply", "")[:200], "user_correction": r.get("correction", ""), "outcome": r.get("outcome")}
             for r in rows]
    try:
        d = cloud.ask_json(
            "You review mistakes made by a Windows voice assistant. For each case decide what it SHOULD have done.\n"
            f"Available tools: {', '.join(tool_names) or '(unknown)'}\n\nCASES:\n{json.dumps(cases, ensure_ascii=False)}\n\n"
            'Reply JSON: {"items": [{"id": "...", "verdict": "fix|fine|noise|skip", "tool": "tool name or empty", '
            '"args": {...}, "note": "one short sentence why"}]}. Use "fix" only when one tool call with clear arguments '
            "would have been right for that exact sentence (use the user's correction if there is one). Messages to people, "
            "deletions and anything risky are never 'fix'.", kind="coach", temperature=0.1)
    except cloud.Unavailable as exc:
        return {"ok": False, "message": f"Couldn't review: {exc}."}
    by_id = {r["id"]: r for r in rows}
    props = _read(PROPOSALS, [])
    added = 0
    for it in (d.get("items") or []) if isinstance(d, dict) else []:
        r = by_id.get(str(it.get("id")))
        if not r:
            continue
        verdict = it.get("verdict") if it.get("verdict") in ("fix", "fine", "noise", "skip") else "skip"
        if verdict == "fix" and (not it.get("tool") or (tool_names and it["tool"] not in tool_names)):
            verdict = "skip"
        props.append({"id": r["id"], "t": time.time(), "said": r["user"], "replied": r.get("reply", "")[:200],
                      "correction": r.get("correction", ""), "verdict": verdict, "tool": it.get("tool") or "",
                      "args": it.get("args") or {}, "note": str(it.get("note", ""))[:200], "status": "new"})
        added += 1
    _write(PROPOSALS, props[-300:])
    return {"ok": True, "message": f"Reviewed {added} mistakes.", "count": added}


def proposals() -> list[dict]:
    return [p for p in reversed(_read(PROPOSALS, [])) if p.get("status") == "new"][:60]


def decide(pid: str, approve: bool, tool: str = "", args=None) -> dict:
    props = _read(PROPOSALS, [])
    p = next((x for x in props if x["id"] == pid and x.get("status") == "new"), None)
    if not p:
        return {"ok": False, "message": "That suggestion isn't there any more."}
    if approve:
        tool = (tool or p["tool"]).strip()
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except ValueError:
                return {"ok": False, "message": "The arguments aren't valid JSON."}
        args = p["args"] if args is None else args
        if not tool:
            return {"ok": False, "message": "Pick the tool it should have used."}
        add_fix(p["said"], tool, args)
    p["status"] = "approved" if approve else "rejected"
    _write(PROPOSALS, props)
    return {"ok": True, "message": f"Approved: \"{p['said']}\" now runs {tool} instantly." if approve else "Dismissed."}


def add_fix(said: str, tool: str, args: dict) -> None:
    fixes = [f for f in _read(FIXES, []) if f["norm"] != _norm(said)]
    fixes.append({"said": said, "norm": _norm(said), "tool": tool, "args": args or {}, "t": time.time()})
    _write(FIXES, fixes)


def fixes() -> list[dict]:
    return _read(FIXES, [])


def remove_fix(said: str) -> dict:
    items = _read(FIXES, [])
    left = [f for f in items if f["norm"] != _norm(said)]
    _write(FIXES, left)
    return {"ok": len(left) < len(items), "message": "Removed." if len(left) < len(items) else "Not found."}


# "That was wrong" on the Activity page: this exact sentence from now on means another one
MEANINGS = config.APPDATA_DIR / "coach_meanings.json"
_RISKY = re.compile(r"\b(?:send|text|message|msg|dm|tell|reply|forward|delete|remove|erase|buy|pay|order|shut\s*down|restart|reboot|sign\s*out|log\s*out|lock|kill|close\s+every\w*)\b", re.I)


def add_meaning(said: str, meant: str) -> str:
    """'' = learned, else the reason why this sentence isn't turned into a shortcut."""
    a, b = _norm(said), _norm(meant)
    if a == b:
        return "It's the same sentence, so there's nothing to change it to."
    if len(a.split()) < 2 or len(a) < 6:
        return "It's too short to always mean one thing, but he'll remember the correction."
    if _RISKY.search(meant):
        return "Messages, deleting and power stay out of the shortcuts, but he'll remember the correction."
    items = [m for m in _read(MEANINGS, []) if m["norm"] not in (a, b)] + [{"said": said, "norm": a, "meant": meant, "t": time.time()}]
    _write(MEANINGS, items[-200:])
    return ""


def meanings() -> list[dict]:
    return _read(MEANINGS, [])


def remove_meaning(said: str) -> dict:
    items = _read(MEANINGS, [])
    left = [m for m in items if m["norm"] != _norm(said)]
    _write(MEANINGS, left)
    return {"ok": len(left) < len(items), "message": "Forgotten." if len(left) < len(items) else "Not found."}


def meant(text: str) -> str:
    """What you taught him this sentence means, or ''. Only the same words count, never a similar sentence."""
    q = _norm(text)
    return next((m["meant"] for m in _read(MEANINGS, []) if m["norm"] == q), "") if q else ""


def exact(text: str):
    """(tool, args) if this sentence has an approved fix, else None."""
    q = _norm(text)
    if len(q) < 3:
        return None
    best, score = None, 0.0
    for f in _read(FIXES, []):
        s = 1.0 if f["norm"] == q else difflib.SequenceMatcher(None, q, f["norm"]).ratio()
        if s > score:
            best, score = f, s
    return (best["tool"], best["args"]) if best and score >= MATCH else None
