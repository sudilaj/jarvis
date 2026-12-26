"""On-screen agent: look -> act -> check inside any app, using Windows UI Automation + Gemini (Ollama as backup).

- Sees a window like a screen reader (real names of buttons, servers, DMs, tabs), picks ONE action per step,
  then looks again to check what changed.
- Every finished task is saved as a routine with blanks ("go to the {0} server on discord"). A matching request
  later replays the steps with no AI at all; if the app changed, the AI takes over and re-learns it.
- Actions that errored or changed nothing are remembered per app ("didn't work before") for 30 days.
- Pressing Enter in a chat box asks "Send '...'?" first. Never types into password boxes.
"""
import difflib
import hashlib
import json
import re
import time

import config
import turnctl
import winutils

ROUTINES_FILE = config.APPDATA_DIR / "routines.json"
LESSONS_FILE = config.APPDATA_DIR / "agent_lessons.json"
MAX_STEPS, MAX_SECONDS, MAX_ROUTINES, MAX_ROUTINE_STEPS = 15, 150, 150, 12
OWN_EXES = {"python.exe", "pythonw.exe"}
_PREFIX = re.compile(r"^(?:\d+\s+mentions?,\s*|unread,\s*|\(\d+\)\s*)", re.I)
APP_TIPS = ("Discord: Ctrl+K opens the quick switcher (type a server, channel or friend name, then Enter). "
            "Spotify: Ctrl+L focuses search. Chrome/Edge: Ctrl+L address bar, Ctrl+T new tab. Slack: Ctrl+K. "
            "VS Code: Ctrl+P go to file, Ctrl+Shift+P commands.")


# ---------------------------------------------------------------- windows

def _exe(hwnd) -> str:
    return winutils.process_exe(winutils.window_pid(hwnd))


def _find_window(app: str):
    """Largest visible window whose exe or title matches app."""
    a = app.lower().replace(" ", "")
    best, area = None, 0
    for w in winutils.list_top_windows():
        if w["exe"] in OWN_EXES:
            continue
        if a and a not in w["exe"].replace(" ", "") and a not in w["title"].lower().replace(" ", ""):
            continue
        r = winutils.window_rect(w["hwnd"])
        if r and (r[2] - r[0]) * (r[3] - r[1]) > area:
            best, area = w["hwnd"], (r[2] - r[0]) * (r[3] - r[1])
    return best


def _target_window(app: str):
    if app:
        hwnd = _find_window(app)
        if not hwnd:
            from system_tools import open_app
            open_app(app)
            for _ in range(40):
                turnctl.checkpoint()
                time.sleep(0.25)
                hwnd = _find_window(app)
                if hwnd:
                    time.sleep(1.5)
                    break
        if hwnd:
            _focus(hwnd)
        return hwnd
    fg = winutils.user32.GetForegroundWindow()
    if fg and _exe(fg) not in OWN_EXES:
        return fg
    wins = [w for w in winutils.list_top_windows() if w["exe"] not in OWN_EXES]
    return wins[0]["hwnd"] if wins else None


def _focus(hwnd) -> None:
    try:
        winutils.focus_window(hwnd)
    except Exception:
        pass
    time.sleep(0.25)


_SEND_TASK = re.compile(r"\b(send|text|message|say|saying|tell)\b.*\b(saying|say|message|to)\b", re.I)


def _bring(hwnd) -> bool:
    """Bring the window to the front and confirm it really is in front. Commands from Telegram arrive while the user
    is away; Windows may refuse to switch windows (or the PC is locked), and keys would then go nowhere."""
    try:
        import system_tools
        return bool(system_tools._force_foreground(hwnd))
    except Exception as exc:
        print(f"[agent] couldn't bring the window forward: {exc}")
        return False


def _box_text(el):
    """What a text box holds right now, or None when the app doesn't expose it."""
    try:
        return el["ctrl"].GetValuePattern().Value or ""
    except Exception:
        return None


def _left_box(el, text: str) -> bool:
    """True once the message is no longer sitting in the box (or the box can't be read)."""
    if not el:
        return True
    now = _box_text(el)
    want = re.sub(r"\s+", " ", text).strip().lower()
    return now is None or not want or want[:40] not in re.sub(r"\s+", " ", now).lower()


# ---------------------------------------------------------------- seeing

_INTERACTIVE = {"ButtonControl", "EditControl", "ListItemControl", "TreeItemControl", "TabItemControl", "MenuItemControl",
                "HyperlinkControl", "CheckBoxControl", "ComboBoxControl", "RadioButtonControl", "SplitButtonControl",
                "DocumentControl"}


