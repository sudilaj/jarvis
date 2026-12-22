"""Audio I/O: VAD recording, Groq Whisper STT, edge-tts + pygame playback."""
import asyncio
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid

import numpy as np
from scipy.io.wavfile import write as wav_write

import config
import island
import turnctl

# ---------------------------------------------------------------------------
# Text sanitising for TTS
# ---------------------------------------------------------------------------
_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # pictographs, emoticons, transport, symbols & pictographs ext.
    "\U00002600-\U000027BF"  # misc symbols + dingbats (✅ ✔ ★ …)
    "\U0001F1E6-\U0001F1FF"  # flags
    "\U00002B00-\U00002BFF"  # arrows / stars
    "\U0000FE0F\U0000200D"   # variation selector / ZWJ
    "]+",
    flags=re.UNICODE,
)


def sanitize_for_speech(text: str) -> str:
    s = text or ""
    s = re.sub(r"```.*?```", " ", s, flags=re.DOTALL)              # code blocks
    s = re.sub(r"\[([^\]]+)\]\((?:[^)]+)\)", r"\1", s)              # [label](url) -> label
    s = re.sub(r"^\s{0,3}(?:#{1,6}|[-*+]|\d+\.)\s+", "", s, flags=re.MULTILINE)  # headings / bullets
    s = _EMOJI_RE.sub(" ", s)
    s = re.sub(r"[*#`|_~>]+", " ", s)                                # leftover markdown symbols
    # No comma right before the callsign -> no awkward breath pause before "Sir".
    s = re.sub(rf"\s*,\s*({re.escape(config.USER_CALLSIGN)})\b", r" \1", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


# ---------------------------------------------------------------------------
# Playback
# ---------------------------------------------------------------------------
_mixer_ready = False
_mixer_lock = threading.Lock()


def _ensure_mixer() -> None:
    global _mixer_ready
    with _mixer_lock:
        if not _mixer_ready:
            import pygame
            pygame.mixer.init()
            _mixer_ready = True


def _release_mixer() -> None:
    global _mixer_ready
    with _mixer_lock:
        if _mixer_ready:
            import pygame
            pygame.mixer.quit()
            _mixer_ready = False


async def _edge_tts_save(text: str, path: str) -> list[tuple[float, str]]:
    """Saves the MP3 and returns word timings [(start_seconds, word), ...] for live captions."""
    import edge_tts
    import ultron_voice
    voice, rate, pitch = ultron_voice.voice_params()  # Ultron has his own; Jarvis's stay as configured
    communicate = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch, boundary="WordBoundary")
    words: list[tuple[float, str]] = []
    with open(path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                words.append((chunk["offset"] / 1e7, chunk["text"]))
    return words


# ---------------------------------------------------------------------------
# Live captions for the Dynamic Island: the pill wraps onto up to 3 lines (~55 characters each), so the
# reply is shown a 2-3 line chunk at a time, switched in step with the audio.
# ---------------------------------------------------------------------------
CAPTION_CHARS = 120
_BEAT = re.compile(r"\s(?:\.{3}|…)\s")
SENTENCE_BREAK_MIN = 70  # a new sentence only starts a new caption once the current one is this long


def caption_pages(spoken: str, words: list[tuple[float, str]]) -> list[tuple[float, str]]:
    """[(start_seconds, text_of_chunk), ...]. Chunks keep the original punctuation and prefer to end at a
    sentence or comma rather than mid-phrase."""
    spans = []  # (start_s, char_start, char_end) of each spoken word within `spoken`
    cursor = 0
    for start, word in words:
        i = spoken.find(word, cursor)
        if i < 0:
            continue
        spans.append((start, i, i + len(word)))
        cursor = i + len(word)
    if not spans:
        return []

    def end_with_punct(pos: int) -> int:  # include the punctuation/quote right after a word
        while pos < len(spoken) and spoken[pos] in ".,!?;:'\")…":
            pos += 1
        return pos

    pages, first = [], 0
    while first < len(spans):
        last = first
        best_break = None
        while last + 1 < len(spans) and end_with_punct(spans[last + 1][2]) - spans[first][1] <= CAPTION_CHARS:
            if _BEAT.search(spoken[spans[last][2]:spans[last + 1][1]]):
                break  # a dramatic pause ("... ... ..."): what comes next stays hidden until it is said
            ends_sentence = any(c in ".!?" for c in spoken[spans[last][2]:end_with_punct(spans[last][2])])
            if ends_sentence and spans[last][2] - spans[first][1] >= SENTENCE_BREAK_MIN:
                break  # a new sentence starts a new caption
            last += 1
            if spoken[spans[last][2]:end_with_punct(spans[last][2])].strip() and last - first >= 2:
                best_break = last  # a punctuation mark: a natural place to end the chunk
        nxt = last + 1
        # If the chunk is full and a comma/full stop sits in its back half, end there instead.
        if nxt < len(spans) and best_break is not None and best_break < last and \
                spans[best_break][2] - spans[first][1] >= CAPTION_CHARS // 2:
            last = best_break
        text = spoken[spans[first][1]:end_with_punct(spans[last][2])].strip()
        pages.append((spans[first][0], text))
        first = last + 1
    return pages


def _sapi_fallback(text: str) -> None:
    """Offline fallback voice (Windows SAPI) if edge-tts is unreachable."""
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.Speak([Console]::In.ReadToEnd())"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        input=text, text=True, encoding="utf-8",
        # pythonw has no console handles to inherit: without explicit stdout/stderr this failed with WinError 50
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW, check=False, timeout=120,
    )


