"""Talking over him: while he speaks, the mic is cleaned of his own voice (WebRTC echo cancellation) and he stops only for YOUR voice.

- Runs only while he is speaking in a voice turn, on the CPU. Never during a yes/no question, and not in games.
- The reference is what the PC is really playing (WASAPI loopback). Both streams are lined up by clock time, never by counting samples:
  loopback sends nothing during silence, so counting drifts.
- A loud sound isn't enough: it has to match your voice print (Settings: BARGE_IN, VOICE_ID_THRESHOLD). No voice print = switched off.
"""
import threading
import time
from collections import deque

import numpy as np

import config

SR, FRAME = 16000, 1280            # 80 ms, the size the microphone already delivers
IGNORE_FIRST = 0.8                 # seconds: the canceller is still settling
MIN_VOICE, STEP, GIVE_UP = 0.40, 0.16, 1.44   # judge after 0.4 s of voice, again every 0.16 s, forget it after 1.44 s
_s = {"watch": None, "lead": None, "hit": False}
_lock = threading.Lock()


class Timeline:
    """Samples placed by the clock. Callbacks are only ever late, so the earliest arrivals are followed."""

    def __init__(self, seconds: float = 12):
        self.n = int(seconds * SR)
        self.buf, self.end, self.t0 = np.zeros(self.n, np.float32), None, time.perf_counter()
        self.lock = threading.Lock()

    def add(self, x: np.ndarray, t: float | None = None) -> int:
        at = int(((time.perf_counter() if t is None else t) - self.t0) * SR)
        with self.lock:
            want = at if self.end is None else self.end + len(x)
            if at < want or at - want > 0.15 * SR:
                want = at
            start, last = want - len(x), self.end or 0
            if start > last:  # a gap is silence
                self._put(last if start - last < self.n else start - self.n + 1, np.zeros(min(start - last, self.n - 1), np.float32))
            self._put(start, x)
            self.end = want
            return want

    def _put(self, start: int, x: np.ndarray) -> None:
        self.buf[np.arange(start, start + len(x)) % self.n] = x

    def get(self, end: int, n: int) -> np.ndarray:
        with self.lock:
            out = self.buf[np.arange(end - n, end) % self.n].copy()
            if self.end is None or end - n >= self.end:
                return np.zeros(n, np.float32)
            if end > self.end:
                out[n - (end - self.end):] = 0
            return out


class Judge:
    """Cleaned 80 ms frames in, True out when the owner is talking over him."""

    def __init__(self, passes=None, threshold: float | None = None, floor: float | None = None):
        import voice_id
        base = float(getattr(config, "VOICE_ID_THRESHOLD", 0.25)) if threshold is None else threshold
        self.limit = min(0.18, max(0.12, base - 0.06))
        self.score = passes or (lambda a: float(voice_id.embed(a) @ voice_id._owner()))
        self.floor = (1.4 * float(config.SILENCE_THRESHOLD) if floor is None else floor) / 32768.0
        self.voice: list[np.ndarray] = []
        self.quiet, self.next, self.recent, self.best = 0, MIN_VOICE, deque(maxlen=20), 0.0

    def feed(self, x: np.ndarray, echo_rms: float = 0.0) -> bool:
        self.recent.append(x)
        rms = float(np.sqrt(np.mean(x ** 2)))
        if rms > max(self.floor, 0.12 * echo_rms):
            self.voice.append(x)
            self.quiet = 0
        elif self.voice:
            self.quiet += 1
            if self.quiet > 4:
                self.reset()
            return False
        have = len(self.voice) * FRAME / SR
        if have >= self.next:
            self.next = have + STEP
            s = self.score(np.concatenate(self.voice))
            self.best = max(self.best, s)
            if s >= self.limit:
                return True
            if have >= GIVE_UP:
                self.reset()
        return False

    def reset(self) -> None:
        self.voice, self.quiet, self.next = [], 0, MIN_VOICE


