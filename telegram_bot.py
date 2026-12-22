"""Telegram: text Jarvis from your phone.

- The bot token lives only in the Windows user environment variable TELEGRAM_BOT_TOKEN (never in a file).
- Only ONE private chat is obeyed: the one that sent the pairing code shown on the dashboard. Everything else is
  ignored. Pairing codes last 10 minutes and die after 5 wrong tries.
- Commands run like typed ones, but risky actions are asked about in the chat (yes/no), not assumed.
- Messages older than 2 minutes (sent while the PC was off or Jarvis was down) are skipped, never run late.
- Only outgoing HTTPS long-polling to api.telegram.org: no open ports, no web server. Idle cost: one waiting connection.
"""
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
import winreg

import activity
import config
import turnctl

API = "https://api.telegram.org"
STATE_FILE = config.APPDATA_DIR / "telegram.json"          # settings: written by the dashboard and on pairing
STATUS_FILE = config.APPDATA_DIR / "telegram_status.json"  # live status: written only by the bot thread
MAX_AGE = 120
PAIR_SECONDS = 600
ANSWER_SECONDS = 120
HELP = ("Text me any command, like you'd say it: \"open Valorant on account1\", \"turn the light blue\".\n"
        "/status - is the PC on and am I busy\n/stop - cancel what I'm doing\n/help - this message")

_status = {"running": False, "last_poll": 0.0, "error": "", "last_command": "", "last_t": 0.0}
_pending: dict = {}   # a yes/no question waiting for an answer from the chat
_busy = threading.Lock()


# ------------------------------------------------------------------ settings
def load() -> dict:
    try:
        s = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    s.setdefault("enabled", True)
    s.setdefault("chat_id", 0)
    s.setdefault("chat_name", "")
    s.setdefault("speak", False)
    return s


def _save(s: dict) -> None:
    activity.write_json_atomic(STATE_FILE, s)