def speak(text: str, interrupt_event: threading.Event | None = None) -> None:
    """Speak text (blocking). If interrupt_event gets set (push-to-talk), playback stops early."""
    spoken = sanitize_for_speech(text)
    if not spoken:
        island.set_state("idle")
        return

    out_file = os.path.join(tempfile.gettempdir(), f"jarvis_reply_{uuid.uuid4().hex[:8]}.mp3")
    try:
        try:
            words = asyncio.run(_edge_tts_save(spoken, out_file))
        except Exception as exc:  # the voice service sometimes drops the connection mid-reply: try once more
            print(f"[tts] edge-tts hiccup ({str(exc)[:80]}); retrying once")
            words = asyncio.run(_edge_tts_save(spoken, out_file))
        import ultron_voice
        out_file = ultron_voice.process(out_file)  # no-op for Jarvis; Ultron's DSP chain otherwise
        pages = caption_pages(spoken, words) or [(0.0, text)]
        _ensure_mixer()
        import pygame
        pygame.mixer.music.load(out_file)
        pygame.mixer.music.play()
        shown = -1
        while pygame.mixer.music.get_busy():
            if (interrupt_event is not None and interrupt_event.is_set()) or turnctl.CANCEL.is_set():
                pygame.mixer.music.stop()
                break
            now = pygame.mixer.music.get_pos() / 1000.0
            page = shown
            while page + 1 < len(pages) and pages[page + 1][0] <= now + 0.08:
                page += 1
            if page != shown and page >= 0:
                island.set_state("speaking", pages[page][1])
                shown = page
            time.sleep(0.04)
        pygame.mixer.music.unload()
        _release_mixer()  # close the audio device so no mixing thread runs while idle / gaming
    except Exception as exc:
        print(f"[tts] edge-tts/pygame failed ({exc}); using SAPI fallback")
        island.set_state("speaking", text)  # no word timings here: fall back to the island's own tail view
        try:
            _sapi_fallback(spoken)
        except Exception as exc2:
            print(f"[tts] SAPI fallback failed: {exc2}")
    finally:
        try:
            os.remove(out_file)
        except OSError:
            pass
        island.set_state("idle")


# ---------------------------------------------------------------------------
# Streaming speech: say each sentence as soon as it arrives, while the rest is still being written.
# The next sentence is synthesised while the current one plays, so there is no gap between them.
# ---------------------------------------------------------------------------
_SENT_END = re.compile(r"[.!?…]+[\"')\]]*\s")
MIN_STREAM_SENTENCE = 24  # shorter pieces ("Yes." / "Mr.") are joined to the next sentence


