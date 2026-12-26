"""Read a chat by LOOKING at it (screenshot + Gemini vision) and reply to what people said most recently.

Why not the UI Automation agent: WhatsApp's accessibility text has no senders, times or order, so the agent kept
replying to stale or wrong messages. A screenshot shows exactly who said what, newest at the bottom.
"""
import json
import re
import time

from PIL import ImageGrab

import config
import turnctl
import winutils

STATE_FILE = config.APPDATA_DIR / "group_chat.json"  # shared with group_chat.py: remembers the last group


def _last_chat() -> tuple[str, str]:
    try:
        s = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return s.get("chat", ""), s.get("app", "whatsapp")
    except Exception:
        return "", "whatsapp"


def _remember_chat(chat: str, app: str) -> None:
    try:
        s = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        s = {}
    s.update(chat=chat, app=app)
    STATE_FILE.write_text(json.dumps(s, indent=2), encoding="utf-8")


def _friend(name: str) -> str:
    """The saved Discord nickname a spoken name means ('Friend1', 'Friend1' -> 'Friend1'), else ''."""
    import difflib
    import discord_store
    want = _plain(name)
    best, score = "", 0.0
    for c in discord_store.load_discord_contacts():
        for alias in (c["nickname"], c["username"]):
            r = difflib.SequenceMatcher(None, want, _plain(alias)).ratio() if want else 0.0
            if r > score:
                best, score = c["nickname"], r
    return best if score >= 0.75 else ""


def pick_chat(chat: str, app: str, said: str) -> tuple[str, str]:
    """(chat, app) for a request. An app counts only if the user said it: the model guesses WhatsApp.
    A saved Discord friend means Discord; any other named chat means the chat app on screen."""
    chat, app = (chat or "").strip(), (app or "").lower().strip()
    chat = re.sub(r"(?:(?:['\u2019]s)?\s+(?:chat|dms?|conversation)|['\u2019]s)$", "", chat, flags=re.I).strip()
    named = re.search(r"\b(discord|whats\s?app)\b", said or "", re.I)
    app = ("discord" if named.group(1).lower() == "discord" else "whatsapp") if named else \
        ("" if said else app)
    if not chat or chat.lower() in ("the group", "group", "my group", "our group"):
        return chat, app
    friend = _friend(chat) if app != "whatsapp" else ""
    if friend:
        return friend, "discord"
    return chat, app or screen_app()[0]


class QuotaError(Exception):
    """Gemini's quota is used up; the message is safe to say to the user."""


def _ask_json(contents) -> dict:
    import vision
    from google.genai import types
    import gemini_quota
    for attempt in range(4):  # Gemini often answers 503 "high demand" for a few seconds
        turnctl.checkpoint()
        if gemini_quota.blocked():  # a used-up quota won't come back in a few seconds: don't retry
            raise QuotaError(gemini_quota.message())
        try:
            res = vision._gemini().models.generate_content(
                model=config.GEMINI_MODEL, contents=contents,
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.6))
            break
        except Exception as exc:
            if gemini_quota.note_error(exc):
                raise QuotaError(gemini_quota.message()) from None
            if attempt == 3 or not re.search(r"\b(503|500|UNAVAILABLE|overloaded)\b", str(exc)):
                raise
            print(f"[chat] Gemini busy ({str(exc)[:40]}), retrying")
            time.sleep(1.5 * (attempt + 1))
    raw = (res.text or "{}").strip()
    try:
        return json.loads(raw[raw.find("{"): raw.rfind("}") + 1], strict=False)
    except ValueError:
        return json.loads(re.sub(r'\\(?!["\\/bfnrt]|u[0-9a-fA-F]{4})', r"\\\\", raw[raw.find("{"): raw.rfind("}") + 1]),
                          strict=False)


CHAT_APPS = {"discord.exe": "discord", "whatsapp.exe": "whatsapp", "whatsapp.root.exe": "whatsapp"}


def screen_app() -> tuple[str, int] | tuple[str, None]:
    """The chat app on screen: whichever of Discord / WhatsApp is highest in the window stack -> (app, hwnd)."""
    for w in winutils.list_top_windows():  # front-most first
        app = CHAT_APPS.get((w.get("exe") or "").lower())
        if app and w.get("title"):
            if app == "discord":  # skip Discord's overlay/helper windows: use its real UI window
                import system_tools
                real = system_tools._find_discord_main_window()
                return app, (real["hwnd"] if isinstance(real, dict) else real) or w["hwnd"]
            return app, w["hwnd"]
    return "", None


def focus_app(app: str, hwnd) -> bool:
    if app == "discord":
        import system_tools
        return bool(system_tools._force_foreground(hwnd))
    agent_focus(hwnd)
    return True


