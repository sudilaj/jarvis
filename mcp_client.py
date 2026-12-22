"""MCP connections: plug Jarvis into any Model Context Protocol server (Notion, GitHub, Google Drive, Slack,
a local filesystem, home automation... there are hundreds).

- Written from scratch (no `mcp` package). Two transports:
    stdio: a local program (e.g. `npx -y @modelcontextprotocol/server-filesystem C:\\Users\\me\\Documents`),
           newline-delimited JSON-RPC over its stdin/stdout, started below-normal priority with no window.
    http:  a URL (Streamable HTTP). Answers can be plain JSON or server-sent events; the session id is kept.
- Servers start only when used and stop after 5 idle minutes. Tool lists are cached in mcp_tools.json.
- Servers are saved in %LOCALAPPDATA%\\Jarvis\\mcp_servers.json (dashboard: Lab -> Connections).
- use_connection() is the tool the brain calls: a small loop (at most 6 steps) where Gemini picks tools from the
  connected servers. Anything that changes things is asked about first (yes/no), unless the server is set to
  "never ask". Read-only tools (readOnlyHint, or names like get/list/search/read) just run.
"""
import json
import os
import re
import shlex
import subprocess
import threading
import time
import urllib.request

import config

SERVERS_FILE = config.APPDATA_DIR / "mcp_servers.json"
TOOLS_FILE = config.APPDATA_DIR / "mcp_tools.json"
IDLE_SECONDS = 300
PROTOCOL = "2025-06-18"
MAX_STEPS = 6
_live: dict = {}
_lock = threading.Lock()
_READ_ONLY = re.compile(r"^(?:get|list|search|read|find|fetch|query|describe|show|lookup|view|count|check|status)", re.I)


class MCPError(Exception):
    pass