def _loopback(line: Timeline, stop: threading.Event):
    """Opens the PC's own sound as the reference. Returns a function that closes it."""
    import pyaudiowpatch as pa
    from scipy.signal import firwin, lfilter
    p = pa.PyAudio()
    try:
        dev = p.get_default_wasapi_loopback()
    except Exception:
        p.terminate()
        raise
    rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])
    taps = firwin(63, min(0.95, 7600 / (rate / 2)))
    st = {"zi": np.zeros(62), "phase": 0.0}

    def cb(data, n, _info, _status):
        x = np.frombuffer(data, np.int16).reshape(-1, ch).mean(axis=1) / 32768.0
        y, st["zi"] = lfilter(taps, 1.0, x, zi=st["zi"])
        step = rate / SR
        idx = np.arange(st["phase"], len(y), step)
        st["phase"] = (idx[-1] + step - len(y)) if len(idx) else st["phase"] - len(y)
        i = np.minimum(idx.astype(int), len(y) - 1)
        line.add(y[i].astype(np.float32))
        return None, pa.paContinue
    s = p.open(format=pa.paInt16, channels=ch, rate=rate, input=True, input_device_index=dev["index"], frames_per_buffer=rate // 50, stream_callback=cb)

    def close():
        try:
            s.stop_stream()
            s.close()
        finally:
            p.terminate()
    return close


class Watch:
    def __init__(self, stream):
        self.stream, self.stop = stream, threading.Event()
        self.hit = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="barge-in")
        self.thread.start()

    def _run(self) -> None:
        close = None
        try:
            from pywebrtc_audio import EchoCanceller
            line, t0 = Timeline(), time.perf_counter()
            mic = Timeline()
            mic.t0 = line.t0
            close = _loopback(line, self.stop)
            aec, judge = EchoCanceller(sample_rate=SR), Judge()
            while not self.stop.is_set():
                if self.stream.read_available < config.CHUNK_SIZE:
                    time.sleep(0.01)
                    continue
                raw = self.stream.read(config.CHUNK_SIZE)[0].flatten().astype(np.float32) / 32768.0
                ref = line.get(mic.add(raw), len(raw))
                clean = clean_block(aec, raw, ref)
                if time.perf_counter() - t0 < IGNORE_FIRST:
                    continue
                if judge.feed(clean, float(np.sqrt(np.mean(ref ** 2)))):
                    print(f"[barge-in] that's you ({judge.best:.2f}): stopping")
                    _s["lead"] = [(np.clip(b, -1, 1) * 32767).astype(np.int16).reshape(-1, 1) for b in list(judge.recent)[-(len(judge.voice) + 3):]]
                    _s["hit"] = True
                    self.hit.set()
                    return
        except Exception as exc:
            print(f"[barge-in] off for now: {str(exc)[:120]}")
        finally:
            if close:
                try:
                    close()
                except Exception:
                    pass


def clean_block(aec, mic: np.ndarray, ref: np.ndarray) -> np.ndarray:
    return np.asarray(aec.process(mic.astype(np.float32), ref.astype(np.float32)), dtype=np.float32).reshape(-1)[:len(mic)]


def allowed() -> bool:
    import turnctl
    if not getattr(config, "BARGE_IN", True) or turnctl._state["stream"] is None or not turnctl._state["source"].startswith(("wake", "hotkey")):
        return False
    if turnctl._state.get("asking"):
        return False
    try:
        import voice_id
        import games
        return voice_id.active() and not games.playing()
    except Exception:
        return False


def start() -> None:
    """He starts speaking."""
    with _lock:
        if _s["watch"] is None and not _s["hit"] and allowed():
            import turnctl
            _s["watch"] = Watch(turnctl._state["stream"])


def stopped() -> bool:
    """Should the playback stop now?"""
    return _s["hit"]


def release() -> None:
    """He has finished, or something else needs the microphone."""
    with _lock:
        w, _s["watch"] = _s["watch"], None
    if w:
        w.stop.set()
        if w.thread is not threading.current_thread():
            w.thread.join(timeout=2)


def take():
    """After speaking: the first words you said over him (audio blocks), or None."""
    release()
    hit, lead = _s["hit"], _s["lead"]
    _s.update(hit=False, lead=None)
    return lead if hit else None
