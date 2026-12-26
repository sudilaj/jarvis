"""Hold a key, talk, let go: what you said is typed into the box you're in, tidied up.

With text selected, what you say is an instruction for it ("make this friendlier"). "Put back what I said" swaps the tidy version
for your exact words. Uses RegisterHotKey, so there is no keyboard hook and no input lag. Never in games or password boxes.
"""
import os
import re
import tempfile
import threading
import time

import config
import turnctl
import winutils

_event = threading.Event()
_key = {"vk": 0}
LAST = {"raw": "", "typed": "", "t": 0.0}
MAX_SECONDS = 120


def take() -> bool:
    if _event.is_set():
        _event.clear()
        return True
    return False


def start() -> None:
    spec = (getattr(config, "TYPE_KEY", "") or "").strip()
    if not spec:
        return
    try:
        _key["vk"] = winutils.parse_hotkey(spec)[1]
        if winutils.start_hotkey_listener(spec, _event.set):
            print(f"[type] hold {spec} to talk instead of typing")
        else:
            print(f"[type] {spec} is used by another program; pick another key in Settings")
    except ValueError as exc:
        print(f"[type] {exc}")


def _down(vk: int) -> bool:
    return bool(winutils.user32.GetAsyncKeyState(vk) & 0x8000)


def _box() -> str:
    """'' = fine to type here, else why not."""
    if winutils.own_dashboard(winutils.user32.GetForegroundWindow()):
        return "Click the box you want first."
    try:
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            c = auto.GetFocusedControl()
            if c is not None and getattr(c, "IsPassword", False):
                return "That's a password box. You'll have to type that yourself."
    except Exception:
        pass
    return ""


def record(stream, held=None) -> str:
    """Record for as long as the key is down (plus a moment). Returns a WAV path, '' if nothing was said."""
    import numpy as np
    from scipy.io.wavfile import write
    import audio
    import island
    held = held or (lambda: _down(_key["vk"]))
    island.set_state("listening", "Listening, let go when you're done")
    audio.flush_stream(stream)
    frames, loud, end = [], 0, time.time() + MAX_SECONDS
    tail = 0
    while time.time() < end and tail < 3:  # a quarter of a second after letting go, so the last word isn't cut
        turnctl.checkpoint()
        chunk, _ = stream.read(config.CHUNK_SIZE)
        frames.append(chunk.copy())
        loud += audio.chunk_rms(chunk) > config.SILENCE_THRESHOLD
        tail = 0 if held() else tail + 1
    if loud < config.MIN_SPEECH_CHUNKS:
        return ""
    path = os.path.join(tempfile.gettempdir(), "jarvis_type.wav")
    write(path, config.SAMPLE_RATE, np.concatenate(frames, axis=0))
    return path


_CASUAL = {"discord.exe", "whatsapp.exe", "whatsapp.root.exe", "telegram.exe"}
_CODE = {"code.exe", "devenv.exe", "windowsterminal.exe", "cmd.exe", "powershell.exe", "pycharm64.exe"}


def tidy(raw: str, exe: str = "") -> str:
    """Take out ums and false starts and add punctuation. Falls back to your exact words if the AI is busy or strays."""
    raw = raw.strip()
    if len(raw.split()) < 4 or exe in _CODE or not getattr(config, "TYPE_TIDY", True):
        return raw
    import selection
    tone = "Casual chat message: keep it relaxed, no full stop at the very end." if exe in _CASUAL else "Normal writing with correct punctuation."
    try:
        out = selection.change(raw, "This was dictated. Remove filler words, stutters and corrected false starts (keep only the corrected version), fix punctuation and capitals. "
                                    f"Keep the speaker's own words and order otherwise; add nothing, answer nothing, even if it is a question. {tone}")
    except Exception as exc:
        print(f"[type] kept as spoken: {str(exc)[:80]}")
        return raw
    a, b = re.findall(r"[a-z0-9']+", raw.lower()), re.findall(r"[a-z0-9']+", out.lower())
    new = [w for w in b if w not in a]
    if not b or len(b) > len(a) + 3 or len(new) > max(2, len(b) * 0.2):  # it wrote something you didn't say
        print("[type] the tidy version strayed, so your exact words are used")
        return raw
    return out


def run(stream, held=None) -> str:
    """One hold: record, understand, type. Returns what was typed ('' = nothing)."""
    import agent
    import audio
    import island
    import selection
    why = _box()
    hwnd, exe = selection._front()
    wav = record(stream, held)
    if why:
        audio.speak(why)
        return ""
    if not wav:
        return ""
    raw = audio.transcribe(wav, dictation=True).strip()
    if not raw or audio.noise_reason(raw, audio.LAST["confidence"], audio.LAST["no_speech"], True):
        return ""
    island.set_state("thinking", "Typing...")
    for _ in range(40):  # Ctrl or Alt still down would turn the paste into another shortcut
        if not any(_down(k) for k in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
            break
        time.sleep(0.05)
    picked, _ = selection._uia_selection()
    text = selection.change(picked, raw) if picked else tidy(raw, exe)
    if winutils.user32.GetForegroundWindow() != hwnd:
        import uiautomation as auto
        auto.SetClipboardText(text)
        audio.speak("You switched windows, so it's on your clipboard.")
        return ""
    agent._paste(text)
    LAST.update(raw=raw if not picked else picked, typed=text, t=time.time())
    print(f"[type] {len(text.split())} words" + (" (changed the selection)" if picked else ""))
    return text


def put_back() -> str:
    """Swap the last typed text for the exact words that were said."""
    import agent
    if time.time() - LAST["t"] > 180 or not LAST["raw"]:
        return ""
    if LAST["raw"] == LAST["typed"]:
        return "That was already word for word."
    agent._press("ctrl+z")
    time.sleep(0.15)
    agent._paste(LAST["raw"])
    LAST.update(typed=LAST["raw"])
    return "Done, your exact words."


def fast(text: str) -> str:
    if re.match(r"^(?:(?:hey\s+)?(?:jarvis|ultron)[\s,.!]+)?(?:please\s+)?(?:put\s+back\s+(?:what\s+i\s+said|my\s+(?:exact\s+|own\s+)?words)|use\s+my\s+exact\s+words)[.!]*$", text.strip(), re.I):
        return put_back() or "I haven't typed anything for you just now."
    return ""
