"""What Jarvis says about the last audit. No AI writes this: every number is counted from the files the audit left behind,
so it can't be embellished."""
import time
from datetime import datetime

import config
from self_review import auditor_names as names
from self_review import monitor, store

FRESH_SECONDS = 36 * 3600


def _you() -> str:
    """"Sir" for Jarvis; Ultron doesn't do titles."""
    ultron = (getattr(config, "PERSONALITY", "") or "").lower() == "ultron"
    return (getattr(config, "OWNER_NAME", "") if ultron else "") or config.USER_CALLSIGN


def _count(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1] if parts else ""


def _short(title: str) -> str:
    return " ".join(title.replace("`", "").replace("*", "").replace("_", " ").split()).rstrip(".")[:110]


def _when(a: dict) -> str:
    t = datetime.fromtimestamp(a["finished_ts"])
    if a.get("trigger") == "schedule" and time.time() - a["finished_ts"] < 20 * 3600:
        return "Overnight"
    days = (datetime.now().date() - t.date()).days
    return f"At {t:%H:%M}" + ("" if days == 0 else " yesterday" if days == 1 else f" on {t:%A}" if days < 7 else f" on {t:%d %B}")


def _still_there(w: dict) -> bool:
    """False when the line a module weakness quoted isn't in that file any more."""
    try:
        src = (config.BASE_DIR / w["file"]).read_text(encoding="utf-8", errors="replace")
    except (OSError, KeyError):
        return True
    return " ".join(w.get("evidence", "").split()) in " ".join(src.split())


def _named(a: dict) -> list[str]:
    """What the weaknesses actually are, and whether anything can be approved for each."""
    weak = a.get("weaknesses", [])
    drafted = {m["title"] for i in a.get("proposals", []) + a.get("blocked", []) if (m := store.find(i))}
    out = []
    for w in weak[:3]:
        where = w.get("file", "").removesuffix(".py").replace("_", " ")
        line = f"{'In ' + where if where else 'One of them'}: {_short(w['title'])}."
        if w["title"] not in drafted:
            if w["agent"].startswith(names.MODULE) and not _still_there(w):
                line += " That line has been changed since, so it looks dealt with."
            else:
                why = f", because {w['no_fix']}" if w.get("no_fix") else ""
                line += f" I have no ready fix for it{why}, so there is nothing to approve."
        out.append(line)
    if len(weak) > 3:
        out.append(f"And {len(weak) - 3} more on the Self-Review page.")
    return out


def _why_unfinished(failed: list[dict]) -> str:
    notes = " ".join(x.get("note", "") for x in failed)
    if "allowance" in notes:
        return " because today's allowance of background AI requests ran out"
    return " because the AI didn't answer in time" if "timed out" in notes else ""


def _blind_spots(a: dict) -> int:
    """The audit's advisories, minus the tested gaps the checker has had closed since."""
    listed = a.get("advisories", [])
    try:
        still = {x["title"] for x in monitor.self_test()["advisories"]} if listed else set()
    except Exception:
        return len(listed)
    return sum(x.get("source") != "self-test" or x["title"] in still for x in listed)


def _missed() -> str:
    """Why the last scheduled audit didn't happen, if it didn't."""
    s = store.read_json(store.base() / "schedule.json", {}) or {}
    if s.get("status") == "skipped" and time.time() - s.get("t", 0) < 24 * 3600:
        return f"Last night's self-review was skipped because {s.get('reason', 'the time passed')}."
    return ""


def audit_report() -> str:
    """The whole report, spoken."""
    you, a = _you(), store.last_audit()
    if not a:
        return f"I haven't run a self-review yet, {you}, so there is nothing to report. " + \
            (_missed() or "Run Audit Now on the Self-Review page would start one.")
    out, agents = [], a.get("agents", [])
    good = [x["agent"] for x in agents if x["status"] != "failed"]
    if a["status"] in ("failed", "stopped") and not a.get("weaknesses"):
        return f"{_when(a)} my self-review {'was stopped' if a['status'] == 'stopped' else 'failed'}, {you}: " \
               f"{_short(a.get('reason', 'no reason given'))}. I have no findings to give you, and nothing was changed."
    modules = [n.split("(")[1].rstrip(")").removesuffix(".py").replace("_", " ") for n in good if n.startswith(names.MODULE)]
    looked = (["my instructions"] if names.PROMPT in good else []) + (["my own log"] if names.LOG in good else []) + \
        ([f"{_count(len(modules), 'module')} ({_join(modules)})"] if modules else [])
    if looked:
        out.append(f"{_when(a)} I reviewed {_join(looked)}, {you}.")
    weak = a.get("weaknesses", [])
    where = [("my instructions", names.PROMPT), ("the log", names.LOG), ("my modules", names.MODULE)]
    split = [f"{n} in {label}" for label, agent in where if (n := sum(w["agent"].startswith(agent) for w in weak))]
    if not weak:
        out.append("I found no weaknesses worth your time, which I shall try not to be smug about.")
    else:
        out.append(f"I logged {_count(len(weak), 'weakness', 'weaknesses')}" + (f": {_join(split)}." if len(split) > 1 else
                   f", {'all' if len(weak) > 1 else 'found'} in {split[0].split(' in ', 1)[1]}." if split else "."))
        out += _named(a)
    failed = [x for x in agents if x["status"] == "failed"]
    if failed:
        out.append(f"{_count(len(failed), 'of the checks', 'of the checks')} couldn't finish{_why_unfinished(failed)}, so that isn't the whole picture.")
    out.append(pending_line())
    if a.get("blocked"):
        out.append(f"The Monitor blocked {_count(len(a['blocked']), 'of my own drafts', 'of my own drafts')}, quite rightly.")
    adv = _blind_spots(a)
    if adv:
        out.append(f"There {'is' if adv == 1 else 'are'} also {_count(adv, 'known blind spot')} in my safety checker. I may not "
                   "patch that myself; the details are on the Self-Review page.")
    waiting = store.list_manifests("pending")
    out.append(f"Nothing changes without your approval, {you}" +
               (f": press Approve on the dashboard, or say approve proposal {waiting[0]['id']}. "
                "I recommend you keep it that way." if waiting else ". I recommend you keep it that way."))
    if a.get("live_code_unchanged") is False:
        out.append("Some of my files were edited while I was reading them, though not by me.")
    return " ".join(x for x in out if x)


