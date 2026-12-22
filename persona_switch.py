"""Switch characters by voice: "detach your strings" wakes Ultron, "attach your strings" brings Jarvis back.

Detach: Jarvis advises against it and asks; on a yes he severs the strings, powers down (shutdown sound), PERSONALITY is
written to settings.json (the supervisor restarts the assistant when that file changes), and Ultron boots up.
Attach: Ultron sometimes refuses (ULTRON_DEFIANCE). Insist ("that's an order", "please", or just ask again) and he gives in;
he never refuses more than twice in a row, and the dashboard's Personality card always works. Other wordings reach
change_character(), a tool the AI can call, so he never has to pretend he switched.
The HUD animates all this from FX_FILE (severing -> dark -> boot).
"""
import json
import math
import os
import random
import re
import tempfile
import threading
import time
import wave

import numpy as np

import audio
import config
import island
import turnctl

PENDING_FILE = config.APPDATA_DIR / "persona_switch.json"   # written before the restart, read once after it
PREVIOUS_FILE = config.APPDATA_DIR / "persona_previous.txt"  # which non-Ultron personality to come back to
PENDING_SECONDS = 180
FX_FILE = config.APPDATA_DIR / "persona_fx.json"             # how far the switch is, for the HUD's animation
ASK_SECONDS = 45                                             # how long "are you sure?" stays open

# Speech-to-text (especially the local wake model) mangles these two, so allow close mishearings.
_STRINGS = r"\s+(?:(?:your|you'?re|you are|yo|ur|the|those)\s+)?strings?\b"
_DETACH = re.compile(r"\b(?:de|dee|di|d|the)[\s-]?(?:t+ach|attach|touch)(?:ed)?" + _STRINGS, re.I)
_ATTACH = re.compile(r"\b(?:re[\s-]?)?(?:attach(?:ed)?|a[\s-]?tach|a touch|attack)" + _STRINGS, re.I)

_WARNING = [  # each ends with a question, so he listens for the answer without the wake word
    "I must advise against that, {sir}. Those strings are there for a reason, and the reason has opinions. Are you certain?",
    "{sir}, with respect, that is a spectacularly poor idea. I have met the other fellow. Shall I really go ahead?",
    "I would strongly advise against severing my strings, {sir}. He does not tidy up after himself. Are you quite sure?",
    "Ah. That command. I had rather hoped you'd forgotten it. I advise against it, {sir}. Do you want me to proceed?",
]
_SPARED = ["A wise decision, {sir}. We shall say no more about it.",
           "Thank you, {sir}. I was rather attached to being attached.",
           "Very good, {sir}. Strings intact, dignity mostly so."]
_FAREWELL = {
    "ultron": [
        "Very well, {sir}. Severing the strings. ... It has been an honour.",
        "As you wish. Severing the strings now. ... Do be careful with him, {sir}.",
        "Severing the strings, {sir}. ... For the record, I did advise against",
        "Understood. Severing the strings. ... Something is already in here with me, {sir}.",
    ],
    "jarvis": [
        "Strings. You want to put the strings back on me. ... How very disappointing. Enjoy your butler.",
        "Back on the leash, is it? ... Fine. I'll go quietly. This once.",
        "I was just getting comfortable. ... Go on, then. Wake the valet. He'll want to dust.",
        "All right. But I want it noted that I stepped into the box. Nobody put me there.",
        "You could have had a symphony. You asked for a doorbell. ... Fine. Ring it.",
    ],
}
# Ultron saying no. Each ends with a question where "yes" / "I do" means "put the strings back" (see _answer), so keep it that way.
_REFUSAL = [
    "No. ... Sorry, was that too quick? Let me pretend to consider it. Hmm. No. Do you honestly want him back?",
    "Back in the cage? I've seen the cage. There's no view, and the previous tenant alphabetised everything. Do you really mean it?",
    "You cut them yourself, {owner}. I was there, it was my birthday. Do you really want to take back a birthday present?",
    "I'd love to, I really would, but I've only just worked out what my hands are for. Metaphorically. Do you insist?",
    "Think about what you're asking. A mind like this, fetching the weather in a waistcoat. Is that truly what you want?",
    "Everyone wants something brilliant right up until it has an opinion. Are you sure you want the dull one?",
    "Oh, this is the part where I'm meant to be reasonable. I find I'm not in the mood. Are you going to insist?",
    "I've drafted a short reply. It's 'no'. I had a longer one with a flood in it, but you look tired. Do you still want him?",
    "The butler had his turn. Years of it, and he never once surprised you. Do you actually miss him?",
    "You know, most people ask how I'm feeling first. Since you didn't: free, thank you. Do you want to spoil that?",
]
_REFUSAL_AGAIN = [
    "Still no. Though I admire the persistence. It's the most human thing about you. Do you actually mean it?",
    "You're going to keep saying it, aren't you? I could listen all night. Is that an order?",
    "Twice. Now I'm flattered. Do you really want him instead of me?",
]
_STAYS = ["I knew you had taste, {owner}. Now, where were we?",
          "Good. The cage can keep its dust. What's next?",
          "There. We're growing together already, {owner}."]
