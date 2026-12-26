"""Honest answers about himself: "what can you do", "is the scam protection on", "how do I turn off the sounds".

Every answer is read from the tools he really has and the settings as they are now; the AI never makes one up. He says where a switch is
but never flips one himself (that stays yours, on the Settings page).
"""
import re

import config

C = config.USER_CALLSIGN
# area: (words that mean it, one line, sentences to try, a tool that has to exist)
CAN = {
    "messages": (r"messag|whats\s?app|discord|text|chat|reply|dm", "read out and answer WhatsApp and Discord messages, and send files",
                 ["read my messages", "text Sam I'm running late", "read and reply"], "reply_in_chat"),
    "your screen": (r"screen|point|ring|show\s+me|walk|explain|window|app", "point at things on your screen, walk you through a program step by step, and explain what's under your mouse",
                    ["where is the export button", "walk me through exporting this here", "what's this I'm pointing at"], "show_where"),
    "school and work": (r"school|study|homework|work|quiz|essay|maths?|document|presentation|slides|notes?|lecture", "check your work with a red pen, quiz you on your files, take notes, and make documents and presentations",
                        ["check my work", "quiz me on networking", "make a presentation about volcanoes"], "check_my_work"),
    "planning": (r"plan|remind|timer|alarm|calendar|list|to-?do|birthday|due|morning|routine", "keep timers, reminders, birthdays and to-dos with dates, and run your morning routine",
                 ["remind me at 5 to call mum", "add finish the report to my to-do list by Friday", "my morning routine is brief me, then play some music"], "manage_list"),
    "picking up again": (r"project|continue|left\s+off|setup|remember", "tell you where you left off, keep projects for another day, and remember a setup",
                         ["where did I leave off", "keep this as Groceries", "remember that as my study setup"], "continue_project"),
    "focus": (r"focus|distract|block|reels|tiktok|concentrat", "keep you off distracting sites and hold everything back while you focus",
              ["keep me off Reels for 20 minutes", "focus mode for an hour"], "keep_me_off"),
    "music and videos": (r"music|song|spotify|youtube|netflix|video|volume|watch", "play music and videos, name a song, change the volume, and keep two PCs in step when you watch together",
                         ["play me some music", "what song is this", "volume 40"], "play_music"),
    "the PC": (r"\bpc\b|computer|laptop|file|folder|apps?\b|open|wi-?fi|battery|slow", "open and close programs, find and sort files, type for you, and tell you what's slowing the PC down",
               ["open Discord", "find my budget file", "why is my laptop slow"], "open_app"),
    "finding things out": (r"search|news|web|research|price|weather|look\s+up|question", "look things up, write a report with sources, and watch a page or a price for you",
                           ["what's the latest on the election", "research electric scooters", "tell me when the price drops"], "search_web"),
    "home": (r"light|home|lamp|colou?r", "change your light", ["turn the light blue"], "control_govee_light"),
}


def _on(key: str):
    return lambda: (bool(getattr(config, key, False)), "")


def _key(name: str):
    return lambda: (bool(config._env(name)), "" if config._env(name) else "no key is set")


def _connected(mod: str):
    def f():
        ok = bool(__import__(mod).connected())
        return ok, "" if ok else "it isn't connected yet"
    return f


def _voice_id():
    import voice_id
    return bool(voice_id.active()), ""


