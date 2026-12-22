"""Learning from your conversations - the training data for your own assistant.

Every exchange is saved locally to %LOCALAPPDATA%\\Jarvis\\training\\turns.jsonl: what you said, what Jarvis did
(each tool call with its arguments and result) and what he said. Nothing leaves the PC.

Labels are worked out from how you react:
- you correct him straight after ("no, I meant...", "wrong one", "not that") -> that turn is "bad" and your
  correction is stored with it
- Esc, an error, or saying no to a confirmation -> "bad"
- "perfect", "good job", "that's right", "thanks" -> "good"
- otherwise it's "ok" (counts as good once nothing corrected it)

How it's used:
1. Live: for each new request Jarvis is shown how he handled similar requests before (the good ones), and the
   mistakes you corrected, so he repeats what worked and doesn't repeat what didn't.
2. Later: export_training.py turns the good turns into a fine-tuning dataset (chat format with tool calls) to train
   your own model (e.g. qwen2.5 with Unsloth, then load it into Ollama).
"""
import difflib
import json
import re
import threading
import time

import config

DIR = config.APPDATA_DIR / "training"
TURNS = DIR / "turns.jsonl"
_lock = threading.Lock()
_last = {"id": "", "ts": 0.0}

CORRECTION_RX = re.compile(r"^(?:no+|nope|nah|wrong|not (?:that|this|what i)|that'?s (?:not|wrong)|i (?:said|meant)|"
                           r"actually|you (?:got it wrong|misheard|did it wrong)|wrong (?:one|song|person|app|thing)|"
                           r"i didn'?t (?:say|ask|mean))\b", re.I)
PRAISE_RX = re.compile(r"^(?:perfect|good (?:job|boy|stuff|work)|nice(?: one)?|well done|that'?s (?:right|it|correct)|"
                       r"exactly|great|thanks|thank you|cheers|legend)\b", re.I)


def _write(rows: list[dict]) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = TURNS.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(TURNS)


def load(limit: int = 0) -> list[dict]:
    try:
        lines = TURNS.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines[-limit:] if limit else lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _relabel(turn_id: str, label: str, correction: str = "") -> None:
    rows = load()
    for r in rows:
        if r.get("id") == turn_id:
            r["label"] = label
            if correction:
                r["correction"] = correction
            break
    _write(rows)


def log_turn(user_text: str, reply: str, tool_calls: list, brain: str, outcome: str, source: str = "") -> None:
    """Called after every turn (jarvis.handle_text). Also labels the PREVIOUS turn from how you reacted to it."""
    user_text = (user_text or "").strip()
    if not user_text:
        return
    with _lock:
        now = time.time()
        prev_id = _last["id"] if now - _last["ts"] < 120 else ""
        is_reaction = False
        if prev_id and CORRECTION_RX.match(user_text):
            _relabel(prev_id, "bad", user_text)  # this turn (the fix) is kept as a good example of doing it right
        elif prev_id and PRAISE_RX.match(user_text) and len(user_text.split()) <= 6:
            _relabel(prev_id, "good")
            is_reaction = True
        declined = any(str(r).startswith("Cancelled: the user said no") for _, _, r in tool_calls)
        failed = outcome in ("error", "cancelled") or declined
        row = {"id": f"{int(now * 1000)}", "ts": now, "source": source, "user": user_text, "reply": reply or "",
               "tools": [{"name": n, "args": {k: str(v)[:500] for k, v in (a or {}).items()}, "result": str(r)[:500]}
                         for n, a, r in tool_calls],
               "brain": brain, "outcome": outcome, "label": "bad" if failed else "ok",
               "reaction": is_reaction, "persona": _persona()}
        DIR.mkdir(parents=True, exist_ok=True)
        with open(TURNS, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        _last.update(id=row["id"], ts=now)


def _norm(t: str) -> str:
    t = re.sub(r"^(?:hey\s+)?jarvis[,\s]+", "", (t or "").lower())
    return " ".join(re.findall(r"[a-z0-9']+", t))


def _describe(r: dict) -> str:
    calls = "; ".join(f"{c['name']}({', '.join(f'{k}={v!r}' for k, v in c['args'].items())})" for c in r["tools"][:4])
    said = f"; you said: {r['reply'][:120]!r}" if r.get("persona") == _persona() else ""  # not the other character's voice
    return f"you did: {calls or 'no tools'}{said}"


def _persona() -> str:
    import memory
    return memory.persona()


def examples_for(user_text: str, k: int = 3) -> str:
    """Past handling of similar requests (good ones), plus corrected mistakes, for the system prompt."""
    q = _norm(user_text)
    if len(q) < 4:
        return ""
    rows = load(limit=3000)
    scored = []
    for r in rows:
        if r.get("reaction"):
            continue
        s = difflib.SequenceMatcher(None, q, _norm(r["user"])).ratio()
        if s >= 0.62:
            scored.append((s, r))
    if not scored:
        return ""
    scored.sort(key=lambda x: (-x[0], -x[1]["ts"]))
    good, bad, seen = [], [], set()
    for s, r in scored:
        key = _norm(r["user"])
        if key in seen:
            continue
        seen.add(key)
        if r["label"] == "bad" and r.get("correction") and len(bad) < 2:
            bad.append(f"- \"{r['user']}\": {_describe(r)} -> the user corrected you: \"{r['correction']}\"")
        elif r["label"] in ("good", "ok") and r["outcome"] == "done" and r["tools"] and len(good) < k \
                and not r.get("imported"):  # old log: unverified, from before today's rules
            good.append(f"- \"{r['user']}\": {_describe(r)}")
    out = ""
    if good:
        out += "HOW YOU HANDLED SIMILAR REQUESTS BEFORE (it worked; do the same unless asked otherwise):\n" + "\n".join(good)
    if bad:
        out += ("\n" if out else "") + "MISTAKES YOU MADE ON SIMILAR REQUESTS (don't repeat them):\n" + "\n".join(bad)
    return out


def import_history() -> int:
    """One-off seed from the activity log (history.jsonl). Tool names only (the old log has no arguments)."""
    if TURNS.exists():
        return 0
    try:
        lines = config.HISTORY_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    rows, prev = [], None
    for line in lines:
        try:
            h = json.loads(line)
        except ValueError:
            continue
        heard = (h.get("heard") or "").strip()
        if not heard:
            continue
        r = {"id": f"{int(h.get('ts', 0) * 1000)}", "ts": h.get("ts", 0), "source": h.get("source", ""), "user": heard,
             "reply": h.get("reply", ""), "tools": [{"name": n, "args": {}, "result": ""} for n in h.get("tools", [])],
             "brain": h.get("brain", ""), "outcome": h.get("outcome", ""),
             "label": "bad" if h.get("outcome") in ("error", "cancelled") else "ok", "reaction": False, "imported": True}
        if prev and r["ts"] - prev["ts"] < 120 and CORRECTION_RX.match(heard):
            prev["label"], prev["correction"] = "bad", heard
        rows.append(r)
        prev = r
    _write(rows)
    return len(rows)


def stats() -> dict:
    rows = load()
    by = {}
    for r in rows:
        by[r["label"]] = by.get(r["label"], 0) + 1
    return {"turns": len(rows), **by}


def training_progress() -> str:
    """How much Jarvis has learned from your conversations so far (turns logged, good vs corrected)."""
    s = stats()
    if not s["turns"]:
        return "I haven't logged any conversations yet, Sir."
    return (f"I've logged {s['turns']} exchanges: {s.get('good', 0) + s.get('ok', 0)} went fine, "
            f"{s.get('bad', 0)} needed correcting. Every one of them is training data, Sir.")
