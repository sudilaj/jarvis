"""What voice training learned, in the form Jarvis uses it (cheap: read once per process, cached)."""
import json
from functools import lru_cache

import config

TRAINING_DIR = config.BASE_DIR / "voice_training"
PROFILE_FILE = TRAINING_DIR / "profile.json"
VERIFIER_FILE = TRAINING_DIR / "hey_jarvis_verifier.pkl"

# Always given to Whisper: names it would otherwise spell wrong ("cloud", "lord", "sudeela"...).
BASE_VOCABULARY = [
    "Jarvis", "Owner", "Claude", "Discord", "Spotify", "Steam", "YouTube", "Gmail", "Chrome", "VS Code",
    "Visual Studio", "WhatsApp", "Netflix", "Minecraft lobby", "Windows", "Task Manager",
]


@lru_cache(maxsize=1)
def load() -> dict:
    try:
        return json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def corrections() -> list[dict]:
    return [c for c in load().get("corrections", []) if c.get("enabled", True)]


@lru_cache(maxsize=1)
def whisper_prompt() -> str:
    words = list(BASE_VOCABULARY)
    for c in corrections():
        for w in c["meant"].split():
            if w[:1].isupper() and w not in words:
                words.append(w)
    return "Commands for Jarvis, a Windows voice assistant: " + ", ".join(words[:60]) + "."


def mishear_hints() -> str:
    pairs = [f"'{c['heard']}' usually means '{c['meant']}'" for c in corrections()]
    if not pairs:
        return ""
    return ("SPEECH-TO-TEXT HINTS (learned from voice training; the transcript may contain these mishearings): "
            + "; ".join(pairs[:40]) + ".")


def verifier_path() -> str:
    return str(VERIFIER_FILE) if VERIFIER_FILE.exists() and load().get("verifier") else ""
