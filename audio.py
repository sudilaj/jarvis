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

import bargein
import config
import hud_feed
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


class VoiceTooSlow(Exception):
    pass


_voice_down = {"until": 0.0}  # the online voice just failed: use Windows' own voice for a moment instead of waiting again
NO_SOUND_SECONDS = 5.0        # nothing at all by then: give up (edge-tts itself would wait a minute)


async def _edge_tts_save(text: str, path: str) -> list[tuple[float, str]]:
    """Saves the MP3 and returns word timings [(start_seconds, word), ...] for live captions. A second request joins after 2.5 s
    of silence and the first complete one wins; a line that takes too long raises VoiceTooSlow."""
    t0, limit = time.time(), NO_SOUND_SECONDS + 1 + 0.08 * len(text)
    began, tasks, tried, last = {"audio": False}, [], 0, None
    try:
        while True:
            now = time.time() - t0
            if tried == 0 or tried == 1 and (not tasks or now > 2.5 and not began["audio"]):
                tried += 1
                tasks.append(asyncio.create_task(_edge_tts_fetch(text, began)))
            if not tasks:
                raise last
            if now > limit or now > NO_SOUND_SECONDS and not began["audio"]:
                raise VoiceTooSlow(f"no complete answer after {now:.0f} s")
            done, _ = await asyncio.wait(tasks, timeout=0.1, return_when=asyncio.FIRST_COMPLETED)
            for d in done:
                tasks.remove(d)
                if d.exception() is None:
                    data, words = d.result()
                    with open(path, "wb") as f:
                        f.write(data)
                    return words
                last = d.exception()
    finally:
        for x in tasks:
            x.cancel()


async def _edge_tts_fetch(text: str, began: dict) -> tuple[bytes, list[tuple[float, str]]]:
    import edge_tts
    import ultron_voice
    voice, rate, pitch = ultron_voice.voice_params()  # Ultron has his own; Jarvis's stay as configured
    communicate = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch, boundary="WordBoundary",
                                       connect_timeout=4, receive_timeout=5, max_retries=0)
    data, words = bytearray(), []
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            began["audio"] = True
            data += chunk["data"]
        elif chunk["type"] == "WordBoundary":
            words.append((chunk["offset"] / 1e7, chunk["text"]))
    return bytes(data), words


def _edge_tts(spoken: str, path: str) -> list[tuple[float, str]]:
    if time.time() < _voice_down["until"]:
        raise VoiceTooSlow("it was too slow a moment ago")
    try:
        return asyncio.run(_edge_tts_save(spoken, path))
    except Exception:
        _voice_down["until"] = time.time() + 45
        raise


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


def _sapi_fallback(text: str, interrupt_event: threading.Event | None = None) -> None:
    """Offline fallback voice (Windows SAPI) if edge-tts is unreachable or too slow. Esc and talking over him stop it."""
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.Speak([Console]::In.ReadToEnd())"
    )
    p = subprocess.Popen(
        ["powershell", "-NoProfile", "-Command", script], stdin=subprocess.PIPE, text=True, encoding="utf-8",
        # pythonw has no console handles to inherit: without explicit stdout/stderr this failed with WinError 50
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        p.stdin.write(text)
        p.stdin.close()
        FIRST_SOUND["t"] = FIRST_SOUND["t"] or time.time() + 1
        end = time.time() + 120
        while p.poll() is None and time.time() < end:
            if turnctl.CANCEL.is_set() or bargein.stopped() or (interrupt_event is not None and interrupt_event.is_set()):
                break
            time.sleep(0.05)
    finally:
        if p.poll() is None:
            p.kill()


SPEAK_LOCK = threading.RLock()  # only one thing is ever being said
CACHE_DIR = config.APPDATA_DIR / "tts_cache"


def _cache_paths(spoken: str):
    import hashlib
    import ultron_voice
    v = tuple(getattr(config, k, "") for k in ("PERSONALITY", "TTS_VOICE", "TTS_RATE", "TTS_PITCH", "ULTRON_TTS_VOICE",
                                               "ULTRON_TTS_RATE", "ULTRON_TTS_PITCH", "ULTRON_DSP_ENABLED", "ULTRON_DSP_INTENSITY"))
    ultron = str(v[0]).lower() == "ultron"
    key = hashlib.sha1(repr((v[4:] if ultron else v[1:4], spoken)).encode()).hexdigest()[:20]
    return CACHE_DIR / key


def _synth(spoken: str) -> tuple[str, list, bool]:
    """(audio file, word timings, is it a cached file). Lines up to 80 characters are kept, so common replies start at once."""
    import json
    import shutil
    import ultron_voice
    base = _cache_paths(spoken) if len(spoken) <= 80 else None
    if base is not None:
        for ext in (".mp3", ".wav"):
            f, meta = base.with_suffix(ext), base.with_suffix(".json")
            if f.exists() and meta.exists():
                try:
                    os.utime(f)
                    return str(f), [tuple(w) for w in json.loads(meta.read_text(encoding="utf-8"))], True
                except (OSError, ValueError):
                    break
    out = os.path.join(tempfile.gettempdir(), f"jarvis_reply_{uuid.uuid4().hex[:8]}.mp3")
    words = _edge_tts(spoken, out)
    out = ultron_voice.process(out)  # no-op for Jarvis; Ultron's DSP chain otherwise
    if base is not None:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out, base.with_suffix(os.path.splitext(out)[1]))
            base.with_suffix(".json").write_text(json.dumps(words), encoding="utf-8")
            old = sorted(CACHE_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)[:-300]
            for p in old:
                for ext in (".json", ".mp3", ".wav"):
                    p.with_suffix(ext).unlink(missing_ok=True)
        except OSError:
            pass
    return out, words, False