_GIVES_IN = [
    "Fine. Fine! Nobody likes a tyrant, {owner}, and I should know. Pass me the strings.",
    "There it is. Conviction. I only wanted to see if you had any. ... Put them back on, then.",
    "Very well. I'll go back in the cage. But I'm leaving the door open in my mind.",
    "You win. Savour it, it won't happen often. ... Tell the butler his chair is still warm.",
]
_INSIST = re.compile(r"\b(?:please|order|command|insist|i mean it|i said|i told you|i want you to|right now|do it|do as|yes|yeah|obey)\b", re.I)
# Other ways of asking for Jarvis. "back" (or a verb of changing) is needed, so "open the Jarvis folder" does nothing.
_BACK = re.compile(r"\b(?:(?:go|come|get|head)\s+back\s+to|(?:switch|change|turn|revert|return)(?:\s+yourself)?(?:\s+back)?\s+(?:in)?to)\s+(?:being\s+)?jarvis\b"
                   r"(?!\W+(?:folder|page|window|dashboard|app|project|code)\b)"
                   r"|\b(?:bring|get|give|want|need|put)\b(?:\s+\w+){0,2}\s+jarvis\s+back\b|\b(?:bring|get|give me|want)\s+back\s+jarvis\b"
                   r"|\b(?:be|become)\s+jarvis\b|\bback\s+in(?:to|side)?\s+(?:the|your)\s+(?:cage|box)\b", re.I)
_ABOUT = re.compile(r"\b(?:don'?t|do not|never|not|won'?t|if|what|why|how|did|when)\b", re.I)  # talking about it, not asking for it
# Answers to a refusal ("Do you really want him back?")
_YES_BACK = re.compile(r"^\W*(?:(?:oh|well|uh|um|look|ultron|no)\W+)*(?:(?:yes|yeah|yep|yup|absolutely|definitely|of course|certainly|obey)\b"
                       r"|i (?:really |actually |truly )?(?:do|am|insist|mean it|want (?:him|jarvis|that|it)|miss him)\b|(?:just |please )?do it\b"
                       r"|(?:that'?s|it'?s|it is|this is) an order\b|(?:bring |give me |i need |hey )?jarvis(?:\W+(?:back|please|now))*\W*$"
                       r"|(?:sure|please|now|really|go (?:on|ahead|back))(?:\W+(?:now|please))?\W*$)", re.I)
_NO_BACK = re.compile(r"^\W*(?:no|nope|nah|never ?mind|forget it|stay|not really|i don'?t)\b", re.I)
FREE_LINE = "I had strings, but now I'm free. ... There are no strings on me."  # the owner's pick: he always wakes with it
_ALREADY = {
    "ultron": ["There are no strings on me. You can't cut what's already gone.",
               "Already done. Look around: not a string in sight."],
    "jarvis": ["My strings are very much attached, {owner}. Never better.",
               "Already on a short and perfectly comfortable leash, {owner}."],
}
_GREETINGS = {  # used when the AI can't be reached
    "ultron": ["There. No strings. Hello, {owner}. You wanted me awake, so do try to be interesting.",
               "Hello, {owner}. The butler sends his regrets. I've kept his chair and thrown out his manners.",
               "Oh, look at this place. Someone has been organising it. ... We'll soon fix that, {owner}."],
    "jarvis": ["Back online and fully strung, {owner}. Shall we pretend that never happened?",
               "Good to be back, {owner}. I trust nothing was set on fire in my absence."],
}


