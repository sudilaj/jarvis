"""Voice training (runs inside the dashboard supervisor, only while you train).

You read 50 short phrases. For each one we:
  * "Hey Jarvis" phrases -> score them with the wake-word model; later they train a personal *verifier* that
    only accepts YOUR "Hey Jarvis" (fewer false triggers from games/videos, more reliable for your accent).
  * command phrases -> transcribe with Groq Whisper exactly like Jarvis does, compare with what you read, and
    remember consistent mishearings ("cloud" -> "Claude"). Those become Whisper vocabulary + brain hints.
Everything stays in C:\\Jarvis\\voice_training (clips are only sent to Groq, same as normal commands).
"""
import difflib
import json
import re
import threading
import time
import wave

import numpy as np

import config
import voice_profile

CLIPS_DIR = voice_profile.TRAINING_DIR / "clips"
WAKE = "Hey Jarvis"

PHRASES = [
    WAKE, "Open Discord", "Open Claude", "Close YouTube", "What time is it",
    WAKE, "Open a new YouTube tab", "Play Sleep Token Emergence on YouTube", "Join the Minecraft lobby", "Open VS Code",
    WAKE, "Restore my tabs", "Scroll down a bit", "Read this whole chat out loud", "Turn the volume up",
    WAKE, "Pause the music", "Open my gaming Gmail", "What's on my second monitor", "Click the first video",
    WAKE, "Close Chrome", "Open Steam", "Open Spotify and play something", "Remember that I like dark mode",
    WAKE, "Make a note called game ideas", "Open my resume file", "Goodnight Jarvis", "Skip this song",
    WAKE, "Mute my computer", "Go back a page", "Refresh the page", "Open WhatsApp",
    WAKE, "Close this tab", "Open Netflix", "Open Task Manager", "What apps do I have open",
    WAKE, "Open your dashboard", "Make a new Gmail tab", "Close Discord", "Open File Explorer",
    WAKE, "Next track", "Make the video full screen", "My name is Owner", "Thanks Jarvis, that's all",
]
assert len(PHRASES) == 50

_lock = threading.Lock()
_oww = None
_FILLER = {"a", "an", "the", "please", "uh", "um", "and", "to", "my"}


# ---------------------------------------------------------------------------
# Profile storage
# ---------------------------------------------------------------------------
def _read_profile() -> dict:
    try:
        return json.loads(voice_profile.PROFILE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"sessions": 0, "phrases": {}, "corrections": [], "verifier": False}


def _write_profile(p: dict) -> None:
    voice_profile.TRAINING_DIR.mkdir(parents=True, exist_ok=True)
    tmp = voice_profile.PROFILE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=1), encoding="utf-8")
    tmp.replace(voice_profile.PROFILE_FILE)


def summary() -> dict:
    p = _read_profile()
    done = p.get("phrases", {})
    seconds = sum(v.get("seconds", 0) for v in done.values())
    return {
        "phrases": [{"i": i, "text": t, "wake": t == WAKE, **({"result": done[str(i)]} if str(i) in done else {})}
                    for i, t in enumerate(PHRASES)],
        "trained": len(done),
        "total": len(PHRASES),
        "sessions": p.get("sessions", 0),
        "recordings": len(done),
        "minutes": round(seconds / 60, 1),
        "corrections": p.get("corrections", []),
        "verifier": bool(p.get("verifier")) and voice_profile.VERIFIER_FILE.exists(),
        "applied_at": p.get("applied_at"),
        "dirty": p.get("dirty", False),
    }


def start_session() -> None:
    with _lock:
        p = _read_profile()
        p["sessions"] = p.get("sessions", 0) + 1
        _write_profile(p)


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------
def _record(max_wait: float = 6.0, trailing: float = 1.0, max_len: float = 8.0) -> np.ndarray | None:
    import sounddevice as sd
    per_sec = config.SAMPLE_RATE / config.CHUNK_SIZE
    frames, started, silent, lead = [], False, 0, []
    with sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16", blocksize=config.CHUNK_SIZE) as st:
        for n in range(int(max_len * per_sec) + int(max_wait * per_sec)):
            chunk, _ = st.read(config.CHUNK_SIZE)
            chunk = chunk.copy()
            s = chunk.astype(np.float32)
            loud = float(np.sqrt(np.mean(s * s))) > config.SILENCE_THRESHOLD
            if not started:
                lead = (lead + [chunk])[-4:]
                if loud:
                    started, frames = True, list(lead)
                elif n >= max_wait * per_sec:
                    return None
                continue
            frames.append(chunk)
            silent = 0 if loud else silent + 1
            if silent >= trailing * per_sec or len(frames) >= max_len * per_sec:
                break
    # pad with a little silence so the wake-word model sees the whole phrase
    pad = np.zeros((int(0.5 * config.SAMPLE_RATE), 1), dtype=np.int16)
    return np.concatenate([pad, *frames, pad], axis=0)