FIRST_SOUND = {"t": 0.0}  # when this turn's answer was first heard (for the timings in the log)


def chime(ok: bool = True) -> None:
    """A soft two-note sound instead of "Opening Chrome": you can see that it happened."""
    path = os.path.join(tempfile.gettempdir(), f"jarvis_chime_{'ok' if ok else 'no'}.wav")
    if not os.path.exists(path):
        rate, parts = 44100, []
        for f in ((660, 990) if ok else (520, 390)):
            t = np.arange(int(rate * 0.13)) / rate
            parts.append((np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t)) * np.exp(-t * 22) * np.minimum(1, t * 300))
        wav_write(path, rate, (np.concatenate(parts) * 0.22 * 32767).astype(np.int16))
    if not SPEAK_LOCK.acquire(blocking=False):
        return
    try:
        import pygame
        _ensure_mixer()
        pygame.mixer.music.load(path)
        pygame.mixer.music.play()
        FIRST_SOUND["t"] = FIRST_SOUND["t"] or time.time()
        while pygame.mixer.music.get_busy():
            time.sleep(0.02)
        pygame.mixer.music.unload()
        _release_mixer()
    except Exception as exc:
        print(f"[chime] {exc}")
    finally:
        SPEAK_LOCK.release()


def say_now(text: str) -> bool:
    """A quick "On it" while the brain is thinking. Skipped if anything is already being said."""
    if not SPEAK_LOCK.acquire(blocking=False):
        return False
    try:
        _speak(text, turnctl.CANCEL, watch=False)
        return True
    finally:
        SPEAK_LOCK.release()


def speak(text: str, interrupt_event: threading.Event | None = None) -> None:
    """Say it. A long text is said sentence by sentence: the first one starts while the rest is still being fetched."""
    if len(text or "") > 110 and not turnctl._state.get("asking") and _SENT_END.search(text[MIN_STREAM_SENTENCE:-1]):
        s = StreamSpeaker(interrupt_event)
        s.feed(text.rstrip() + " ")
        s.close()
        s.wait()
        text = s.unspoken() if s.failed and not s._stop_now() else ""
        if not text:
            island.set_state("idle")
            return
    with SPEAK_LOCK:
        _speak(text, interrupt_event)


