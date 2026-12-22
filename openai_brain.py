"""Extra free cloud brains (NVIDIA and OpenRouter) that take over when Gemini's free quota is used up.

Order used by brain.py: Gemini -> NVIDIA -> OpenRouter -> Ollama (offline). Both services speak the OpenAI
chat-completions format, so no extra package is needed (httpx is already installed with google-genai).

Keys live only in Windows user environment variables: NVIDIA_API_KEY, OPENROUTER_API_KEY. With no key set,
this module does nothing. Model names are settings (NVIDIA_MODEL, OPENROUTER_MODEL) because free model lists change.
"""
import inspect
import json
import time

import config
import redact
import turnctl

_PROVIDERS = [
    {"name": "nvidia", "url": "https://integrate.api.nvidia.com/v1/chat/completions",
     "key": "NVIDIA_API_KEY", "model": "NVIDIA_MODEL"},
    {"name": "openrouter", "url": "https://openrouter.ai/api/v1/chat/completions",
     "key": "OPENROUTER_API_KEY", "model": "OPENROUTER_MODEL"},
]
_cool: dict[str, float] = {}        # provider -> time it may be tried again after an error
_schema_cache: dict[str, dict] = {}
TIMEOUT = 25.0


def configured() -> list[dict]:
    """Providers that have a key and a model set and aren't cooling down."""
    now = time.time()
    return [p for p in _PROVIDERS if config._env(p["key"]) and getattr(config, p["model"], "")
            and _cool.get(p["name"], 0) <= now]


def available() -> bool:
    return bool(configured())


_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}


def _schema(fn) -> dict:
    cached = _schema_cache.get(fn.__name__)
    if cached:
        return cached
    props, required = {}, []
    for name, p in inspect.signature(fn).parameters.items():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        ann = p.annotation if p.annotation is not inspect.Parameter.empty else str
        props[name] = {"type": _TYPES.get(ann, "string")}
        if p.default is inspect.Parameter.empty:
            required.append(name)
    doc = (inspect.getdoc(fn) or fn.__name__).strip().split("\n\n")[0].replace("\n", " ")[:500]
    out = {"type": "function", "function": {"name": fn.__name__, "description": doc,
                                            "parameters": {"type": "object", "properties": props, "required": required}}}
    _schema_cache[fn.__name__] = out
    return out


def _post(provider: dict, payload: dict, timeout: float = TIMEOUT) -> dict:
    import httpx
    r = httpx.post(provider["url"], json={**payload, "model": getattr(config, provider["model"])},
                   headers={"Authorization": f"Bearer {config._env(provider['key'])}"}, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"{provider['name']} HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def _note_failure(provider: dict, exc: Exception) -> None:
    s = str(exc)
    wait = 600 if ("429" in s or "402" in s or "quota" in s.lower()) else 60
    _cool[provider["name"]] = time.time() + wait
    print(f"[{provider['name']}] failed ({s[:160]}); skipping it for {wait // 60} min")


def chat(messages: list, tools: list | None = None, tool_map: dict | None = None, json_mode: bool = False,
         temperature: float = 0.4, max_rounds: int = 6, timeout: float = TIMEOUT) -> tuple[str, str]:
    """Runs a conversation (with tool calls) on the first provider that answers.
    Returns (text, provider_name). Raises RuntimeError if none can answer."""
    last = None
    for prov in configured():
        msgs = list(messages)
        try:
            for _ in range(max_rounds):
                turnctl.checkpoint()
                payload = {"messages": msgs, "temperature": temperature, "stream": False}
                if tools:
                    payload["tools"] = [_schema(t) for t in tools]
                if json_mode:
                    payload["response_format"] = {"type": "json_object"}
                data = _post(prov, payload, timeout)
                msg = (data.get("choices") or [{}])[0].get("message") or {}
                calls = msg.get("tool_calls") or []
                if not calls:
                    return (msg.get("content") or "").strip(), prov["name"]
                msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
                for c in calls:
                    fn_info = c.get("function") or {}
                    name = fn_info.get("name", "")
                    try:
                        args = json.loads(fn_info.get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    fn = (tool_map or {}).get(name)
                    if fn is None:
                        result = f"Unknown tool {name}"
                    else:
                        try:
                            result = fn(**args)
                        except TypeError as exc:
                            result = f"Bad arguments for {name}: {exc}"
                    msgs.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": str(result)})
            return "", prov["name"]
        except turnctl.Cancelled:
            raise
        except Exception as exc:
            last = exc
            _note_failure(prov, exc)
            if any(m.get("role") == "tool" for m in msgs):  # a tool already ran: never repeat it on another brain
                raise RuntimeError("a tool already ran; not retrying on another brain")
    raise RuntimeError(f"no extra cloud brain answered ({last})" if last else "no extra cloud brain is set up")


def ask_command(user_text: str, system_prompt: str, recent: list, tools: list, tool_map: dict) -> tuple[str, str]:
    """The voice-command brain: same prompt, history and tools as Gemini/Ollama. Returns (reply, provider)."""
    messages = [{"role": "system", "content": system_prompt}]
    for u, a in recent:
        messages += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
    messages.append({"role": "user", "content": user_text})
    return chat(messages, tools=tools, tool_map=tool_map)


def ask_text(prompt: str, system: str = "", json_mode: bool = False, temperature: float = 0.3, redacted: bool = False,
             timeout: float = TIMEOUT) -> str:
    """Plain prompt -> text, for background features and the on-screen agent. Raises RuntimeError if unavailable."""
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt if redacted else redact.clean(prompt)}]
    return chat(messages, json_mode=json_mode, temperature=temperature, timeout=timeout)[0]
