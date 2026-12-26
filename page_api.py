"""What the dashboard asks the running assistant to do: list messages, write a reply, send one, learn from a mistake.

The inbox lives in memory in this process, so the dashboard can't read it itself: it posts {"do": ..., ...} to /page on the
command port (same token as typed commands). Nothing here sends without a press of Send: `send` is only reached from that button.
"""
import re
import threading
import time

import config
import inbox
import turnctl

# replies that repeat what somebody else wrote never go into the weekly recap
_PRIVATE = re.compile(r"message|inbox|email|chat|read_|screen|whatsapp|discord|calendar|note|journal|recall|memory|file|quiz|connection|netflix|valorant", re.I)


def _waiting() -> dict:
    """{key: batch} of everything that came in and hasn't been dealt with, the ones you cut off with Esc included."""
    out: dict = {}
    with inbox._lock:
        for b, skipped in [(b, True) for b in inbox.HELD.values()] + [(b, False) for b in [*inbox.READY, *inbox._batch.values()]]:
            if b.get("ping") or b.get("many") or not b.get("texts"):
                continue
            k = inbox._key(b)
            if k in out:
                out[k]["texts"] = out[k]["texts"] + list(b["texts"])
                out[k]["missed"] += b.get("missed", 0)
                out[k]["t"] = max(out[k]["t"], b["t"])
            else:
                out[k] = {"app": b["app"], "person": b["person"], "chat": b.get("chat") or b["person"], "texts": list(b["texts"]), "t": b["t"],
                          "missed": b.get("missed", 0), "skipped": skipped, "stranger": bool(b.get("stranger"))}
    return out


def unread() -> int:
    return sum(len(b["texts"]) + b["missed"] for b in _waiting().values())


def waiting() -> list[dict]:
    """Who wrote, how much and when, for the HUD's radar. Never what they wrote."""
    return [{"person": b["person"][:24], "n": len(b["texts"]) + b["missed"], "t": b["t"]} for b in _waiting().values()][:8]


def _person(app: str, chat: str) -> str:
    import people
    p = people.by_app(app, chat)
    return p["name"] if p else inbox.spoken_name(chat)


def _threads() -> dict:
    import people
    out = {}
    for k, items in inbox._convos().items():
        app, chat = k.split(":", 1)
        out[k] = {"key": k, "app": app, "chat": chat, "person": _person(app, chat), "new": 0, "missed": 0, "skipped": False,
                  "items": [{"me": bool(x["me"]), "text": x["text"], "t": x["t"]} for x in items]}
    import redact
    for k, b in _waiting().items():
        th = out.setdefault(k, {"key": k, "app": b["app"], "chat": b["chat"], "person": b["person"], "new": 0, "missed": 0, "skipped": False, "items": []})
        known = [x for x in th["items"] if not x["me"]][-len(b["texts"]):]
        texts = [redact.clean(t)[:300] for t in b["texts"]]
        if [x["text"] for x in known] == texts:  # read out already, then cut off with Esc
            for x in known:
                x["new"] = True
        else:
            th["items"] += [{"me": False, "text": t, "t": b["t"], "new": True} for t in texts]
        th["new"], th["missed"], th["skipped"] = len(texts), b["missed"], b["skipped"]
    for m in turnctl.sent_messages(30):  # what you sent by voice belongs in the conversation too
        app, to, text = m.get("app"), str(m.get("to", "")), turnctl.unsigned(str(m.get("text", "")))
        if app not in ("whatsapp", "discord") or not text:
            continue
        if app == "discord":
            import discord_store
            real, saved = discord_store.resolve_contact(to)
            to = real if saved else to
        p = people.find(to)
        name = p[0]["name"] if p[0] and p[1] == "exact" else inbox.spoken_name(to)
        th = next((x for x in out.values() if x["app"] == app and x["person"].lower() == name.lower()), None)
        if th is None:
            chat = (p[0] or {}).get(app) or to
            th = out[f"{app}:{chat}"] = {"key": f"{app}:{chat}", "app": app, "chat": chat, "person": name, "new": 0, "missed": 0, "skipped": False, "items": []}
        if not any(x["me"] and x["text"][:200] == text[:200] and abs(x["t"] - m["t"]) < 300 for x in th["items"]):
            th["items"].append({"me": True, "text": text[:300], "t": m["t"]})
    for th in out.values():
        th["items"].sort(key=lambda x: x["t"])
        th["t"] = th["items"][-1]["t"] if th["items"] else 0
    return out