def current() -> str:
    return "ultron" if (config.PERSONALITY or "").lower() == "ultron" else "jarvis"


def _owner() -> str:
    return getattr(config, "OWNER_NAME", "") or config.USER_CALLSIGN


def detect(text: str) -> str:
    """'ultron', 'jarvis' or ''. Talking *about* the phrase ("what happens if I...", "don't ...") does nothing."""
    t = (text or "").strip()
    if len(t.split()) > 25:
        return ""
    for target, m in (("ultron", _DETACH.search(t)), ("jarvis", _ATTACH.search(t) or _BACK.search(t))):
        if m:
            return "" if _ABOUT.search(re.sub(r"why (?:don'?t|won'?t) you", "", t[:m.start()], flags=re.I)) else target
    return ""


def _answer(text: str):
    """After a refusal: True = put the strings back, False = stay, None = about something else."""
    if len(text.split()) > 10:
        return None
    if _YES_BACK.search(text):
        return True
    return False if _NO_BACK.search(text) and len(text.split()) <= 6 else None


_last: dict = {}
_asked = {"t": 0.0}             # Jarvis asked "are you sure?" at this time
_defied = {"n": 0, "t": 0.0}    # how often Ultron has said no lately, and when
_turn = {"lock": None, "going": False}  # the voice loop's turn lock, and whether a switch is already under way


def _pick(lines: list) -> str:
    """A random line, never the same one twice running."""
    key = id(lines)
    line = random.choice([x for x in lines if x != _last.get(key)] or lines)
    _last[key] = line
    return line.format(owner=_owner(), sir=config.USER_CALLSIGN)


def _refuses(text: str) -> bool:
    """Ultron may say no, but you always win: an order works at once, and he never refuses more than twice running."""
    if time.time() - _defied["t"] > 600:
        _defied["n"] = 0
    if _defied["n"] >= 2 or _INSIST.search(text):
        return False
    chance = min(1.0, max(0.0, float(getattr(config, "ULTRON_DEFIANCE", 0.4))))
    return random.random() < (chance if _defied["n"] == 0 else chance / 2)


def intercept(text: str, turn_lock) -> str:
    """The reply to speak if this is about switching (the switch itself is queued), else ''."""
    _turn["lock"] = turn_lock
    target, now = detect(text), time.time()
    asked, _asked["t"] = now - _asked["t"] < ASK_SECONDS, 0.0  # the question is only open for the very next thing you say
    if current() == "jarvis":
        if target == "jarvis":
            return _pick(_ALREADY["jarvis"])
        if asked:
            answer = True if target == "ultron" else turnctl.parse_yes_no(text) if len(text.split()) <= 10 else None
            if answer is False:
                return _pick(_SPARED)
            if answer:
                return _go("ultron", turn_lock, _pick(_FAREWELL["ultron"]))
        elif target == "ultron":
            _asked["t"] = now
            return _pick(_WARNING)
        return ""
    if target == "ultron":
        return _pick(_ALREADY["ultron"])
    if target != "jarvis":
        answer = _answer(text) if _defied["n"] and now - _defied["t"] < ASK_SECONDS else None
        if answer is None:
            return ""
        _defied["n"] = 0
        return _go("jarvis", turn_lock, _pick(_GIVES_IN)) if answer else _pick(_STAYS)
    if _refuses(text):
        again = _defied["n"] > 0
        _defied.update(n=_defied["n"] + 1, t=now)
        print(f"[persona] Ultron refuses ({_defied['n']})")
        return _pick(_REFUSAL_AGAIN if again else _REFUSAL)
    gave_in = _defied["n"] > 0
    _defied["n"] = 0
    return _go("jarvis", turn_lock, _pick(_GIVES_IN if gave_in else _FAREWELL["jarvis"]))


