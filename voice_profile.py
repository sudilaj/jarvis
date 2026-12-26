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
    "Visual Studio", "WhatsApp", "Valorant", "Netflix", "Minecraft lobby", "Windows", "Task Manager",
]


@lru_cache(maxsize=1)
def load() -> dict:
    try:
        return json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def corrections() -> list[dict]:
    return [c for c in load().get("corrections", []) if c.get("enabled", True)
            and not set(c.get("heard", "").lower().split()) <= SMALL_WORDS]


def _people() -> list[str]:
    out = []
    try:
        import people
        out += people.hint_names()
    except Exception:
        pass
    try:  # "log in to Night Owl on Valorant" came back as "night owl on weather"
        import riot_store
        out += riot_store.names()[:4]
    except Exception:
        pass
    return out


def whisper_prompt() -> str:
    """Hint words, most important first: my name, people, the rest. Kept under ~90 tokens: Whisper shares its limit
    between the hints and the answer, and too many hints cut your sentence short."""
    words = BASE_VOCABULARY[:2] + _people() + BASE_VOCABULARY[2:]
    for c in corrections():
        words += [w for w in c["meant"].split() if w[:1].isupper()]
    out, used = [], 12
    for w in words:
        cost = max(1, round(len(w) / 3.5)) + 1
        if w.lower() in (o.lower() for o in out) or used + cost > 90:
            continue
        out.append(w)
        used += cost
    return "Commands for Jarvis, a Windows voice assistant: " + ", ".join(out) + "."


# small words must never be learned or swapped: "the" -> "my" once damaged every sentence in a sister project
SMALL_WORDS = set("a an the my your his her its our their to of in on at for with and or but is are was be do does did it this that "
                  "i you he she we they me him us them can could will would should go get one two room new up down off out".split())


def mishear_hints() -> str:
    pairs = [f"'{c['heard']}' usually means '{c['meant']}'" for c in corrections()]
    if not pairs:
        return ""
    return ("SPEECH-TO-TEXT HINTS (learned from voice training; the transcript may contain these mishearings): "
            + "; ".join(pairs[:40]) + ".")


def verifier_path() -> str:
    return str(VERIFIER_FILE) if VERIFIER_FILE.exists() and load().get("verifier") else ""