def messages() -> dict:
    import people
    th = sorted(_threads().values(), key=lambda x: (x["new"] > 0, x["t"]), reverse=True)
    with inbox._lock:
        groups = [{"name": inbox.spoken_name(g), "n": n} for g, n in sorted(inbox.GROUPS.items(), key=lambda x: -x[1])]
        ping = any(b.get("ping") for b in inbox.READY) or bool(inbox._mark.get("ping_missed"))
    who = [{"key": f"{app}:{p[app]}", "app": app, "person": p["name"]} for p in people.load() for app in ("whatsapp", "discord") if p.get(app)]
    return {"ok": True, "threads": th, "groups": groups, "ping": ping, "people": [w for w in who if w["key"] not in {t["key"] for t in th}],
            "reading": bool(getattr(config, "INBOX_ENABLED", True)) and not inbox._state().get("off")}


def _batch(key: str) -> dict | None:
    """The chat behind a key: only ones that wrote to you or that you saved, never a name typed into the page."""
    th = _threads().get(key)
    if th:
        return {"app": th["app"], "person": th["person"], "chat": th["chat"], "texts": [], "items": th["items"]}
    p = next((w for w in messages()["people"] if w["key"] == key), None)
    return {"app": p["app"], "person": p["person"], "chat": key.split(":", 1)[1], "texts": [], "items": []} if p else None


def seen(key: str) -> dict:
    """You opened this conversation on the page, so he doesn't read those messages out any more."""
    b = _waiting().get(key)
    if not b:
        return {"ok": True}
    import redact
    old = [x["text"] for x in inbox._convos().get(key, []) if not x["me"]][-len(b["texts"]):]
    if old != [redact.clean(t)[:300] for t in b["texts"]]:
        inbox._remember(b, b["texts"], me=False)
    with inbox._lock:
        for d in (inbox.HELD, inbox._batch):
            for k in [k for k, x in d.items() if x.get("texts") and inbox._key(x) == key]:
                d.pop(k)
        keep = [x for x in inbox.READY if x.get("ping") or x.get("many") or inbox._key(x) != key]
        inbox.READY.clear()
        inbox.READY.extend(keep)
    return {"ok": True}


def draft(key: str, avoid: list) -> dict:
    b = _batch(key)
    if not b:
        return {"ok": False, "message": "I don't know that conversation any more."}
    for x in reversed(b["items"]):  # everything since your last reply
        if x["me"]:
            break
        b["texts"].insert(0, x["text"])
    if not b["texts"]:
        return {"ok": False, "message": f"You wrote last, so there's nothing from {b['person']} to answer."}
    try:
        got = inbox.understand_messages(b, [str(a)[:200] for a in avoid or []][-5:])
    except Exception as exc:
        print(f"[page] no draft: {str(exc)[:120]}")
        return {"ok": False, "message": "I couldn't reach my brain for that. Try again in a moment."}
    if not got["reply"]:
        return {"ok": False, "gist": got["gist"], "message": "That one needs you: I'd be guessing about your plans or your day."}
    return {"ok": True, "reply": got["reply"], "gist": got["gist"]}


def send(key: str, text: str, drafted: str, lock) -> dict:
    """Only from the Send button. Words he wrote carry his sign-off, yours go out exactly as typed."""
    text = str(text or "").strip()[:2000]
    b = _batch(key)
    if not text or not b:
        return {"ok": False, "message": "Type a message first." if b else "I don't know that conversation any more."}
    if drafted and text == str(drafted).strip():
        text = turnctl.sign(text)
    if not lock.acquire(timeout=45):
        return {"ok": False, "message": "I'm in the middle of something. Try again in a moment. Nothing was sent."}
    try:
        turnctl.begin("typed")
        import guard
        guard.reset()
        turnctl.USER_SAID["text"] = text
        reply = inbox._send(b, text)
    except turnctl.Cancelled:
        return {"ok": False, "message": "Cancelled with Esc. Check the chat before you send it again."}
    finally:
        turnctl.end()
        try:
            import island
            island.set_state("idle")
        finally:
            lock.release()
    if reply.startswith("Sent"):
        seen(key)
    return {"ok": reply.startswith("Sent"), "message": reply}