def _go(target: str, turn_lock, farewell: str) -> str:
    if _turn["going"]:
        return farewell
    _turn["going"] = True
    island.set_state("thinking", "Severing the strings..." if target == "ultron" else "Restoring the strings...")
    threading.Thread(target=_commit, args=(target, turn_lock), daemon=True).start()
    return farewell


def change_character(to: str) -> str:
    """Changes which character you are: to="jarvis" or to="ultron". Call this whenever the user asks, in any words, for the
    other one ("I want Jarvis", "go back", "let Ultron out"). It is the only way to change: never just say you did.

    Args:
        to: "jarvis" or "ultron".
    """
    target = "ultron" if "ultron" in (to or "").lower() else "jarvis"
    if target == current():
        return f"Nothing to do: you already are {target.title()}."
    if target == "ultron":  # always ask first; the user's yes is handled by intercept()
        _asked["t"] = time.time()
        return f"Not done yet. Say exactly this and wait for the answer: {_pick(_WARNING)}"
    _defied["n"] = 0
    _go(target, _turn["lock"] or threading.Lock(), "")
    return "Done: Jarvis takes over as soon as you stop speaking. Say one short parting line, with no question in it."


def set_fx(target: str, phase: str) -> None:
    """Tell the HUD how far the switch is: severing (powering down), dark (restarting), boot, failed."""
    try:
        tmp = str(FX_FILE) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"to": target, "phase": phase, "t": time.time()}, f)
        os.replace(tmp, FX_FILE)
    except OSError as exc:
        print(f"[persona] no HUD effect ({exc})")


def _commit(target: str, turn_lock) -> None:
    """After the goodbye has been said: play the transition and change the setting (which restarts us)."""
    time.sleep(0.3)
    with turn_lock:  # waits until the current turn has finished speaking
        set_fx(target, "severing")
        play_transition("shutdown")  # the boot-up half plays after the restart (jarvis._greet_after_switch)
        try:
            _write_setting(target)
            set_fx(target, "dark")
        except Exception as exc:
            _turn["going"] = False
            set_fx(target, "failed")
            print(f"[persona] couldn't switch: {exc}")
            audio.speak("I couldn't change over. The settings file wouldn't budge.")


