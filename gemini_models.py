"""Which Gemini model to ask, and racing a second model when the first is slow.

Asking the same model again when it's slow hardly helps (the queue is on Google's side), so after HEDGE_AFTER seconds
the NEXT model gets the same question and the first real answer wins. Each model has its own state here:
- 404: skipped until the next restart.   - 429: skipped until its retry time.   - slow or overloaded: asked last for 3 minutes.
"""
import concurrent.futures as cf
import re
import threading
import time

import config

HEDGE_AFTER = 2.5
SLOW_SECONDS, SLOW_FOR = 9.0, 180
_gone: set[str] = set()
_skip: dict[str, float] = {}
_slow: dict[str, float] = {}
_lock = threading.Lock()
_pool = None


def names() -> list[str]:
    out = []
    for m in (config.GEMINI_MODEL, getattr(config, "GEMINI_FALLBACK_MODEL", "")):
        m = (m or "").strip()
        if m and m not in out:
            out.append(m)
    return out


def order() -> list[str]:
    """Usable models, best first. Never empty: with everything skipped the main model is still tried."""
    now = time.time()
    with _lock:
        ok = [m for m in names() if m not in _gone and _skip.get(m, 0) < now]
        ok.sort(key=lambda m: _slow.get(m, 0) > now)  # stable: a slow one goes last
    return ok or [config.GEMINI_MODEL]


def note_ok(model: str, seconds: float) -> None:
    with _lock:
        if seconds > SLOW_SECONDS:
            _slow[model] = time.time() + SLOW_FOR
        else:
            _slow.pop(model, None)


def note_error(model: str, exc) -> None:
    msg = str(exc)
    with _lock:
        if "404" in msg[:60] or "NOT_FOUND" in msg:
            _gone.add(model)
        elif "429" in msg[:60] or "RESOURCE_EXHAUSTED" in msg:
            m = re.search(r"retry(?:Delay)?\W+(?:in\s+)?(\d+(?:\.\d+)?)\s*s", msg, re.I)
            daily = "PerDay" in msg or "per day" in msg.lower()
            _skip[model] = time.time() + (3600 if daily else max(20.0, float(m.group(1)) if m else 60.0))
        elif re.search(r"\b50[0234]\b", msg[:60]) or "UNAVAILABLE" in msg or "overloaded" in msg:
            _slow[model] = time.time() + SLOW_FOR
    print(f"[gemini] {model} failed: {msg[:110]}")


def generate(client, contents, cfg=None, check=None):
    """generate_content on the best model; the next one joins after HEDGE_AFTER s or at once after an error.
    check: called every 0.1 s while waiting (raises to cancel). Raises the last error if every model fails."""
    global _pool
    if _pool is None:
        _pool = cf.ThreadPoolExecutor(max_workers=8, thread_name_prefix="gemini")
    todo, t0, running, last = order(), time.time(), {}, None

    def call(model, n):
        s = time.time()
        r = client.models.generate_content(model=model, contents=contents, config=cfg)
        note_ok(model, time.time() - s)
        print(f"[gemini] request {n} ({model}) answered after {time.time() - t0:.1f}s")
        return r

    n = 0

    def launch():
        nonlocal n
        n += 1
        m = todo.pop(0)
        running[_pool.submit(call, m, n)] = m

    launch()
    while True:
        if check:
            check()
        done, _ = cf.wait(list(running), timeout=0.1, return_when=cf.FIRST_COMPLETED)
        for fut in done:
            model = running.pop(fut)
            if fut.exception() is None:
                return fut.result()
            last = fut.exception()
            note_error(model, last)
        if todo and (not running or time.time() - t0 > HEDGE_AFTER):
            launch()
        elif not running:
            raise last