class StreamSpeaker:
    def __init__(self, interrupt_event: threading.Event | None = None):
        import queue
        self._int = interrupt_event
        self._buf = ""
        self._in: "queue.Queue" = queue.Queue()
        self._out: "queue.Queue" = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._closed = False
        self.failed = False        # edge-tts failed mid-way: the caller speaks the rest with audio.speak
        self.cancelled = False
        self._sentences: list[str] = []   # everything handed to the speaker, in order
        self._played = 0                  # how many of those finished playing

    # -- feeding
    def feed(self, text: str) -> None:
        if self._closed or not text:
            return
        self._buf += text
        while True:
            m = None
            for cand in _SENT_END.finditer(self._buf):
                if cand.end() >= MIN_STREAM_SENTENCE:
                    m = cand
                    break
            if not m:
                return
            self._emit(self._buf[:m.end()].strip())
            self._buf = self._buf[m.end():]

    def close(self, flush: bool = True) -> None:
        """No more text is coming. flush=False drops the unfinished sentence (the answer turned into a tool call)."""
        if self._closed:
            return
        if flush and self._buf.strip():
            self._emit(self._buf.strip())
        self._buf = ""
        self._closed = True
        if self._threads:
            self._in.put(None)

    def _emit(self, sentence: str) -> None:
        if not sentence:
            return
        if not self._threads:
            self._threads = [threading.Thread(target=self._synth_loop, daemon=True, name="stream-synth"),
                             threading.Thread(target=self._play_loop, daemon=True, name="stream-play")]
            for t in self._threads:
                t.start()
        self._sentences.append(sentence)
        self._in.put(sentence)

    # -- workers
    def _stop_now(self) -> bool:
        return self.cancelled or turnctl.CANCEL.is_set() or (self._int is not None and self._int.is_set())

    def _synth_loop(self) -> None:
        for sentence in iter(self._in.get, None):
            if self.failed or self._stop_now():
                self._out.put(("skip", sentence))
                continue
            spoken = sanitize_for_speech(sentence)
            if not spoken:
                self._out.put(("skip", sentence))
                continue
            path = os.path.join(tempfile.gettempdir(), f"jarvis_stream_{uuid.uuid4().hex[:8]}.mp3")
            try:
                try:
                    words = asyncio.run(_edge_tts_save(spoken, path))
                except Exception:
                    words = asyncio.run(_edge_tts_save(spoken, path))
                import ultron_voice
                path = ultron_voice.process(path)
                self._out.put(("play", sentence, path, caption_pages(spoken, words) or [(0.0, sentence)]))
            except Exception as exc:
                print(f"[tts] streaming synth failed ({str(exc)[:80]}); the rest will use the normal voice")
                self.failed = True
                self._out.put(("skip", sentence))
                try:
                    os.remove(path)
                except OSError:
                    pass
        self._out.put(None)

    def _play_loop(self) -> None:
        mixer_used = False
        try:
            for item in iter(self._out.get, None):
                if item[0] == "skip" or self._stop_now():
                    if item[0] == "play":
                        _rm(item[2])
                    continue
                _, _sentence, path, pages = item
                try:
                    _ensure_mixer()
                    mixer_used = True
                    import pygame
                    pygame.mixer.music.load(path)
                    pygame.mixer.music.play()
                    shown = -1
                    while pygame.mixer.music.get_busy():
                        if self._stop_now():
                            pygame.mixer.music.stop()
                            break
                        now = pygame.mixer.music.get_pos() / 1000.0
                        page = shown
                        while page + 1 < len(pages) and pages[page + 1][0] <= now + 0.08:
                            page += 1
                        if page != shown and page >= 0:
                            island.set_state("speaking", pages[page][1])
                            shown = page
                        time.sleep(0.04)
                    pygame.mixer.music.unload()
                    if not self._stop_now():
                        self._played += 1
                except Exception as exc:
                    print(f"[tts] streaming playback failed ({exc})")
                    self.failed = True
                finally:
                    _rm(path)
        finally:
            if mixer_used:
                _release_mixer()

    # -- after the answer
    def wait(self) -> None:
        """Blocks until everything handed over has been spoken (or Esc)."""
        if not self._closed:
            self.close()
        for t in self._threads:
            while t.is_alive():
                t.join(0.2)
                if turnctl.CANCEL.is_set():
                    self.cancelled = True

    def spoke_anything(self) -> bool:
        return bool(self._sentences)

    def unspoken(self) -> str:
        """Text that was handed over but never finished playing (only needed after a failure)."""
        return " ".join(self._sentences[self._played:])

    def cancel(self) -> None:
        self.cancelled = True