def _observe(hwnd) -> list[dict]:
    import uiautomation as auto
    out, seen, texts, side_texts = [], set(), 0, 0
    r = winutils.window_rect(hwnd)
    if not r:
        return out
    left, top, right, bottom = r
    for attempt in range(2):
        root = auto.ControlFromHandle(hwnd)
        deadline = time.time() + 2.5
        for ctrl, _depth in auto.WalkControl(root, maxDepth=40):
            if time.time() > deadline or len(out) >= 220:
                break
            try:
                ctype = ctrl.ControlTypeName
                name = (ctrl.Name or "").strip()
                if ctype not in _INTERACTIVE and ctype != "TextControl":
                    continue
                if not name and ctype not in ("EditControl", "DocumentControl"):
                    continue
                b = ctrl.BoundingRectangle
                if b.width() <= 0 or b.height() <= 0 or b.right < left or b.left > right or b.bottom < top or b.top > bottom:
                    continue
                # left third of the window = chat/channel list (previews of OTHER chats), not the open conversation
                side = (b.left + b.right) / 2 < left + (right - left) * 0.36 and b.width() < (right - left) * 0.5
                if ctype == "TextControl":
                    if len(name) < 2 or (side and side_texts >= 15) or (not side and texts >= 150):
                        continue
                    if side:
                        side_texts += 1
                    else:
                        texts += 1
                key = (ctype, name, b.left // 20, b.top // 20)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"type": ctype.replace("Control", ""), "name": _PREFIX.sub("", name)[:90], "raw": name, "side": side,
                            "ctrl": ctrl, "password": bool(getattr(ctrl, "IsPassword", False))})
            except Exception:
                continue
        if len(out) >= 8 or attempt:
            break
        # Electron/Chromium apps build their accessibility tree only once someone asks: knock and look again.
        try:
            winutils.user32.SendMessageTimeoutW(hwnd, 0x003D, 0, -4, 0x0002, 300, None)
        except Exception:
            pass
        time.sleep(0.6)
        out, seen, texts, side_texts = [], set(), 0, 0
    # chats list oldest first: keep only the NEWEST 45 texts of the main area, so replies answer what was said last
    main = [e for e in out if e["type"] == "Text" and not e["side"]]
    if len(main) > 45:
        old = {id(e) for e in main[:-45]}
        out = [e for e in out if id(e) not in old]
    for i, e in enumerate(out):
        e["i"] = i + 1
    return out


def _chat_name(el) -> str:
    """'Type a message to group SAMPLE FRIENDS' -> 'SAMPLE FRIENDS'."""
    raw = (el or {}).get("raw", "")
    return re.sub(r"^(?:type|write|send)\s+a\s+message(?:\s+(?:to|in))?\s+(?:group\s+|#)?", "", raw, flags=re.I).strip() or raw


def _already_sent(text: str) -> bool:
    """True when this exact message (ignoring case, punctuation and the signature) went out in the last 2 hours."""
    p = turnctl._plain(turnctl.unsigned(text))
    return bool(p) and any(turnctl._plain(turnctl.unsigned(m.get("text", ""))) == p
                           for m in turnctl.sent_messages(30) if time.time() - m.get("t", 0) < 7200)


def _recent_chat_sends(limit: int = 4) -> str:
    items = [m for m in turnctl.sent_messages(30) if m.get("app") == "screen" and time.time() - m.get("t", 0) < 7200]
    return "\n".join(f"- to {m['to']}: {' '.join(m['text'].split())[:120]}" for m in items[-limit:])


def _screen_hash(hwnd, els) -> str:
    return hashlib.md5((winutils.window_title(hwnd) + "|".join(e["name"] for e in els)).encode()).hexdigest()


# ---------------------------------------------------------------- acting

_KEYNAMES = {"ctrl": "{Ctrl}", "control": "{Ctrl}", "shift": "{Shift}", "alt": "{Alt}", "win": "{Win}", "enter": "{Enter}",
             "return": "{Enter}", "esc": "{Esc}", "escape": "{Esc}", "tab": "{Tab}", "backspace": "{Back}",
             "delete": "{Del}", "del": "{Del}", "up": "{Up}", "down": "{Down}", "left": "{Left}", "right": "{Right}",
             "home": "{Home}", "end": "{End}", "pageup": "{PageUp}", "pagedown": "{PageDown}", "space": " "}


def _keys(spec: str) -> str:
    out = ""
    for part in re.split(r"\s*\+\s*", spec.strip().lower()):
        if part in _KEYNAMES:
            out += _KEYNAMES[part]
        elif re.fullmatch(r"f\d{1,2}", part):
            out += "{" + part.upper() + "}"
        elif len(part) == 1:
            out += part
        else:
            raise ValueError(f"unknown key {part!r}")
    return out


