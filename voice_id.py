"""Speaker check: is this command in the owner's voice? (idea from OpenUltron's voice ID, written from scratch)

Uses the WeSpeaker ResNet34 speaker model (trained on VoxCeleb, CC BY 4.0) through onnxruntime on the CPU, with
no GPU. Each command clip becomes a 256-number voiceprint and is compared with yours (cosine similarity).

Files live in %LOCALAPPDATA%\\Jarvis\\voiceid\\ : the model (voxceleb_resnet34_LM.onnx, ~26 MB, downloaded only
when the user allows it) and owner.npy (your voiceprint, local only).

It fails OPEN on purpose: no model, no enrolment, a clip that is too short or any error means "let it through",
so this can never make Jarvis deaf. Only the speech in a clip is compared (see speech_only). VOICE_ID_THRESHOLD in
settings; 0.25 separates the owner (~0.66 on training clips) from other voices (~0.0-0.1).
VOICE_ID_ENABLED=False turns the gate off.
"""
import functools
import hashlib
import math
import threading

import numpy as np

import config

DIR = config.APPDATA_DIR / "voiceid"
MODEL = DIR / "voxceleb_resnet34_LM.onnx"
OWNER = DIR / "owner.npy"
URL = "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx"
SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
SR = 16000
MIN_SECONDS = 0.7   # seconds of speech; less ("yes", "stop") can't be judged: let it through
_lock = threading.Lock()


@functools.lru_cache(maxsize=1)
def _mel_bank() -> np.ndarray:
    """80 triangular mel filters over 256 FFT bins (20 Hz to 8 kHz). Shape (80, 256)."""
    def mel(f):
        return 1127.0 * np.log(1.0 + f / 700.0)
    lo, hi = mel(20.0), mel(SR / 2.0)
    edges = np.linspace(lo, hi, 82)
    bin_mel = mel(np.arange(256) * (SR / 2.0) / 256)
    bank = np.zeros((80, 256), dtype=np.float64)
    for i in range(80):
        left, centre, right = edges[i], edges[i + 1], edges[i + 2]
        up = (bin_mel - left) / (centre - left)
        down = (right - bin_mel) / (right - centre)
        bank[i] = np.maximum(0.0, np.minimum(up, down))
    return bank


def fbank(audio: np.ndarray) -> np.ndarray:
    """Kaldi-style 80-band log-mel features, shape (frames, 80). audio: 16 kHz float in -1..1."""
    x = np.asarray(audio, dtype=np.float64) * 32768.0
    n = 1 + (len(x) - 400) // 160
    if n < 1:
        raise ValueError("clip too short")
    idx = np.arange(400)[None, :] + 160 * np.arange(n)[:, None]
    frames = x[idx]
    frames = frames - frames.mean(axis=1, keepdims=True)
    pre = np.empty_like(frames)
    pre[:, 0] = frames[:, 0] * (1.0 - 0.97)
    pre[:, 1:] = frames[:, 1:] - 0.97 * frames[:, :-1]
    window = (0.5 - 0.5 * np.cos(2 * math.pi * np.arange(400) / 399)) ** 0.85
    spec = np.abs(np.fft.rfft(pre * window, n=512, axis=1)) ** 2
    mel = np.log(np.maximum(spec[:, :256] @ _mel_bank().T, 1.19e-7))
    return (mel - mel.mean(axis=0, keepdims=True)).astype(np.float32)


@functools.lru_cache(maxsize=1)
def _session():
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2     # light: a short clip, a couple of CPU threads
    opts.inter_op_num_threads = 1
    return ort.InferenceSession(str(MODEL), sess_options=opts, providers=["CPUExecutionProvider"])


def embed(audio: np.ndarray) -> np.ndarray:
    """Unit-length 256-number voiceprint of one clip."""
    out = _session().run(None, {"feats": fbank(audio)[None]})[0][0]
    return out / np.linalg.norm(out)


def model_ready() -> bool:
    return MODEL.exists()


def enrolled() -> bool:
    return OWNER.exists()


def active() -> bool:
    return bool(getattr(config, "VOICE_ID_ENABLED", True)) and model_ready() and enrolled()


@functools.lru_cache(maxsize=1)
def _owner() -> np.ndarray:
    return np.load(OWNER)


def to_float(pcm) -> np.ndarray:
    """int16 samples (as recorded) -> float -1..1 mono."""
    a = np.asarray(pcm)
    if a.ndim > 1:
        a = a[:, 0]
    return a.astype(np.float32) / 32768.0 if a.dtype != np.float32 else a


def speech_only(audio: np.ndarray) -> np.ndarray:
    """The parts of a clip where someone is talking. Essential: with the silence left in, the voiceprint learns
    the room's background noise instead of the voice (pure silence then scores higher than the owner)."""
    n = len(audio) // 320                       # 20 ms frames
    if n == 0:
        return audio[:0]
    frames = audio[:n * 320].reshape(n, 320)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    loud = rms > max(0.008, np.percentile(rms, 10) * 3, rms.max() * 0.08)
    keep = np.convolve(loud, np.ones(7), "same") > 0      # keep ~60 ms around the speech
    return frames[keep].reshape(-1)


def score(audio: np.ndarray):
    """Similarity to the owner (about -1..1), or None when it can't be judged."""
    if not active():
        return None
    speech = speech_only(audio)
    if len(speech) < MIN_SECONDS * SR:
        return None
    return float(embed(speech) @ _owner())


def is_owner(audio: np.ndarray) -> bool:
    try:
        s = score(audio)
    except Exception as exc:
        print(f"[voiceid] check failed ({exc}); letting it through")
        return True
    if s is None:
        return True
    ok = s >= float(getattr(config, "VOICE_ID_THRESHOLD", 0.3))
    print(f"[voiceid] similarity {s:.2f} -> {'you' if ok else 'not you'}")
    return ok


def enroll(clips: list) -> int:
    """Average the voiceprints of several clips (16 kHz, float or int16) and save them. Returns clips used."""
    speech = [speech_only(to_float(c)) for c in clips]
    vecs = [embed(s) for s in speech if len(s) >= MIN_SECONDS * SR]
    if not vecs:
        raise ValueError("no clip had enough speech in it")
    mean = np.mean(vecs, axis=0)
    DIR.mkdir(parents=True, exist_ok=True)
    np.save(OWNER, mean / np.linalg.norm(mean))
    _owner.cache_clear()
    return len(vecs)


def forget() -> None:
    try:
        OWNER.unlink()
    except OSError:
        pass
    _owner.cache_clear()


def download_model() -> str:
    """Downloads the ~26 MB model, checks its SHA-256, and installs it. Only call this with the user's OK."""
    import httpx
    DIR.mkdir(parents=True, exist_ok=True)
    part = MODEL.with_suffix(".part")
    with _lock:
        if MODEL.exists():
            return "already installed"
        h = hashlib.sha256()
        with httpx.stream("GET", URL, follow_redirects=True, timeout=120) as r:
            r.raise_for_status()
            with open(part, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    f.write(chunk)
                    h.update(chunk)
        if h.hexdigest() != SHA256:
            part.unlink(missing_ok=True)
            raise RuntimeError("the downloaded model didn't match its checksum; it was deleted")
        part.replace(MODEL)
    return "installed"