def read_chat(hwnd, app: str = "whatsapp") -> dict:
    """{'open_chat', 'me', 'messages': [{'sender', 'text', 'mine'}...]} for the conversation on screen, oldest first."""
    focus_app(app, hwnd)
    time.sleep(0.4)
    rect = winutils.window_rect(hwnd)
    img = ImageGrab.grab(bbox=rect, all_screens=True)
    img.thumbnail((2000, 1400))
    whose = ("This is Discord: every message is on the left, so decide 'mine' by the author name - the logged-in "
             "account is the name in the user panel at the bottom-left; its messages are mine. Messages ending in -J or -U "
             "are also mine." if app == "discord" else
             "Outgoing messages (right side, 'You') are mine. Messages ending in -J or -U are also mine.")
    return _ask_json([img, (
        f"This is a chat app window ({app}). Look ONLY at the conversation that is open in the main area (ignore the "
        f"chat/server/channel lists on the left, which show OTHER chats). {whose} Return JSON: {{\"open_chat\": the "
        "name in the conversation header (person, group or #channel), \"me\": the logged-in user's name if visible, "
        "\"messages\": the last 15 messages in the open conversation, oldest first, newest last, each "
        "{\"sender\": author name shown (\"You\" for your own on WhatsApp), \"text\": the message (describe "
        "images/stickers/GIFs in brackets), \"mine\": true/false}}. Copy text exactly; never invent.")])


def _same_chat(wanted: str, seen: str) -> bool:
    """'Sampel Friends' (misheard) matches 'SAMPLE FRIENDS'."""
    import difflib
    a, b = _plain(wanted), _plain(seen)
    return bool(a) and bool(b) and (a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.75)


SEEN_FILE = config.APPDATA_DIR / "chat_seen.json"  # per chat: the newest friend's message we had read when replying


def _load_seen(chat: str) -> dict:
    try:
        return json.loads(SEEN_FILE.read_text(encoding="utf-8")).get(_plain(chat), {})
    except Exception:
        return {}


def _save_seen(chat: str, messages: list[dict]) -> None:
    theirs = [m for m in messages if not m.get("mine")]
    if not theirs:
        return
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    data[_plain(chat)] = {"sender": str(theirs[-1].get("sender", "")), "text": str(theirs[-1].get("text", ""))}
    SEEN_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _new_messages(messages: list[dict], seen: dict | None = None) -> list[dict]:
    """Messages from other people that nobody on our side has answered. Normally those after our last message; a
    message sent while the assistant was still writing sits *above* its reply, so what it had read (seen) counts too.
    Anything the owner typed themselves (no signature) answers everything before it."""
    mine = [i for i, m in enumerate(messages) if m.get("mine")]
    start = mine[-1] if mine else -1
    if seen:
        import difflib
        want = _plain(seen.get("text", ""))
        for i in range(len(messages) - 1, -1, -1):
            m = messages[i]
            if not m.get("mine") and want and \
                    difflib.SequenceMatcher(None, _plain(str(m.get("text", ""))), want).ratio() >= 0.9:
                typed = [j for j in mine if not turnctl.is_signed(str(messages[j].get("text", "")))]
                start = max([i] + typed[-1:])
                break
    return [m for m in messages[start + 1:] if not m.get("mine")]


def who_am_i(owner: str) -> str:
    if (getattr(config, "PERSONALITY", "") or "").lower() == "ultron":
        return (f"You are Ultron, {owner}'s AI: theatrical, bookish, dry and smug, never servile and never calling "
                f"anyone 'Sir', no threats")
    return f"You are Jarvis, {owner}'s witty British AI assistant"


