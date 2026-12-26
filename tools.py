"""Tool registry shared by the Gemini and Ollama brains, including drop-in plugins from C:\\Jarvis\\plugins."""
import functools
import importlib.util
import inspect
import re
import sys
import traceback

import config
import hud_feed
import island
import redact
import turnctl
from browser_tools import close_tab, open_gmail, open_website, play_youtube, restore_tabs, youtube_playback
from riot_login import open_valorant
from netflix_open import open_netflix
from memory import create_note
from persona_switch import change_character
from system_tools import (close_app, minimize_app, join_discord_channel, list_running_apps, open_app, open_file,
                          play_spotify, press_key, scroll_screen, send_discord_message, set_audio_output)
from youtube_analytics import get_youtube_analytics
from agent import do_on_screen, manage_routines
from spotify_extras import identify_song, start_spotify_jam
from system_tools import set_app_volume, spotify_volume
from turnctl import draft_message, forward_message
from learning import training_progress
from group_chat import start_group_chat, stop_group_chat
from chat_reply import reply_in_chat
from file_tools import (create_file, create_folder, delete_file, find_file, gather_files, sort_folder_by_type,
                        undo_file_move)
from vision import click_on_screen, read_entire_page, read_screen
from web_search import search_web
from govee_tools import control_govee_light, get_govee_status
from mcp_client import use_connection
from research import research_report, research_topic, stop_research
from monitors import list_watches, stop_watch, watch_for
from semindex import ask_files, search_files_by_meaning
from briefing import morning_briefing
from google_api import check_calendar, check_email
from self_review.report import self_review_report, start_self_review
import claude_tools
import desktop
import documents
import google_api
import inbox
import journal
import livenotes
import own_commands
import people
import planner
import recall
import schedules
import toolkit
import watch_together
import webagent
import whatsapp
import everyday
import quiz
import selection
import showme
import hud_show
import about_me
import dropped
import focus_guard
import morning
import pointer
import projects
import red_pen

# Every tool call made during the current turn: (name, kwargs, result)
TURN_LOG: list[tuple[str, dict, str]] = []


_RISKY_CLICK = re.compile(r"\b(delete|remove|pay|buy|purchase|checkout|order|send|submit|leave|ban|kick|log ?out|sign ?out|"
                          r"reset|block|report|unsubscribe|uninstall|format|erase)\b", re.I)


import guard  # noqa: E402

SENDS = ("send_discord_message", "send_whatsapp_message")
# A schedule or another program started this turn: nobody is there to say yes, so these never run
_UNATTENDED_NEVER = {"show_where", "walk_me_through", "explain_here", "check_my_work", "set_morning_routine", "continue_project", *SENDS, "send_whatsapp_file", "send_this", "quiz_me", "watch_me", "reply_in_chat", "forward_message", "start_group_chat", "start_spotify_jam", "do_on_screen", "do_on_website", "delete_file", "power",
                     "close_everything", "claude_code", "run_terminal", "type_text", "press_keys", "press_key", "click_on_screen", "mouse_grid", "open_valorant", "change_character"}


def _args(fn, args, kwargs) -> dict:
    try:
        return dict(inspect.signature(fn).bind_partial(*args, **kwargs).arguments)
    except TypeError:
        return dict(kwargs)


_VAGUE = re.compile(r"^(?:it|this|that|them|something|some|anything|a|an|my|the|up)\b|\b(?:browser|email|mail|music|website|site|app|game|editor|tab|page|file|folder|link|video|settings)\b", re.I)