# ---------------------------------------------------------------- "that was wrong"
def wrong(heard: str, ts: float, meant: str) -> dict:
    import coach
    import learning
    heard, meant = str(heard or "").strip(), str(meant or "").strip()[:300]
    if not heard:
        return {"ok": False, "message": "There's nothing to correct there."}
    with learning._lock:
        rows = [r for r in learning.load() if r.get("user") == heard and abs(r.get("ts", 0) - ts) < 30]
        if rows:
            best = min(rows, key=lambda r: abs(r["ts"] - ts))
            learning._relabel(best["id"], "bad", f"I meant: {meant}" if meant else "That was wrong.")
    if not meant:
        return {"ok": True, "learned": False, "message": "Noted. He won't copy that answer again."}
    why = coach.add_meaning(heard, meant)
    if why:
        return {"ok": True, "learned": False, "message": f"Noted as a mistake. {why}"}
    return {"ok": True, "learned": True, "message": f"Learned: \u201c{heard}\u201d now means \u201c{meant}\u201d."}


# ---------------------------------------------------------------- weekly recap
def funny(items: list) -> dict:
    """The user's best three lines of the week, picked by the AI from his own replies. One background request."""
    import cloud
    lines = [str(i.get("reply", ""))[:260] for i in items or [] if not any(_PRIVATE.search(t) for t in i.get("tools", []))][-60:]
    if len(lines) < 3:
        return {"ok": False, "message": "There isn't enough banter from this week yet."}
    try:
        r = cloud.ask_json("These are lines a witty voice assistant said this week. Pick the 3 funniest: dry, surprising, well timed. "
                           "Skip plain confirmations, facts, errors, and anything that repeats a private message.\n"
                           + "\n".join(f"{n}. {x}" for n, x in enumerate(lines)) + '\nAnswer as JSON: {"best": [number, number, number]}', kind="recap")
        best = [int(n) for n in r.get("best", []) if str(n).isdigit() and int(n) < len(lines)][:3]
    except Exception as exc:
        print(f"[page] recap: {str(exc)[:120]}")
        return {"ok": False, "message": "I couldn't reach my brain to pick them. Try again later."}
    return {"ok": bool(best), "best": [lines[n] for n in dict.fromkeys(best)], "message": "" if best else "Nothing funny enough this week."}


def ask_file(question: str, lock) -> dict:
    """A question typed under a file you dropped on the page."""
    import dropped
    if not lock.acquire(timeout=30):
        return {"ok": False, "message": "I'm in the middle of something. Try again in a moment."}
    try:
        turnctl.begin("typed")
        ans = dropped.ask_dropped_file(str(question or "")[:500])
        import redact
        return {"ok": True, "answer": redact.clean(ans)}
    except turnctl.Cancelled:
        return {"ok": False, "message": "Cancelled with Esc."}
    finally:
        turnctl.end()
        lock.release()


def handle(body: dict, lock: threading.Lock) -> dict:
    do = body.get("do")
    if do == "file":
        import dropped
        return dropped.take(str(body.get("path", "")))
    if do == "ask_file":
        return ask_file(body.get("question", ""), lock)
    if do == "messages":
        return messages()
    if do == "seen":
        return seen(str(body.get("key", "")))
    if do == "draft":
        return draft(str(body.get("key", "")), body.get("avoid") or [])
    if do == "send":
        return send(str(body.get("key", "")), body.get("text", ""), body.get("drafted", ""), lock)
    if do == "wrong":
        return wrong(body.get("heard", ""), float(body.get("ts") or 0), body.get("meant", ""))
    if do == "funny":
        return funny(body.get("items") or [])
    return {"ok": False, "message": "unknown request"}
