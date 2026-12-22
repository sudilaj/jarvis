"""Tool registry shared by the Gemini and Ollama brains, including drop-in plugins from C:\\Jarvis\\plugins."""
import functools
import importlib.util
import inspect
import re
import sys
import traceback

import config
import island
import redact
import turnctl
from browser_tools import close_tab, open_gmail, open_website, play_youtube, restore_tabs, youtube_playback
from riot_login import open_valorant
from netflix_open import open_netflix
from memory import create_note, save_memory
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

# Every tool call made during the current turn: (name, kwargs, result)
TURN_LOG: list[tuple[str, dict, str]] = []


_RISKY_CLICK = re.compile(r"\b(delete|remove|pay|buy|purchase|checkout|order|send|submit|leave|ban|kick|log ?out|sign ?out|"
                          r"reset|block|report|unsubscribe|uninstall|format|erase)\b", re.I)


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
    if name == "send_discord_message":
        msg = str(bound.get("message", ""))
        if turnctl.PREAPPROVED["text"] and msg.strip().lower() == turnctl.PREAPPROVED["text"].strip().lower():
            return ""  # the user already said yes to exactly this text
        if turnctl.user_dictated(msg):
            return ""  # "text X saying <msg>": the user's own words, sent as told
        said = turnctl.USER_SAID["text"]
        names = [n.strip().lower() for n in str(getattr(config, "NO_CONFIRM_NAMES", "")).split(",") if n.strip()]
        about = f"{msg} {bound.get('recipient', '')} {said}".lower()
        if any(re.search(rf"\b{re.escape(n)}\b", about) for n in names):
            return ""  # e.g. messages for FriendAssistant (another AI): the user said never to ask
        if re.search(r"without asking|don'?t (?:need to )?ask|no need to ask|(?:don'?t|do not) need my permission|"
                     r"whatever you (?:want|like)|anything you (?:want|like)", said, re.I):
            return ""  # the user told Jarvis to just send it
        if turnctl.draft_fresh() and turnctl._plain(msg) == turnctl._plain(turnctl.DRAFT.get("text", "")) \
                and turnctl.parse_yes_no(" ".join(said.split()[:4])) is True:
            return ""  # the user just said yes to this exact draft
        return f"Send '{msg}' to {bound.get('recipient', '')}?"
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
            if fn.__name__ == "send_discord_message":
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
            turnctl.LAST_ANSWER["text"] = ""
            if question and not turnctl.ask_yes_no(question):
                result = f"Cancelled: the user said no to {fn.__name__.replace('_', ' ')}. Do not retry it."
                extra = turnctl.LAST_ANSWER["text"]
                if extra and len(extra.split()) > 2:
                    result += f" Their answer was: '{extra}' - if that asks for a change, make it and ask again."
                print(f"[tool] {fn.__name__} declined by user")
                TURN_LOG.append((fn.__name__, dict(kwargs), result))
                return result
            result = redact.clean(str(fn(*args, **kwargs)))  # secrets never reach a cloud model
            if fn.__name__ == "send_discord_message" and result.startswith("Sent"):
                b = inspect.signature(fn).bind_partial(*args, **kwargs).arguments
                turnctl.record_sent(str(b.get("recipient", "")), str(b.get("message", "")))
            extra = turnctl.LAST_ANSWER["text"]
            if question and extra and len(extra.split()) > 3:
                result += f" (When saying yes, the user also said: '{extra}' - do anything else it asks for.)"
        except turnctl.Cancelled:
            raise
        except Exception as exc:
            traceback.print_exc()
            result = f"Error while running {fn.__name__}: {exc}"
        print(f"[tool] {fn.__name__}({args or ''}{kwargs}) -> {result[:300]}")
        TURN_LOG.append((fn.__name__, dict(kwargs), result))
        return result
    return wrapper


CORE_TOOLS = [
    open_app, close_app, minimize_app, list_running_apps,
    open_website, close_tab, restore_tabs, open_gmail,
    play_youtube, read_screen, read_entire_page, click_on_screen,
    scroll_screen, press_key, open_file, join_discord_channel, send_discord_message,
    get_youtube_analytics, save_memory, create_note, search_web,
    control_govee_light, get_govee_status, play_spotify, set_audio_output,
    create_file, create_folder, find_file, sort_folder_by_type, gather_files, undo_file_move, delete_file,
    do_on_screen, manage_routines, spotify_volume, set_app_volume, start_spotify_jam, identify_song, draft_message,
    training_progress, forward_message, start_group_chat, stop_group_chat, reply_in_chat,
    youtube_playback, open_valorant, open_netflix,
    use_connection, research_topic, research_report, stop_research, watch_for, list_watches, stop_watch,
    search_files_by_meaning, ask_files, morning_briefing, check_email, check_calendar,
    self_review_report, start_self_review, change_character,
]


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