def _wrong_app(name: str, target: str) -> bool:
    """The user said "open X" and the AI picked something that sounds nothing like X."""
    import difflib
    said = turnctl.USER_SAID["text"]
    m = re.search(r"\b(?:open|launch|start)\s+(?:up\s+)?(?:the\s+|my\s+)?([\w .'+-]{2,40}?)(?:\s+(?:and|then|on|in|for|with|please|app|website)\b|[,.!?]|$)", said, re.I)
    if not m or _VAGUE.search(m.group(1)) or len(m.group(1).split()) > 3:
        return False
    from system_tools import APP_ALIASES
    flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    x, y = m.group(1).lower().strip(), re.sub(r"^https?://(?:www\.)?|\.(?:com|org|net|io|tv|gg|ai)\b.*$", "", target.lower()).strip()
    if flat(x) in flat(target) or flat(y) and flat(y) in flat(said) or APP_ALIASES.get(x, x) == APP_ALIASES.get(y, y) or "code" in x and "discord" in y:
        return False
    words = set(re.findall(r"\w+", x))
    if words and len(words & set(re.findall(r"\w+", target.lower()))) * 2 >= len(words):
        return False
    if "".join(w[0] for w in re.findall(r"\w+", y)) == flat(x):  # "vs" for Visual Studio
        return False
    return difflib.SequenceMatcher(None, flat(x), flat(y)).ratio() < 0.6


def _sign_if_mine(fn, args, kwargs):
    """Messages Jarvis wrote (not the user's dictated words) always end with the signature on its own line."""
    b = inspect.signature(fn).bind_partial(*args, **kwargs).arguments
    msg = str(b.get("message", ""))
    if msg and not turnctl.user_dictated(msg) and msg.strip() != turnctl.PREAPPROVED["text"].strip():
        b["message"] = turnctl.sign(msg)
    return (), dict(b)


def _confirm_question(fn, args, kwargs) -> str:
    """A yes/no question to ask before running a risky tool, or '' to run it straight away."""
    try:
        bound = inspect.signature(fn).bind_partial(*args, **kwargs).arguments
    except TypeError:
        bound = dict(kwargs)
    name = fn.__name__
    if name in SENDS:
        msg = str(bound.get("message", ""))
        if turnctl.PREAPPROVED["text"] and msg.strip().lower() == turnctl.PREAPPROVED["text"].strip().lower():
            return ""  # the user already said yes to exactly this text
        if turnctl.user_dictated(msg):
            return ""  # "text X saying <msg>": the user's own words, sent as told
        said = turnctl.USER_SAID["text"]
        names = [n.strip().lower() for n in str(getattr(config, "NO_CONFIRM_NAMES", "")).split(",") if n.strip()]
        about = f"{msg} {bound.get('recipient', '')} {said}".lower()
        if any(re.search(rf"\b{re.escape(n)}\b", about) for n in names):
            return ""  # e.g. messages for Charlotte (another AI): the user said never to ask
        if re.search(r"without asking|don'?t (?:need to )?ask|no need to ask|(?:don'?t|do not) need my permission|"
                     r"whatever you (?:want|like)|anything you (?:want|like)", said, re.I):
            return ""  # the user told Jarvis to just send it
        if turnctl.draft_fresh() and turnctl._plain(msg) == turnctl._plain(turnctl.DRAFT.get("text", "")) \
                and turnctl.parse_yes_no(" ".join(said.split()[:4])) is True:
            return ""  # the user just said yes to this exact draft
        return f"Send '{msg}' to {bound.get('recipient', '')}{' on WhatsApp' if 'whatsapp' in name else ''}?"
    if name == "delete_file":
        return f"Move {bound.get('name', 'that file')} to the Recycle Bin?"
    if name == "click_on_screen" and _RISKY_CLICK.search(str(bound.get("target", ""))):
        return f"Click {bound.get('target')}? That looks like it can't be undone."
    if name == "press_key" and re.search(r"alt\s*\+\s*f4|ctrl\s*\+\s*[wq]\b", str(bound.get("action", "")), re.I):
        return "That closes the window. Go ahead?"
    return ""


