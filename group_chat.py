"""Keep Jarvis active in a group chat (WhatsApp 24/7 if you like): reply to new messages as they come in.

State lives in %LOCALAPPDATA%\\Jarvis\\group_chat.json and is re-read every tick, so the dashboard's switch
(or "stop talking in the group") takes effect within seconds without a restart.

Cheap: every TICK seconds it reads WhatsApp's text through UI Automation (no screenshot, no AI, no focus change).
Only when that text changed does it take a screenshot and ask Gemini to read and reply (chat_reply.reply_in_chat).
Game-friendly: never during a fullscreen app or a voice turn. With "only when I'm away" on (default), it waits
until you've left the keyboard/mouse for IDLE_SECONDS, because replying brings WhatsApp to the front for a moment.
Esc cancels a check that is running.
"""
import ctypes
import hashlib
import json
import re
import threading
import time

import config

STATE_FILE = config.APPDATA_DIR / "group_chat.json"
TICK = 10
IDLE_SECONDS = 45
DEFAULT = {"active": False, "app": "whatsapp", "chat": "", "every_sec": 30, "until": 0, "only_when_away": True,
           "reply_to_each": True, "last_check": 0, "last_result": "", "replies": 0, "started": 0, "fingerprint": ""}


def load() -> dict:
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    if "every_min" in raw and "every_sec" not in raw:  # state saved by the older version
        raw["every_sec"] = int(raw["every_min"]) * 60
    return {**DEFAULT, **raw}


def save(state: dict) -> dict:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)
    return state


def update(**changes) -> dict:
    return save({**load(), **changes})


def status_text(s: dict | None = None) -> str:
    s = s or load()
    if not s["active"]:
        return "Off."
    left = f" Stops in {max(1, int((s['until'] - time.time()) / 60))} min." if s["until"] else " Runs until you turn it off."
    away = " Replies only while you're away from the PC." if s["only_when_away"] else " Replies even while you use the PC."
    return f"On in '{s['chat']}' ({s['app']}), watching for new messages every {s['every_sec']} s.{left}{away}"


# ------------------------------------------------------------------ voice tools

def start_group_chat(chat: str = "", app: str = "whatsapp", every_seconds: int = 30, for_minutes: int = 0,
                     only_when_away: bool = True) -> str:
    """Keep Jarvis active in a group chat: watch it and reply as Jarvis whenever people send new messages.
    Use for "stay active in the group", "keep replying in <group>", "stay on WhatsApp 24/7".

    Args:
        chat: The group name, e.g. "Sample Friends". Leave EMPTY unless the user names it: the Discord chat on screen, else the last WhatsApp group.
        app: "whatsapp" or "discord".
        every_seconds: How often to look for new messages (20-1800).
        for_minutes: Stop automatically after this long (0 = until told to stop).
        only_when_away: True = only reply while the user isn't using the PC (WhatsApp pops to the front to reply).
    """
    s = load()
    chat, app = (chat or "").strip(), (app or "whatsapp").lower().strip()
    import chat_reply
    if app == "discord" or not chat and chat_reply.screen_app()[0] == "discord":  # never an old chat from the other app
        import discord_live
        return discord_live.start(chat)
    chat = chat or s.get("chat", "").strip()
    if not chat:
        return "Which group should I stay active in, Sir?"
    every = max(10, min(1800, int(every_seconds or 30)))
    until = time.time() + int(for_minutes) * 60 if for_minutes else 0
    s = update(active=True, chat=chat, app=app, every_sec=every, until=until,
               only_when_away=bool(only_when_away), last_check=0, replies=0, started=time.time(), last_result="",
               fingerprint="")
    return status_text(s) + " Turn it off on the dashboard's Apps page, or say 'stop talking in the group'."