# ------------------------------------------------------------------ saved servers
def load_servers() -> list[dict]:
    try:
        return json.loads(SERVERS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save_servers(items: list[dict]) -> None:
    import activity
    activity.write_json_atomic(SERVERS_FILE, items)


def save_server(name: str, target: str, confirm: str = "auto", headers: str = "") -> dict:
    name = re.sub(r"[^\w -]", "", (name or "").strip())[:40]
    target = (target or "").strip()
    if not name or not target:
        return {"ok": False, "message": "Give the connection a name and a command or URL."}
    kind = "http" if re.match(r"https?://", target, re.I) else "stdio"
    hdrs = {}
    for line in (headers or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            hdrs[k.strip()] = v.strip()
    items = [s for s in load_servers() if s["name"].lower() != name.lower()]
    items.append({"name": name, "type": kind, "target": target, "confirm": confirm if confirm in ("auto", "always", "never") else "auto",
                  "headers": hdrs, "enabled": True})
    _save_servers(items)
    stop(name)
    return {"ok": True, "message": f"Saved '{name}'. Press Test to check it starts and see its tools."}


def delete_server(name: str) -> dict:
    items = load_servers()
    left = [s for s in items if s["name"].lower() != (name or "").lower()]
    if len(left) == len(items):
        return {"ok": False, "message": f"No connection called '{name}'."}
    _save_servers(left)
    stop(name)
    cache = _tool_cache()
    cache.pop(name, None)
    _write_cache(cache)
    return {"ok": True, "message": f"Deleted '{name}'."}


def public_list() -> list[dict]:
    cache = _tool_cache()
    out = []
    for s in load_servers():
        out.append({"name": s["name"], "type": s["type"], "target": s["target"], "confirm": s.get("confirm", "auto"),
                    "headers": list(s.get("headers", {}).keys()), "running": s["name"] in _live,
                    "tools": [t["name"] for t in cache.get(s["name"], {}).get("tools", [])]})
    return out


def _tool_cache() -> dict:
    try:
        return json.loads(TOOLS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_cache(c: dict) -> None:
    import activity
    activity.write_json_atomic(TOOLS_FILE, c)


# ------------------------------------------------------------------ transports
class _Stdio:
    def __init__(self, target: str):
        args = shlex.split(target, posix=False)
        args = [a.strip('"') for a in args]
        import shutil
        exe = shutil.which(args[0]) or args[0]  # npx -> npx.cmd
        self.p = subprocess.Popen([exe] + args[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  creationflags=0x08000000 | 0x00004000,  # no window, below-normal priority
                                  env={**os.environ})
        self.pending: dict = {}
        self.cv = threading.Condition()
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        for raw in self.p.stdout:
            try:
                msg = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if "id" in msg and ("result" in msg or "error" in msg):
                with self.cv:
                    self.pending[msg["id"]] = msg
                    self.cv.notify_all()
        with self.cv:
            self.cv.notify_all()

    def request(self, msg: dict, timeout: float) -> dict | None:
        data = (json.dumps(msg) + "\n").encode("utf-8")
        try:
            self.p.stdin.write(data)
            self.p.stdin.flush()
        except OSError as exc:
            raise MCPError(f"the program stopped ({exc})")
        if "id" not in msg:
            return None
        end = time.time() + timeout
        with self.cv:
            while msg["id"] not in self.pending:
                left = end - time.time()
                if left <= 0:
                    raise MCPError("it didn't answer in time")
                if self.p.poll() is not None:
                    raise MCPError("the program closed")
                self.cv.wait(min(left, 0.5))
            return self.pending.pop(msg["id"])

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(3)
        except Exception:
            pass
        if self.p.poll() is None:
            self.p.kill()


class _Http:
    def __init__(self, url: str, headers: dict):
        self.url, self.headers, self.session = url, dict(headers or {}), ""

    def request(self, msg: dict, timeout: float) -> dict | None:
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": PROTOCOL, **self.headers}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode("utf-8"), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                self.session = r.headers.get("Mcp-Session-Id") or self.session
                body = r.read().decode("utf-8", "replace")
                ctype = r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            raise MCPError(f"the server answered {exc.code}")
        except Exception as exc:
            raise MCPError(f"couldn't reach it ({exc})")
        if "id" not in msg:
            return None
        if "text/event-stream" in ctype:
            for block in body.split("\n\n"):
                data = "".join(line[5:].strip() for line in block.splitlines() if line.startswith("data:"))
                if data:
                    try:
                        m = json.loads(data)
                    except ValueError:
                        continue
                    if m.get("id") == msg["id"]:
                        return m
            raise MCPError("no answer in the event stream")
        return json.loads(body) if body.strip() else None

    def close(self):
        pass


class _Session:
    def __init__(self, spec: dict):
        self.spec = spec
        self.t = _Http(spec["target"], spec.get("headers")) if spec["type"] == "http" else _Stdio(spec["target"])
        self.n = 0
        self.used = time.time()
        r = self.call("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                     "clientInfo": {"name": "desktop-assistant", "version": "1.0"}}, timeout=60)
        self.info = r
        self.t.request({"jsonrpc": "2.0", "method": "notifications/initialized"}, 10)

    def call(self, method: str, params: dict, timeout: float = 60):
        self.n += 1
        self.used = time.time()
        r = self.t.request({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}, timeout)
        if r is None:
            raise MCPError("no answer")
        if "error" in r:
            raise MCPError(str(r["error"].get("message", r["error"]))[:300])
        return r.get("result", {})

    def close(self):
        self.t.close()


def _session(name: str) -> _Session:
    with _lock:
        s = _live.get(name)
        if s:
            return s
        spec = next((x for x in load_servers() if x["name"].lower() == name.lower()), None)
        if not spec:
            raise MCPError(f"there's no connection called '{name}'")
        s = _Session(spec)
        _live[spec["name"]] = s
        _start_reaper()
        return s


def stop(name: str) -> None:
    with _lock:
        s = next((k for k in _live if k.lower() == (name or "").lower()), None)
        if s:
            _live.pop(s).close()


_reaper = [False]


def _start_reaper():
    if _reaper[0]:
        return
    _reaper[0] = True

    def loop():
        while True:
            time.sleep(30)
            with _lock:
                for k in [k for k, s in _live.items() if time.time() - s.used > IDLE_SECONDS]:
                    print(f"[mcp] stopping idle connection {k}")
                    _live.pop(k).close()
    threading.Thread(target=loop, daemon=True, name="mcp-reaper").start()


# ------------------------------------------------------------------ tools
def list_tools(name: str, refresh: bool = False) -> list[dict]:
    cache = _tool_cache()
    if not refresh and name in cache and time.time() - cache[name].get("t", 0) < 86400:
        return cache[name]["tools"]
    s = _session(name)
    tools, cursor = [], None
    for _ in range(10):
        r = s.call("tools/list", {"cursor": cursor} if cursor else {})
        tools += r.get("tools", [])
        cursor = r.get("nextCursor")
        if not cursor:
            break
    cache[s.spec["name"]] = {"t": time.time(), "tools": tools}
    _write_cache(cache)
    return tools


def test_server(name: str) -> dict:
    try:
        stop(name)
        tools = list_tools(name, refresh=True)
        return {"ok": True, "message": f"Connected: {len(tools)} tools ({', '.join(t['name'] for t in tools[:8])}"
                                       f"{'…' if len(tools) > 8 else ''})."}
    except Exception as exc:
        stop(name)
        return {"ok": False, "message": f"Couldn't connect: {exc}"}


def needs_ok(server: dict, tool: dict) -> bool:
    mode = server.get("confirm", "auto")
    if mode == "always":
        return True
    if mode == "never":
        return False
    ann = tool.get("annotations") or {}
    if ann.get("readOnlyHint") is True:
        return False
    if ann.get("destructiveHint") is True:
        return True
    return not _READ_ONLY.match(tool.get("name", ""))


def call_tool(server: str, tool: str, args: dict) -> str:
    r = _session(server).call("tools/call", {"name": tool, "arguments": args or {}}, timeout=120)
    parts = []
    for c in r.get("content", []):
        if c.get("type") == "text":
            parts.append(c.get("text", ""))
        elif c.get("type") == "resource":
            parts.append(str(c.get("resource", {}).get("text", ""))[:4000])
        else:
            parts.append(f"[{c.get('type')}]")
    if r.get("structuredContent") and not parts:
        parts.append(json.dumps(r["structuredContent"])[:4000])
    text = "\n".join(parts).strip() or "(no output)"
    return ("ERROR: " if r.get("isError") else "") + text[:6000]


def names() -> list[str]:
    return [s["name"] for s in load_servers() if s.get("enabled", True)]


def _catalog(only: str = "") -> tuple[str, dict]:
    lines, index = [], {}
    for spec in load_servers():
        if not spec.get("enabled", True) or (only and spec["name"].lower() != only.lower()):
            continue
        try:
            tools = list_tools(spec["name"])
        except Exception as exc:
            lines.append(f"## {spec['name']}: unavailable ({exc})")
            continue
        lines.append(f"## server: {spec['name']}")
        for t in tools[:60]:
            schema = json.dumps((t.get("inputSchema") or {}).get("properties", {}))[:400]
            lines.append(f"- {t['name']}: {(t.get('description') or '')[:200]} args={schema}")
            index[(spec["name"].lower(), t["name"])] = (spec, t)
    return "\n".join(lines), index


def use_connection(request: str, connection: str = "") -> str:
    """Do something through one of the user's connected services (MCP connections set up on the dashboard), e.g.
    "add a page to my Notion", "what are my open GitHub issues", "search my Drive for the budget". Use whenever a
    request is about a service listed under CONNECTIONS in your instructions.

    Args:
        request: What to do, in the user's words (plus any detail from the conversation).
        connection: The connection's name if it's clear which one, else "".
    """
    import cloud
    import turnctl
    if not load_servers():
        return "No connections are set up yet. Add one on the dashboard: Lab, Connections."
    catalog, index = _catalog(connection)
    if not index:
        return f"I couldn't load any tools from the connections. {catalog[:300]}"
    steps = []
    for step in range(MAX_STEPS):
        turnctl.checkpoint()
        history = "\n".join(f"Step {i + 1}: called {s['server']}/{s['tool']}({json.dumps(s['args'])[:300]}) -> {s['result'][:1500]}"
                            for i, s in enumerate(steps)) or "(nothing yet)"
        prompt = (f"You operate the user's connected services through tools.\nREQUEST: {request}\n\nTOOLS:\n{catalog}\n\n"
                  f"DONE SO FAR:\n{history}\n\nReply with JSON only: either "
                  '{"call": {"server": "...", "tool": "...", "args": {...}}} for the next single step, or '
                  '{"answer": "short spoken answer for the user"} when finished or impossible. Never repeat an identical call. '
                  + ("This is the last step: you must answer now." if step == MAX_STEPS - 1 else ""))
        try:
            d = cloud.ask_json(prompt, kind="mcp_client", background=False)
        except cloud.Unavailable as exc:
            return f"I can't use the connections right now: {exc}."
        if isinstance(d, dict) and d.get("answer"):
            return str(d["answer"])
        call = (d or {}).get("call") if isinstance(d, dict) else None
        if not call:
            break
        key = (str(call.get("server", "")).lower(), str(call.get("tool", "")))
        if key not in index:
            steps.append({"server": call.get("server"), "tool": call.get("tool"), "args": call.get("args") or {},
                          "result": "ERROR: no such tool"})
            continue
        if any(s["server"].lower() == key[0] and s["tool"] == key[1] and s["args"] == (call.get("args") or {}) for s in steps):
            break
        spec, tool = index[key]
        args = call.get("args") or {}
        if needs_ok(spec, tool):
            brief = ", ".join(f"{k} {str(v)[:60]}" for k, v in list(args.items())[:3])
            if not turnctl.ask_yes_no(f"Use {spec['name']} to {tool['name'].replace('_', ' ')}{': ' + brief if brief else ''}?"):
                return f"Okay, I didn't {tool['name'].replace('_', ' ')} on {spec['name']}."
        print(f"[mcp] {spec['name']}/{tool['name']}")
        try:
            result = call_tool(spec["name"], tool["name"], args)
        except Exception as exc:
            result = f"ERROR: {exc}"
        steps.append({"server": spec["name"], "tool": tool["name"], "args": args, "result": result})
    last = steps[-1]["result"] if steps else ""
    return f"I couldn't finish that through the connections. Last result: {last[:300]}" if last else \
        "I couldn't work out how to do that with the connected services."