def _wrap(fn):
    """Logs each call, shows it on the island, and turns exceptions into readable results."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        turnctl.checkpoint()  # Esc pressed -> stop before doing anything else
        island.set_state("thinking", fn.__name__.replace("_", " ") + "...")
        try:
            if turnctl._state["source"] in ("schedule", "api") and fn.__name__ in _UNATTENDED_NEVER:
                result = f"I don't do that without you: {fn.__name__.replace('_', ' ')} was skipped."
                TURN_LOG.append((fn.__name__, _args(fn, args, kwargs), result))
                return result
            if fn.__name__ in SENDS:
                args, kwargs = _sign_if_mine(fn, args, kwargs)
                msg = str(kwargs.get("message", ""))
                import agent
                if msg and not turnctl.user_dictated(msg) and msg.strip() != turnctl.PREAPPROVED["text"].strip() \
                        and agent._already_sent(msg):
                    result = ("Not sent: that exact message has already gone out. Write a new one, or use "
                              "forward_message if the user wants the same text sent to someone else.")
                    TURN_LOG.append((fn.__name__, dict(kwargs), result))
                    return result
            question = _confirm_question(fn, args, kwargs)
            risky = guard.question(fn.__name__, _args(fn, args, kwargs))
            if risky:
                if not turnctl.can_ask():  # typed or background: nobody can be asked, so the user has to say it themselves
                    print(f"[guard] {fn.__name__} refused after reading {guard.STATE['source']}")
                    TURN_LOG.append((fn.__name__, _args(fn, args, kwargs), guard.REFUSED))
                    return guard.REFUSED
                question = risky
            if fn.__name__ in ("open_app", "open_website") and turnctl.can_ask():
                target = str(next(iter(_args(fn, args, kwargs).values()), ""))
                if _wrong_app(fn.__name__, target):
                    question = f"Did you mean {target}?"
            turnctl.LAST_ANSWER["text"] = ""
            if question and not turnctl.ask_yes_no(question):
                result = f"Cancelled: the user said no to {fn.__name__.replace('_', ' ')}. Do not retry it."
                extra = turnctl.LAST_ANSWER["text"]
                if extra and len(extra.split()) > 2:
                    result += f" Their answer was: '{extra}' - if that asks for a change, make it and ask again."
                print(f"[tool] {fn.__name__} declined by user")
                TURN_LOG.append((fn.__name__, _args(fn, args, kwargs), result))
                return result
            with hud_feed.step("tool", fn.__name__):
                result = redact.clean(str(fn(*args, **kwargs)))  # secrets never reach a cloud model
            hud_feed.tool_done(fn.__name__, _args(fn, args, kwargs), result)
            guard.after(fn.__name__, result)
            if fn.__name__ in SENDS and result.startswith("Sent"):
                b = inspect.signature(fn).bind_partial(*args, **kwargs).arguments
                turnctl.record_sent(str(b.get("recipient", "")), str(b.get("message", "")), app="whatsapp" if "whatsapp" in fn.__name__ else "discord")
            extra = turnctl.LAST_ANSWER["text"]
            if question and extra and len(extra.split()) > 3:
                result += f" (When saying yes, the user also said: '{extra}' - do anything else it asks for.)"
        except turnctl.Cancelled:
            raise
        except Exception as exc:
            traceback.print_exc()
            result = f"Error while running {fn.__name__}: {exc}"
        print(f"[tool] {fn.__name__}({args or ''}{kwargs}) -> {result[:300]}")
        TURN_LOG.append((fn.__name__, _args(fn, args, kwargs), result))
        return result
    return wrapper


CORE_TOOLS = [
    open_app, close_app, minimize_app, list_running_apps,
    open_website, close_tab, restore_tabs, open_gmail,
    play_youtube, read_screen, read_entire_page, click_on_screen,
    scroll_screen, press_key, open_file, join_discord_channel, send_discord_message,
    get_youtube_analytics, *recall.TOOLS, create_note, search_web, *whatsapp.TOOLS,
    control_govee_light, get_govee_status, play_spotify, set_audio_output,
    create_file, create_folder, find_file, sort_folder_by_type, gather_files, undo_file_move, delete_file,
    do_on_screen, manage_routines, spotify_volume, set_app_volume, start_spotify_jam, identify_song, draft_message,
    training_progress, forward_message, start_group_chat, stop_group_chat, reply_in_chat,
    youtube_playback, open_valorant, open_netflix,
    use_connection, research_topic, research_report, stop_research, watch_for, list_watches, stop_watch,
    search_files_by_meaning, ask_files, morning_briefing, check_email, check_calendar,
    self_review_report, start_self_review, change_character,
]

# Offered to the AI only when the request (or the last minutes) sounds like it: a short list keeps him fast and accurate.
# name: (when, module, extra rules for the prompt)
GROUPS = {
    "plan": (r"timer|alarm|remind|calendar|event|appointment|meeting|schedule|\blists?\b|to-?\s?do|shopping|grocer|stopwatch|focus|every\s+\w+|planned|plans?\b|\bdue\b|overdue|tomorrow|tonight|wake\s+me|birthday|deadline|"
             r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|free\s+(?:on|at)|anniversar", planner,
             "BIRTHDAYS: a birthday or anniversary the user tells you = remember_birthday (it reminds them every year), not save_memory. "
             "PLANNER: timers, alarms, reminders, events and lists have their own tools; pass times as the user said them. Something at a time (\"dentist Friday at 3\") = add_event; "
             "\"remind me\" = set_reminder; no time given = ask when. \"Every day at 8 ...\" = add_schedule. \"What have I got on\" = whats_planned. "
             "A to-do can have a date: manage_list(\"add\", \"finish the report by Friday\"); another date = move_todo; what is due or overdue = whats_due."),
    "schedules": (r"every|daily|weekly|weekday|weekend|schedule|each\s+(?:day|morning|night)|routine", schedules, ""),
    "pc": (r"weather|rain|temperature|forecast|umbrella|hot|cold|battery|storage|disk|memory|\bram\b|\bcpu\b|uptime|\bip\b|pc|computer|laptop|bright|dim|dark|light\s+mode|screenshot|slow|space", toolkit, ""),
    "own": (r"(?:when|whenever|if|every\s+time)\s+i\s+say|my\s+(?:own\s+)?commands?|own\s+command|custom|shortcut|suggest|set\s?up|(?:remember|save|keep)\s+(?:that|this|it)", own_commands,
            "SETUPS: \"remember that as my study setup\" = remember_setup(name): it saves what was just done; saying the name later does it again. "
            "OWN COMMANDS: \"when I say X, do A, then B\" = add_own_command(phrase=X, steps=\"A; B\"), steps written as spoken commands."),
    "people": (r"nickname|contact|goes\s+by|is\s+called|call(?:s|ed)?\s+(?:him|her|them)|saved\s+as|people|whats\s?app|my\s+(?:mum|mom|dad|brother|sister|friend|girlfriend|boyfriend|wife|husband|cousin)", people, ""),
    "inbox": (r"messages?|notifications?|miss(?:ed)?|texted|unread|who\s+wrote|whats\s?app", inbox, "WHATSAPP READING: what one person sent = read_messages_from(person); all unread WhatsApp chats = read_whatsapp; reply_in_chat only to reply."),
    "windows": (r"window|maximi|minimi|restore|switch|desktop|close\s+(?:every|all)|drive|grid|\btype\b|press|\bkeys?\b|shortcut|download|profile|lock|shut|restart|reboot|power|snap|front|screen", desktop,
                "WINDOWS: \"type X\" = type_text (never adds Enter). Lock, shut down and restart only when clearly asked."),
    "notes": (r"\bnotes?\b|meeting|lecture|class|transcri", livenotes, "LIVE NOTES: \"take notes on this\" = start_notes (listens to a lecture, call or video); create_note is for a note the user dictates."),
    "journal": (r"did\s+i|was\s+i|have\s+i|yesterday|my\s+day|today|left\s+off|last\s+time", journal, "\"Where did I leave off\" = left_off; what they did on a day = day_summary."),
    "point": (r"where|show\s+me|walk\s+me|guide\s+me|how\s+(?:do|can|would)\s+i|point|circle|\bring\b|mouse|cursor|hover|highlight|button|menu", pointer,
              "POINTING: \"where is the X button\" about something on their screen = show_where (never search the web for it). \"How do I X\" about the program they have open, or \"walk me through X here\" = walk_me_through: "
              "it rings the first thing and waits for THEIR click; say its result word for word and nothing more. General how-to questions that aren't about the open program: just answer. "
              "Something under their mouse = explain_here. Doing it for them = do_on_screen."),
    "redpen": (r"check|\bmark\b|correct|mistake|homework|red\s+pen|answers?|\bright\b|maths?|working", red_pen,
               "RED PEN: \"check my work / maths / answers\" on the screen = check_my_work; don't add mistakes of your own to its result. If they don't want the answers, hints_only=true."),
    "offsites": (r"keep\s+me|\bblock|\boff\b|distract|let\s+me|reels|tik\s?tok|insta|shorts|unblock|focus|scroll", focus_guard,
                 "FOCUS GUARD: \"keep me off Reels for 20 minutes\" = keep_me_off; \"let me back\" = let_me_back. Only when they ask; never suggest it yourself."),
    "projects": (r"project|continue|carry\s+on|working\s+on|resume|keep\s+(?:this|that)|left\s+off", projects,
                 "PROJECTS: \"keep this as X\" = keep_project; \"continue X\" = continue_project; \"what were we working on\" = list_projects. A coding project folder = open_project."),
    "morning": (r"morning|routine|sit\s+down", morning, "MORNING ROUTINE: what happens when they first sit down in the morning = set_morning_routine(steps separated with ;). At a fixed clock time = add_schedule."),
    "dropped": (r"\bfile\b|document|\bpdf\b|picture|image|paper|dropped|spreadsheet", dropped, "DROPPED FILE: a question about the file they dropped on the dashboard = ask_dropped_file; their own folders = ask_files."),
    "about": (r"(?:can|could|do|are)\s+you|turn(?:ed)?\s+(?:on|off)|switch(?:ed)?\s+(?:on|off)|enabled?|feature|setting|abilit|shortcut|hot\s?key", about_me,
              "ABOUT YOURSELF: what you can do = what_can_you_do; whether one of your features is on, or where its switch is = is_it_on. Never answer those from memory, and never claim to have switched a setting."),
    "docs": (r"canva|presentation|slides?|slideshow|power\s?point|\bdeck\b|document|\bword\b|\bpdf\b|essay|report|write|letter|page|paragraph|shorter|longer|undo", documents,
             "DOCUMENTS: \"make a presentation / essay / report about X\" = make_document (file_type from the user's words: presentation or slides = powerpoint, even if they say pages). "
             "Changes to the last one (\"make slide 3 shorter\", \"undo that\") = edit_document with their words. "
             "\"... in Canva\" = open_document(where=\"canva\"); for a new one call make_document first, then open_document. The user drags the file in: never say it was uploaded. Just \"open Canva\" = open_website."),
    "web": (r"website|\bsite\b|page|online|browser|web|amazon|ebay|reddit|wikipedia|github|shop|cart|book|form|fill|look\s+up|find\s+me|cheapest|compare", webagent,
            "WEBSITES: do_on_website works a website for the user in a separate Chrome with no sign-ins (searching, filtering, reading results). It never buys, signs in or enters passwords or cards. Just opening a site = open_website."),
    "google": (r"e-?mails?|inbox|g-?mail|draft|tasks?\b|reply|calendar", google_api, "EMAIL: read_emails reads them one by one; draft_email_reply only saves a draft, the user sends it."),
    "dev": (r"claude|project|terminal|command|\bgit\b|\bpip\b|python|\bnpm\b|node|code|coding|repo|\bping\b|\bip\b|install|vs\s?code", claude_tools,
            "CLAUDE: \"ask Claude X\" = ask_claude; \"have Claude Code do X in my Y project\" = claude_code. run_terminal takes one plain command; if it refuses, say so and don't look for a way round."),
    "everyday": (r"volume|louder|quieter|\bmute|\bsound\b|music|\bsongs?\b|\bplay\b|tunes|eat|food|restaurant|hungry|dinner|lunch|breakfast|coffee|caf|pharmac|\batm\b|petrol|fuel|supermarket|"
                 r"cinema|near(?:by|\s+me|est)|slow|lag|loud|\bhot\b|fans?\b", everyday,
                 "VOLUME: the PC's own volume = set_volume (exact number, up, down, mute); one app = set_app_volume; never press_key for volume. "
                 "MUSIC: nothing named (\"play me some music\") = play_music; a song, artist or playlist named = play_spotify. "
                 "PLACES: somewhere to eat or a shop nearby = find_places; it has no ratings, so never call one good or the best. \"Why is my laptop slow\" = whats_slowing_me_down."),
    "this": (r"\bthis\b|\bthat\b|\bthese\b|\bthose\b|\bfiles?\b|select|highlight|shorten|shorter|proofread|translate|rewrite|spelling|grammar", selection,
             "THIS: \"shorten / fix / translate / explain this\" is about what the user has selected = work_on_this; if it says nothing is selected and they mean something on screen, read_screen. "
             "\"Send this to X\" = send_this. SENDING FILES: \"send these (two) files to X\" = send_this(X, what=\"these two files\"): they are selected in a folder window, so never search for them. "
             "\"The two files in <folder>\" or files by name = send_whatsapp_file(X, file=their words, folder=the folder). If the user says where the files are after a failed try, call it again with folder and the same person."),
    "quiz": (r"quiz|test\s+me|flash\s?cards?|viva|exam|revis|practi[sc]e|study", quiz, "QUIZ: \"quiz me on X\" = quiz_me(topic=X); viva or oral exam practice = quiz_me(topic=X, viva=true). Never quiz from your own head: it uses their files."),
    "hud": (r"\bshow\b|\bhud\b|(?:pull|bring|put)\s+(?:\w+\s+)?up|on\s+(?:the\s+)?screen|display", hud_show,
            "HUD: \"show me my week / the weather / my messages / what's playing\" = show_on_hud; the result is what to say. It has no other panels, so never promise one."),
    "showme": (r"show\s+you|teach\s+you|watch\s+me|that'?s\s+it|watching|learn\s+(?:this|how)", showme, "LEARNING BY WATCHING: \"let me show you how to X\" = watch_me(what=X); when they are finished = done_showing."),
    "watch": (r"both\s+of\s+us|together|\bsync|in\s+step|for\s+both|same\s+(?:scene|spot|part|moment)|bili\s?bili|her\s+(?:side|video|site|screen)", watch_together,
              "WATCHING TOGETHER (facts, never guess others): set up ONCE with setup_watch_together, then reused every time; never say it must be set up again or that they sync timestamps by hand. "
              "Each time: the other person double-clicks Start.bat in the Watch together folder and leaves it open, both open the video and play it for a second, then the user says \"play it for both of us\" or \"unpause it at 10:30 for both of us\". "
              "Different sites are fine (YouTube, Bilibili, most sites in a browser). If one version has another intro or cut: both pause at the same scene and the user says \"we're at the same scene\" = watch_together(\"match\"). "
              "After one had to load or fell behind: \"sync us up\" = watch_together(\"sync\"). \"Are we in sync\" = watch_together(\"check\"). It can't speed up slow internet: a lower quality on that side helps. Adverts put them out of step: sync after them."),
}
CORE_TOOLS += [fn for _, mod, _ in GROUPS.values() for fn in mod.TOOLS]


# ---------------------------------------------------------------------------
# Plugins: any C:\Jarvis\plugins\*.py that defines  TOOLS = [func, ...]
# Optional: PROMPT = "extra instructions for the brain", DESCRIPTION = "shown in the dashboard"
# ---------------------------------------------------------------------------
PLUGIN_STATUS: list[dict] = []
PLUGIN_PROMPTS: list[str] = []


def _validate_tool(fn) -> str:
    if not callable(fn) or not getattr(fn, "__name__", ""):
        return "not a function"
    if not (fn.__doc__ or "").strip():
        return "needs a docstring (the brain uses it to decide when to call the tool)"
    for p in inspect.signature(fn).parameters.values():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            return "*args/**kwargs are not allowed"
        if p.annotation is p.empty:
            return f"parameter '{p.name}' needs a type hint (str, int, float or bool)"
        if isinstance(p.annotation, str):
            return "don't use 'from __future__ import annotations' in plugins"
    return ""


def load_plugins(existing_names: set[str]) -> list:
    loaded = []
    if not config.PLUGINS_DIR.is_dir():
        return loaded
    for path in sorted(config.PLUGINS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        status = {"file": path.name, "ok": False, "tools": [], "error": "", "description": ""}
        PLUGIN_STATUS.append(status)
        try:
            mod_name = f"jarvis_plugin_{path.stem}"
            spec = importlib.util.spec_from_file_location(mod_name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
            doc_lines = (module.__doc__ or "").strip().splitlines()
            status["description"] = str(getattr(module, "DESCRIPTION", "") or (doc_lines[0] if doc_lines else ""))
            plugin_tools = getattr(module, "TOOLS", None)
            if not isinstance(plugin_tools, (list, tuple)) or not plugin_tools:
                raise ValueError("plugin must define TOOLS = [your_function, ...]")
            for fn in plugin_tools:
                problem = _validate_tool(fn)
                if problem:
                    raise ValueError(f"{getattr(fn, '__name__', fn)}: {problem}")
                if fn.__name__ in existing_names:
                    raise ValueError(f"tool name '{fn.__name__}' is already used")
                existing_names.add(fn.__name__)
            prompt = str(getattr(module, "PROMPT", "") or "").strip()
            if prompt:
                PLUGIN_PROMPTS.append(prompt)
            loaded.extend(plugin_tools)
            status.update(ok=True, tools=[fn.__name__ for fn in plugin_tools])
            print(f"[plugins] loaded {path.name}: {status['tools']}")
        except Exception as exc:
            status["error"] = f"{type(exc).__name__}: {exc}"
            print(f"[plugins] FAILED {path.name}: {status['error']}")
    return loaded


_PLUGIN_TOOLS = load_plugins({fn.__name__ for fn in CORE_TOOLS})
TOOLS = [_wrap(fn) for fn in CORE_TOOLS + _PLUGIN_TOOLS]
TOOL_MAP = {fn.__name__: fn for fn in TOOLS}
_GROUP_OF = {fn.__name__: g for g, (_, mod, _) in GROUPS.items() for fn in mod.TOOLS}


def _route(name: str):
    return functools.wraps(TOOL_MAP[name])(lambda *a, **k: TOOL_MAP[name](*a, **k))


# The instant phrases inside those modules use the same logged, checked tools as the AI (and the bench can swap them)
for _mod in [m for _, m, _ in GROUPS.values()] + [whatsapp]:
    for _fn in _mod.TOOLS:
        setattr(_mod, _fn.__name__, _route(_fn.__name__))


def groups_for(text: str) -> set:
    return {g for g, (rx, _, _) in GROUPS.items() if re.search(rx, text or "", re.I)}


def for_request(text: str) -> list:
    """The tools to offer the AI for this request (text = the request plus the last minutes of talk)."""
    want = groups_for(text)
    return [fn for fn in TOOLS if _GROUP_OF.get(fn.__name__) is None or _GROUP_OF[fn.__name__] in want]


def rules_for(text: str) -> str:
    return "\n".join(GROUPS[g][2] for g in GROUPS if g in groups_for(text) and GROUPS[g][2])
_PLUGIN_NAMES = {fn.__name__ for fn in _PLUGIN_TOOLS}


def manifest() -> dict:
    tools = []
    for fn in TOOLS:
        doc = inspect.getdoc(fn) or ""
        summary = doc.split("\n\n")[0].replace("\n", " ").strip()
        params = [p for p in inspect.signature(fn).parameters]
        tools.append({"name": fn.__name__, "summary": summary, "params": params,
                      "source": "plugin" if fn.__name__ in _PLUGIN_NAMES else "core"})
    return {"tools": tools, "plugins": PLUGIN_STATUS}


if __name__ == "__main__":
    for fn in TOOLS:
        print(f"Loaded tool: {fn.__name__}")
    for p in PLUGIN_STATUS:
        print("plugin:", p)