def _press(spec: str) -> None:
    import uiautomation as auto
    keys = _keys(spec)
    if "{Back}" in keys:
        turnctl.OWN_BACK["t"] = time.time()
    if "{Esc}" in keys:
        with turnctl.own_esc():
            auto.SendKeys(keys, interval=0.02, waitTime=0.05)
    else:
        auto.SendKeys(keys, interval=0.02, waitTime=0.05)


def _paste(text: str) -> None:
    import uiautomation as auto
    old = None
    try:
        old = auto.GetClipboardText()
    except Exception:
        pass
    auto.SetClipboardText(text)
    _press("ctrl+v")
    time.sleep(0.15)
    if old is not None:
        try:
            auto.SetClipboardText(old)
        except Exception:
            pass


def _is_chat_box(el) -> bool:
    # never the search box ("Search or start a new chat") or anything in the left chat list
    return bool(el) and el["type"] in ("Edit", "Document") and not el.get("side") \
        and not re.search(r"\b(search|find|filter|start a new)\b", el["raw"], re.I) \
        and bool(re.search(r"\b(message|reply|chat|type a)\b", el["raw"], re.I))


_RISKY = re.compile(r"\b(delete|remove|erase|format|reset|uninstall|leave|ban|kick|block|report|unsubscribe|unfriend|"
                    r"log ?out|sign ?out|close account|deactivate|join call|start call|call|post|publish|submit)\b", re.I)
_MONEY = re.compile(r"\b(buy|pay|purchase|checkout|check out|place (?:your )?order|order now|subscribe|donate|bid|transfer)\b", re.I)


def expected_person(task: str) -> str:
    """Who a "send a message to X" task is for, or ''."""
    m = re.search(r"\b(?:send|text|message|dm|write|reply)\b.*?\bto\s+(?:group\s+)?(?P<w>.+?)"
                  r"(?=\s+(?:on|in|via|saying|says|that|and)\b|[,:.]|$)", task or "", re.I) or \
        re.search(r"\b(?:text|message|dm|tell)\s+(?P<w>(?!a\b|the\b|him\b|her\b|them\b).+?)"
                  r"(?=\s+(?:on|in|via|saying|says|that)\b|[,:.]|$)", task or "", re.I)
    who = (m.group("w").strip(" '\"") if m else "")
    return "" if who.lower() in ("him", "her", "them", "the group", "everyone", "it", "this", "chat", "the chat") else who


def wrong_chat(el, task: str) -> str:
    """The name of the chat this box belongs to when it clearly isn't the person in the task, else ''."""
    want = turnctl._plain(expected_person(task))
    seen = _chat_name(el)
    have = turnctl._plain(re.sub(r"^message\s+[@#]?", "", seen, flags=re.I))
    if not want or not have or have in ("message", "type a message", "reply", "write a message", "send a message"):
        return ""
    if want in have or have in want or difflib.SequenceMatcher(None, want, have).ratio() >= 0.75:
        return ""
    try:  # "friend1" may be saved under another name in this app
        import people
        if people.same(want, have):
            return ""
    except Exception:
        pass
    return seen


