"""Central configuration for Jarvis. Import this module FIRST (it fixes pythonw stdio)."""
import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(r"C:\Jarvis")
MEMORIES_DIR = BASE_DIR / "Chat_Memories"
NOTES_DIR = BASE_DIR / "Notes"
PROJECTS_DIR = BASE_DIR / "Projects"

APPDATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Jarvis"
APPDATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_FILE = APPDATA_DIR / "state.json"
LOG_FILE = APPDATA_DIR / "jarvis.log"
DASHBOARD_LOG_FILE = APPDATA_DIR / "dashboard.log"
HISTORY_FILE = APPDATA_DIR / "history.jsonl"      # one line per command (dashboard Activity)
EVENTS_FILE = APPDATA_DIR / "events.jsonl"        # starts, restarts, crashes, installs, rollbacks
HEARTBEAT_FILE = APPDATA_DIR / "heartbeat.json"   # written by Jarvis every few seconds
MANIFEST_FILE = APPDATA_DIR / "manifest.json"     # tools + plugin load status, written at startup
SETTINGS_FILE = BASE_DIR / "settings.json"        # overrides edited from the dashboard
PLUGINS_DIR = BASE_DIR / "plugins"
BACKUPS_DIR = BASE_DIR / "backups"
DASHBOARD_PORT = 47821
COMMAND_PORT = 47822  # Jarvis' own local endpoint for typed commands from the dashboard

# ---------------------------------------------------------------------------
# Silent background execution (pythonw.exe has no stdout/stderr)
# ---------------------------------------------------------------------------
if sys.stdout is None or sys.stderr is None:
    _log = open(LOG_FILE, "a", encoding="utf-8", buffering=1, errors="replace")
    if sys.stdout is None:
        sys.stdout = _log
    if sys.stderr is None:
        sys.stderr = _log

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")