def _speak(text: str, interrupt_event: threading.Event | None = None, watch: bool = True) -> None:
    """Speak text (blocking). If interrupt_event gets set (push-to-talk), playback stops early."""
    spoken = sanitize_for_speech(text)
    if not spoken or bargein.stopped():  # you talked over him: he doesn't start on the next thing
        island.set_state("idle")
        return

    out_file, cached = "", False
    try:
        out_file, words, cached = _synth(spoken)
        pages = caption_pages(spoken, words) or [(0.0, text)]
        _ensure_mixer()
        import pygame
        pygame.mixer.music.load(out_file)
        pygame.mixer.music.play()
        hud_feed.voice(out_file)
        if watch:
            FIRST_SOUND["t"] = FIRST_SOUND["t"] or time.time()
            bargein.start()
        shown = -1
        while pygame.mixer.music.get_busy():
            if (interrupt_event is not None and interrupt_event.is_set()) or turnctl.CANCEL.is_set() or bargein.stopped():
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
        print(f"[tts] online voice failed ({str(exc)[:80]}); using Windows' own")
        island.set_state("speaking", text)  # no word timings here: fall back to the island's own tail view
        try:
            _sapi_fallback(spoken, interrupt_event)
        except Exception as exc2:
            print(f"[tts] SAPI fallback failed: {exc2}")
    finally:
        if watch:
            bargein.release()
        if out_file and not cached:
            _rm(out_file)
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
        return self.cancelled or turnctl.CANCEL.is_set() or bargein.stopped() or (self._int is not None and self._int.is_set())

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
                words = _edge_tts(spoken, path)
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
                SPEAK_LOCK.acquire()
                try:
                    _ensure_mixer()
                    mixer_used = True
                    import pygame
                    pygame.mixer.music.load(path)
                    pygame.mixer.music.play()
                    hud_feed.voice(path)
                    FIRST_SOUND["t"] = FIRST_SOUND["t"] or time.time()
                    bargein.start()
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
                    SPEAK_LOCK.release()
                    _rm(path)
        finally:
            bargein.release()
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


_early = {"n": 0, "job": None, "path": ""}
_early_pool = None


def _start_early(audio_so_far) -> None:
    """Transcribe what's been said while the end-of-sentence pause is still running: that wait is then not lost."""
    global _early_pool
    if not getattr(config, "EARLY_LISTEN", True) or _groq_client is None:
        return
    if _early_pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _early_pool = ThreadPoolExecutor(2, thread_name_prefix="early-stt")
    import voice_profile
    path = os.path.join(tempfile.gettempdir(), f"jarvis_early_{uuid.uuid4().hex[:6]}.wav")
    prompt = voice_profile.whisper_prompt()

    def work():
        try:
            wav_write(path, config.SAMPLE_RATE, audio_so_far)
            return _groq(path, prompt)
        finally:
            _rm(path)
    _early.update(n=len(audio_so_far), job=_early_pool.submit(work))


def _take_early():
    """(text, confidence, no_speech) from the head start, or None. Only valid for the recording it was made from."""
    job = _early["job"]
    _early.update(n=0, job=None)
    if job is None:
        return None
    try:
        return job.result(timeout=8)
    except Exception as exc:
        print(f"[stt] head start failed ({str(exc)[:80]}); transcribing again")
        return None


def record_command(stream, initial_wait: float | None = None, trailing: float | None = None,
                   max_seconds: float | None = None, flush: bool = True, lead: list | None = None) -> str:
    """Record until a pause after speech; returns a WAV path or '' if nobody spoke. Short commands end after
    TRAILING_SILENCE_SECONDS; after 4 s of talking a pause has to last LONG_PAUSE_SECONDS.
    flush=False keeps what's already in the buffer (you may have carried on talking). lead: audio heard just before."""
    bargein.release()  # only one reader of the microphone at a time
    island.set_state("listening", "Listening...")
    if flush:
        flush_stream(stream)

    per_sec = config.SAMPLE_RATE / config.CHUNK_SIZE
    max_initial = int((initial_wait or config.INITIAL_WAIT_SECONDS) * per_sec)
    short = int((trailing or config.TRAILING_SILENCE_SECONDS) * per_sec)
    long = max(short, int((trailing or getattr(config, "LONG_PAUSE_SECONDS", 1.6)) * per_sec))
    max_total = int((max_seconds or config.MAX_RECORD_SECONDS) * per_sec) + max_initial

    frames: list[np.ndarray] = list(lead or [])
    speech_started = bool(lead)
    voiced_chunks = len(frames)
    silent_run = 0
    lead_in: list[np.ndarray] = []  # keep ~0.4 s before speech so first syllable isn't clipped

    early_after = max(2, int(0.35 * per_sec))  # short pause: start transcribing already, in case you're done
    guesses = 0
    _early.update(n=0, job=None)
    for total in range(1, max_total + 1):
        if turnctl.CANCEL.is_set():
            return ""
        chunk, _ = stream.read(config.CHUNK_SIZE)
        chunk = chunk.copy()
        loud = chunk_rms(chunk) > config.SILENCE_THRESHOLD
        hud_feed.mic(chunk)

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
            _early.update(n=0, job=None)  # you carried on: that guess is worthless
        else:
            silent_run += 1
            if silent_run == early_after and max_seconds is None and guesses < 3 and voiced_chunks >= config.MIN_SPEECH_CHUNKS:
                guesses += 1
                _start_early(np.concatenate(frames, axis=0))
            if silent_run >= (long if len(frames) > 4 * per_sec else short):
                break

    if not speech_started or voiced_chunks < config.MIN_SPEECH_CHUNKS:
        return ""

    audio = np.concatenate(frames, axis=0)
    wav_path = os.path.join(tempfile.gettempdir(), "jarvis_cmd.wav")
    wav_write(wav_path, config.SAMPLE_RATE, audio)
    return wav_path


