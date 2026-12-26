"""One small helper for the background features (research, watches, file answers, briefing, coach, connections).

- Respects the Gemini quota guard and a daily cap for background work (BACKGROUND_GEMINI_PER_DAY, default 60),
  so these features can never eat the free key's 500 requests a day that voice commands need.
- Falls back to the local Ollama model when allowed (offline=True), else raises Unavailable.
"""
import json
import re

import config
import gemini_quota
import stats


class Unavailable(Exception):
    """Gemini can't be used right now (no key, quota cooldown or the background cap). Safe to show the user."""


_client = None


import threading  # noqa: E402
_client_lock = threading.Lock()


def _gemini():
    with _client_lock:  # two threads at once made two clients, and the dropped one closed under a request
        return _make_client()


def _make_client():
    global _client
    if _client is None:
        from google import genai
        _client = genai.Client(api_key=config.GEMINI_API_KEY)
    return _client


def _first_model(prompt, cfg):
    """One model after the other (no racing: nobody is waiting, and every request counts against the free quota)."""
    import time
    import gemini_models
    last = None
    for model in gemini_models.order():
        t0 = time.time()
        try:
            r = _gemini().models.generate_content(model=model, contents=prompt, config=cfg)
            gemini_models.note_ok(model, time.time() - t0)
            return r
        except Exception as exc:
            gemini_models.note_error(model, exc)
            last = exc
    raise last


def _somebody_waits(prompt, cfg):
    """The user is waiting: a second model joins when the first is slow, Esc works, and it ends after a minute (requests can hang for minutes)."""
    import time
    import gemini_models
    import turnctl
    end = time.time() + 60

    def check() -> None:
        turnctl.checkpoint()
        if time.time() > end:
            raise TimeoutError("Google didn't answer within a minute")
    return gemini_models.generate(_gemini(), prompt, cfg, check=check)


def budget_left() -> int:
    cap = int(getattr(config, "BACKGROUND_GEMINI_PER_DAY", 60))
    return max(0, cap - stats.calls_today(stats.BACKGROUND))


def ask(prompt: str, *, kind: str, json_mode: bool = False, max_tokens: int = 0, temperature: float = 0.3,
        background: bool = True, offline: bool = False, system: str = "", redacted: bool = False) -> str:
    """Text from Gemini (or Ollama when offline=True and Gemini can't be used). json_mode returns a JSON string."""
    why = ""
    if not config.GEMINI_API_KEY:
        why = "no Gemini key is set"
    elif gemini_quota.blocked():
        why = gemini_quota.message(config.USER_CALLSIGN)
    elif background and budget_left() <= 0:
        why = "today's allowance for background AI work is used up (it resets at midnight)"
    if not redacted:  # True = the caller already removed the secrets (self_review does it per kind of text)
        import redact
        prompt = redact.clean(prompt)
    if not why:
        from google.genai import types
        cfg = types.GenerateContentConfig(temperature=temperature, **({"max_output_tokens": max_tokens} if max_tokens else {}),
                                          **({"response_mime_type": "application/json"} if json_mode else {}),
                                          **({"system_instruction": system} if system else {}))
        try:
            with stats.label(kind):
                r = (_first_model if background else _somebody_waits)(prompt, cfg)
            return (r.text or "").strip()
        except Exception as exc:
            if gemini_quota.note_error(exc):
                why = gemini_quota.message(config.USER_CALLSIGN)
            else:
                why = f"Gemini failed ({str(exc)[:120]})"
    try:  # the extra free cloud brains (NVIDIA / OpenRouter), if their keys are set
        import openai_brain
        if openai_brain.available():
            return openai_brain.ask_text(prompt, system=system, json_mode=json_mode, temperature=temperature, redacted=redacted,
                                         timeout=90.0 if background else openai_brain.TIMEOUT)  # nobody is waiting: give it time
    except Exception as exc:
        print(f"[cloud] backup brains failed: {str(exc)[:120]}")
        why += f"; the backup AI didn't answer either ({str(exc)[:100]})"
    if offline:
        return _ollama(prompt, json_mode, system)
    raise Unavailable(why)


def _ollama(prompt: str, json_mode: bool, system: str) -> str:
    import urllib.request
    body = {"model": config.OLLAMA_MODEL, "prompt": prompt, "stream": False, "keep_alive": config.OLLAMA_KEEP_ALIVE,
            "options": {"num_thread": config.OLLAMA_CPU_THREADS}}
    if system:
        body["system"] = system
    if json_mode:
        body["format"] = "json"
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read()).get("response", "").strip()
    except Exception as exc:
        raise Unavailable(f"neither Gemini nor the offline model answered ({exc})")


def ask_json(prompt: str, **kw):
    """ask() with json_mode, parsed. Tolerates code fences and stray text around the JSON."""
    text = ask(prompt, json_mode=True, **kw)
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"[\[{].*[\]}]", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise Unavailable("the AI's answer wasn't readable")