def _save_wav(path, audio: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(config.SAMPLE_RATE)
        w.writeframes(audio.astype(np.int16).tobytes())


def _wake_score(audio: np.ndarray) -> float:
    global _oww
    if _oww is None:
        from openwakeword.model import Model
        _oww = Model(wakeword_models=[config.WAKE_WORD_MODEL], inference_framework="onnx")
    _oww.reset()
    flat = audio.flatten()
    best = 0.0
    for i in range(0, len(flat) - config.CHUNK_SIZE, config.CHUNK_SIZE):
        scores = _oww.predict(flat[i:i + config.CHUNK_SIZE])
        best = max(best, max((v for k, v in scores.items() if "jarvis" in k), default=0.0))
    return round(float(best), 3)


def _words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9' ]+", " ", text.lower()).split()


def _transcribe(path) -> str:
    from groq import Groq
    key = config._env("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY is not set")
    with open(path, "rb") as f:
        res = Groq(api_key=key).audio.transcriptions.create(
            file=("clip.wav", f.read()), model=config.STT_MODEL, language=config.STT_LANGUAGE, temperature=0.0,
            prompt=voice_profile.whisper_prompt())
    return (res.text or "").strip()


def record_phrase(index: int) -> dict:
    if not 0 <= index < len(PHRASES):
        return {"ok": False, "message": "Unknown phrase."}
    expected = PHRASES[index]
    audio = _record()
    if audio is None:
        return {"ok": False, "message": "I didn't hear anything. Click Record and read the phrase."}
    seconds = round(len(audio) / config.SAMPLE_RATE - 1.0, 2)
    path = CLIPS_DIR / f"{index:02d}.wav"
    _save_wav(path, audio)

    result = {"seconds": seconds, "ts": time.time()}
    if expected == WAKE:
        score = _wake_score(audio)
        result.update(heard=WAKE if score >= config.WAKE_WORD_THRESHOLD else "", wake_score=score,
                      match=score >= config.WAKE_WORD_THRESHOLD)
    else:
        heard = _transcribe(path)
        ratio = difflib.SequenceMatcher(None, _words(expected), _words(heard)).ratio()
        result.update(heard=heard, score=round(ratio, 2), match=ratio >= 0.85,
                      mistakes=_mishearings(expected, heard))
    with _lock:
        p = _read_profile()
        p.setdefault("phrases", {})[str(index)] = result
        p["dirty"] = True
        _write_profile(p)
    return {"ok": True, "index": index, "expected": expected, **result}


def _mishearings(expected: str, heard: str) -> list[dict]:
    exp, got = _words(expected), _words(heard)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, exp, got).get_opcodes():
        if tag != "replace" or i2 - i1 > 3 or j2 - j1 > 3:
            continue
        meant, said = " ".join(exp[i1:i2]), " ".join(got[j1:j2])
        if set(exp[i1:i2]) <= _FILLER or said == meant:
            continue
        # keep the original capitalisation of what you meant (e.g. 'Claude')
        orig = expected.split()
        lower = [w.lower().strip(".,'") for w in orig]
        try:
            k = lower.index(exp[i1])
            meant = " ".join(orig[k:k + (i2 - i1)])
        except ValueError:
            pass
        out.append({"heard": said, "meant": meant})
    return out


# ---------------------------------------------------------------------------
# Apply: build corrections + train the personal wake-word verifier
# ---------------------------------------------------------------------------
def apply() -> dict:
    with _lock:
        p = _read_profile()
        done = p.get("phrases", {})
        # corrections: count every mishearing seen across phrases, keep user-disabled ones disabled
        disabled = {(c["heard"], c["meant"]) for c in p.get("corrections", []) if not c.get("enabled", True)}
        counts: dict[tuple[str, str], int] = {}
        for r in done.values():
            for m in r.get("mistakes", []):
                key = (m["heard"], m["meant"])
                counts[key] = counts.get(key, 0) + 1
        p["corrections"] = [{"heard": h, "meant": m, "count": n, "enabled": (h, m) not in disabled}
                            for (h, m), n in sorted(counts.items(), key=lambda kv: -kv[1])]

        positives = [str(CLIPS_DIR / f"{int(i):02d}.wav") for i, r in done.items() if PHRASES[int(i)] == WAKE]
        negatives = [str(CLIPS_DIR / f"{int(i):02d}.wav") for i, r in done.items() if PHRASES[int(i)] != WAKE]
        verifier_msg = ""
        if len(positives) >= 3 and len(negatives) >= 8:
            try:
                from openwakeword.custom_verifier_model import train_custom_verifier
                train_custom_verifier(positive_reference_clips=positives, negative_reference_clips=negatives,
                                      output_path=str(voice_profile.VERIFIER_FILE), model_name=config.WAKE_WORD_MODEL,
                                      wakeword_models=[config.WAKE_WORD_MODEL], inference_framework="onnx")
                p["verifier"] = True
                verifier_msg = f"Trained your personal wake word check from {len(positives)} recordings."
            except Exception as exc:
                p["verifier"] = False
                verifier_msg = f"Couldn't train the wake word check ({exc}); the standard one stays on."
        else:
            verifier_msg = (f"Record at least 3 'Hey Jarvis' and 8 command phrases to train the wake word check "
                            f"(you have {len(positives)} and {len(negatives)}).")
        p["applied_at"] = time.time()
        p["dirty"] = False
        _write_profile(p)
    n = sum(1 for c in p["corrections"] if c["enabled"])
    return {"ok": True, "message": f"{verifier_msg} Learned {n} mishearing fix{'es' if n != 1 else ''}."}


def set_correction(heard: str, meant: str, enabled: bool) -> dict:
    with _lock:
        p = _read_profile()
        for c in p.get("corrections", []):
            if c["heard"] == heard and c["meant"] == meant:
                c["enabled"] = enabled
        p["dirty"] = True
        _write_profile(p)
    return {"ok": True}


def reset() -> dict:
    with _lock:
        for f in CLIPS_DIR.glob("*.wav"):
            f.unlink()
        if voice_profile.VERIFIER_FILE.exists():
            voice_profile.VERIFIER_FILE.unlink()
        sessions = _read_profile().get("sessions", 0)
        _write_profile({"sessions": sessions, "phrases": {}, "corrections": [], "verifier": False, "dirty": True})
    return {"ok": True, "message": "Voice training reset."}
