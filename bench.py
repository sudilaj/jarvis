"""Bench: replays every sentence you've ever said to Jarvis through his local routing and checks nothing changed.

It never runs a real action and never calls Gemini: every tool is swapped for a recorder, so it only sees which
route each sentence takes (instant shortcut + which tool with which arguments, chained steps, direct web answer,
or "goes to Gemini"). Run it after every change:

    venv\\Scripts\\python.exe bench.py run       # compare with the accepted baseline
    venv\\Scripts\\python.exe bench.py accept    # the current routes become the new baseline

Results: %LOCALAPPDATA%\\Jarvis\\bench\\last.json and baseline.json. The dashboard's Lab page runs the same thing.
"""
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402

DIR = config.APPDATA_DIR / "bench"
LAST, BASELINE = DIR / "last.json", DIR / "baseline.json"
EXTRA = Path(__file__).resolve().parent / "bench_cases.json"  # your own must-keep sentences (optional)
MAX_CASES = 600


def _norm(t: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", (t or "").lower()))


def cases() -> list[str]:
    import activity
    import learning
    seen, out = set(), []
    texts = [r.get("user", "") for r in learning.load()] + [r.get("heard", "") for r in activity.read(config.HISTORY_FILE)]
    try:
        texts += [c["text"] if isinstance(c, dict) else c for c in json.loads(EXTRA.read_text(encoding="utf-8"))]
    except (OSError, ValueError):
        pass
    for t in reversed(texts):  # newest first
        t = (t or "").strip()
        k = _norm(t)
        if t and k and k not in seen and len(t) < 400:
            seen.add(k)
            out.append(t)
    return out[:MAX_CASES]


def _router():
    """Load the brain with every tool replaced by a harmless recorder."""
    import brain
    import turnctl
    calls = []

    def recorder(name):
        def rec(*a, **kw):
            args = list(a) + [f"{k}={v}" for k, v in sorted(kw.items())]
            calls.append(f"{name}({', '.join(str(x) for x in args)})")
            if name == "youtube_playback":
                return "Playing the video."
            return f"Done {name}."
        return rec

    for name in list(brain.TOOL_MAP):
        brain.TOOL_MAP[name] = recorder(name)
    # the few shortcuts that act without a tool
    import choices
    import documents
    import inbox
    import livenotes
    import spotify_api
    import toolkit

    def no_network(*a, **k):
        raise OSError("bench")
    choices._open.clear()
    toolkit._json = no_network
    livenotes.finish = recorder("stop_notes")
    inbox._set_state = lambda **k: calls.append(f"inbox({k})")
    documents._state = lambda: {}
    spotify_api.play_liked = recorder("play_liked")

    def single(text: str) -> str:
        calls.clear()
        brain.TURN_LOG.clear()
        try:
            turnctl.USER_SAID["text"] = text
            quick = brain._fast_path(text)
        except Exception as exc:
            return f"error:{type(exc).__name__}"
        if quick:
            return "instant:" + (" + ".join(calls) if calls else "chat")
        if brain._needs_web(text):
            return "web"
        return "gemini"

    def route(text: str) -> str:
        brain._history.clear()
        turnctl.DRAFT.clear()
        parts = brain._split_chain(text)
        if parts:
            return "chain:" + " || ".join(single(p) for p in parts)
        return single(text)

    return route


def run() -> dict:
    import io
    import contextlib
    t0 = time.time()
    with contextlib.redirect_stdout(io.StringIO()):
        route = _router()
        results = {t: route(t) for t in cases()}
    try:
        base = json.loads(BASELINE.read_text(encoding="utf-8"))["routes"]
    except (OSError, ValueError, KeyError):
        base = {}
    changed = [{"text": t, "before": base[t], "after": r} for t, r in results.items() if t in base and base[t] != r]
    new = [t for t in results if t not in base]
    errors = [{"text": t, "after": r} for t, r in results.items() if r.startswith("error:")]
    counts = {}
    for r in results.values():
        k = r.split(":")[0]
        counts[k] = counts.get(k, 0) + 1
    out = {"t": time.time(), "seconds": round(time.time() - t0, 1), "total": len(results), "routes": results,
           "changed": changed, "new": len(new), "errors": errors, "counts": counts, "has_baseline": bool(base)}
    DIR.mkdir(parents=True, exist_ok=True)
    LAST.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def accept() -> dict:
    last = json.loads(LAST.read_text(encoding="utf-8"))
    BASELINE.write_text(json.dumps({"t": time.time(), "routes": last["routes"]}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "message": f"Baseline saved ({len(last['routes'])} sentences)."}


def last_summary() -> dict:
    try:
        r = json.loads(LAST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    r.pop("routes", None)
    return r


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "accept":
        print(accept()["message"])
    else:
        r = run()
        print(json.dumps({k: v for k, v in r.items() if k != "routes"}, ensure_ascii=False, indent=1) if "--json" in sys.argv else
              f"{r['total']} sentences in {r['seconds']}s: {r['counts']}. Changed: {len(r['changed'])}, new: {r['new']}, "
              f"errors: {len(r['errors'])}" + "".join(f"\n  CHANGED {c['text']!r}\n    was {c['before']}\n    now {c['after']}"
                                                      for c in r["changed"][:40]))