def _env(name: str) -> str:
    """Read an env var; fall back to the user's saved environment (HKCU) if this process started before it was set."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value = str(winreg.QueryValueEx(key, name)[0]).strip()
            if value:
                os.environ[name] = value
            return value
    except OSError:
        return ""

# ---------------------------------------------------------------------------
# Identity / voice
# ---------------------------------------------------------------------------
USER_CALLSIGN = "Sir"
TTS_VOICE = "en-GB-RyanNeural"
TTS_RATE = "+8%"
TTS_PITCH = "+0Hz"
# Ultron's own voice (used only while PERSONALITY is "ultron"; Jarvis keeps the voice above)
ULTRON_TTS_VOICE = "en-US-ChristopherNeural"   # or "en-GB-ThomasNeural"
ULTRON_TTS_RATE = "-8%"
ULTRON_TTS_PITCH = "-10Hz"
ULTRON_DSP_ENABLED = True         # the local metallic/chest effect on Ultron's voice (False = plain edge-tts)
ULTRON_DSP_INTENSITY = 1.5        # 0.5 = subtle, 1.0 = default, 1.5 = heavy (the user's pick)

# ---------------------------------------------------------------------------
# Brains
# ---------------------------------------------------------------------------
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_FALLBACK_MODEL = "gemini-3.1-flash-lite"  # asked as well when the main one is slow or failing
GEMINI_API_KEY = _env("GEMINI_API_KEY")
OLLAMA_MODEL = "qwen2.5:3b"
OLLAMA_KEEP_ALIVE = "30s"
OLLAMA_GPU_MODE = "cpu"     # cpu = never the graphics card | auto = CPU while a fullscreen game is in front, GPU otherwise | gpu
OLLAMA_CPU_THREADS = 4      # threads the offline brain may use when it runs on the CPU
# Extra free cloud brains used after Gemini's free quota runs out and before the offline model.
# Keys: env vars NVIDIA_API_KEY / OPENROUTER_API_KEY (never in files). Model names change often: edit them in Settings.
NVIDIA_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
OPENROUTER_MODEL = "nvidia/nemotron-3.5-lightning:free"
REDACT_SECRETS = True       # hide API keys, passwords, card numbers and one-time codes before text goes to a cloud AI
STREAM_REPLIES = True       # start speaking a chat answer as soon as its first sentence arrives
VOICE_ID_ENABLED = True     # only obey your voice after "Hey Jarvis" (needs the speaker model + enrolment; fails open)
VOICE_ID_THRESHOLD = 0.25   # similarity needed (speech only): you score ~0.66, other voices ~0.0-0.1
MAX_TOOL_ROUNDS = 8
HISTORY_TURNS = 6  # short-term conversational memory kept in RAM

# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------
GROQ_API_KEY = _env("GROQ_API_KEY")
GOVEE_API_KEY = _env("GOVEE_API_KEY")  # optional: Govee smart lights (govee_tools.py)
STT_MODEL = "whisper-large-v3"
STT_LANGUAGE = "en"

# ---------------------------------------------------------------------------
# Audio capture / Voice Activity Detection
# ---------------------------------------------------------------------------
SAMPLE_RATE = 16000
CHUNK_SIZE = 1280                 # 80 ms @ 16 kHz (what openwakeword expects)
SILENCE_THRESHOLD = 350           # RMS (int16). Lower if quiet words get cut off; raise if room noise keeps it open.
INITIAL_WAIT_SECONDS = 4.0        # How long to wait for you to START speaking
TRAILING_SILENCE_SECONDS = 0.9    # Stop after this much silence (short commands)
LONG_PAUSE_SECONDS = 1.6          # ...once you have been talking for 4 s, a pause must last this long
UNFINISHED_WAIT_SECONDS = 3.5     # "send a message to ..." and then silence: wait this long for the rest
DICTATION_SECONDS = 300           # "take dictation" / "long prompt": longest recording
DICTATION_PAUSE = 3.0             # ...which ends after this much silence
MIN_CONFIDENCE = 0.35             # speech-to-text less sure than this is treated as noise
MAX_RECORD_SECONDS = 60.0         # Hard cap
CONFIRM_RISKY = True              # ask "Send '...'?" / "Delete ...?" before risky actions (voice turns)
YES_NO_SECONDS = 8.0              # how long to wait for a yes/no answer
FOLLOWUP_SECONDS = 6.0            # after Jarvis asks a question, listen this long without the wake word
FOLLOWUP_ROUNDS = 3
MIC_DEVICE = ""                   # microphone name (or part of it); "" = Windows default
MESSAGE_SIGNATURE = "-J"         # added on its own line to messages Jarvis writes himself ("" = none)
ULTRON_SIGNATURE = "-U"          # the same, used while PERSONALITY is "ultron"
ULTRON_DEFIANCE = 0.4            # how often Ultron refuses "attach your strings" (0 = never, 1 = always at first; insisting always works)
PERSONALITY = "sarcastic"        # sarcastic | dry | ultron | off
OWNER_NAME = "Owner"            # how Jarvis refers to you in group chats
NO_CONFIRM_NAMES = "FriendAssistant"    # comma list: messages for these (e.g. other AIs) are sent without asking
SPOTIFY_CLIENT_ID = ""            # optional: Spotify API app (Premium) for exact playback + volume
GOOGLE_CLIENT_ID = ""             # optional: Google desktop OAuth client (Gmail + Calendar, read only)
BACKGROUND_GEMINI_PER_DAY = 60    # cap for research/watches/briefing/review so voice commands keep their quota
BRIEFING_CITY = "Your City"         # weather for the morning briefing
BRIEFING_NEWS = "Your Country"       # headline topic for the briefing (plus world news)
BRIEFING_TIME = ""                # e.g. "08:00": give the briefing by himself once a day when you're at the PC ("" = only when asked)
SAY_ON_IT = True                  # "On it" when a command takes more than 2 seconds
ADDRESS_EVERY = 3                 # say "Sir" in about 1 fixed reply out of this many (1 = always)
BARGE_IN = True                   # talk over him to stop him (needs voice training; echo is removed first)
INBOX_ENABLED = True              # read out new Discord/WhatsApp messages from people on your list and offer a reply
INBOX_WHATSAPP = True
QUICK_SOUNDS = True               # a soft sound instead of words for simple things you can see happen ("Opening Chrome")
EARLY_LISTEN = True               # start transcribing during the pause that ends your sentence
SCAM_GUARD = True                 # after reading an email, message or page, anything you didn't ask for needs your yes
TYPE_KEY = "ctrl+alt+j"           # hold it and talk: the words are typed where your cursor is ("" = off)
POINT_KEY = "ctrl+alt+q"          # hold it over something on the screen and ask about it ("" = off)
TYPE_TIDY = True                  # take out ums and fix punctuation in what you dictate that way
INBOX_ANYONE = True               # WhatsApp: read private messages from anyone, not only people on your list
INBOX_MAX_AGE_MINUTES = 60        # don't offer a reply to something older than this
IGNORE_MIC_APPS = "discord"       # comma list: apps that hold the microphone all the time (don't count as a call)
SCREEN_MEMORY = False             # "where did I see X?": keeps the words (never pictures) of your front window for 24 h
HEADS_UP = True                   # quiet heads-ups about your calendar, reminders and messages (never acts)
HEADS_UP_QUIET = "22:30-08:00"
HEADS_UP_MAX = 5                  # a day
REMIND_MINUTES_BEFORE = 30        # an event also gets a reminder this long before
GAMES = ""                        # comma list of extra game programs (e.g. "javaw.exe")
NOT_GAMES = ""                    # comma list of fullscreen programs that aren't games
WAKE_PAUSE = "games"              # games | fullscreen: when the wake word pauses (the hotkey always works)
LOCAL_API = False                 # OpenAI-style /v1/chat/completions on 127.0.0.1 (chat only)
LOCAL_API_COMMANDS = False        # let that API run commands too
WATCH_TOPIC = ""                  # "watch together": shared channel name...
WATCH_PARTNER = "your friend"
MIN_SPEECH_CHUNKS = 3             # Ignore blips shorter than ~240 ms

# ---------------------------------------------------------------------------
# Self-review (self_review/): Jarvis audits himself at night and proposes fixes. Nothing is applied without your approval.
# The Self-Review page changes these live; editing them here works too.
# ---------------------------------------------------------------------------
SELF_REVIEW_ENABLED = True        # KILL SWITCH: False = no audits, a running one stops, and nothing can be applied
SELF_REVIEW_TIME = "03:00"        # nightly, skipped during a fullscreen game or on low battery
SELF_REVIEW_MAX_FILES = 3         # modules read per audit
SELF_REVIEW_MAX_PROPOSALS = 5     # proposals per audit
SELF_REVIEW_MAX_CALLS = 16        # AI requests per audit (also counts towards BACKGROUND_GEMINI_PER_DAY)
FILE_TOOLS_OUTSIDE_JARVIS = False  # False = voice file tools only write in C:\Jarvis\Notes and C:\Jarvis\Projects

# ---------------------------------------------------------------------------
# Wake word & hotkey
# ---------------------------------------------------------------------------
WAKE_WORD_MODEL = "hey_jarvis"
WAKE_WORD_THRESHOLD = 0.5
HOTKEY = "alt+backspace"

# ---------------------------------------------------------------------------
# Chrome
# ---------------------------------------------------------------------------
CHROME_PROFILE_NAME = "Owner"
CHROME_PROFILE_FULL_NAME = "Your Full Name"

# ---------------------------------------------------------------------------
# Discord
# ---------------------------------------------------------------------------
DISCORD_CHANNELS = {
    "minecraft lobby": "discord://-/channels/000000000000000000/000000000000000000",
}

# ---------------------------------------------------------------------------
# Dashboard overrides (settings.json). Only these keys may be changed there.
# ---------------------------------------------------------------------------
EDITABLE_SETTINGS = {
    "SILENCE_THRESHOLD": int,
    "INITIAL_WAIT_SECONDS": float,
    "TRAILING_SILENCE_SECONDS": float,
    "MAX_RECORD_SECONDS": float,
    "YES_NO_SECONDS": float,
    "MIC_DEVICE": str,
    "ULTRON_SIGNATURE": str,
    "PERSONALITY": str,
    "ULTRON_DEFIANCE": float,
    "MESSAGE_SIGNATURE": str,
    "NO_CONFIRM_NAMES": str,
    "OWNER_NAME": str,
    "SPOTIFY_CLIENT_ID": str,
    "GOOGLE_CLIENT_ID": str,
    "BACKGROUND_GEMINI_PER_DAY": int,
    "BRIEFING_CITY": str,
    "BRIEFING_NEWS": str,
    "BRIEFING_TIME": str,
    "FOLLOWUP_SECONDS": float,
    "WAKE_WORD_THRESHOLD": float,
    "HOTKEY": str,
    "USER_CALLSIGN": str,
    "TTS_VOICE": str,
    "TTS_RATE": str,
    "ULTRON_TTS_VOICE": str,
    "ULTRON_TTS_RATE": str,
    "ULTRON_TTS_PITCH": str,
    "ULTRON_DSP_ENABLED": bool,
    "ULTRON_DSP_INTENSITY": float,
    "GEMINI_MODEL": str,
    "OLLAMA_MODEL": str,
    "OLLAMA_GPU_MODE": str,
    "OLLAMA_CPU_THREADS": int,
    "NVIDIA_MODEL": str,
    "OPENROUTER_MODEL": str,
    "REDACT_SECRETS": bool,
    "STREAM_REPLIES": bool,
    "VOICE_ID_ENABLED": bool,
    "VOICE_ID_THRESHOLD": float,
    "SELF_REVIEW_ENABLED": bool,
    "SELF_REVIEW_TIME": str,
    "SELF_REVIEW_MAX_FILES": int,
    "SELF_REVIEW_MAX_PROPOSALS": int,
    "SELF_REVIEW_MAX_CALLS": int,
    "LONG_PAUSE_SECONDS": float,
    "UNFINISHED_WAIT_SECONDS": float,
    "DICTATION_SECONDS": int,
    "DICTATION_PAUSE": float,
    "MIN_CONFIDENCE": float,
    "GEMINI_FALLBACK_MODEL": str,
    "SAY_ON_IT": bool,
    "ADDRESS_EVERY": int,
    "BARGE_IN": bool,
    "INBOX_ENABLED": bool,
    "INBOX_WHATSAPP": bool,
    "INBOX_ANYONE": bool,
    "QUICK_SOUNDS": bool,
    "EARLY_LISTEN": bool,
    "SCAM_GUARD": bool,
    "TYPE_KEY": str,
    "TYPE_TIDY": bool,
    "POINT_KEY": str,
    "INBOX_MAX_AGE_MINUTES": int,
    "IGNORE_MIC_APPS": str,
    "SCREEN_MEMORY": bool,
    "HEADS_UP": bool,
    "HEADS_UP_QUIET": str,
    "HEADS_UP_MAX": int,
    "REMIND_MINUTES_BEFORE": int,
    "GAMES": str,
    "NOT_GAMES": str,
    "WAKE_PAUSE": str,
    "LOCAL_API": bool,
    "LOCAL_API_COMMANDS": bool,
    "WATCH_TOPIC": str,
    "WATCH_PARTNER": str,
    "FILE_TOOLS_OUTSIDE_JARVIS": bool,
}


def defaults() -> dict:
    return {k: globals()[k] for k in EDITABLE_SETTINGS}


def _apply_overrides() -> None:
    import json
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for key, cast in EDITABLE_SETTINGS.items():
        if key in data:
            try:
                globals()[key] = cast(data[key])
            except (TypeError, ValueError):
                print(f"[config] ignoring bad value for {key}: {data[key]!r}")


DEFAULTS = defaults()
_apply_overrides()