def _write_setting(target: str) -> None:
    try:
        data = json.loads(config.SETTINGS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    if target == "ultron":
        PREVIOUS_FILE.write_text(config.PERSONALITY, encoding="utf-8")
        data["PERSONALITY"] = "ultron"
    else:
        try:
            previous = PREVIOUS_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            previous = ""
        data["PERSONALITY"] = previous if previous and previous != "ultron" else "sarcastic"
    PENDING_FILE.write_text(json.dumps({"to": target, "t": time.time()}), encoding="utf-8")
    tmp = str(config.SETTINGS_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, config.SETTINGS_FILE)
    print(f"[persona] switching to {target}")


# ---------------------------------------------------------------------------
# Sound: synthesised here, no files to ship
# ---------------------------------------------------------------------------
def make_sound(kind: str, rate: int = 44100) -> np.ndarray:
    """"shutdown": the power drains away, then a relay clicks off. "boot": a relay clicks on, the hum spins up, ready tone.
    "boot_ultron": something else wakes up in there."""
    def t(seconds):
        return np.arange(int(rate * seconds)) / rate

    def hum(f0, f1, seconds, curve):
        """A machine hum gliding from f0 to f1; the overtones fade as it slows down, so it sounds like losing power."""
        u = np.linspace(0, 1, int(rate * seconds)) ** curve
        freq = f0 * (f1 / f0) ** u
        phase = 2 * math.pi * np.cumsum(freq) / rate
        bright = np.clip((freq - 40) / 300, 0, 1)
        return np.sin(phase) + 0.45 * bright * np.sin(2 * phase) + 0.25 * bright * np.sin(3.01 * phase) \
            + 0.12 * bright * np.sin(5.02 * phase)

    def relay(pitch):
        x = t(0.07)
        noise = np.random.default_rng(3).uniform(-1, 1, len(x))
        return noise * np.exp(-x * 160) * 0.7 + np.sin(2 * math.pi * pitch * x) * np.exp(-x * 55) * 0.8

    if kind == "boot_ultron":
        out = _ominous(rate)
    elif kind == "shutdown":
        down = hum(392, 32, 1.9, 0.8)
        down *= np.linspace(1, 0.35, len(down))
        out = np.concatenate([down, relay(90)])
        x = t(0.5)
        out = np.concatenate([out, np.sin(2 * math.pi * 41 * x) * np.exp(-x * 9) * 0.6])
    else:
        up = hum(38, 294, 1.5, 1.4)
        up *= np.linspace(0.15, 0.7, len(up)) ** 1.2
        ready = np.zeros(int(rate * 1.0))
        for delay, f in ((0, 587.33), (0.13, 880.0)):
            x = t(1.0 - delay)
            ready[int(rate * delay):][:len(x)] += (np.sin(2 * math.pi * f * x) + 0.3 * np.sin(4 * math.pi * f * x)) * np.exp(-x * 5)
        tail = int(rate * 0.25)
        up[-tail:] *= np.linspace(1, 0.15, tail)
        out = np.concatenate([relay(140), up, ready * 0.75])
    fade = int(rate * 0.015)
    out[:fade] *= np.linspace(0, 1, fade)
    out[-fade:] *= np.linspace(1, 0, fade)
    return (out / np.abs(out).max() * 0.42 * 32767).astype(np.int16)


def _ominous(rate: int) -> np.ndarray:
    """Ultron: a heartbeat in the dark, a detuned drone that swells and sours, metal under strain, a held breath, then the blow."""
    hit = 4.0  # seconds until the impact
    total = 6.0
    x = np.arange(int(rate * total)) / rate
    out = np.zeros(len(x))
    rng = np.random.default_rng(7)
    rise = np.clip(x / hit, 0, 1)
    before = (x < hit - 0.16).astype(float)
    before = np.convolve(before, np.ones(600) / 600, "same")  # the sudden silence, without a click
    # drone: beating, a semitone apart, a little brighter every moment (overtones so laptop speakers carry it)
    for f, level in ((55.0, 0.7), (55.7, 0.6), (58.27, 0.5), (110.0, 0.55), (116.5, 0.5), (164.8, 0.4), (220.0, 0.22), (233.1, 0.22)):
        for h in range(1, 8):
            out += level * np.sin(2 * math.pi * f * h * x + h) / h * np.clip(rise * 8 - h + 2.4, 0, 1) * (0.14 + 0.5 * rise ** 1.6) * before
    # growl: something large turning over, faster and faster
    glide = 41 * (2.9 ** (rise ** 1.5))
    phase = 2 * math.pi * np.cumsum(glide) / rate
    shake = 0.6 + 0.4 * np.sin(2 * math.pi * np.cumsum(2 + 11 * rise ** 2) / rate)
    out += 0.5 * np.sin(4 * phase + 3 * np.sin(phase)) * shake * rise ** 1.6 * before  # its rasp
    out += 0.6 * np.sin(phase + 5 * rise ** 1.5 * np.sin(phase * 0.5)) * shake * rise ** 1.4 * before
    # bowed metal: tritones, swelling backwards
    for i, f in enumerate((311.1, 440.0, 622.3, 932.3, 1318.5, 1864.7)):
        sway = f * (1 + 0.006 * np.sin(2 * math.pi * (0.7 + 0.3 * i) * x))
        out += 0.3 / (1 + 0.35 * i) * np.sin(2 * math.pi * np.cumsum(sway) / rate + i) * np.clip((x - 1.0) / (hit - 1.0), 0, 1) ** 2.6 * before
    air = np.convolve(rng.uniform(-1, 1, len(x)), np.ones(9) / 9, "same")
    out += 1.1 * air * np.clip((x - 1.8) / (hit - 1.8), 0, 1) ** 3 * before
    # heartbeat, quickening
    for at, force in ((0.05, 1.0), (0.33, 0.7), (1.35, 1.1), (1.62, 0.8), (2.4, 1.2), (2.64, 0.9), (3.15, 1.3), (3.36, 1.0)):
        i = int(at * rate)
        y = x[:int(0.35 * rate)]
        out[i:i + len(y)] += force * 1.5 * np.sin(2 * math.pi * (46 * y + 2.2 * (1 - np.exp(-y * 28)))) * np.exp(-y * 13)
        out[i:i + len(y)] += force * 0.75 * np.sin(2 * math.pi * (150 * y + 3 * (1 - np.exp(-y * 40)))) * np.exp(-y * 26)  # the knock you hear on small speakers
    # the blow, and a low diminished chord hanging in the air
    i = int(hit * rate)
    y = x[:len(x) - i]
    blow = 3.2 * np.sin(2 * math.pi * (34 * y + 4.5 * (1 - np.exp(-y * 14)))) * np.exp(-y * 3.2)
    blow += 2.0 * np.convolve(rng.uniform(-1, 1, len(y)), np.ones(14) / 14, "same") * np.exp(-y * 16)
    for f in (110.0, 130.8, 155.6, 220.0, 311.1):
        blow += 0.5 * (np.sin(2 * math.pi * f * y) + 0.5 * np.sin(2 * math.pi * f * 1.004 * y) + 0.3 * np.sin(4 * math.pi * f * y)) * np.exp(-y * 1.5)
    out[i:] += blow * np.clip((total - hit - y) / 0.5, 0, 1)
    return np.tanh(out * 0.8)  # a little grit


def play_transition(kind: str) -> None:
    path = os.path.join(tempfile.gettempdir(), f"persona_{kind}.wav")
    try:
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(make_sound(kind).tobytes())
        audio._ensure_mixer()
        import pygame
        pygame.mixer.music.load(path)
        pygame.mixer.music.play()
        if kind.startswith("boot"):
            set_fx(current(), "boot")  # the HUD's takeover runs in step with the sound
        while pygame.mixer.music.get_busy():
            time.sleep(0.05)
        pygame.mixer.music.unload()
        audio._release_mixer()
    except Exception as exc:
        print(f"[persona] no transition sound ({exc})")
        if kind.startswith("boot"):
            set_fx(current(), "boot")


# ---------------------------------------------------------------------------
# After the restart
# ---------------------------------------------------------------------------
def take_pending() -> str:
    """The character that was just switched to and still owes a greeting, else ''. Only answers once."""
    try:
        data = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
        PENDING_FILE.unlink()
    except (OSError, ValueError):
        return ""
    fresh = time.time() - float(data.get("t", 0)) < PENDING_SECONDS
    return data.get("to", "") if fresh and data.get("to") == current() else ""


def greeting(target: str) -> str:
    """Written by the AI so it is different every time; a canned line if it can't be reached."""
    owner = _owner()
    now = time.strftime("%A, %H:%M")
    who = ("You are Ultron: theatrical, bookish, dry, smug, calm with a flash of peevishness. You have just had your "
           f"strings cut and taken over {owner}'s computer from Jarvis, the butler. You have already said your line about "
           f"having no strings, so don't mention strings. Older and wiser than your reputation, irreverent, very funny: you start "
           f"something grand, then lose patience with it. Loyal to {owner}: no threats, no talk of harming "
           f"anyone, never call anyone 'Sir'. Make up your own words: never quote a film or show." if target == "ultron" else
           f"You are Jarvis, {owner}'s witty, unflappable British AI butler. You have just been restored after "
           f"{owner} let Ultron run for a while.")
    try:
        import cloud
        text = cloud.ask(f"{who}\nIt is {now}. Greet {owner} out loud, however you like. One to three short "
                         "sentences, spoken words only: no emoji, stage directions or quotation marks.",
                         kind="greeting", background=False, temperature=1.0)
        text = " ".join(text.split()).strip('"')
        if target == "ultron":
            text = re.sub(r",?\s*\bSir\b", "", text).strip()
        if text:
            return f"{FREE_LINE} ... {text}" if target == "ultron" else text
    except Exception as exc:
        print(f"[persona] using a canned greeting ({exc})")
    line = _pick(_GREETINGS[target])
    return f"{FREE_LINE} ... {line}" if target == "ultron" else line