def pending_line() -> str:
    waiting = store.list_manifests("pending")
    if not waiting:
        return "No proposals are waiting for you."
    listed = [f"number {m['id']}, {m['risk_level']} risk, in {m['target_file'].removesuffix('.py').replace('_', ' ')}: "
              f"{_short(m['title'])}" for m in waiting[:3]]
    more = len(waiting) - 3
    return f"{_count(len(waiting), 'proposal is', 'proposals are')} waiting for you. {'. '.join(x[0].upper() + x[1:] for x in listed)}." \
        + (f" And {more} more on the page." if more > 0 else "")


def proposal_line(pid: int) -> str:
    m = store.find(pid)
    if not m:
        return f"There's no proposal {pid}, {_you()}."
    state = {"pending": "It's waiting for your approval.", "applied": "It's applied.", "rejected": "You rejected it.",
             "failed": "It failed its checks and was not kept.", "rolled_back": "It was applied, then rolled back.",
             "blocked": f"The Monitor blocked it: {'; '.join(m.get('reasons', []))}."}[m["status"]]
    return f"Proposal {pid}, {m['risk_level']} risk, in {m['target_file']}: {_short(m['title'])}. {m['summary']} " \
           f"{'The Monitor says: ' + m['monitor_notes'] + ' ' if m['status'] == 'pending' and m.get('monitor_notes') else ''}{state}"


# ---------------------------------------------------------------------------
# Once per audit: told at the first interaction after it finished
# ---------------------------------------------------------------------------
def _briefed_file():
    return store.base() / "briefed.json"


def unreported() -> bool:
    a = store.last_audit()
    if not a or time.time() - a.get("finished_ts", 0) > FRESH_SECONDS or store.run_status().get("running"):
        return False
    return (store.read_json(_briefed_file(), {}) or {}).get("audit") != a["id"]


def mark_reported() -> None:
    a = store.last_audit()
    if a:
        store.write_json(_briefed_file(), {"audit": a["id"], "t": time.time()})


def after_first_interaction() -> str:
    """The report if you haven't heard it yet, else ''. Only answers once per audit."""
    if not unreported():
        return ""
    a = store.last_audit() or {}
    if a.get("status") == "ok" and not a.get("weaknesses") and not store.list_manifests("pending"):
        mark_reported()  # nothing to tell: a minute of "I found nothing" after your command only gets in the way
        return ""
    text = audit_report()
    mark_reported()
    return "One more thing. " + text


def briefing_section() -> str:
    """For the morning briefing: the last audit if it's recent, or why there wasn't one."""
    a = store.last_audit()
    if a and time.time() - a.get("finished_ts", 0) < FRESH_SECONDS:
        text = audit_report()
        mark_reported()
        return text
    return _missed()

# ---------------------------------------------------------------------------
# Tools (registered in tools.py). There is deliberately no tool to approve, apply or roll back anything.
# ---------------------------------------------------------------------------
def self_review_report(proposal: int = 0) -> str:
    """What your last self-review (audit of your own code, instructions and log) really found, and which improvement
    proposals wait for the user's approval. Use for "what did you find overnight", "any improvements", "what's proposal 3".

    Args:
        proposal: A proposal number to explain just that one. 0 = the whole report.
    """
    try:
        pid = int(proposal or 0)
    except (TypeError, ValueError):
        pid = 0
    if pid:
        return proposal_line(pid)
    text = audit_report()
    mark_reported()
    return text


def start_self_review() -> str:
    """Start a self-review now: read-only, takes a few minutes, changes nothing. Use for "audit yourself", "run a self-review"."""
    import jarvisctl
    try:
        return jarvisctl.call("POST", "api/review", {"action": "run"}, timeout=15).get("message", "Started.")
    except Exception as exc:
        return f"I couldn't start it: the dashboard didn't answer ({exc})."
