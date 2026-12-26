"""One parser for spoken times: "in 20 minutes", "half past four", "tomorrow morning", "next Friday at 5", "24/12"."""
import re
from datetime import datetime, timedelta

_UNITS = {"zero": 0, "one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
          "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_WORDS = {**{k: v for k, v in _UNITS.items() if k not in ("a", "an")}, **_TENS}


def digits(text: str) -> str:
    """Number words -> digits ("twenty five" -> "25"), leaving everything else alone."""
    def tens(m):
        return str(_TENS[m.group(1).lower()] + (_UNITS[m.group(2).lower()] if m.group(2) else 0))
    t = re.sub(r"\b(" + "|".join(_TENS) + r")(?:[\s-]+(one|two|three|four|five|six|seven|eight|nine))?\b", tens, text, flags=re.I)
    return re.sub(r"\b(" + "|".join(k for k in _UNITS if k not in ("a", "an")) + r")\b",
                  lambda m: str(_UNITS[m.group(1).lower()]), t, flags=re.I)


_DUR = r"(\d+(?:\.\d+)?|an?|half\s+an?|a\s+couple(?:\s+of)?)\s*(?:more\s+)?(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)(\s+and\s+a\s+half)?"


def duration(text: str):
    """(seconds, matched text) for "20 minutes", "an hour and a half", "1 hour 20 minutes", else (0, '')."""
    t = digits(text)
    total, spans = 0.0, []
    for m in re.finditer(r"\b" + _DUR + r"\b", t, re.I):
        if spans and not re.fullmatch(r"\s*(?:,|and)?\s*", t[spans[-1][1]:m.start()]):
            break
        n = re.sub(r"\s+", " ", m.group(1).lower())
        n = 0.5 if n.startswith("half") else 2 if n.startswith("a couple") else 1 if n in ("a", "an") else float(n)
        n += 0.5 if m.group(3) else 0
        u = m.group(2).lower()
        total += n * (1 if u.startswith("sec") else 60 if u.startswith("min") else 3600 if u[0] == "h" else
                      86400 if u[0] == "d" else 604800)
        spans.append((m.start(), m.end()))
    return (total, t[spans[0][0]:spans[-1][1]]) if spans else (0, "")


def _clock(t: str):
    """(hour, minute, has am/pm, span) or None"""
    m = re.search(r"\b(half\s+past|quarter\s+past|quarter\s+to|(\d{1,2})\s+(?:minutes?\s+)?(past|to))\s+(\d{1,2})(?:\s*([ap])\.?\s*m\b\.?)?", t, re.I)
    if m:
        h, k = int(m.group(4)), m.group(1).lower()
        mins = 30 if k.startswith("half") else 15 if "quarter past" in re.sub(r"\s+", " ", k) else -15 if k.startswith("quarter") else \
            int(m.group(2)) * (1 if m.group(3).lower() == "past" else -1)
        ap = m.group(5)
        if ap:
            h = h % 12 + (12 if ap.lower() == "p" else 0)
        total = h * 60 + mins
        return (total // 60) % 24, total % 60, bool(ap), m.span()
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\s*(?:([ap])\.?\s*m\b\.?)?(?!\d)", t, re.I) or \
        re.search(r"\b(\d{1,2})()\s*([ap])\.?\s*m\b\.?", t, re.I) or \
        re.search(r"\b(?:at|for|by|until)\s+(\d{1,2})()()(?:\s*o'?clock)?(?!\s*(?:%|st|nd|rd|th|/|\d|minutes?|mins?|hours?|seconds?|days?|people|times))\b", t, re.I) or \
        re.search(r"\b(\d{1,2})()()\s*o'?clock\b", t, re.I)
    if m:
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        if h > 24 or mi > 59:
            return None
        if ap:
            h = h % 12 + (12 if ap.lower() == "p" else 0)
        return h % 24, mi, bool(ap) or h > 12 or h == 0, m.span()
    m = re.search(r"\b(?:at\s+)?(noon|midday|midnight)\b", t, re.I)
    if m:
        return (0 if m.group(1).lower() == "midnight" else 12), 0, True, m.span()
    return None


_PART = {"morning": 9, "afternoon": 15, "evening": 19, "night": 21, "tonight": 20}


def when(text: str, now: datetime | None = None, alarm: bool = False):
    """(datetime, text without the time words, did they say a clock time) or (None, text, False).
    "at 5" means the afternoon for 1-7, except for alarms."""
    now = now or datetime.now()
    t = digits(text)
    rest = t

    def cut(span):
        nonlocal rest
        rest = rest[:span[0]] + " " * (span[1] - span[0]) + rest[span[1]:]

    m = re.search(r"\b(?:in|after)\s+(?=" + _DUR + ")", t, re.I)
    if m:
        secs, span = duration(t[m.end():])
        if secs:
            cut((m.start(), m.end() + len(span)))
            return now + timedelta(seconds=secs), _tidy(rest), secs < 86400

    day, said_day, part = None, False, None
    m = re.search(r"\b(?:on\s+)?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
    if m and 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12:
        day = _date(now, int(m.group(1)), int(m.group(2)), m.group(3))
        cut(m.span())
    if day is None:
        mon = "|".join(x[:3] + r"(?:" + x[3:] + r")?" if len(x) > 3 else x for x in MONTHS)
        m = re.search(rf"\b(?:on\s+)?(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({mon})\b(?:\s+(\d{{4}}))?", t, re.I)
        n = re.search(rf"\b(?:on\s+)?({mon})\s+(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", t, re.I)
        if m or n:
            d, mo, y = (m.group(1), m.group(2), m.group(3)) if m else (n.group(2), n.group(1), n.group(3))
            idx = next(i for i, x in enumerate(MONTHS) if x.startswith(mo.lower()[:3]))
            day = _date(now, int(d), idx + 1, y)
            cut((m or n).span())
    if day is None:  # "by the 5th": the next one
        m = re.search(r"\b(?:on|by|for|due)\s+the\s+(\d{1,2})(?:st|nd|rd|th)(?=\s*(?:$|[,.!?]|at\b))", t, re.I)
        if m and 1 <= int(m.group(1)) <= 31:
            for k in range(12):
                try:
                    d = now.replace(year=now.year + (now.month - 1 + k) // 12, month=(now.month - 1 + k) % 12 + 1, day=int(m.group(1)), hour=9, minute=0, second=0, microsecond=0)
                except ValueError:
                    continue  # there is no 31st that month
                if d.date() >= now.date():
                    day = d
                    cut(m.span())
                    break
    if day is None:
        m = re.search(r"\b(?:the\s+)?day\s+after\s+tomorrow\b", t, re.I)
        n = re.search(r"\b(tomorrow|tmrw|today|tonight)\b", t, re.I)
        if m or n:
            day = now + timedelta(days=2 if m else 0 if n.group(1).lower() in ("today", "tonight") else 1)
            part = "tonight" if n and not m and n.group(1).lower() == "tonight" else None
            cut((m or n).span())
    if day is None:
        m = re.search(r"\b(?:on\s+)?(?:(next|this|coming)\s+)?(" + "|".join(DAYS) + r")\b", t, re.I)
        if m:
            ahead = (DAYS.index(m.group(2).lower()) - now.weekday()) % 7 or 7
            if (m.group(1) or "").lower() == "next" and ahead < 7 and DAYS.index(m.group(2).lower()) > now.weekday():
                ahead += 7
            day = now + timedelta(days=ahead)
            cut(m.span())
    if day is None:
        m = re.search(r"\bnext\s+week\b", t, re.I)
        if m:
            day = now + timedelta(days=7)
            cut(m.span())
    said_day = day is not None
    m = re.search(r"\b(?:in\s+the\s+|this\s+|at\s+)?(morning|afternoon|evening|night)\b", rest, re.I)
    if m and (said_day or re.match(r"(in|this|at)\b", m.group(0), re.I)):
        part = m.group(1).lower()
        cut(m.span())
    c = _clock(rest)
    if c:
        h, mi, exact, span = c
        cut(span)
        if not exact:
            if part in ("afternoon", "evening", "night", "tonight") and h < 12:
                h += 12
            elif part != "morning" and not alarm and 1 <= h <= 7:
                h += 12
        base = (day or now).replace(hour=h, minute=mi, second=0, microsecond=0)
        if not said_day and base <= now:
            if not exact and not alarm and h < 12 and base + timedelta(hours=12) > now and not part:
                base += timedelta(hours=12)  # "at 9" said at 14:00 is this evening
            else:
                base += timedelta(days=1)
        return base, _tidy(rest), True
    if said_day or part:
        d = (day or now).replace(hour=_PART.get(part or "", 9), minute=0, second=0, microsecond=0)
        if d <= now and not said_day:
            d += timedelta(days=1)
        return d, _tidy(rest), bool(part)
    return None, text, False


def _date(now, d, mo, y):
    year = int(y) if y else now.year
    year += 2000 if year < 100 else 0
    try:
        out = now.replace(year=year, month=mo, day=d, hour=9, minute=0, second=0, microsecond=0)
    except ValueError:
        return None
    return out.replace(year=year + 1) if not y and out.date() < now.date() else out


def _tidy(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip(" ,.")
    return re.sub(r"\s+(?:at|on|for|by|in|to)$", "", s, flags=re.I).strip(" ,.")


def spoken(d: datetime, now: datetime | None = None) -> str:
    now = now or datetime.now()
    clock = d.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    days = (d.date() - now.date()).days
    if days == 0:
        return clock
    return f"{'tomorrow' if days == 1 else d.strftime('%A') if 1 < days < 7 else d.strftime('%d %B').lstrip('0')} at {clock}"


def spoken_length(seconds: float) -> str:
    s = int(round(seconds))
    out = []
    for n, name in ((s // 86400, "day"), (s % 86400 // 3600, "hour"), (s % 3600 // 60, "minute"), (s % 60, "second")):
        if n and not (name == "second" and s >= 3600):
            out.append(f"{n} {name}{'s' if n != 1 else ''}")
    return " and ".join([", ".join(out[:-1]), out[-1]] if len(out) > 1 else out) or "0 seconds"
