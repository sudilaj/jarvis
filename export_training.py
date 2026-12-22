"""Turn your conversations with Jarvis into a fine-tuning dataset for your own assistant.

    venv\\Scripts\\python.exe export_training.py

Writes to %LOCALAPPDATA%\\Jarvis\\training\\:
  dataset.jsonl   one conversation per line, OpenAI/Hugging Face chat format with tool calls
                  ({"messages": [system, user, assistant(tool_calls), tool, assistant]}, "tools": [...])
  tools.json      the tool definitions (names, descriptions, parameters)
Only turns that went well are used (corrected, cancelled, failed or declined ones are left out).

To train (on a GPU machine or free Google Colab), e.g. with Unsloth:
  1. Load "unsloth/Qwen2.5-3B-Instruct" (the same family as Jarvis's offline brain) with LoRA.
  2. Train on dataset.jsonl with the model's chat template (tools included) for 1-3 epochs.
  3. Save as GGUF (q4_k_m), then in Ollama: a Modelfile with "FROM ./jarvis.gguf" and `ollama create jarvis-me -f Modelfile`.
  4. Set Settings -> "Offline brain (Ollama)" to jarvis-me.
A few hundred good turns is a useful start; more (and more varied) is better.
"""
import inspect
import json
import sys

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
import config  # noqa: E402
import learning  # noqa: E402

SYSTEM = ("You are Jarvis, a concise, witty British desktop assistant controlling the user's Windows PC by voice. "
          "Address the user as \"Sir\". Replies are spoken aloud: plain sentences, 1-2 short sentences. Use the tools "
          "to act; never claim an action worked unless a tool result confirmed it.")


def _tool_specs() -> list[dict]:
    import tools
    specs = []
    for fn in tools.TOOLS:
        doc = inspect.getdoc(fn) or ""
        props = {}
        for p in inspect.signature(fn).parameters.values():
            t = {int: "integer", float: "number", bool: "boolean"}.get(p.annotation, "string")
            props[p.name] = {"type": t}
        specs.append({"type": "function", "function": {
            "name": fn.__name__, "description": doc.split("\n\n")[0].replace("\n", " "),
            "parameters": {"type": "object", "properties": props,
                           "required": [p.name for p in inspect.signature(fn).parameters.values() if p.default is p.empty]}}})
    return specs


def build() -> dict:
    rows = learning.load()
    out, skipped = [], 0
    for r in rows:
        if r.get("label") == "bad" or r.get("reaction") or not r.get("reply"):
            skipped += 1
            continue
        if r.get("imported") and r.get("tools"):  # old log has tool names but no arguments: can't teach the call
            skipped += 1
            continue
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": r["user"]}]
        if r["tools"]:
            calls = [{"id": f"call_{i}", "type": "function",
                      "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
                     for i, c in enumerate(r["tools"])]
            msgs.append({"role": "assistant", "content": "", "tool_calls": calls})
            for i, c in enumerate(r["tools"]):
                msgs.append({"role": "tool", "tool_call_id": f"call_{i}", "name": c["name"], "content": c["result"]})
        msgs.append({"role": "assistant", "content": r["reply"]})
        out.append({"messages": msgs})
    learning.DIR.mkdir(parents=True, exist_ok=True)
    with open(learning.DIR / "dataset.jsonl", "w", encoding="utf-8") as f:
        for ex in out:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    (learning.DIR / "tools.json").write_text(json.dumps(_tool_specs(), indent=1), encoding="utf-8")
    return {"examples": len(out), "skipped": skipped, "folder": str(learning.DIR)}


if __name__ == "__main__":
    res = build()
    print(f"Wrote {res['examples']} training examples ({res['skipped']} left out) to {res['folder']}")