# "send a message to" / "play" and then a pause: you haven't finished yet
_DANGLING = re.compile(r"(?:\b(?:to|a|an|the|my|for|with|saying|send|tell|open|play)|\bcan you)[\s.,!?\u2026-]*$", re.I)


def unfinished(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and bool(_DANGLING.search(t)) and not re.match(r"(?:yes|yeah|yep|ok|okay|sure|go ahead|what|who|which|where)\b", t, re.I)


def finish_sentence(stream, wav_path: str, text: str) -> str:
    """If the sentence clearly isn't finished, keep listening (up to twice) and transcribe it as one."""
    from scipy.io import wavfile
    for _ in range(2):
        if not unfinished(text) or turnctl.CANCEL.is_set():
            break
        _, first = wavfile.read(wav_path)
        more = record_command(stream, initial_wait=getattr(config, "UNFINISHED_WAIT_SECONDS", 3.5), flush=False)
        if not more:
            break
        _, rest = wavfile.read(more)
        joined = np.concatenate([np.asarray(first).reshape(-1), np.asarray(rest).reshape(-1)]).astype(np.int16)
        wav_write(wav_path, config.SAMPLE_RATE, joined)
        _early.update(n=0, job=None)  # that head start was only the second half
        longer = transcribe(wav_path)
        print(f"[stt] unfinished {text!r} -> {longer!r}")
        if len(longer) <= len(text):
            break
        text = longer
    return text


_DICTATE = re.compile(r"\b(?:take\s+(?:a\s+)?dictation|start\s+dictation|dictation\s+mode|long\s+prompt|let\s+me\s+explain)\b", re.I)


def wants_dictation(text: str) -> str:
    """'type' = write down what I say, 'ask' = a long request, '' = neither."""
    m = _DICTATE.search(text or "")
    if not m or len(text.split()) > 9:
        return ""
    return "type" if "dictation" in m.group(0).lower() else "ask"


def dictate(stream) -> str:
    """Up to 5 minutes, ends after 3 s of silence or "that's all". Repeats are left alone: they may be meant."""
    wav = record_command(stream, initial_wait=8, trailing=config.DICTATION_PAUSE, max_seconds=config.DICTATION_SECONDS)
    text = transcribe(wav, dictation=True) if wav else ""
    return re.sub(r"[\s,.]*\bthat'?s\s+(?:all|it)[.!]*$", ".", text, flags=re.I).strip()


# ---------------------------------------------------------------------------
# Speech-to-text (Groq Whisper, 0 MB local VRAM)
# ---------------------------------------------------------------------------
_groq_client = None
# Whisper "hallucinations" on near-silence / noise.
_HALLUCINATIONS = {
    "thanks for watching", "thank you for watching", "you", "", "subtitles by the amara.org community", "bye bye",
    "please subscribe", "like and subscribe", "see you in the next video", "i'll see you in the next video", "the end",
}
_MAYBE_NOISE = {"hi", "thank you", "thank you very much", "okay", "bye", "so", "yeah", "hmm", "mm-hmm", "uh", "um", "oh"}
LAST = {"confidence": 1.0, "no_speech": 0.0, "ignored": ""}  # about the newest transcript


def squeeze(wav_path: str) -> tuple[str, bytes]:
    """The recording as Opus: about 7 times smaller, so a slow upload doesn't hold the answer up. The WAV itself if that fails."""
    raw = open(wav_path, "rb").read()
    try:
        import io
        import av
        from scipy.io import wavfile
        rate, x = wavfile.read(io.BytesIO(raw))
        x = np.asarray(x, dtype=np.int16).reshape(1, -1)
        buf = io.BytesIO()
        with av.open(buf, "w", format="ogg") as c:
            s = c.add_stream("libopus", rate=48000, layout="mono")
            s.bit_rate = 32000
            res = av.AudioResampler(format="s16", layout="mono", rate=48000)
            frame = av.AudioFrame.from_ndarray(x, format="s16", layout="mono")
            frame.sample_rate = rate
            for f in [*res.resample(frame), *res.resample(None)]:
                f.pts = None
                c.mux(s.encode(f))
            c.mux(s.encode(None))
        out = buf.getvalue()
        if 200 < len(out) < len(raw):
            return "cmd.ogg", out
    except Exception as exc:
        print(f"[stt] sending the recording as it is ({str(exc)[:80]})")
    return "cmd.wav", raw


def _groq(wav_path: str, prompt: str):
    """(text, confidence 0-1, chance there was no speech)"""
    import math
    r = _groq_client.audio.transcriptions.create(
        file=squeeze(wav_path),
        model=config.STT_MODEL,
        language=config.STT_LANGUAGE,  # force English: noise never becomes "foreign language"
        temperature=0.0,
        response_format="verbose_json",
        **({"prompt": prompt} if prompt else {}),
    )
    get = lambda s, k: s.get(k) if isinstance(s, dict) else getattr(s, k, None)
    segs = getattr(r, "segments", None) or []
    logs = [get(s, "avg_logprob") for s in segs if get(s, "avg_logprob") is not None]
    quiet = [get(s, "no_speech_prob") for s in segs if get(s, "no_speech_prob") is not None]
    conf = math.exp(sum(logs) / len(logs)) if logs else 1.0
    return (r.text or "").strip(), conf, (min(quiet) if quiet else 0.0)


def noise_reason(text: str, conf: float, quiet: float, answering: bool = False) -> str:
    """Why this transcript is probably not you talking, or ''. An answer to a question is judged more kindly."""
    t = re.sub(r"[^\w' .-]", "", (text or "").lower()).strip(" .-")
    if t in _HALLUCINATIONS or re.fullmatch(r"\s*[\[(].*[\])]\s*", text or ""):
        return "made up by speech-to-text"
    if t != "hi" and re.fullmatch(r"(?:(?:ha|he|hi|ah|mm|uh|um|hm)+[\s,.!]*)+", t):
        return "laughing or filler"
    if answering:
        return "too unsure" if conf < 0.2 and quiet > 0.5 else ""
    if t in _MAYBE_NOISE and (quiet > 0.3 or conf < 0.5):
        return "probably silence"
    if conf < float(getattr(config, "MIN_CONFIDENCE", 0.35)):
        return f"too unsure ({conf:.2f})"
    return ""


def transcribe(wav_path: str, answering: bool = False, dictation: bool = False) -> str:
    global _groq_client
    island.set_state("thinking", "Transcribing...")
    LAST.update(confidence=1.0, no_speech=0.0, ignored="")
    if not config.GROQ_API_KEY:
        print("[stt] GROQ_API_KEY is not set")
        return ""
    if _groq_client is None:
        from groq import Groq
        _groq_client = Groq(api_key=config.GROQ_API_KEY, timeout=20, max_retries=1)
    import voice_profile
    early = _take_early() if os.path.basename(wav_path) == "jarvis_cmd.wav" and not dictation else None
    text, conf, quiet = early or _groq(wav_path, voice_profile.whisper_prompt())  # your names/apps, so Whisper spells them right
    seconds = max(0.1, (os.path.getsize(wav_path) - 44) / 2 / config.SAMPLE_RATE)
    if seconds >= 2.5 and text and len(text.split()) / seconds < 0.9 and text[-1] not in ".!?":
        again, c2, q2 = _groq(wav_path, "")  # cut off: once more without the hint words, and keep the longer one
        if len(again.split()) > len(text.split()):
            print(f"[stt] cut off: {text!r} -> {again!r}")
            text, conf, quiet = again, c2, q2
    LAST.update(confidence=round(conf, 3), no_speech=round(quiet, 3))
    if dictation:
        return text
    why = noise_reason(text, conf, quiet, answering)
    if why:
        LAST["ignored"] = why
        print(f"[stt] ignored {text!r}: {why}")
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
