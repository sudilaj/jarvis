"""An OpenAI-style door for other programs on THIS PC: POST /v1/chat/completions on 127.0.0.1, with a token. Off by default (Settings: LOCAL_API).
It only talks. Running commands through it is a separate switch (LOCAL_API_COMMANDS), and anything that needs your yes is refused.
Token: %LOCALAPPDATA%\\Jarvis\\api_token"""
import hmac
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config

TOKEN_FILE = config.APPDATA_DIR / "api_token"
PORT = 47824


def token() -> str:
    try:
        t = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(t) >= 24:
            return t
    except OSError:
        pass
    t = secrets.token_urlsafe(32)
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(t, encoding="utf-8")
    return t


def make_server(run_command, port: int = PORT) -> ThreadingHTTPServer:
    key = token()

    class H(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *a):
            pass

        def _send(self, code: int, body: dict) -> None:
            b = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost") or self.headers.get("Origin"):  # never from a web page
                self._send(403, {"error": {"message": "not from a browser"}})
                return False
            if not hmac.compare_digest((self.headers.get("Authorization") or "").encode(), f"Bearer {key}".encode()):
                self._send(401, {"error": {"message": "wrong token"}})
                return False
            return True

        def do_GET(self):
            if self._ok():
                self._send(200, {"object": "list", "data": [{"id": "jarvis", "object": "model"}]} if self.path == "/v1/models" else {"error": "not found"})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not self._ok():
                if n <= 200_000:
                    self.rfile.read(n)  # closing with unread data makes Windows cut the connection before the answer arrives
                return
            if self.path != "/v1/chat/completions" or n > 200_000:
                return self._send(404, {"error": {"message": "not found"}})
            try:
                msgs = json.loads(self.rfile.read(n))["messages"]
                text = str(msgs[-1]["content"])[:4000]
            except (ValueError, KeyError, IndexError, TypeError):
                return self._send(400, {"error": {"message": "send messages"}})
            try:
                if getattr(config, "LOCAL_API_COMMANDS", False):
                    reply = run_command(text)
                else:
                    import cloud
                    said = "\n".join(f"{m.get('role', 'user')}: {str(m.get('content', ''))[:4000]}" for m in msgs[-10:] if isinstance(m, dict))
                    reply = cloud.ask(said + "\nassistant:", kind="local_api", background=True)
            except Exception as exc:
                return self._send(503, {"error": {"message": str(exc)[:200]}})
            self._send(200, {"id": f"chatcmpl-{secrets.token_hex(6)}", "object": "chat.completion", "created": int(time.time()), "model": "jarvis",
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}]})
    return ThreadingHTTPServer(("127.0.0.1", port), H)


def start_background(run_command) -> None:
    if not getattr(config, "LOCAL_API", False):
        return
    try:
        s = make_server(run_command)
    except OSError as exc:
        print(f"[api] couldn't start: {exc}")
        return
    print(f"[api] listening on 127.0.0.1:{PORT}")
    threading.Thread(target=s.serve_forever, daemon=True, name="local-api").start()
