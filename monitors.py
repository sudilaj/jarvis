"""Scheduled checks ("watches"): "tell me when the RTX 5090 drops below 1500 dollars", "let me know if Valorant
servers go down", "check the Arsenal score every hour".

- Saved in %LOCALAPPDATA%\\Jarvis\\monitors.json. A background thread looks every 5 minutes for checks that are due.
- One check = free web sources (DuckDuckGo + Google News, no AI) + ONE Gemini request that compares the new facts
  with the last ones and decides if the condition is met. Background allowance only, never more than
  MAX_CHECKS_PER_DAY in total. At least 1 hour between checks of the same watch.
- notify: "condition" (tell me once when it's true, then the watch ends), "change" (tell me whenever it changes),
  "always" (tell me every time). Announced by voice when you're not busy and on Telegram if linked.
- Watches end on their own after `days` (default 14).
"""
import json
import re
import threading
import time
import uuid
from datetime import datetime

import config

FILE = config.APPDATA_DIR / "monitors.json"
TICK = 300
MIN_HOURS = 1.0
MAX_CHECKS_PER_DAY = 24
_lock = threading.Lock()


def load() -> list[dict]:
    """[] only when there is no file yet. A file that can't be read RAISES: treating it as empty once meant the next
    save could write the empty list over every watch."""
    for attempt in range(3):
        try:
            return json.loads(FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(0.2)


def _save(items: list[dict]) -> None:
    import activity
    try:  # every removal goes in the log, and the previous list is kept beside the file
        old = load()
        gone = [w["what"] for w in old if w["id"] not in {x["id"] for x in items}]
        if gone:
            activity.write_json_atomic(FILE.with_suffix(".bak.json"), old)
            print(f"[monitors] removing {len(gone)} watch(es): {'; '.join(gone)[:300]}")
    except (OSError, ValueError) as exc:
        print(f"[monitors] couldn't read the old list before saving: {exc}")
    activity.write_json_atomic(FILE, items)


def _checks_today(items) -> int:
    today = datetime.now().date()
    return sum(1 for w in items for t in w.get("history", []) if datetime.fromtimestamp(t["t"]).date() == today)


def add(what: str, every_hours: float = 6, notify: str = "condition", days: float = 14, url: str = "",
        postcode: str = "") -> dict:
    what = (what or "").strip()
    if not what:
        return {"ok": False, "message": "Say what to watch."}
    every = max(MIN_HOURS, float(every_hours or 6))
    w = {"id": uuid.uuid4().hex[:8], "what": what[:300], "every_h": every, "notify": notify if notify in ("condition", "change", "always") else "condition",
         "created": time.time(), "until": time.time() + max(1, float(days or 14)) * 86400, "next": time.time() + 30,
         "fact": "", "history": [], "done": False}
    if url:  # a product page: read directly, every price/stock change is announced, the watch keeps going
        w.update(url=url, postcode=postcode, notify="change", reading=None)
    with _lock:
        items = load()
        items.append(w)
        _save(items)
    return {"ok": True, "message": f"Watching: {what}. I'll check every {every:g} hours.", "watch": w}


def remove(wid_or_text: str) -> dict:
    q = (wid_or_text or "").lower().strip()
    with _lock:
        items = load()
        left = [w for w in items if not (w["id"] == q or (q and q in w["what"].lower()))]
        if len(left) == len(items):
            return {"ok": False, "message": f"I'm not watching anything like '{wid_or_text}'."}
        _save(left)
    return {"ok": True, "message": f"Stopped {len(items) - len(left)} watch{'es' if len(items) - len(left) > 1 else ''}."}


def _gather(what: str) -> str:
    import web_search
    out = []
    for name, fn in (("Web", web_search._duckduckgo), ("News", web_search._google_news)):
        try:
            items = fn(re.sub(r"^(?:tell me |let me know )?(?:when|if|whether)\s+", "", what, flags=re.I))
            out.append(f"## {name}\n" + "\n".join(f"- {x}" for x in items[:8]))
        except Exception as exc:
            out.append(f"## {name}: unavailable ({type(exc).__name__})")
    return "\n".join(out)


def check_product(w: dict) -> dict:
    """A product-page watch: read the page itself (no AI). Any price or stock change is news."""
    import product_watch
    new = product_watch.read(w["url"], w.get("postcode", ""))
    news = product_watch.compare(w.get("reading"), new)
    w["reading"] = new
    fact = product_watch.describe(new)
    return {"fact": (("; ".join(news).capitalize() + ". Now: ") if news else "") + fact, "changed": bool(news),
            "met": bool(news)}


def check(w: dict) -> dict:
    """Run one check (1 Gemini request). Returns {"fact", "changed", "met"}."""
    if w.get("url"):
        return check_product(w)
    import cloud
    found = _gather(w["what"])
    d = cloud.ask_json(
        f"Now: {datetime.now():%d %B %Y %H:%M}. The user asked to watch: {w['what']}\n"
        f"Previous finding: {w.get('fact') or '(first check)'}\n\nFresh search results:\n{found}\n\n"
        'Reply JSON: {"fact": "the current state in one short sentence (with numbers/dates)", '
        '"changed": true/false (meaningfully different from the previous finding), '
        '"met": true/false (the user\'s condition is clearly true now, false if unclear)}', kind="monitors", temperature=0.1)
    return {"fact": str(d.get("fact", ""))[:300], "changed": bool(d.get("changed")), "met": bool(d.get("met"))}


def tick(now: float | None = None, checker=None) -> int:
    """Check whatever is due. Returns how many checks ran."""
    import announce
    now = now or time.time()
    ran = 0
    with _lock:
        items = load()
    for w in items:
        if w.get("done") or w["next"] > now:
            continue
        if now > w["until"]:
            w["done"] = True
            announce.say(f"I've stopped watching '{w['what']}': it ran for its full time.", speak=False)
            continue
        if _checks_today(items) >= MAX_CHECKS_PER_DAY:
            break
        try:
            r = (checker or check)(w)
        except Exception as exc:
            print(f"[monitors] check failed for {w['what']!r}: {exc}")
            w["next"] = now + 3600
            continue
        ran += 1
        first = not w["fact"]
        w["history"] = (w.get("history", []) + [{"t": now, **r}])[-30:]
        w["fact"], w["next"] = r["fact"] or w["fact"], now + w["every_h"] * 3600
        if w["notify"] == "condition" and r["met"]:
            w["done"] = True
            announce.say(f"Heads up, {config.USER_CALLSIGN}: {r['fact']} (you asked me to watch: {w['what']}).")
        elif w["notify"] == "change" and r["changed"] and not first:
            announce.say(f"Update on {w['what']}: {r['fact']}")
        elif w["notify"] == "always":
            announce.say(f"{w['what']}: {r['fact']}", speak=False)
    with _lock:  # merge: keep watches added or removed while checking
        current = {w["id"]: w for w in load()}
        _save([next((x for x in items if x["id"] == i), w) for i, w in current.items()])
    return ran


def _loop() -> None:
    time.sleep(60)
    while True:
        try:
            import turnctl
            import winutils
            if not turnctl.busy() and not winutils.is_foreground_fullscreen():
                tick()
        except Exception as exc:
            print(f"[monitors] {exc}")
        time.sleep(TICK)


def start_background() -> None:
    threading.Thread(target=_loop, daemon=True, name="monitors").start()


# ------------------------------------------------------------------ tools
def watch_for(what: str, every_hours: float = 6, notify: str = "condition", url: str = "", postcode: str = "") -> str:
    """Keep checking something on the web on a schedule and tell the user (voice + Telegram) when it matters.
    Use for "tell me when X", "let me know if X", "keep an eye on X", "check X every N hours".

    Args:
        what: The thing to watch, including the condition, e.g. "RTX 5090 price drops below $1500 in Your Country".
        every_hours: How often to check (at least 1 hour; default 6).
        notify: "condition" = tell me once when it's true (default), "change" = whenever it changes, "always" = every check.
        url: A product page link (e.g. Amazon) to read directly; then every price or stock change is announced.
        postcode: Delivery postcode for that shop's country (Amazon only shows offers for local postcodes).
    """
    return add(what, every_hours, notify, url=url, postcode=postcode)["message"]


def list_watches() -> str:
    """Say what Jarvis is currently watching (scheduled checks) and the latest finding for each."""
    items = [w for w in load() if not w.get("done")]
    if not items:
        return "I'm not watching anything at the moment."
    out = []
    for i, w in enumerate(items):
        r = w.get("reading")
        if r:  # product watch: short and speakable, no repeated title
            money = f"${r['price']:,.0f}" if r.get("price") else "no price showing"
            was = f", down from ${r['list_price']:,.0f}" if r.get("list_price") else ""
            ago = int((time.time() - (w["history"][-1]["t"] if w.get("history") else time.time())) / 60)
            when = f"{ago} minutes ago" if ago < 120 else f"{ago // 60} hours ago"
            out.append(f"{w['what'].split(' (')[0].split(' on ')[0]}: {money}{was}, {r['stock']} (checked {when}).")
        else:
            out.append(f"{w['what']}{': ' + w['fact'].rstrip('.') if w['fact'] else ''}.")
    return " ".join(out) if len(out) == 1 else " ".join(f"{i + 1}. {s}" for i, s in enumerate(out))


def stop_watch(what: str) -> str:
    """Stop a scheduled check. Use for "stop watching X", "cancel the X alert".

    Args:
        what: Words from the watch to stop, or "all".
    """
    if (what or "").lower().strip() == "all":
        n = len(load())
        _save([])
        return f"Stopped all {n} watches."
    return remove(what)["message"]