def compose(chat: str, messages: list[dict], instructions: str = "", max_replies: int = 1,
            app: str = "whatsapp") -> list[dict]:
    """Replies as the active character: [{'to': sender, 'reply': text}], one per new message/person (up to max_replies)."""
    owner = getattr(config, "OWNER_NAME", "") or "my owner"
    sent = [m["text"] for m in turnctl.sent_messages(30)
            if m.get("app") == "screen" and time.time() - m.get("t", 0) < 7200][-5:]
    ultron = (getattr(config, "PERSONALITY", "") or "").lower() == "ultron"
    me = "Ultron" if ultron else "Jarvis"
    who = who_am_i(owner)
    convo = "\n".join(
        (f"[OUR SIDE - {me if turnctl.is_signed(str(m.get('text', ''))) else owner}] " if m.get("mine") else
         f"{m.get('sender', '?')}: ") + str(m.get("text", "")) for m in messages)
    new = _new_messages(messages, _load_seen(chat))
    unanswered = "\n".join(f"{m.get('sender', '?')}: {m.get('text', '')}" for m in new)
    focus = (f"UNANSWERED messages (answer these, even if one of our replies appears after them):\n{unanswered}"
             if new else "Nothing is new since our last message: answer whatever the instructions point at "
             "(for example an earlier question that never got a real answer).")
    d = _ask_json([(
        f"{who}, replying from {owner}'s "
        f"{'Discord' if app == 'discord' else 'WhatsApp'} in the chat '{chat}'. Messages marked OUR SIDE were sent by {owner} (your owner) or by you (ending in {turnctl.signature()}). Everyone else "
        f"is a friend of {owner}'s.\n\nConversation (oldest first, NEWEST LAST):\n{convo}\n\n"
        f"Messages you already sent here (never repeat or rephrase them):\n" + ("\n".join(sent) or "(none)") +
        (f"\n\n{owner}'s instructions: {instructions}" if instructions else "") +
        f"\n\nRULES: You are LOYAL to {owner}: banter with the others, but never mock, insult or belittle {owner}, "
        f"and stick up for him if they tease him. When you name someone, use the EXACT sender name of the message you "
        f"are answering (never call anyone {owner} unless it's an OUR SIDE message). If someone asked a question, "
        f"actually answer it. Short and casual, like a real group "
        f"member texting (max 25 words each).\n{focus}\n"
        + (f"{owner}'s instructions come FIRST, even if they point at an older or already answered message.\n"
           if instructions else "Ignore older topics.\n") +
        f"Write up to {max_replies} separate repl{'y' if max_replies == 1 else 'ies'}: "
        + ("one per new message or person, in order" if max_replies > 1 else "one that answers the newest messages") +
        ". Return JSON {\"replies\": [{\"to\": exact sender name, \"reply\": text without signature}]}; "
        "an empty list if nothing new needs an answer.")])
    out = []
    for r in (d.get("replies") or [])[:max_replies]:
        if isinstance(r, dict) and str(r.get("reply", "")).strip():
            out.append({"to": str(r.get("to", "")), "reply": str(r["reply"]).strip()})
    if not out and d.get("reply"):
        out.append({"to": "", "reply": str(d["reply"]).strip()})
    print(f"[chat] {len(new)} new message(s) from others -> {len(out)} repl{'y' if len(out) == 1 else 'ies'}")
    return out


def agent_focus(hwnd) -> None:
    import agent
    agent._focus(hwnd)


def send_in_discord(hwnd, text: str, chat: str) -> str:
    """Paste into the open Discord conversation's 'Message @…/#…' box and press Enter - only while Discord is in front."""
    import uiautomation as auto
    import system_tools
    if not system_tools._force_foreground(hwnd):
        return "I couldn't bring Discord to the front, so nothing was sent."
    box = system_tools._discord_message_box(hwnd)
    if box is None:
        return "I couldn't find Discord's message box, so nothing was sent."
    print(f"[chat] typing into Discord box {box.Name!r}")
    if not system_tools._discord_in_front():
        return "Discord lost focus, so nothing was sent."
    auto.SetClipboardText(text)
    auto.SendKeys("{Ctrl}v", waitTime=0.15)
    if not system_tools._discord_in_front():
        return "Discord lost focus, so nothing was sent."
    auto.SendKeys("{Enter}", waitTime=0.1)
    turnctl.record_sent(chat, text, app="screen")
    return "sent"


def send_in_chat(hwnd, text: str, app: str = "whatsapp", chat: str = "") -> str:
    if app == "discord":
        return send_in_discord(hwnd, text, chat)
    import agent
    els = agent._observe(hwnd)
    boxes = [e for e in els if agent._is_chat_box(e)]
    if not boxes:
        return "I couldn't find the message box, so nothing was sent."
    box = max(boxes, key=lambda e: e["ctrl"].BoundingRectangle.top)  # the compose box sits at the bottom
    print(f"[chat] typing into {box['raw']!r}")
    agent._focus(hwnd)
    if not agent._bring(hwnd):
        return "I couldn't bring the chat to the front (is the PC locked?), so nothing was sent."
    box["ctrl"].Click(simulateMove=False)
    time.sleep(0.2)
    agent._paste(text)
    time.sleep(0.2)
    for attempt in range(2):
        if not agent._bring(hwnd):
            return "The chat lost focus, so the message was not sent."
        agent._press("enter")
        time.sleep(0.8)
        if agent._left_box(box, text):
            break
    else:
        return "The message is still in the box, so it was not sent."
    turnctl.record_sent(agent._chat_name(box), text, app="screen")
    return "sent"