def token() -> str:
    """Read fresh every time, so a token saved on the dashboard works without restarting anything."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, "TELEGRAM_BOT_TOKEN")[0]).strip()
    except OSError:
        import os
        return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def start_pairing() -> dict:
    s = load()
    s.update(pair_code=f"{secrets.randbelow(10**6):06d}", pair_until=time.time() + PAIR_SECONDS, pair_fails=0)
    _save(s)
    return {"ok": True, "code": s["pair_code"], "message": "Send the code to your bot within 10 minutes."}


def unpair() -> dict:
    s = load()
    s.update(chat_id=0, chat_name="", pair_code="", pair_until=0)
    _save(s)
    return {"ok": True, "message": "Unlinked. Jarvis ignores every Telegram chat until you pair again."}


def change_settings(enabled=None, speak=None) -> dict:
    s = load()
    if enabled is not None:
        s["enabled"] = bool(enabled)
    if speak is not None:
        s["speak"] = bool(speak)
    _save(s)
    return {"ok": True, "message": "Saved."}


def public_status() -> dict:
    s = load()
    try:
        st = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    pairing = bool(s.get("pair_code")) and s.get("pair_until", 0) > time.time()
    return {"token_set": bool(token()), "enabled": s["enabled"], "paired": bool(s["chat_id"]), "chat_name": s["chat_name"],
            "speak": s["speak"], "pairing": pairing, "code": s.get("pair_code", "") if pairing else "",
            "online": time.time() - st.get("last_poll", 0) < 90, "error": st.get("error", ""),
            "last_command": st.get("last_command", ""), "last_t": st.get("last_t", 0)}


# ------------------------------------------------------------------ Telegram API
def _call(method: str, net_timeout: float = 20, **params):
    tok = token()
    if not tok:
        raise RuntimeError("no bot token")
    req = urllib.request.Request(f"{API}/bot{tok}/{method}", data=json.dumps(params).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=net_timeout) as r:
        data = json.loads(r.read())
    if not data.get("ok"):
        raise RuntimeError(data.get("description", "Telegram error"))
    return data["result"]


def send(chat_id: int, text: str) -> None:
    text = (text or "(no reply)").strip()
    for i in range(0, min(len(text), 12000), 4000):
        try:
            _call("sendMessage", chat_id=chat_id, text=text[i:i + 4000])
        except Exception as exc:
            print(f"[telegram] couldn't send: {_safe(exc)}")
            return


def notify(text: str) -> bool:
    """Send a message Jarvis starts himself (report ready, a watch triggered) to the linked chat, if any."""
    s = load()
    if not (s["enabled"] and s["chat_id"] and token()):
        return False
    send(s["chat_id"], text)
    return True


def _safe(exc) -> str:
    """Error text without the bot token (it's part of every request URL)."""
    msg = str(exc)
    tok = token()
    return msg.replace(tok, "<token>") if tok else msg


# ------------------------------------------------------------------ yes / no in the chat
def _asker(chat_id: int):
    def ask(question: str) -> bool:
        ev = threading.Event()
        _pending.clear()
        _pending.update(event=ev, answer=None)
        send(chat_id, f"{question}\nReply yes or no.")
        end = time.time() + ANSWER_SECONDS
        while time.time() < end and not ev.is_set():
            turnctl.checkpoint()
            ev.wait(0.5)
        text = _pending.get("answer") or ""
        _pending.clear()
        turnctl.LAST_ANSWER["text"] = text
        answer = turnctl.parse_yes_no(text)
        print(f"[telegram] {question!r} -> {text!r}")
        if not ev.is_set():
            send(chat_id, "No answer, so I didn't do it.")
        return bool(answer)
    return ask


# ------------------------------------------------------------------ the loop
def _status_write() -> None:
    try:
        activity.write_json_atomic(STATUS_FILE, _status)
    except Exception:
        pass


def _run(chat_id: int, text: str, run_command) -> None:
    try:
        _status.update(last_command=text[:200], last_t=time.time())
        reply = run_command(text, _asker(chat_id), load()["speak"])
        send(chat_id, reply)
    except Exception as exc:
        send(chat_id, f"Something went wrong: {exc}")
    finally:
        _busy.release()


def _handle(msg: dict, run_command) -> None:
    chat, text = msg.get("chat") or {}, (msg.get("text") or "").strip()
    if chat.get("type") != "private" or not text:
        return
    if time.time() - msg.get("date", 0) > MAX_AGE:
        print("[telegram] skipped an old message")
        return
    s, cid = load(), chat["id"]
    if not s["chat_id"]:
        code = re.sub(r"\D", "", text)
        if s.get("pair_code") and s.get("pair_until", 0) > time.time():
            if code and secrets.compare_digest(code, s["pair_code"]):
                name = chat.get("username") or chat.get("first_name") or str(cid)
                s.update(chat_id=cid, chat_name=name, pair_code="", pair_until=0)
                _save(s)
                print(f"[telegram] paired with {name}")
                send(cid, "Linked. I'll only listen to this chat.\n\n" + HELP)
                return
            s["pair_fails"] = s.get("pair_fails", 0) + 1
            if s["pair_fails"] >= 5:
                s.update(pair_code="", pair_until=0)
                print("[telegram] pairing code cancelled after 5 wrong tries")
            _save(s)
        return  # unknown chats get no answer at all
    if cid != s["chat_id"]:
        print("[telegram] ignored a message from another chat")
        return
    if _pending.get("event") and not _pending["event"].is_set():
        _pending["answer"] = text
        _pending["event"].set()
        return
    low = text.lower()
    if low in ("/start", "/help"):
        return send(cid, HELP)
    if low == "/stop":
        turnctl.CANCEL.set()
        return send(cid, "Stopping." if turnctl.busy() else "I'm not doing anything right now.")
    if low == "/status":
        return send(cid, "PC is on. " + ("I'm busy with something." if turnctl.busy() else "I'm free."))
    if not _busy.acquire(blocking=False):
        return send(cid, "Still working on your last message. Send /stop to cancel it.")
    print(f"[telegram] command: {text!r}")
    threading.Thread(target=_run, args=(cid, text, run_command), daemon=True, name="telegram-cmd").start()


def _loop(run_command) -> None:
    offset, warned = None, ""
    _status["running"] = True
    while True:
        s = load()
        if not s["enabled"] or not token():
            _status.update(last_poll=time.time(), error="" if token() else "no token")
            _status_write()
            time.sleep(10)
            continue
        try:
            params = {"timeout": 50, "allowed_updates": ["message"]}
            if offset is not None:
                params["offset"] = offset
            updates = _call("getUpdates", net_timeout=65, **params)
            _status.update(last_poll=time.time(), error="")
            _status_write()
            warned = ""
            for u in updates:
                offset = u["update_id"] + 1
                if u.get("message"):
                    _handle(u["message"], run_command)
        except urllib.error.HTTPError as exc:
            err = "the bot token was rejected" if exc.code in (401, 404) else (
                f"Telegram is briefly unavailable ({exc.code}), retrying" if exc.code >= 500 else f"Telegram error {exc.code}")
            if exc.code == 409:
                err = "another program is using this bot"
            _status.update(error=err, last_poll=time.time())
            _status_write()
            if err != warned:
                print(f"[telegram] {err}")
                warned = err
            time.sleep(30)
        except Exception as exc:  # offline, timeout: try again quietly
            _status.update(error=f"can't reach Telegram ({_safe(exc)[:80]})")
            _status_write()
            time.sleep(15)


def start_background(run_command) -> None:
    """run_command(text, ask_yes_no, speak) -> reply. Started from jarvis.main."""
    threading.Thread(target=_loop, args=(run_command,), daemon=True, name="telegram").start()
