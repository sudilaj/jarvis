"""How the music sounds right now, for the HUD: 16 bands of what the PC is playing, about 30 times a second.

Only while the HUD asks for it (it does so only when something plays, it's on a screen and no game is in front). The sound is turned into 16 numbers at once
and never kept. One listener, however many windows ask; it closes itself 2 s after the last one stops.
"""
import threading
import time

import numpy as np

import hud_feed

_lock = threading.Condition()
_s: dict = {"n": 0, "frame": "", "asked": 0.0, "on": False, "error": 0.0}
_top = np.full(hud_feed.BANDS, 0.02)


def level(samples, rate: int) -> str:
    """16 bands as hex digits, each measured against its own recent loudest moment, so quiet songs move as much as loud ones."""
    global _top
    n = len(samples)
    spec = np.abs(np.fft.rfft(samples * np.hanning(n))) / n
    edges = np.geomspace(45, 9000, hud_feed.BANDS + 1) * n / rate
    v = np.array([spec[int(a):max(int(a) + 1, int(np.ceil(b)))].max() for a, b in zip(edges, edges[1:])])
    _top = np.maximum(np.maximum(_top * 0.996, v), 0.0006)  # forgets in a few seconds; near silence stays flat
    return "".join("0123456789abcdef"[int(x)] for x in np.clip(np.round(15 * (v / _top) ** 0.8), 0, 15))


def _listen() -> None:
    import pyaudiowpatch as pa
    p = stream = None
    try:
        p = pa.PyAudio()
        dev = p.get_default_wasapi_loopback()
        rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])
        size, buf = 2048 if rate > 30000 else 1024, np.zeros(4096, np.float32)

        def heard(data, _n, _info, _status):
            x = np.frombuffer(data, np.int16).reshape(-1, ch).mean(axis=1).astype(np.float32) / 32768
            buf[:-len(x)] = buf[len(x):].copy()
            buf[-len(x):] = x
            frame = level(buf[-size:], rate)
            with _lock:
                _s.update(n=_s["n"] + 1, frame=frame)
                _lock.notify_all()
            return None, pa.paContinue
        stream = p.open(format=pa.paInt16, channels=ch, rate=rate, input=True, input_device_index=dev["index"], frames_per_buffer=rate // 30, stream_callback=heard)
        while time.time() - _s["asked"] < 2:
            time.sleep(0.25)
    except Exception as exc:
        _s["error"] = time.time()
        print(f"[music] can't hear the PC's sound: {str(exc)[:120]}")
    finally:
        try:
            if stream is not None:
                stream.stop_stream()
                stream.close()
            if p is not None:
                p.terminate()
        finally:
            with _lock:
                _s.update(on=False, frame="")
                _lock.notify_all()


def frames(seconds: float = 600):
    """Yields one line per moment. An empty line now and then keeps the connection honest while nothing sounds."""
    end, seen = time.time() + seconds, -1
    while time.time() < end:
        with _lock:
            _s["asked"] = time.time()
            if not _s["on"]:
                if time.time() - _s["error"] < 20:
                    return
                _s["on"] = True
                threading.Thread(target=_listen, daemon=True, name="music-feel").start()
            _lock.wait_for(lambda: _s["n"] != seen, timeout=0.5)
            new, frame = _s["n"] != seen, _s["frame"]
            seen = _s["n"]
        yield (frame if new else "") + "\n"