class _Run:
    def __init__(self, task, hwnd):
        self.task, self.hwnd, self.history, self.steps = task, hwnd, [], []
        self.typed_into = None   # element of the last type action
        self.typed_text = ""
        self.sent = False
        self.asked_user = False

    def act(self, action: str, el: dict | None, text: str) -> str:
        """Do one action. Returns a short result string."""
        turnctl.checkpoint()
        import uiautomation as auto
        if action not in ("wait", "scroll", "open_app") and winutils.own_dashboard(self.hwnd):
            return "refused: this is your own dashboard, only the user presses buttons here. give_up and say so"
        if action in ("click", "double_click", "right_click"):
            if not el:
                return "no such element"
            why = self._may_click(el)
            if why:
                return why
            _focus(self.hwnd)
            c = el["ctrl"]
            {"click": c.Click, "double_click": c.DoubleClick, "right_click": c.RightClick}[action](simulateMove=False)
            if action == "click" and self.typed_text and re.fullmatch(r"\s*send\b.*", el["raw"], re.I) \
                    and _is_chat_box(getattr(self, "_typed_el", None)):
                self.sent = True  # the Send button: remember it, so the same text is never sent twice
                turnctl.record_sent(_chat_name(self._typed_el), self.typed_text, app="screen")
            return f"{action} {el['name']!r}"
        if action == "type":
            if el and el.get("password"):
                return "refused: never types into password boxes"
            if _is_chat_box(el) and _already_sent(text) and not turnctl.user_dictated(text):
                return ("refused: you already sent exactly this message. Look at the NEWEST messages below your last signed message "
                        "message and reply to those with different words, or finish with done if nobody wrote anything new")
            _focus(self.hwnd)
            if _is_chat_box(el) and not _bring(self.hwnd):
                return ("error: couldn't bring the app to the front (the PC may be locked or another app took focus), "
                        "so nothing was typed. give_up and say the message was NOT sent")
            if el:
                el["ctrl"].Click(simulateMove=False)
                time.sleep(0.2)
                if re.search(r"search|find|filter|address|url|go to", el["raw"], re.I):
                    _press("ctrl+a")
            if self.typed_text == text and self.typed_into == (el or {}).get("raw"):
                return "already typed that; do not type it again"
            _paste(text)
            box = (el or {}).get("ctrl")
            if box is not None and el["type"] == "Edit" and _box_text(el) is not None \
                    and " ".join(text.split())[:40].lower() not in " ".join((_box_text(el) or "").split()).lower():
                try:  # it didn't land: click into the box once more and try again
                    box.SetFocus()
                    time.sleep(0.15)
                    _paste(text)
                except Exception:
                    pass
                if " ".join(text.split())[:40].lower() not in " ".join((_box_text(el) or "").split()).lower():
                    return "error: the text didn't land in that box. Click the box first, or pick another one"
            self.typed_into, self.typed_text = (el or {}).get("raw"), text
            self._typed_el = el
            return f"typed {text!r}"
        if action == "press":
            spec = (text or "").strip().lower()
            if not spec:
                return "no keys given"
            if re.search(r"alt\s*\+\s*f4", spec):
                return "refused: closing windows needs the user"
            if spec in ("enter", "return") and self.typed_text and _is_chat_box(getattr(self, "_typed_el", None) or self._focused()):
                if self.sent:
                    return "refused: the message was already sent; finish with done"
                other = wrong_chat(getattr(self, "_typed_el", None), self.task)
                if other:
                    _press("ctrl+a")
                    _press("backspace")
                    self.typed_text = ""
                    return (f"refused: that box belongs to {other!r}, not {expected_person(self.task)!r}. "
                            "The text was erased; open the right chat first")
                told = turnctl.user_dictated(self.typed_text) or \
                    self.typed_text.strip().lower() == turnctl.PREAPPROVED["text"].strip().lower()
                if not told and not turnctl.ask_yes_no(
                        f"Send '{self.typed_text}' to {_chat_name(getattr(self, '_typed_el', None)) or 'this chat'}?"):
                    _press("ctrl+a")
                    _press("backspace")
                    self.asked_user = True
                    return "user said no; text erased. Finish with done."
                box = getattr(self, "_typed_el", None)
                for attempt in range(2):
                    if not _bring(self.hwnd):
                        return ("error: couldn't bring the app to the front, so the message was NOT sent. "
                                "give_up and say so")
                    _press("enter")
                    time.sleep(0.8)
                    if _left_box(box, self.typed_text):
                        break
                    print(f"[agent] message still in the box after Enter (try {attempt + 1})")
                else:
                    return "error: the message is still in the box, so it was NOT sent. give_up and say so"
                self.sent = True
                turnctl.record_sent(_chat_name(getattr(self, "_typed_el", None)), self.typed_text, app="screen")
                return "sent"
            _focus(self.hwnd)
            _press(spec)
            return f"pressed {spec}"
        if action == "scroll":
            r = winutils.window_rect(self.hwnd)
            if r:
                winutils.set_cursor((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)
            winutils.wheel("up" if "up" in (text or "").lower() else "down", 5)
            return f"scrolled {text or 'down'}"
        if action == "wait":
            time.sleep(1.5)
            return "waited"
        if action == "read_top":  # open the best search result and really read it before claiming it was found
            if not el:
                return "no such element"
            why = self._may_click(el)
            if why:
                return why
            _focus(self.hwnd)
            el["ctrl"].Click(simulateMove=False)
            after = _settled(self.hwnd)
            body = " ".join(e["name"] for e in after if e["type"] == "Text" and not e["side"])[-900:]
            self.read = body or el["name"]
            return f"opened it; it says: {self.read}"
        if action == "open_app":
            from system_tools import open_app
            res = open_app(text)
            time.sleep(1.5)
            h = _find_window(text)
            if h:
                self.hwnd = h
                _focus(h)
            return res
        return f"unknown action {action}"

    def _may_click(self, el) -> str:
        """'' = go ahead. Risky buttons are asked about here in code, whatever the model decided."""
        name = el["raw"]
        if el["type"] in ("Edit", "Document") or len(name) > 60:
            return ""  # a text box or a long message/title that happens to contain the word
        if re.fullmatch(r"\s*send\b.*", name, re.I) and self.typed_text and _is_chat_box(getattr(self, "_typed_el", None)):
            other = wrong_chat(self._typed_el, self.task)
            if other:
                return f"refused: that box belongs to {other!r}, not {expected_person(self.task)!r}. Erase the text and open the right chat"
            if self.sent:
                return "refused: the message was already sent; finish with done"
            told = turnctl.user_dictated(self.typed_text) or \
                self.typed_text.strip().lower() == turnctl.PREAPPROVED["text"].strip().lower()
            if not told and not turnctl.ask_yes_no(f"Send '{self.typed_text}' to {_chat_name(self._typed_el)}?"):
                self.asked_user = True
                return "user said no. Finish with done."
            return ""
        money, risky = _MONEY.search(name), _RISKY.search(name)
        if not money and not risky:
            return ""
        if risky and not money and re.search(rf"\b{re.escape(risky.group(1))}\b", self.task, re.I):
            return ""  # exactly what was asked for
        if not turnctl.can_ask():
            return f"refused: {name!r} needs the user's yes and they can't be asked right now. give_up and say so"
        self.asked_user = True
        if turnctl.ask_yes_no(f"Click {name}? That may not be undoable."):
            return ""
        return "user said no to that button. Finish with done or try another way."

    def _focused(self):
        try:
            import uiautomation as auto
            f = auto.GetFocusedControl()
            return {"type": f.ControlTypeName.replace("Control", ""), "raw": f.Name or ""} if f else None
        except Exception:
            return None


def _settled(hwnd, timeout: float = 3.0) -> list[dict]:
    """Wait until the clickable things stop changing (instead of a fixed pause), then return what's on screen."""
    last, end = None, time.time() + timeout
    while True:
        time.sleep(0.25)
        turnctl.checkpoint()
        els = _observe(hwnd)
        now = [e["name"] for e in els if e["type"] != "Text"]
        if now == last or time.time() > end:
            return els
        last = now


_LEAK = re.compile(r"(?:</?think>|['\"]\s*,\s*['\"]?(?:target|action|note)['\"]?\s*:).*$", re.S)  # model text that once leaked into a chat
_FIND_TASK = re.compile(r"\b(?:find|look\s+for|search\s+for)\b.{0,60}\b(?:message|chat|text|email|mail)\b", re.I)


# ---------------------------------------------------------------- the model

_SYSTEM = """You operate a Windows app for the user, ONE action at a time, like a careful person with a screen reader.
Reply with JSON only: {"note": "what you see / why", "action": "...", "target": <element number or 0>, "text": "..."}
Actions:
- click / double_click / right_click: target = element number
- type: text = what to type; target = the text box (or 0 for the focused box). Then press enter if needed.
- press: text = keys, e.g. "enter", "ctrl+k", "escape", "down"
- scroll: text = "up" or "down"
- wait: the app is still loading
- read_top: target = a search result; opens it and reads it to you. When asked to find a message, use this before done
- open_app: text = app name (only if the needed app isn't open)
- done: text = one short sentence for the user saying what you did
- give_up: text = why
- ask_user: text = a short question (only if the request is truly ambiguous)
Rules: use the exact element numbers listed. Prefer keyboard shortcuts: """ + APP_TIPS + """
Never type passwords. Never buy, delete, log out or leave anything unless the task says exactly that.
Don't repeat an action that didn't work; try another way. When the task is complete, use done straight away.
CHATS (WhatsApp, Discord, etc.): elements marked LEFT LIST are the chat list - each row shows the LAST message of a
DIFFERENT chat. Never read or reply to those. To read a chat, first make sure it is the open one (its name is in the
conversation header, not only in the left list), then use only the unmarked message texts in the main area. If you
can't see any messages from the open chat, scroll up in it or give_up - never invent what people said."""


def _ask_model(prompt: str) -> dict:
    import brain
    import redact
    prompt = redact.clean(prompt)  # window text can contain passwords, codes, card numbers
    raw = ""
    try:
        from google.genai import types
        client = brain._gemini()
        if client is None:
            raise RuntimeError("no Gemini key")
        import gemini_quota
        if gemini_quota.blocked():
            raise RuntimeError("Gemini quota cooldown")
        cfg = types.GenerateContentConfig(system_instruction=_SYSTEM, temperature=0.1,
                                          response_mime_type="application/json")
        contents = [types.Content(role="user", parts=[types.Part(text=prompt)])]
        resp = brain._generate_hedged(client, contents, cfg)
        raw = resp.text or ""
    except turnctl.Cancelled:
        raise
    except Exception as exc:
        import gemini_quota
        gemini_quota.note_error(exc)
        raw = ""
        try:  # the extra free cloud brains first (they're much smarter than the offline model)
            import openai_brain
            if openai_brain.available():
                raw = openai_brain.ask_text(prompt, system=_SYSTEM, json_mode=True, temperature=0.1)
        except turnctl.Cancelled:
            raise
        except Exception as exc2:
            print(f"[agent] backup brains failed ({str(exc2)[:100]})")
        if not raw:
            print(f"[agent] Gemini failed ({str(exc)[:120]}); using Ollama")
            import ollama
            r = ollama.chat(model=config.OLLAMA_MODEL, format="json", keep_alive=config.OLLAMA_KEEP_ALIVE,
                            messages=[{"role": "system", "content": _SYSTEM}, {"role": "user", "content": prompt}],
                            options={**brain._ollama_hardware_options(), "temperature": 0.1})
            raw = r.message.content or ""
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip()
    blob = raw[raw.find("{"): raw.rfind("}") + 1] or "{}"
    try:
        data = json.loads(blob, strict=False)
    except ValueError:  # e.g. "Invalid \uXXXX escape": double every backslash that isn't a valid escape
        data = json.loads(re.sub(r'\\(?!["\\/bfnrt]|u[0-9a-fA-F]{4})', r"\\\\", blob), strict=False)
    return {"note": str(data.get("note", "")), "action": str(data.get("action", "")).lower().strip(),
            "target": int(data.get("target") or 0) if str(data.get("target") or "0").isdigit() else 0,
            "text": str(data.get("text", "") or "").split("</think>")[-1].strip()}


# ---------------------------------------------------------------- lessons

def _load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def _lessons_for(exe: str) -> list[str]:
    now = time.time()
    return [l["what"] for l in _load(LESSONS_FILE, {}).get(exe, []) if now - l["ts"] < 30 * 86400]


def _lesson(exe: str, what: str, worked: bool) -> None:
    data = _load(LESSONS_FILE, {})
    items = [l for l in data.get(exe, []) if l["what"] != what and time.time() - l["ts"] < 30 * 86400]
    if not worked:
        items.append({"what": what, "ts": time.time()})
        print(f"[agent] LESSON {exe}: {what}")
    data[exe] = items[-12:]
    _save(LESSONS_FILE, data)


# ---------------------------------------------------------------- routines

def _norm(t: str) -> str:
    t = re.sub(r"^(?:hey\s+)?jarvis[,\s]+", "", t.strip(), flags=re.I)
    t = re.sub(r"^(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?", "", t, flags=re.I)
    t = re.sub(r"[\s,]+(?:please|thanks|thank you)$", "", t.strip(" .!?"), flags=re.I)
    return re.sub(r"\s+", " ", t.strip(" .!?,")).lower()


def _learn(task: str, exe: str, steps: list[dict]) -> None:
    if not steps or len(steps) > MAX_ROUTINE_STEPS:
        return
    template, slots = _norm(task), []
    steps = [dict(s) for s in steps]
    for s in steps:  # typed text / clicked names that came from the request become blanks
        for key in ("text", "name"):
            val = (s.get(key) or "").strip().lower()
            if len(val) < 2 or s["action"] == "press":
                continue
            if val in slots:
                s[key] = "{%d}" % slots.index(val)
            elif val in template:
                template = template.replace(val, "{%d}" % len(slots), 1)
                s[key] = "{%d}" % len(slots)
                slots.append(val)
    pattern = re.escape(template)
    for i in range(len(slots)):
        pattern = pattern.replace(re.escape("{%d}" % i), f"(?P<s{i}>.+?)")
    routines = [r for r in _load(ROUTINES_FILE, []) if r["pattern"] != pattern]
    routines.append({"pattern": pattern, "template": template, "exe": exe, "steps": steps, "fails": 0,
                     "uses": 0, "last": time.time()})
    routines.sort(key=lambda r: r["last"])
    _save(ROUTINES_FILE, routines[-MAX_ROUTINES:])
    print(f"[agent] learned routine: {template!r} ({len(steps)} steps)")


def match_routine(text: str):
    """(routine, slot values) for a request a saved routine covers, else None."""
    t = _norm(text)
    best = None
    for r in _load(ROUTINES_FILE, []):
        if r.get("fails", 0) >= 2:
            continue
        m = re.fullmatch(r["pattern"], t)
        if m is None and "{" not in r["template"] and difflib.SequenceMatcher(None, t, r["template"]).ratio() >= 0.93:
            m = True
        if m:
            vals = [m.group(f"s{i}") for i in range(r["template"].count("{"))] if m is not True else []
            if best is None or len(r["steps"]) < len(best[0]["steps"]):
                best = (r, vals)
    return best


def _fill(s: str, vals: list[str]) -> str:
    for i, v in enumerate(vals):
        s = s.replace("{%d}" % i, v)
    return s


def _find_el(hwnd, name: str, timeout: float = 6.0):
    end = time.time() + timeout
    while time.time() < end:
        turnctl.checkpoint()
        els = _observe(hwnd)
        exact = [e for e in els if e["name"].lower() == name.lower()]
        if exact:
            return exact[0]
        close = max(els, key=lambda e: difflib.SequenceMatcher(None, e["name"].lower(), name.lower()).ratio(), default=None)
        if close and difflib.SequenceMatcher(None, close["name"].lower(), name.lower()).ratio() >= 0.9:
            return close
        time.sleep(0.4)
    return None


def _replay(routine, vals, task):
    """Replay a routine with no model. Returns (reply, run) - reply '' means it broke partway (run continues live)."""
    hwnd = _target_window(routine["exe"].replace(".exe", ""))
    if not hwnd:
        return "", None
    run = _Run(task, hwnd)
    print(f"[agent] replaying routine {routine['template']!r} with {vals}")
    for s in routine["steps"]:
        action, name, text = s["action"], _fill(s.get("name", ""), vals), _fill(s.get("text", ""), vals)
        el = None
        if name:
            el = _find_el(run.hwnd, name)
            if el is None:
                print(f"[agent] routine step missing {name!r}; handing over to the AI")
                run.history.append(f"(routine broke: couldn't find {name!r})")
                return "", run
        res = run.act(action, el, text)
        run.history.append(f"{action} {name or ''} {text or ''} -> {res}")
        run.steps.append({"action": action, "name": el["name"] if el else "", "text": text})
        if res.startswith(("refused", "user said no", "no such")):
            return ("Okay, I stopped there." if "said no" in res else ""), run
        time.sleep(0.6)
    routines = _load(ROUTINES_FILE, [])
    for r in routines:
        if r["pattern"] == routine["pattern"]:
            r["uses"] = r.get("uses", 0) + 1
            r["last"] = time.time()
    _save(ROUTINES_FILE, routines)
    return "Done.", run


# ---------------------------------------------------------------- main loop

def _live(task: str, run: "_Run") -> str:
    t0 = time.time()
    exe = _exe(run.hwnd)
    last_hash, repeats, last_act, used, last_box = "", 0, None, {}, False
    for step in range(1, MAX_STEPS + 1):
        turnctl.checkpoint()
        if time.time() - t0 > MAX_SECONDS:
            return "That took too long, so I stopped."
        import island
        els = _observe(run.hwnd)
        h = _screen_hash(run.hwnd, els)
        if last_act and h == last_hash and not last_act[0] in ("wait", "type") and not last_box \
                and not (last_act[0] == "press" and run.sent):  # a verified send isn't "nothing changed"
            _lesson(exe, f"{last_act[0]} {last_act[1]!r} changed nothing", False)
            run.history[-1] += " (NOTHING CHANGED)"
        last_hash = h
        lessons = _lessons_for(exe)
        listing = "\n".join(f"{e['i']}. [{e['type']}{' | LEFT LIST' if e.get('side') else ''}] {e['name'] or '(empty box)'}"
                            for e in els)
        prompt = (f"TASK: {task}\nSTEP {step} of {MAX_STEPS}\nWINDOW: {winutils.window_title(run.hwnd)} ({exe})\n"
                  f"HISTORY:\n" + ("\n".join(run.history[-8:]) or "(none)") +
                  (f"\nDIDN'T WORK BEFORE IN THIS APP:\n" + "\n".join(lessons) if lessons else "") +
                  (f"\nMESSAGES YOU ALREADY SENT IN CHATS (never repeat these; only answer messages newer than "
                   f"them):\n{sends}" if (sends := _recent_chat_sends()) else "") +
                  f"\nELEMENTS:\n{listing or '(none visible)'}")
        d = _ask_model(prompt)
        print(f"[agent] step {step}: {d}")
        island.set_state("thinking", (d["note"] or d["action"])[:80])
        a = d["action"]
        d["text"] = _LEAK.sub("", d["text"] or "").strip() if a == "type" else d["text"]
        if a == "done" and _FIND_TASK.search(task) and not getattr(run, "read", "") and not getattr(run, "pushed_read", False):
            run.pushed_read = True
            run.history.append(f"{step}. done -> REFUSED: open the best result with read_top first, then say what it says.")
            continue
        if a == "done" and not run.sent and not getattr(run, "pushed_back", False) and _SEND_TASK.search(task):
            # "already sent according to the history" - a past record can be wrong (an earlier try that failed)
            run.pushed_back = True
            run.history.append(f"{step}. done -> REFUSED: nothing has been sent in THIS task yet. Earlier records may be "
                               "wrong. Open the right chat, type the message in the message box and press enter.")
            continue
        if a == "done":
            # one-off messages ("reply to Friend1 saying ...") aren't routines worth replaying
            # text the AI wrote itself (an intro, a reply) must never be replayed word for word
            wrote = any(s.get("action") == "type" and (s.get("text") or "").strip().lower() not in task.lower()
                        for s in run.steps)
            chatty = re.search(r"\b(reply|respond|introduce|message|say|tell|chat|talk)\b", task, re.I)
            if not run.asked_user and not run.sent and not wrote and not chatty:
                _learn(task, exe, run.steps)
            if run.typed_text and _is_chat_box(getattr(run, "_typed_el", None)) and not run.sent:
                # the model said "sent" but no send ever went through: never report a send that didn't happen
                return (f"I typed '{run.typed_text}' but couldn't confirm it was sent, so it probably wasn't. "
                        "Check the chat.")
            return d["text"] or "Done."
        if a == "give_up":
            return d["text"] or "I couldn't manage that one."
        if a == "ask_user":
            run.asked_user = True
            return d["text"] or "What exactly should I do?"
        el = els[d["target"] - 1] if 0 < d["target"] <= len(els) else None
        is_box = bool(el) and el["type"] in ("Edit", "Document")
        if a == "click" and is_box and (d["text"] or "").strip():
            a = d["action"] = "type"  # "click the message box" with text attached = type that text there
        key = (a, el["name"] if el else "", d["text"])
        repeats = repeats + 1 if key == last_act else 1
        used[key] = used.get(key, 0) + 1  # the same action anywhere in this task, not just back to back
        if repeats >= 4 or used[key] >= 4:
            return "I kept trying the same thing without luck, so I stopped."
        last_act, last_box = key, is_box
        try:
            res = run.act(a, el, d["text"])
            if a == "click" and is_box and not res.startswith(("error", "no such")):
                res += " - the box is focused now (clicking it again won't change the screen); next use type with the text"
        except turnctl.Cancelled:
            raise
        except Exception as exc:
            res = f"error: {exc}"
            _lesson(exe, f"{a} {key[1]!r} failed: {exc}"[:150], False)
        if repeats == 3 or used[key] == 3:
            res += " (you've done exactly this 3 times now and it isn't helping: do something different, or give_up)"
        run.history.append(f"{step}. {a} {key[1]!r} {d['text']!r} -> {res}")
        if not res.startswith(("error", "refused", "no such", "unknown")):
            run.steps.append({"action": a, "name": el["name"] if el else "", "text": d["text"]})
            if a in ("click", "double_click") and not is_box:
                _lesson(exe, f"{a} {key[1]!r} changed nothing", True)
        if run.asked_user and "said no" in res:
            return "Okay, I didn't send it."
        time.sleep(0.3)
        _settled(run.hwnd, 2.0)
    return "I ran out of steps before finishing."


def do_on_screen(task: str, app: str = "") -> str:
    """Do something INSIDE an app by looking at its window and clicking/typing step by step (like a person would):
    go to a Discord server/channel, open a Spotify playlist, click through settings or menus, etc. Learns the steps
    so the same request is near-instant next time.

    Args:
        task: The user's full request in their own words, e.g. "go to the Life of Pi server on Discord".
        app: The app to work in (e.g. "discord", "spotify", "chrome"). Empty = the window in front.
    """
    found = match_routine(task)
    if found:
        reply, run = _replay(found[0], found[1], task)
        if reply:
            return reply
        if run is None:
            return "I couldn't find the app for that routine, Sir."
        routines = _load(ROUTINES_FILE, [])
        for r in routines:
            if r["pattern"] == found[0]["pattern"]:
                r["fails"] = r.get("fails", 0) + 1
        _save(ROUTINES_FILE, routines)
        return _live(task, run)  # continue from the current screen, then re-learn
    hwnd = _target_window(app)
    if not hwnd:
        return f"I couldn't find {app or 'a window'} to work in, Sir."
    return _live(task, _Run(task, hwnd))


def manage_routines(action: str, phrase: str = "") -> str:
    """List or forget the routines Jarvis has learned, or forget the on-screen mistakes it remembers.

    Args:
        action: "list", "forget" (one routine, matched by phrase), "forget_all", or "forget_mistakes".
        phrase: For "forget": words from the routine, e.g. "life of pi server".
    """
    routines = _load(ROUTINES_FILE, [])
    a = action.lower()
    if a == "list":
        if not routines:
            return "I haven't learned any routines yet."
        names = [r["template"].replace("{", "<").replace("}", ">") for r in routines[-8:]]
        return f"I know {len(routines)} routines, including: " + "; ".join(names) + "."
    if a == "forget_all":
        _save(ROUTINES_FILE, [])
        return f"Forgot all {len(routines)} routines."
    if a == "forget_mistakes":
        _save(LESSONS_FILE, {})
        return "Forgot every on-screen mistake I'd noted."
    if a == "forget":
        p = _norm(phrase)
        keep = [r for r in routines if p not in r["template"] and not re.fullmatch(r["pattern"], p)]
        n = len(routines) - len(keep)
        _save(ROUTINES_FILE, keep)
        return f"Forgot {n} routine{'s' if n != 1 else ''}." if n else f"I don't have a routine like '{phrase}'."
    return "Say list, forget, forget all, or forget mistakes."
