"""Gemini free-tier quota guard.

The free key allows 500 requests per day. Once Google answers 429 "per day" (or any 429 with a retry delay),
every Gemini caller should stop trying until the delay passes instead of burning time on doomed retries.
"""
import re
import time

_blocked_until = 0.0
_daily = False


def note_error(exc) -> bool:
    """Call with any Gemini exception. Returns True if it was a quota error (and starts the cooldown)."""
    global _blocked_until, _daily
    s = str(exc)
    if "429" not in s and "RESOURCE_EXHAUSTED" not in s:
        return False
    m = re.search(r"retry in (?:(\d+)h)?(?:(\d+)m)?([\d.]+)s", s) or None
    if m:
        wait = int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + float(m.group(3) or 0)
    else:
        m2 = re.search(r"retryDelay'?:\s*'(\d+)s", s)
        wait = float(m2.group(1)) if m2 else 60.0
    _daily = bool(re.search(r"PerDay|per day", s, re.I))
    _blocked_until = max(_blocked_until, time.time() + max(10.0, wait))
    print(f"[quota] Gemini {'daily' if _daily else 'rate'} limit hit - skipping Gemini for {wait / 60:.0f} min")
    return True


def blocked() -> bool:
    return time.time() < _blocked_until


def minutes_left() -> int:
    return max(1, round((_blocked_until - time.time()) / 60))


def message(c: str = "Sir") -> str:
    kind = "daily free limit" if _daily else "rate limit"
    return f"Gemini's {kind} is used up for about {minutes_left()} more minutes, {c}"
