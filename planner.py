"""Timers, alarms, reminders, calendar, stopwatch, lists and focus mode. One JSON file, a lock and atomic writes.

A 1-second thread rings what is due. Reminders missed while the PC was off are read out if they're under 12 hours late;
alarms are skipped after an hour. A calendar event also gets a reminder REMIND_MINUTES_BEFORE minutes earlier.
"""
import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta

import config
import timeparse as tp

FILE = config.APPDATA_DIR / "planner.json"
_lock = threading.RLock()
C = config.USER_CALLSIGN


def load() -> dict:
    base = {"items": [], "lists": {}, "stopwatch": {}}
    if not FILE.exists():
        return base
    for _ in range(5):  # Windows may lock the file for a moment while it's being replaced
        try:
            return {**base, **json.loads(FILE.read_text(encoding="utf-8"))}
        except ValueError:
            break
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("the planner file can't be read, so nothing was changed")  # never save over it with an empty one


def save(d: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    for i in range(20):
        try:
            tmp.replace(FILE)
            return
        except OSError:
            time.sleep(0.05 * (i + 1) / 2)
    raise RuntimeError("couldn't save the planner")


def add(kind: str, label: str, at: float, **more) -> dict:
    with _lock:
        d = load()
        it = {"id": uuid.uuid4().hex[:8], "kind": kind, "label": label.strip(), "at": at, "made": time.time(), **more}
        d["items"].append(it)
        save(d)
    return it


def upcoming(kinds=("timer", "alarm", "reminder", "event")) -> list[dict]:
    now = time.time()
    return sorted((i for i in load()["items"] if i["kind"] in kinds and not i.get("done") and i["at"] > now), key=lambda i: i["at"])


# ---------------------------------------------------------------- tools
def set_timer(length: str, name: str = "") -> str:
    """Start a countdown timer.

    Args:
        length: How long, in words: "20 minutes", "1 hour 30 minutes".
        name: Optional name, e.g. "pasta".
    """
    secs, _ = tp.duration(length)
    if secs <= 0:
        return "How long should the timer be?"
    add("timer", name, time.time() + secs, length=secs)
    return f"{name.capitalize() + ' timer' if name else 'Timer'} set for {tp.spoken_length(secs)}, {C}."


def set_alarm(when: str, label: str = "") -> str:
    """Set an alarm for a clock time.

    Args:
        when: e.g. "7 am tomorrow", "6:30".
        label: Optional reason.
    """
    at, _, clock = tp.when(when if re.search(r"\bat\b", when) else f"at {when}", alarm=True)
    if not at or not clock:
        return "What time should the alarm be?"
    if at <= datetime.now():
        return "That time has already passed."
    add("alarm", label, at.timestamp())
    return f"Alarm set for {tp.spoken(at)}, {C}."


def set_reminder(what: str, when: str) -> str:
    """Remind the user about something at a time.

    Args:
        what: What to remind them of, e.g. "call the dentist".
        when: e.g. "in 20 minutes", "tomorrow at 9", "Friday evening".
    """
    at, _, _ = tp.when(when)
    if not at:
        return f"When should I remind you to {what}?"
    if at <= datetime.now():
        return "That time has already passed."
    add("reminder", what, at.timestamp())
    return f"I'll remind you {'at ' if at.date() == datetime.now().date() else ''}{tp.spoken(at)}: {what}."


def add_event(title: str, when: str) -> str:
    """Put an event on the user's own calendar (kept on this PC). They get a reminder before it starts.

    Args:
        title: What it is, e.g. "dentist".
        when: e.g. "Friday at 3", "24/12 at noon".
    """
    at, _, clock = tp.when(when)
    if not at:
        return f"When is {title}?"
    if at <= datetime.now():
        return "That time has already passed."
    add("event", title, at.timestamp(), all_day=not clock)
    try:
        import google_api
        if google_api.can_write():
            google_api.create_event(title, at, not clock)
    except Exception as exc:
        print(f"[planner] not added to Google: {str(exc)[:100]}")
    return f"{title[:1].upper() + title[1:]} is on your calendar for {tp.spoken(at) if clock else tp.spoken(at).split(' at ')[0]}."


def cancel_planned(what: str) -> str:
    """Cancel a timer, alarm, reminder or event.

    Args:
        what: Which one: "timer", "pasta timer", "alarm", "dentist", or "all timers".
    """
    w = what.lower()
    kind = next((k for k in ("timer", "alarm", "reminder", "event") if k in w), "")
    words = [x for x in re.findall(r"[a-z0-9']+", w) if x not in ("the", "my", "all", "every", "timer", "timers", "alarm", "alarms", "reminder",
                                                                "reminders", "event", "events", "to", "about", "for", "cancel", "stop")]
    with _lock:
        d, now = load(), time.time()
        live = [i for i in d["items"] if not i.get("done") and i["at"] > now and (not kind or i["kind"] == kind)]
        hits = [i for i in live if words and all(x in i["label"].lower() for x in words)] if words else live
        if not hits:
            return "I couldn't find that one."
        if len(hits) > 1 and not re.search(r"\b(all|every)\b", w):
            if len({i["kind"] for i in hits}) > 1 or words or hits[0]["kind"] != "timer":
                return "Which one: " + "; ".join(_say_item(i) for i in sorted(hits, key=lambda i: i["at"])[:6]) + "?"
            hits = [min(hits, key=lambda i: i["at"])]
        ids = {i["id"] for i in hits}
        d["items"] = [i for i in d["items"] if i["id"] not in ids and i.get("event_id") not in ids]
        save(d)
    return f"Cancelled {_say_item(hits[0])}." if len(hits) == 1 else f"Cancelled {len(hits)} of them."


def _say_item(i: dict) -> str:
    at = datetime.fromtimestamp(i["at"])
    if i["kind"] == "timer":
        return f"{i['label'] + ' ' if i['label'] else ''}timer, {tp.spoken_length(max(0, i['at'] - time.time()))} left"
    return f"{i['label'] or i['kind']} {tp.spoken(at)}" if i["kind"] != "alarm" else f"alarm {tp.spoken(at)}"


def whats_planned(day: str = "") -> str:
    """What timers, alarms, reminders and events are coming up on the PC's own planner.

    Args:
        day: "" for everything soon, or "today", "tomorrow", "Friday", "timers", "alarms", "reminders".
    """
    d = (day or "").lower().strip()
    if re.search(r"birthday|anniversar", (day or "").lower()):
        return when_is_birthday("")
    items = sorted(upcoming() + [i for i in upcoming(("yearly",)) if i["at"] < time.time() + 14 * 86400], key=lambda i: i["at"])
    kind = next((k for k in ("timer", "alarm", "reminder") if k in d), "")
    if kind:
        items = [i for i in items if i["kind"] == kind]
    elif d:
        at, _, _ = tp.when(d)
        if at:
            items = [i for i in items if datetime.fromtimestamp(i["at"]).date() == at.date()]
    todo = []
    if d and not kind:
        at, _, _ = tp.when(d)
        if at:
            todo = [f"{x} is due" for x, t in due_items(at) if datetime.fromtimestamp(t).date() == at.date()]
    if todo:
        return "; ".join([_say_item(i) for i in items[:6]] + todo[:4]) + "."
    if not items:
        return f"Nothing {'on your calendar ' + d if d and not kind else 'is set' if not kind else 'like that is set'}."
    return "; ".join(_say_item(i) for i in items[:6]) + "."


# ---------------------------------------------------------------- to-dos with a date
_NO_DATES = re.compile(r"shop|grocer|watch|movie|film|song|music|game|read|book|gift|wish", re.I)  # "Friday" in a film title isn't a deadline


def _split_due(item: str):
    """("finish report", when, did they say a clock time) for "finish report by Friday". Only a date at the END counts."""
    at, rest, clock = tp.when(item)
    rest = re.sub(r"\s+(?:due|by|before|until|on|for)$", "", rest, flags=re.I).strip(" ,.")
    if not at or not rest or not re.sub(r"\s+", " ", tp.digits(item)).strip().lower().startswith(rest.lower()):
        return item, None, False
    return rest, at, clock


def _due_text(d: dict, name: str, item: str, now: datetime | None = None) -> str:
    u = d.get("due", {}).get(name, {}).get(item.lower())
    if not u:
        return ""
    now, at = now or datetime.now(), datetime.fromtimestamp(u["at"])
    days = (at.date() - now.date()).days
    day = "today" if days == 0 else tp.spoken(at, now).split(" at ")[0] if days > 0 else f"{at:%A}" if days > -7 else f"{at.day} {at:%B}"
    if days < 0:
        return f"overdue since {'yesterday' if days == -1 else day}"
    return f"due {day}" + (f" at {tp.spoken(at, at)}" if u.get("clock") else "")


def _tidy_due(d: dict) -> None:
    """Dates of things that are no longer on their list go too."""
    for name, m in list(d.get("due", {}).items()):
        on = {x.lower() for x in d["lists"].get(name, [])}
        d["due"][name] = {k: v for k, v in m.items() if k in on}


def todo_lines(name: str = "to-do", d: dict | None = None) -> list[str]:
    """The list as you'd read it, what is due soonest first."""
    d = d or load()
    due = d.get("due", {}).get(name, {})
    items = sorted(d["lists"].get(name, []), key=lambda x: due.get(x.lower(), {}).get("at", float("inf")))
    return [x + (f", {_due_text(d, name, x)}" if x.lower() in due else "") for x in items]


def due_items(until: datetime, d: dict | None = None) -> list[tuple[str, float]]:
    """[(thing, when)] on any list that is due by then, overdue ones included."""
    d = d or load()
    names = {x.lower(): x for l in d["lists"].values() for x in l}
    out = [(names[k], v["at"]) for m in d.get("due", {}).values() for k, v in m.items() if k in names and datetime.fromtimestamp(v["at"]).date() <= until.date()]
    return sorted(out, key=lambda x: x[1])


def move_todo(item: str, when: str = "") -> str:
    """Give a thing on the to-do list a date, change it, or take the date off: "move the report to Monday", "the essay is due Friday".

    Args:
        item: The thing on the list, in the user's words.
        when: The new date or time, e.g. "Monday", "tomorrow at 5". Empty = no date any more.
    """
    import difflib
    at, _, clock = tp.when(when) if when.strip() else (None, "", False)
    if when.strip() and not at:
        return "To which day?"
    q = re.sub(r"^(?:the|my)\s+", "", item.strip(" ."), flags=re.I).lower()
    with _lock:
        d = load()
        allof = [(n, x) for n, l in d["lists"].items() for x in l]
        hit = next((p for p in allof if q and q in p[1].lower()), None) or next((p for p in allof if difflib.SequenceMatcher(None, q, p[1].lower()).ratio() >= 0.7), None)
        if not hit:
            return f"{item[:1].upper() + item[1:]} isn't on your list."
        m = d.setdefault("due", {}).setdefault(hit[0], {})
        if at:
            m[hit[1].lower()] = {"at": at.timestamp(), "clock": clock}
        else:
            m.pop(hit[1].lower(), None)
        save(d)
        return f"{hit[1][:1].upper() + hit[1][1:]} is now {_due_text(d, *hit)}." if at else f"{hit[1][:1].upper() + hit[1][1:]} has no date any more."


def whats_due(when: str = "this week") -> str:
    """What on the user's lists is due: "what's due this week", "what's overdue", "what do I have to finish today".

    Args:
        when: "today", "tomorrow", "this week", "overdue" or a day.
    """
    now, w = datetime.now(), when.lower()
    if "overdue" in w or "late" in w:
        late = [x for x, at in due_items(now) if datetime.fromtimestamp(at).date() < now.date()]
        return f"Overdue: {', '.join(late[:8])}." if late else "Nothing is overdue."
    at = now + timedelta(days=7) if "week" in w or not w.strip() else tp.when(w)[0] or now
    d = load()
    lists = {x: n for n, l in d["lists"].items() for x in l}
    items = [(x, t) for x, t in due_items(at, d) if "week" in w or not w.strip() or t < now.timestamp() - 86400 or datetime.fromtimestamp(t).date() == at.date()]
    name = "this week" if "week" in w or not w.strip() else when
    return "; ".join(f"{x}, {_due_text(d, lists[x], x)}" for x, _ in items[:8]) + "." if items else f"Nothing on your lists is due {name}."


def manage_list(action: str, item: str = "", list_name: str = "to-do") -> str:
    """The user's lists (to-do, shopping, or any name). A to-do can end with when it's due: "finish the report by Friday".

    Args:
        action: "add", "remove", "done", "read" or "clear".
        item: The thing to add or remove, with its date if they said one; several can be separated with commas.
        list_name: e.g. "to-do", "shopping".
    """
    name = re.sub(r"\s*list$", "", (list_name or "to-do").lower().strip()).replace("todo", "to-do").replace("to do", "to-do") or "to-do"
    a = action.lower()
    with _lock:
        d = load()
        lst = d["lists"].setdefault(name, [])
        if a == "read":
            return f"Your {name} list is empty." if not lst else f"On your {name} list: " + "; ".join(todo_lines(name, d)[:15]) + "."
        if a == "clear":
            import turnctl
            if not lst:
                return f"Your {name} list is already empty."
            if not turnctl.ask_yes_no(f"Clear all {len(lst)} things from your {name} list?"):
                return "Okay, I left it."
            d["lists"][name] = []
            _tidy_due(d)
            save(d)
            return f"Cleared your {name} list."
        things = [x.strip(" .") for x in re.split(r",|\s+and\s+(?=\S+(?:\s+\S+)?$)", item) if x.strip(" .")]
        if not things:
            return f"What should I {a} {'to' if a == 'add' else 'from'} your {name} list?"
        if a == "add":
            new = []
            for x in things:
                x, at, clock = (x, None, False) if _NO_DATES.search(name) else _split_due(x)
                if x.lower() not in (y.lower() for y in lst):
                    lst.append(x)
                    new.append(x)
                elif at:
                    new.append(x)  # already there: it gets the date
                if at:
                    d.setdefault("due", {}).setdefault(name, {})[x.lower()] = {"at": at.timestamp(), "clock": clock}
            save(d)
            said = [x + (f", {_due_text(d, name, x)}," if _due_text(d, name, x) else "") for x in new]
            return re.sub(r",( and|\.|$)", r"\1", f"Added {' and '.join(said)} to your {name} list.") if new else "That's already on it."
        import difflib
        gone = []
        for x in things:
            m = next((y for y in lst if x.lower() in y.lower()), None) or next(iter(difflib.get_close_matches(x, lst, 1, 0.6)), None)
            if m:
                lst.remove(m)
                gone.append(m)
        _tidy_due(d)
        save(d)
        return f"{'Ticked off' if a == 'done' else 'Removed'} {' and '.join(gone)}." if gone else f"I don't see that on your {name} list."


def stopwatch(action: str) -> str:
    """Stopwatch.

    Args:
        action: "start", "stop" or "read".
    """
    with _lock:
        d = load()
        sw = d.get("stopwatch") or {}
        run = sw.get("start", 0)
        if action == "start":
            d["stopwatch"] = {"start": time.time()}
            save(d)
            return "Stopwatch started."
        if not run:
            return "The stopwatch isn't running."
        took = tp.spoken_length(time.time() - run)
        if action == "stop":
            d["stopwatch"] = {}
            save(d)
            return f"Stopped at {took}."
        return f"{took} so far."


def focus_mode(minutes: int = 0) -> str:
    """Focus mode: no messages, heads-ups or announcements until it ends. Reminders and alarms still ring.

    Args:
        minutes: How long; 0 turns it off.
    """
    import modes
    modes.set_focus(minutes)
    return f"Focus mode for {tp.spoken_length(minutes * 60)}. I'll hold everything that can wait." if minutes else "Focus mode is off."


def _next_yearly(at: datetime, now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    y = now.year
    while True:
        try:
            d = at.replace(year=y)
        except ValueError:  # 29 February
            d = at.replace(year=y, day=28)
        if d.date() >= now.date() and (d > now or d.date() == now.date()):
            return d
        y += 1


def remember_birthday(who: str, date: str, occasion: str = "birthday") -> str:
    """Remember a yearly date (birthday, anniversary) and remind the user a week before and on the day, every year.

    Args:
        who: Whose it is: "Mum", "Friend3", or "my" for the user's own.
        date: The day and month, e.g. "4 March".
        occasion: "birthday" or "anniversary".
    """
    at, _, _ = tp.when(re.sub(r"\b(?:19|20)\d\d\b", "", date))
    if not at:
        return f"What date is {who}'s {occasion}?"
    w = re.sub(r"(?:'s|\u2019s)$", "", who.strip())
    own = w.lower() in ("my", "me", "i", "mine", "user")
    label = f"your {occasion}" if own else f"{w[:1].upper() + w[1:]}'s {occasion}"
    label = re.sub(r"^My\s", "your ", label)
    day = at.replace(hour=9, minute=0, second=0, microsecond=0)
    nxt = _next_yearly(day.replace(hour=23) if day.date() == datetime.now().date() else day)
    with _lock:
        d = load()
        d["items"] = [i for i in d["items"] if not (i["kind"] == "yearly" and i["label"].lower() == label.lower())]
        d["items"].append({"id": uuid.uuid4().hex[:8], "kind": "yearly", "label": label, "at": nxt.replace(hour=9).timestamp(), "month": day.month, "day": day.day, "made": time.time()})
        save(d)
    days = (nxt.date() - datetime.now().date()).days
    return f"I'll remember {label} on {day.day} {day:%B}, and remind you a week before and on the day, every year." + (f" That's in {days} days." if 0 < days <= 30 else " That's today!" if not days else "")


def when_is_birthday(who: str) -> str:
    """When someone's saved birthday or anniversary is.

    Args:
        who: Whose, or "" for all of them.
    """
    items = sorted((i for i in load()["items"] if i["kind"] == "yearly"), key=lambda i: i["at"])
    w = re.sub(r"(?:'s|\u2019s)$", "", who.strip().lower())
    w = "your" if w in ("my", "me", "mine") else w
    hits = [i for i in items if not w or w in i["label"].lower()]
    if not hits:
        return f"I don't have a birthday saved for {who}." if who else "I don't have any birthdays saved."
    return "; ".join(f"{i['label'][:1].upper() + i['label'][1:]} is on {i['day']} {datetime(2000, i['month'], 1):%B}" for i in hits[:6]) + "."


TOOLS = [remember_birthday, when_is_birthday, set_timer, set_alarm, set_reminder, add_event, cancel_planned, whats_planned, manage_list, move_todo, whats_due, stopwatch, focus_mode]

# ---------------------------------------------------------------- instant phrases (no AI)
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?"
_E = r"(?:\s+(?:please|for\s+me|thanks|jarvis))?[.!?]*$"


_BIRTHDAY = re.compile(_L + r"(?:(?:remember|note|save|don't\s+forget)\s+(?:that\s+)?)?(?P<w>my(?:\s+\w+(?:'s|\u2019s))?|(?:\w+\s+)?\w+(?:'s|\u2019s))\s+(?P<o>birthday|anniversary)\s+(?:is|falls)\s+(?:on\s+)?(?:the\s+)?(?P<d>.+?)" + _E, re.I)


def _on_a_list(item: str) -> bool:
    q = re.sub(r"^(?:the|my)\s+", "", item.strip(), flags=re.I).lower()
    return len(q) > 2 and any(q in x.lower() for l in load()["lists"].values() for x in l)


def fast(text: str) -> str:
    t = re.sub(r"\s+", " ", text.strip())
    n = tp.digits(t)
    if len(t.split()) > 25:
        return ""
    m = _BIRTHDAY.match(t)
    if m:
        at, rest, clock = tp.when(m.group("d"))
        if at and not clock and len(rest.split()) <= 1:
            return remember_birthday(m.group("w"), m.group("d"), m.group("o").lower())
    m = re.match(_L + r"when(?:'s|\s+is)\s+(?P<w>my(?:\s+\w+(?:'s|\u2019s))?|(?:\w+\s+)?\w+(?:'s|\u2019s))\s+(?:birthday|anniversary)" + _E, t, re.I)
    if m:
        r = when_is_birthday(re.sub(r"^my\s+", "", m.group("w"), flags=re.I))
        return "" if r.startswith("I don't have a birthday") else r  # maybe it's in his memories: let the brain look
    m = re.match(_L + r"(?:set|start|make|create|put\s+on)\s+(?:me\s+)?(?:a\s+|an\s+|the\s+)?(?P<x>.*?)\s*\btimer\b(?P<y>.*?)" + _E, n, re.I)
    if m:
        secs, span = tp.duration(m.group("x") + " | " + m.group("y"))
        if not secs:
            return ""
        name = re.sub(r"^\W*(?:for|of|called|named|to)\b", "", (m.group("x") + " " + m.group("y")).replace(span, " ")).strip(" ,|")
        name = re.sub(r"^(?:for|called|named|of)\s+|\s+(?:for|called)$|-", " ", name, flags=re.I).strip()
        return set_timer(span, name if len(name.split()) <= 4 else "")
    m = re.match(_L + r"(?:(?:set|make|create)\s+(?:me\s+)?(?:an?\s+)?alarm\s+(?P<x>.+?)|wake\s+me\s+(?:up\s+)?(?P<y>.+?))" + _E, n, re.I)
    if m:
        at, rest, clock = tp.when(m.group("x") or m.group("y"), alarm=True)
        return set_alarm(m.group("x") or m.group("y")) if at and clock and len(rest.split()) <= 2 else ""
    m = re.match(_L + r"remind\s+me\s+(?P<x>.+?)" + _E, t, re.I)
    if m:
        at, rest, _ = tp.when(m.group("x"))
        what = re.sub(r"^(?:to|that|about)\s+", "", rest, flags=re.I).strip()
        if at and what and len(what) > 2:
            return set_reminder(what, m.group("x"))
        return "When should I remind you?" if what and not at else ""
    if re.match(_L + r"(?:cancel|stop|delete|turn\s+off)\s+(?:the\s+|my\s+|all\s+(?:the\s+|my\s+)?)?(?:\w+\s+){0,2}(?:timers?|alarms?|reminders?)" + _E, t, re.I):
        return cancel_planned(re.sub(_L, "", t, flags=re.I).strip(" .!?"))
    if re.match(_L + r"(?:how\s+(?:long|much\s+time)(?:\s+is)?(?:\s+left)?(?:\s+on)?\s+(?:the|my)\s+(?:\w+\s+)?timer.*|(?:what|which)\s+timers?\b.*|how\s+much\s+time\s+is\s+left)" + _E, t, re.I):
        return whats_planned("timers")
    if re.match(_L + r"(?:what|which)(?:'s|\s+are|\s+is)?\s+(?:my\s+)?(?:alarms|reminders)\b.*" + _E, t, re.I):
        return whats_planned("alarms" if "alarm" in t.lower() else "reminders")
    m = re.match(_L + r"(?:add|put)\s+(?P<i>.+?)\s+(?:to|on)\s+(?:my\s+|the\s+)?(?P<l>(?:\w+[\s-]){0,2}?(?:to-?\s?do|shopping|grocery|\w+))\s+list(?P<d>\s+(?:for|by|on|due|before|tomorrow|today|tonight|next|this)\b.*?)?" + _E, t, re.I)
    if m and (not m.group("d") or tp.when(m.group("d"))[0]):
        return manage_list("add", m.group("i") + (m.group("d") or ""), m.group("l"))
    m = re.match(_L + r"what(?:'?s|\s+is|\s+do\s+i\s+have)\s+(?:due|overdue|late)(?:\s+(?P<w>today|tomorrow|this\s+week|next\s+week|on\s+\w+day|\w+day))?" + _E, t, re.I)
    if m:
        return whats_due("overdue" if re.search(r"overdue|\blate\b", t, re.I) else m.group("w") or "this week")
    m = re.match(_L + r"(?:move|push|postpone|shift|change)\s+(?P<i>.+?)\s+(?:back\s+)?(?:to|until|till)\s+(?P<w>.+?)" + _E, t, re.I)
    if m and tp.when(m.group("w"))[0] and len(tp.when(m.group("w"))[1]) < 3 and _on_a_list(m.group("i")):
        return move_todo(m.group("i"), m.group("w"))
    m = re.match(_L + r"(?:what'?s|what\s+is|read(?:\s+me)?|show\s+me)\s+(?:on\s+)?(?:my\s+|the\s+)?(?P<l>to-?\s?do|shopping|grocery|\w+)\s+list" + _E, t, re.I)
    if m and m.group("l").lower() not in ("play", "the", "friends", "friend"):
        return manage_list("read", "", m.group("l"))
    m = re.match(_L + r"(?:remove|take|tick|cross)\s+(?:off\s+)?(?P<i>.+?)\s+(?:from|off)\s+(?:my\s+|the\s+)?(?P<l>to-?\s?do|shopping|grocery|\w+)\s+list" + _E, t, re.I)
    if m:
        return manage_list("done", m.group("i"), m.group("l"))
    m = re.match(_L + r"(start|stop|check|read|reset)\s+(?:the\s+|a\s+|my\s+)?stopwatch" + _E, t, re.I)
    if m:
        a = m.group(1).lower()
        return stopwatch("start" if a in ("start", "reset") else "stop" if a == "stop" else "read")
    m = re.match(_L + r"(?:start\s+|turn\s+on\s+)?focus(?:\s+mode)?\s+(?:for\s+)(?P<d>.+?)" + _E, t, re.I)
    if m and tp.duration(m.group("d"))[0]:
        return focus_mode(int(tp.duration(m.group("d"))[0] / 60))
    if re.match(_L + r"(?:(?:stop|end|turn\s+off|exit)\s+focus(?:\s+mode)?)" + _E, t, re.I):
        return focus_mode(0)
    if re.match(_L + r"(?:start|turn\s+on)\s+focus(?:\s+mode)?" + _E, t, re.I):
        return focus_mode(60)
    return ""


# ---------------------------------------------------------------- ringing
def due(now: float | None = None) -> list[tuple[dict, str]]:
    """Marks what is due as done and returns [(item, what to say)]. Too-late ones are dropped quietly."""
    now = now or time.time()
    out = []
    with _lock:
        d = load()
        changed = False
        for name, m in d.get("due", {}).items():  # to-dos with a clock time ring like a reminder; a day only is a morning heads-up
            for k, u in m.items():
                if u.get("clock") and not u.get("rang") and u["at"] <= now:
                    u["rang"] = changed = True
                    label = next((x for x in d["lists"].get(name, []) if x.lower() == k), "")
                    if label and now - u["at"] < 12 * 3600:
                        out.append(({"kind": "reminder", "label": label}, f"{label[:1].upper() + label[1:]} is due now." if now - u["at"] < 300 else f"{label[:1].upper() + label[1:]} was due while I was off."))
        for i in d["items"]:
            if i.get("done"):
                continue
            if i["kind"] == "yearly":
                left = (datetime.fromtimestamp(i["at"]).date() - datetime.fromtimestamp(now).date()).days
                name = i["label"][:1].upper() + i["label"][1:]
                if 0 < left <= 7 and not i.get("warned") and now >= i["at"] - 7 * 86400:
                    i["warned"] = changed = True
                    out.append((i, f"{name} is {'tomorrow' if left == 1 else f'in {left} days'}, on {datetime.fromtimestamp(i['at']):%A}."))
                if now >= i["at"]:
                    changed = True
                    if left == 0:
                        out.append((i, f"It's {i['label']} today."))
                    base = datetime(2000, i["month"], i["day"], 9)
                    i["at"] = _next_yearly(base, datetime.fromtimestamp(now) + timedelta(days=1)).timestamp()
                    i.pop("warned", None)
                continue
            lead = 60 * int(getattr(config, "REMIND_MINUTES_BEFORE", 30))
            if i["kind"] == "event" and not i.get("all_day") and not i.get("warned") and i["at"] - lead <= now < i["at"]:
                i["warned"] = changed = True
                if i["at"] - i["made"] > lead:  # not for something you only just added
                    out.append((i, f"{i['label'][:1].upper() + i['label'][1:]} starts in {tp.spoken_length(max(60, round((i['at'] - now) / 60) * 60))}."))
            if i["at"] > now:
                continue
            i["done"] = changed = True
            late = now - i["at"]
            if i["kind"] == "timer" and late < 3600:
                out.append((i, f"Your {i['label'] + ' ' if i['label'] else ''}timer is done."))
            elif i["kind"] == "alarm" and late < 3600:
                out.append((i, f"It's {tp.spoken(datetime.fromtimestamp(i['at']))}. {i['label'] or 'Time to get up'}, {C}."))
            elif i["kind"] == "reminder" and late < 12 * 3600:
                out.append((i, (f"You missed this while I was off: {i['label']}." if late > 300 else f"Reminder: {i['label']}.")))
            elif i["kind"] == "event" and late < 900 and not i.get("all_day"):
                out.append((i, f"{i['label'][:1].upper() + i['label'][1:]} is starting now."))
        if changed:
            d["items"] = [i for i in d["items"] if not i.get("done") or now - i["at"] < 7 * 86400]
            save(d)
    return out


def _chime(times: int) -> None:
    try:
        import winsound
        for _ in range(times):
            for f in (880, 1175):
                winsound.Beep(f, 160)
            time.sleep(0.25)
    except Exception:
        pass


def _loop() -> None:
    import announce
    while True:
        time.sleep(1)
        try:
            for item, line in due():
                if item["kind"] in ("timer", "alarm"):
                    threading.Thread(target=_chime, args=(4 if item["kind"] == "alarm" else 2,), daemon=True).start()
                import hud_feed
                hud_feed.alert(item["kind"], line)
                announce.say(line, urgent=True)
        except Exception as exc:
            print(f"[planner] {exc}")
            time.sleep(10)


def start_background() -> None:
    threading.Thread(target=_loop, daemon=True, name="planner").start()


_MSG_TIME = re.compile(r"\b(tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday|at \d|\d{1,2}(?::\d{2})?\s*[ap]m|\d{1,2}/\d{1,2})\b", re.I)


def time_in_message(text: str):
    """A future time mentioned in a message ("dinner Friday at 7?"), or None."""
    if not _MSG_TIME.search(text or ""):
        return None
    at, _, clock = tp.when(text)
    return at if at and clock and at > datetime.now() + timedelta(minutes=10) else None