def change_settings(chat: str | None = None, every_seconds: int | None = None, for_minutes: int | None = None,
                    only_when_away: bool | None = None) -> dict:
    """Dashboard: change settings while it's running (applies on the next tick, no restart)."""
    s, ch = load(), {}
    if chat is not None and chat.strip():
        ch["chat"] = chat.strip()
    if every_seconds is not None:
        ch["every_sec"] = max(10, min(1800, int(every_seconds or 30)))
    if for_minutes is not None:
        ch["until"] = time.time() + int(for_minutes) * 60 if int(for_minutes) > 0 else 0
    if only_when_away is not None:
        ch["only_when_away"] = bool(only_when_away)
    if "chat" in ch and ch["chat"] != s.get("chat"):
        ch["fingerprint"] = ""  # new group: look at it straight away
    return update(**ch)


def stop_group_chat() -> str:
    """Stop replying in the group chat (live replies in Discord, or the WhatsApp auto-reply). Use for "stop replying", "stop talking in the group",
    "go quiet", "turn off WhatsApp replies"."""
    import discord_live
    live = discord_live.running()
    if discord_live.stop():
        return f"I've stopped replying in {live['chat']}. I sent {live['replies']}."
    s = load()
    update(active=False)
    return f"Group replies are off. I sent {s['replies']} replies." if s["active"] else "Group replies were already off."


# ------------------------------------------------------------------ background loop

def _idle_seconds() -> float:
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0
    return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0


def fingerprint(app: str) -> str:
    """A hash of the app window's visible text (chat + chat-list previews), read without focusing it. '' = unreadable."""
    import agent
    hwnd = agent._target_window(app)
    if not hwnd:
        return ""
    try:
        els = agent._observe(hwnd)
    except Exception:
        return ""
    texts = [e["raw"] for e in els if e["type"] in ("Text", "ListItem")]
    return hashlib.md5("\n".join(texts).encode("utf-8", "ignore")).hexdigest() if len(texts) >= 3 else ""


def task_for(s: dict) -> str:  # kept for tests that pass their own run_task
    return f"read the '{s['chat']}' group and reply to new messages as Jarvis"


def check_once(run_task=None) -> str:
    """One check: read the group and reply to anything new."""
    import turnctl
    s = load()
    turnctl.begin("group")  # Esc cancels; stream=None so nothing waits for a spoken yes
    try:
        if run_task is None:
            from chat_reply import reply_exact
            result = str(reply_exact(s["chat"], s["app"], "", bool(s.get("reply_to_each", True))))
        else:
            result = str(run_task(task_for(s), s["app"]))
    except turnctl.Cancelled:
        result = "Cancelled with Esc."
    except Exception as exc:
        result = f"Error: {exc}"
    finally:
        turnctl.end()
    m = re.match(r"(?:Sent|Replied)\D*(\d*)", result)
    n = (int(m.group(1)) if m and m.group(1) else 1) if m else 0
    result = re.sub(r"\s*Tell the user.*$", "", result)
    s = load()
    update(last_check=time.time(), last_result=result[:300], replies=s["replies"] + n, fingerprint=fingerprint(s["app"]))
    print(f"[group] checked '{s['chat']}': {result[:160]}")
    return result


def _loop() -> None:
    import turnctl
    import winutils
    while True:
        time.sleep(TICK)
        try:
            s = load()
            if not s["active"]:
                continue
            if s["app"] == "discord":  # saved before Discord had live replies: it kept looking for a WhatsApp chat there
                update(active=False, app="whatsapp", last_result="Turned off: this was looking in Discord by mistake.")
                continue
            if s["until"] and time.time() > s["until"]:
                update(active=False, last_result="Stopped: time was up.")
                print("[group] time is up - group replies off")
                continue
            if time.time() - s["last_check"] < s["every_sec"]:
                continue
            if turnctl.busy() or winutils.is_foreground_fullscreen():
                continue
            if s["only_when_away"] and _idle_seconds() < IDLE_SECONDS:
                continue  # you're using the PC: replying would pull WhatsApp to the front
            fp = fingerprint(s["app"])
            if fp and fp == s.get("fingerprint"):
                update(last_check=time.time())  # nothing changed on screen: no screenshot, no AI call
                continue
            check_once()
        except Exception as exc:
            print(f"[group] loop error: {exc}")


def start_background() -> None:
    threading.Thread(target=_loop, daemon=True, name="group-chat").start()
