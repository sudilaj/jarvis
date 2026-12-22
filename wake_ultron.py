"""'Hey Ultron' wake word for Ultron mode. CPU only, 0 VRAM, nothing runs while the room is quiet.

openwakeword only ships a 'hey_jarvis' model, so in Ultron mode we listen differently: the loud-enough sounds the mic
hears are cut into short utterances, and each one is transcribed locally with faster-whisper (the cached 'base' model,
int8, 2 CPU threads, never the GPU). If the first words are 'hey ultron' it fires, and any command said in the same
breath ("Hey Ultron, open Chrome") is passed along too.
"""
import difflib
import re
import time
import wave
from collections import deque

import numpy as np

import config

_MODEL = None
_PROMPT = "Hey Ultron."
_ALIASES = {"ultron", "altron", "oltron", "ultran", "ultrin", "altran", "ultrone", "ultern", "hultron", "ultrun", "ultr0n"}
_HEY = {"hey", "hay", "hi", "hei", "okay", "ok", "yo", "hello", "a", "eh", "he", "hate"}

PRE_ROLL = 4            # chunks kept from before the sound began (~0.3 s)
END_SILENCE = 6         # quiet chunks that end an utterance (~0.5 s)
MIN_CHUNKS = 5          # shorter blips are ignored (~0.4 s)
MAX_CHUNKS = 62         # longer than ~5 s is cut off
MIN_GAP = 0.8           # seconds between two transcriptions at most


def _model():
    global _MODEL
    if _MODEL is None:
        from faster_whisper import WhisperModel
        _MODEL = WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=2, num_workers=1,
                              local_files_only=True)
    return _MODEL


def transcribe(pcm: np.ndarray) -> str:
    audio = pcm.astype(np.float32) / 32768.0
    segs, _ = _model().transcribe(audio, language="en", beam_size=1, vad_filter=False, initial_prompt=_PROMPT,
                                  condition_on_previous_text=False, no_speech_threshold=0.5, temperature=0.0)
    return " ".join(s.text.strip() for s in segs).strip()


def match(text: str):
    """Return (fired, rest). Fires when 'ultron' (or a close mishearing) is among the first three words."""
    words = re.findall(r"[a-z0-9']+", (text or "").lower())
    for i, w in enumerate(words[:3]):
        if w in _ALIASES or difflib.SequenceMatcher(None, w, "ultron").ratio() >= 0.8:
            if i > 0 and not all(x in _HEY for x in words[:i]):
                continue
            tail = re.split(r"ultron|" + re.escape(w), text, maxsplit=1, flags=re.I)[-1]
            return True, tail.strip(" ,.!?-:;")
    return False, ""


class UltronWake:
    def __init__(self):
        self.pre = deque(maxlen=PRE_ROLL)
        self.buf: list = []
        self.quiet = 0
        self.last = 0.0
        self.clip: np.ndarray | None = None  # audio of the utterance that fired (for the speaker check)

    def warm(self) -> None:
        _model()

    def reset(self) -> None:
        self.pre.clear(); self.buf = []; self.quiet = 0

    def feed(self, chunk: np.ndarray, rms: float):
        """Call with every mic chunk. Returns None, or (True, rest_of_sentence) when 'Hey Ultron' was heard."""
        loud = rms > config.SILENCE_THRESHOLD
        if not self.buf:
            if not loud:
                self.pre.append(chunk.copy())
                return None
            self.buf = list(self.pre) + [chunk.copy()]
            self.quiet = 0
            return None
        self.buf.append(chunk.copy())
        self.quiet = 0 if loud else self.quiet + 1
        if self.quiet < END_SILENCE and len(self.buf) < MAX_CHUNKS:
            return None
        clip = np.concatenate([c.flatten() for c in self.buf])
        voiced = len(self.buf) - self.quiet
        self.reset()
        if voiced < MIN_CHUNKS or time.time() - self.last < MIN_GAP:
            return None
        self.last = time.time()
        try:
            text = transcribe(clip)
        except Exception as exc:
            print(f"[wake] ultron listener error: {exc}")
            return None
        fired, rest = match(text)
        if fired:
            self.clip = clip
            print(f"[wake] hey ultron (heard {text!r})")
            return True, rest
        return None

    def save_clip(self, path: str) -> str:
        with wave.open(path, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(config.SAMPLE_RATE)
            w.writeframes((self.clip if self.clip is not None else np.zeros(0, np.int16)).astype(np.int16).tobytes())
        return path


class NullWake:
    """Stands in for openwakeword while Ultron mode is on (no Jarvis wake word, no model loaded)."""
    def reset(self): pass
