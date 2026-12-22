"""Ultron's voice: a light, local DSP chain on top of edge-tts. Zero cost, CPU only (numpy + scipy + PyAV, all already installed).

process(mp3_path) -> path of the processed WAV (the MP3 is deleted), or the original path if anything goes wrong or the
effect is off, so speech never breaks. Timing is unchanged (no resampling), so the live captions stay in sync.
Chain: low-shelf chest boost + low-mid body -> soft top-end tilt -> short metallic comb -> quiet slapback echo
-> compressor -> makeup gain + soft limiter. Strength: config.ULTRON_DSP_INTENSITY (1.0 = default, 0.5 = subtle, 1.5 = heavy).
The deeper pitch comes from edge-tts itself (ULTRON_TTS_PITCH), because shifting pitch afterwards would change the length.
"""
import os

import numpy as np
from scipy import signal
from scipy.io import wavfile

import config


def _enabled() -> bool:
    return bool(getattr(config, "PERSONALITY", "") == "ultron" and getattr(config, "ULTRON_DSP_ENABLED", True))


def voice_params() -> tuple[str, str, str]:
    """(voice, rate, pitch) for edge-tts: Ultron's own, or Jarvis's untouched."""
    if getattr(config, "PERSONALITY", "") == "ultron":
        return config.ULTRON_TTS_VOICE, config.ULTRON_TTS_RATE, config.ULTRON_TTS_PITCH
    return config.TTS_VOICE, config.TTS_RATE, config.TTS_PITCH


def _decode(path: str) -> tuple[np.ndarray, int]:
    import av
    chunks, rate = [], 24000
    with av.open(path) as c:
        s = c.streams.audio[0]
        rate = s.rate or rate
        rs = av.AudioResampler(format="flt", layout="mono", rate=rate)
        for frame in c.decode(s):
            for f in rs.resample(frame):
                chunks.append(f.to_ndarray().reshape(-1))
    return np.concatenate(chunks).astype(np.float32), rate


def _shelf_low(x, sr, hz, gain):
    return x + gain * signal.sosfilt(signal.butter(2, hz, "low", fs=sr, output="sos"), x)


def _comb(x, sr, ms, fb):
    d = max(1, int(sr * ms / 1000))
    a = np.zeros(d + 1)
    a[0], a[d] = 1.0, -fb
    return signal.lfilter([1.0], a, x)


def _delay(x, sr, ms, gain):
    d = int(sr * ms / 1000)
    out = np.zeros_like(x)
    out[d:] = x[:-d] * gain
    return out


def _compress(x, sr, thresh=0.12, ratio=3.0):
    env = np.abs(x)
    b = 1 - np.exp(-1.0 / (0.02 * sr))  # ~20 ms smoothing
    env = signal.lfilter([b], [1, -(1 - b)], env)
    gain = (np.maximum(env, thresh) / thresh) ** (1 / ratio - 1)
    return x * gain


def process_array(x: np.ndarray, sr: int, k: float) -> np.ndarray:
    pad = int(sr * 0.25)  # room for the echo tail
    x = np.concatenate([x, np.zeros(pad, np.float32)]).astype(np.float64)
    dry = x
    x = _shelf_low(x, sr, 180, 0.55 * k)  # chest resonance
    x = x + 0.25 * k * signal.sosfilt(signal.butter(2, [200, 450], "band", fs=sr, output="sos"), dry)  # body
    x = signal.sosfilt(signal.butter(1, 7000, "low", fs=sr, output="sos"), x) * 0.5 + x * 0.5  # slightly darker top
    metal = _comb(x, sr, 3.1, 0.38 * k) - x  # short comb: the ring
    x = x + 0.28 * k * metal
    echo = signal.sosfilt(signal.butter(2, 900, "high", fs=sr, output="sos"), _delay(x, sr, 68, 1.0))
    x = x + 0.14 * k * echo + 0.06 * k * _delay(echo, sr, 70, 1.0)
    x = _compress(x, sr)
    peak = np.max(np.abs(x)) or 1.0
    x = np.tanh(1.6 * x / peak * 0.9) / np.tanh(1.6 * 0.9) * 0.89  # makeup + soft limit
    return x.astype(np.float32)


def process(path: str) -> str:
    if not _enabled():
        return path
    try:
        x, sr = _decode(path)
        y = process_array(x, sr, float(getattr(config, "ULTRON_DSP_INTENSITY", 1.0)))
        out = os.path.splitext(path)[0] + ".wav"
        wavfile.write(out, sr, (np.clip(y, -1, 1) * 32767).astype(np.int16))
        try:
            os.remove(path)
        except OSError:
            pass
        return out
    except Exception as exc:
        print(f"[ultron-voice] effect skipped ({str(exc)[:80]})")
        return path