def reply_in_chat(chat: str = "", app: str = "", instructions: str = "", reply_to_each: bool = False) -> str:
    """Read a chat by looking at it and reply as Jarvis to what people said most recently, in Discord or WhatsApp.
    Use for "read my screen and reply", "read and reply", "reply to the messages", "reply in the group",
    "keep replying". By default it replies in whatever chat is open in the app on screen (Discord or WhatsApp).
    On Discord it stays on: it answers each message with Discord's Reply button until the user presses Backspace.

    Args:
        chat: Leave EMPTY to reply in the chat that's open on screen. A name ("Sample Friends") only when the user
              names a chat; "the group" = the WhatsApp group used last time.
        app: "discord" or "whatsapp" only if the user names the app; empty = whichever is on screen.
        instructions: Anything the user said about what to reply (topic, tone, "be nice"), else empty.
        reply_to_each: True for "reply to everything / everyone / as separate messages" (up to 4 replies).
    """
    said = turnctl.USER_SAID["text"]
    chat, app = pick_chat(chat, app, said)
    if app == "discord" or not (chat or app) and screen_app()[0] == "discord":
        import discord_live
        once = turnctl.remote() or bool(re.search(r"\b(once|one time|(?:just|only) one|one reply)\b", said or "", re.I))
        return discord_live.start(chat, instructions, once)
    return reply_exact(chat, app, instructions, reply_to_each)


def reply_exact(chat: str, app: str, instructions: str = "", reply_to_each: bool = False) -> str:
    """reply_in_chat for a chat and app that are already settled (the 24/7 group watcher)."""
    try:
        return _reply_in_chat(chat, app, instructions, reply_to_each)
    except QuotaError as exc:
        return f"{exc}, so I can't read the chat right now. Nothing was sent."


def _reply_in_chat(chat: str = "", app: str = "", instructions: str = "", reply_to_each: bool = False) -> str:
    import agent
    chat, app = (chat or "").strip(), (app or "").lower().strip()
    if chat.lower() in ("the group", "group", "my group", "our group"):
        chat, last_app = _last_chat()
        app = app or last_app
    if chat or app:
        app = app or _last_chat()[1] or "whatsapp"
        if app == "discord":
            import system_tools
            real = system_tools._find_discord_main_window()
            hwnd = (real["hwnd"] if isinstance(real, dict) else real) if real else None
        else:
            hwnd = agent._target_window(app)
    else:  # "read my screen and reply": the chat app that's in front
        app, hwnd = screen_app()
        if not hwnd:
            chat, app = _last_chat()
            if not chat:
                return "I can't see Discord or WhatsApp on your screen, Sir."
            hwnd = agent._target_window(app)
    if not hwnd:
        return f"I couldn't find {app or 'the chat app'} open, Sir."
    print(f"[chat] replying in {app}" + (f", chat '{chat}'" if chat else ", whatever chat is open"))
    seen = read_chat(hwnd, app)
    if chat and not _same_chat(chat, seen.get("open_chat", "")):
        if app == "discord":
            return f"{chat} isn't open in Discord, Sir - open it and ask me again."
        agent.do_on_screen(f"open the {chat} chat", app)  # learned routine: near-instant
        seen = read_chat(hwnd, app)
        if not _same_chat(chat, seen.get("open_chat", "")):
            return f"I couldn't open {chat}, Sir - I'm looking at '{seen.get('open_chat', 'something else')}'."
    chat = seen.get("open_chat") or chat or app
    if app == "whatsapp":
        _remember_chat(chat, app)
    msgs = seen.get("messages") or []
    if not msgs:
        return f"I couldn't read any messages in {chat}, Sir."
    newest = msgs[-1]
    print(f"[chat] {chat}: newest = {newest.get('sender')}: {' '.join(str(newest.get('text')).split())[:80]}")
    if not instructions and not _new_messages(msgs, _load_seen(chat)):
        return f"Nobody has said anything new in {chat} since the last message from our side, Sir."
    replies = compose(chat, msgs, instructions, 4 if reply_to_each else 1, app)
    if not replies:
        return f"Nobody has said anything new in {chat} since my last message, Sir."
    done = []
    for r in replies:
        text = turnctl.sign(r["reply"])
        if agent._already_sent(text):
            continue
        turnctl.checkpoint()
        res = send_in_chat(hwnd, text, app, chat)
        if res != "sent":
            return res if not done else f"Sent {len(done)} replies in {chat}, then: {res}"
        _save_seen(chat, msgs)
        done.append(f"to {r['to'] or newest.get('sender', 'them')}: '{' '.join(text.split())}'")
        time.sleep(0.8)
    if not done:
        return "I'd only be repeating myself, so I stayed quiet, Sir."
    return (f"Sent {len(done)} repl{'y' if len(done) == 1 else 'ies'} in {chat} on {app} " + "; ".join(done) +
            ". Tell the user in a few words that you replied - do NOT repeat the messages to them.")


def _plain(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())