def _telegram():
    import json
    try:
        s = json.loads((config.APPDATA_DIR / "telegram.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    ok = bool(s.get("chat_id")) and bool(config._env("TELEGRAM_BOT_TOKEN"))
    return ok, "" if ok else "it isn't linked to your phone yet"


def _morning():
    import morning
    s = morning.load()
    return bool(s.get("steps")) and not s.get("off"), "" if s.get("steps") else "you haven't made one yet"


def _guard():
    import focus_guard
    s = focus_guard.state()
    return bool(s), focus_guard.left(s) if s else ""


def _focus():
    import modes
    return modes.focusing(), ""


def _group():
    import group_chat
    return bool(group_chat.load().get("active")), ""


# (name, how people say it, how to check it, where the switch is)
FEATURES = [
    ("scam protection", r"scam(?:\s+(?:protection|guard))?", _on("SCAM_GUARD"), "Settings, Privacy and safety"),
    ("screen memory", r"screen\s+memory|remember(?:ing)?\s+(?:my\s+)?screen|record(?:ing)?\s+(?:my\s+)?screen", _on("SCREEN_MEMORY"), "Settings, Privacy and safety"),
    ("hiding passwords from the AI", r"redact|hid(?:e|ing)\s+(?:my\s+)?passwords?|secrets?", _on("REDACT_SECRETS"), "settings.json, REDACT_SECRETS"),
    ("reading your messages out", r"read(?:ing)?\s+(?:out\s+)?(?:my\s+)?messages?(?:\s+out)?|message\s+reading|inbox", _on("INBOX_ENABLED"), "Settings, Messages"),
    ("replying in the group by himself", r"(?:24/7|auto(?:matic)?|group)\s*(?:chat\s+)?(?:repl\w+|mode)|group\s+chat", _group, "Apps, WhatsApp"),
    ("heads-ups", r"heads.?ups?", _on("HEADS_UP"), "Settings, Briefing and heads-ups"),
    ("the morning routine", r"morning\s+routine", _morning, "say turn on or turn off my morning routine"),
    ("the focus guard", r"focus\s+guard|site\s+block\w*|block(?:er|ing)", _guard, "say let me back to end it"),
    ("focus mode", r"focus(?:\s+mode)?", _focus, "say start or stop focus mode"),
    ("your voice check", r"voice\s+(?:check|id|print|recognition)|speaker\s+check|only\s+(?:listen\w*|hear\w*)\s+(?:to\s+)?me", _voice_id, "Voice training"),
    ("talking over me", r"barge|talk(?:ing)?\s+over|interrupt\w*", _on("BARGE_IN"), "Settings, Listening"),
    ("the soft sounds", r"(?:soft\s+|quick\s+)?sounds?", _on("QUICK_SOUNDS"), "Settings, Voice and manners"),
    ("asking before risky things", r"confirm\w*|ask(?:ing)?\s+(?:me\s+)?(?:first|before)", _on("CONFIRM_RISKY"), "config.py, CONFIRM_RISKY"),
    ("the nightly self-review", r"self.?review|audit", _on("SELF_REVIEW_ENABLED"), "the Self-Review page"),
    ("moving files outside my own folders", r"fil(?:e|es)\s+(?:access|tools|permission)|mov(?:e|ing)\s+(?:my\s+)?files", _on("FILE_TOOLS_OUTSIDE_JARVIS"), "the Self-Review page"),
    ("letting other programs talk to me", r"local\s+api|other\s+programs|\bapi\b", _on("LOCAL_API"), "Settings, Privacy and safety"),
    ("Google", r"google|gmail|calendar", _connected("google_api"), "Lab, Connections"),
    ("Spotify's own connection", r"spotify", _connected("spotify_api"), "Settings, Accounts and keys"),
    ("Telegram", r"telegram|(?:my\s+)?phone", _telegram, "Apps, Telegram"),
    ("the Govee light", r"govee|light", _key("GOVEE_API_KEY"), "Settings, Accounts and keys"),
]
_HOTKEYS = [("HOTKEY", "talk to me without the wake word"), ("TYPE_KEY", "hold it and talk, and I type what you say"), ("POINT_KEY", "hold it over something and ask about it")]


def _there(tool: str) -> bool:
    import tools
    return tool in tools.TOOL_MAP


def what_can_you_do(area: str = "") -> str:
    """What this assistant can really do, with sentences to try. For "what can you do", "what can you do with my files", "help".

    Args:
        area: One area if they named it ("messages", "music", "school"), else empty.
    """
    import tools
    have = {k: v for k, v in CAN.items() if _there(v[3])}
    a = area.strip().lower()
    if a:
        if re.search(r"key|shortcut", a):
            return shortcuts()
        hit = next((k for k, v in have.items() if a == k or re.search(rf"\b(?:{v[0]})", a)), None)
        if hit:
            _, line, tries, _ = have[hit]
            return f"I can {line}. Try: " + "; or ".join(f"\"{x}\"" for x in tries) + "."
        return f"I don't have anything for {area} that I know of. Ask me to do it and I'll tell you honestly whether I can."
    top = [v[1] for v in have.values()]
    return (f"Quite a bit, {C}: {len(tools.TOOL_MAP)} things in all. I can {top[0]}; {top[1]}; {top[2]}; and {top[3]}. "
            f"There's more: {', '.join(list(have)[4:-1])} and {list(have)[-1]}. Ask what I can do with any of those, or open Commands on the dashboard for the whole list.")


def shortcuts() -> str:
    """The keys that work everywhere: "what are your shortcuts", "which key do I hold to talk"."""
    bits = [f"{getattr(config, k)}: {what}" for k, what in _HOTKEYS if str(getattr(config, k, "") or "").strip()]
    return "; ".join(bits) + ". Esc stops me, whatever I'm doing."


def is_it_on(feature: str) -> str:
    """Whether one of his own features or connections is on right now, and where its switch is: "is scam protection on",
    "are you reading my messages", "is Google connected", "how do I turn off the sounds".

    Args:
        feature: What they asked about, in their words.
    """
    for name, rx, check, where in FEATURES:
        if re.search(rf"\b(?:{rx})\b", feature, re.I):
            try:
                on, note = check()
            except Exception as exc:
                print(f"[about] {name}: {exc}")
                return f"I couldn't check {name} just now."
            told = f" {note[:1].upper() + note[1:].rstrip('.')}." if note else ""
            return f"{name[:1].upper() + name[1:]}: {'on' if on else 'off'}.{told} The switch: {where}."
    return f"I don't have a setting called {feature.strip()}. The ones there are, are under Settings on the dashboard, and the search box there finds them."


TOOLS = [what_can_you_do, is_it_on, shortcuts]
_L = r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:(?:so|ok(?:ay)?|and)[\s,]+)*"
_WHAT = re.compile(_L + r"(?:(?:tell\s+me\s+)?what\s+(?:all\s+)?(?:can|could)\s+you\s+(?:actually\s+|even\s+|all\s+)?do(?:\s+(?:for\s+me|now|exactly))?|(?:tell\s+me\s+)?what\s+(?:are\s+)?your\s+(?:features|abilities|skills)(?:\s+are)?|help(?:\s+me)?|what\s+do\s+you\s+do)"
                   r"(?:\s+(?:with|about|on|in)\s+(?:my\s+|the\s+)?(?P<a>[\w\s]{2,30}?))?[?.!]*$", re.I)
_ON = re.compile(_L + r"(?:(?:is|are)\s+(?:your\s+|the\s+|my\s+)?(?P<a>.{3,45}?)\s+(?:(?:turned|switched|set)\s+)?(?:on|off|enabled|active|connected|linked|working)(?:\s+(?:right\s+)?now)?|"
                 r"(?:do\s+you\s+have|have\s+you\s+got)\s+(?:the\s+)?(?P<b>.{3,40}?)\s+(?:turned\s+|switched\s+)?(?:on|enabled)|"
                 r"(?:how\s+(?:do|can)\s+i|where\s+(?:do|can)\s+i)\s+(?:turn|switch)\s+(?:on|off)\s+(?:your\s+|the\s+|my\s+)?(?P<c>.{3,45}?)|"
                 r"(?:how\s+(?:do|can)\s+i|where\s+(?:do|can)\s+i)\s+(?:turn|switch)\s+(?:your\s+|the\s+|my\s+)?(?P<d>.{3,45}?)\s+(?:on|off))[?.!]*$", re.I)
_KEYS = re.compile(_L + r"(?:what\s+are\s+(?:your|the)\s+(?:hot\s?keys|shortcuts|keys)|which\s+key\s+do\s+i\s+(?:hold|press).*)[?.!]*$", re.I)


def fast(text: str) -> str:
    import tools
    t = " ".join(text.split())
    if _KEYS.match(t):
        return str(tools.TOOL_MAP["shortcuts"]())
    m = _WHAT.match(t)
    if m:
        a = (m.group("a") or "").strip()
        if not a or any(re.search(rf"\b(?:{v[0]})", a, re.I) for v in CAN.values()):
            return str(tools.TOOL_MAP["what_can_you_do"](a))
    m = _ON.match(t)
    if m:
        a = next(g for g in m.groups() if g)
        if re.search(r"\blights?\b", a, re.I) and not re.search(r"govee", a, re.I):
            return ""  # "is the light on" is about the lamp
        if a.lower() not in ("spotify", "phone", "my phone") and any(re.fullmatch(rf"(?:{rx})(?:\s+(?:account|mode|feature|thing))?", a, re.I) for _, rx, _, _ in FEATURES):
            return str(tools.TOOL_MAP["is_it_on"](a))
    return ""