def _rm(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Recording with RMS Voice Activity Detection
# ---------------------------------------------------------------------------
def flush_stream(stream) -> None:
    """Discard audio that piled up in the input buffer while we were busy."""
    try:
        available = stream.read_available
        while available >= config.CHUNK_SIZE:
            stream.read(config.CHUNK_SIZE)
            available = stream.read_available
    except Exception:
        pass


def chunk_rms(chunk: np.ndarray) -> float:
    if chunk.size == 0:
        return 0.0
    samples = chunk.astype(np.float32)
    return float(np.sqrt(np.mean(samples * samples)))


def record_command(stream, initial_wait: float | None = None) -> str:
    """Record until TRAILING_SILENCE after speech; returns a WAV path or '' if nobody spoke."""
    island.set_state("listening", "Listening...")
    flush_stream(stream)

    per_sec = config.SAMPLE_RATE / config.CHUNK_SIZE
    max_initial = int((initial_wait or config.INITIAL_WAIT_SECONDS) * per_sec)
    max_trailing = int(config.TRAILING_SILENCE_SECONDS * per_sec)
    max_total = int(config.MAX_RECORD_SECONDS * per_sec)

    frames: list[np.ndarray] = []
    speech_started = False
    voiced_chunks = 0
    silent_run = 0
    lead_in: list[np.ndarray] = []  # keep ~0.4 s before speech so first syllable isn't clipped

    for total in range(1, max_total + 1):
        if turnctl.CANCEL.is_set():
            return ""
        chunk, _ = stream.read(config.CHUNK_SIZE)
        chunk = chunk.copy()
        loud = chunk_rms(chunk) > config.SILENCE_THRESHOLD

        if not speech_started:
            if loud:
                speech_started = True
                frames.extend(lead_in)
                frames.append(chunk)
                voiced_chunks = 1
            else:
                lead_in.append(chunk)
                lead_in = lead_in[-5:]
                if total >= max_initial:
                    return ""
            continue

        frames.append(chunk)
        if loud:
            voiced_chunks += 1
            silent_run = 0
        else:
            silent_run += 1
            if silent_run >= max_trailing:
                break

    if not speech_started or voiced_chunks < config.MIN_SPEECH_CHUNKS:
        return ""

    audio = np.concatenate(frames, axis=0)
    wav_path = os.path.join(tempfile.gettempdir(), "jarvis_cmd.wav")
    wav_write(wav_path, config.SAMPLE_RATE, audio)
    return wav_path


# ---------------------------------------------------------------------------
# Speech-to-text (Groq Whisper, 0 MB local VRAM)
# ---------------------------------------------------------------------------
_groq_client = None
# Whisper "hallucinations" on near-silence / noise.
_HALLUCINATIONS = {
    "thanks for watching.", "thanks for watching!", "thank you for watching.", "you", "you.",
    ".", "...", "subtitles by the amara.org community",
}


def transcribe(wav_path: str) -> str:
    global _groq_client
    island.set_state("thinking", "Transcribing...")
    if not config.GROQ_API_KEY:
        print("[stt] GROQ_API_KEY is not set")
        return ""
    if _groq_client is None:
        from groq import Groq
        _groq_client = Groq(api_key=config.GROQ_API_KEY)
    import voice_profile
    with open(wav_path, "rb") as f:
        result = _groq_client.audio.transcriptions.create(
            file=("cmd.wav", f.read()),
            model=config.STT_MODEL,
            language=config.STT_LANGUAGE,  # force English: noise never becomes "foreign language"
            temperature=0.0,
            prompt=voice_profile.whisper_prompt(),  # your names/apps, so Whisper spells them right
        )
    text = (result.text or "").strip()
    if text.lower() in _HALLUCINATIONS:
        return ""
    fixed = collapse_repeats(text)
    if fixed != text:
        print(f"[stt] repeat removed: {text!r} -> {fixed!r}")
    return fixed


_TOK = re.compile(r"\S+")


def collapse_repeats(text: str) -> str:
    """Whisper with a name prompt sometimes writes short commands twice ("How are you? How are you?",
    "open, open, open"). Remove back-to-back repeats of 1-8 words, keeping the first copy. A single word
    repeated inside a sentence is kept ("Bora Bora", "Bye Bye Bye") unless the whole text is that word."""
    toks = _TOK.findall(text or "")
    norm = [re.sub(r"[^\w']", "", t.lower()) for t in toks]
    changed = True
    while changed and len(toks) > 1:
        changed = False
        for n in range(min(8, len(toks) // 2), 0, -1):
            i = 0
            while i + 2 * n <= len(toks):
                a, b = norm[i:i + n], norm[i + n:i + 2 * n]
                single_ok = n > 1 or len(set(w for w in norm if w)) == 1
                if a == b and any(a) and single_ok:
                    del toks[i + n:i + 2 * n]
                    del norm[i + n:i + 2 * n]
                    changed = True
                else:
                    i += 1
            if changed:
                break
    return re.sub(r"[,;]+$", "", " ".join(toks)).strip()


def input_device():
    """The sounddevice index for config.MIC_DEVICE (name, or part of it), or None for Windows' default."""
    want = (getattr(config, "MIC_DEVICE", "") or "").strip().lower()
    if not want or want == "windows default":
        return None
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and want in d["name"].lower():
            return i
    print(f"[mic] {config.MIC_DEVICE!r} isn't plugged in; using Windows' default microphone")
    return None


def list_microphones() -> list[str]:
    import sounddevice as sd
    try:
        api = next(i for i, a in enumerate(sd.query_hostapis()) if "MME" in a["name"])
    except StopIteration:
        api = None
    names = []
    for d in sd.query_devices():
        if d["max_input_channels"] > 0 and (api is None or d["hostapi"] == api) and d["name"] not in names \
                and "mapper" not in d["name"].lower() and "primary" not in d["name"].lower():
            names.append(d["name"])
    return names
