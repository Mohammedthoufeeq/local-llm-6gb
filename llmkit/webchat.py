"""Browser chat server (stdlib only).

Serves chat-ui/ and answers POST /api/chat through the context guard. The page and the API share
one origin, so no CORS is needed and the API key never reaches the browser.

Any website you visit can send requests to localhost. Two checks stop that from working here:
  Host    must be this server      -> blocks DNS rebinding
  Origin  must be this server      -> blocks cross-site requests (plus JSON-only POSTs)
"""
import argparse
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from llmkit import chat, grounded, launcher, registry, sources  # noqa: E402

UI_DIR = os.path.join(registry.ROOT, "chat-ui")
APP_ID = "local-llm-6gb-chat"
FILES = {"/": ("index.html", "text/html"), "/styles.css": ("styles.css", "text/css"),
         "/app.js": ("app.js", "text/javascript"), "/markdown.js": ("markdown.js", "text/javascript"),
         "/presets.js": ("presets.js", "text/javascript")}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
MAX_BODY = 15 * 1024 * 1024   # a 10 MB file is about 13.4 MB as base64


def current_status(reg):
    st = launcher.status(reg)
    s = st["state"]
    out = {"app": APP_ID, "state": st["guard"] if st["model"] == "ready" else st["model"]}
    if s:
        e = reg["models"].get(s["model"], {})
        out.update(model=e.get("label", s["model"]), mode=s["mode"], context=s["per_slot"], thinking=s["thinking"])
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "local-llm-chat"
    sys_version = ""

    def log_message(self, fmt, *a):
        pass

    def reply(self, code, data, ctype="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def fail(self, code, message):
        self.reply(code, {"error": {"message": message}})

    def local(self):
        port = self.server.server_address[1]
        hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in hosts and (origin is None or origin in ["http://" + h for h in hosts]):
            return True
        self.fail(403, "Only requests from this page are accepted.")
        return False

    def do_GET(self):
        if not self.local():
            return
        path = self.path.split("?")[0]
        if path == "/api/status":
            self.reply(200, current_status(registry.load()))
        elif path == "/api/docs":
            self.reply(200, sources.list_docs())
        elif path in FILES:
            name, ctype = FILES[path]
            with open(os.path.join(UI_DIR, name), "rb") as f:
                self.reply(200, f.read(), ctype)
        else:
            self.fail(404, "Not found")

    def do_POST(self):
        if not self.local():
            return
        route = {"/api/chat": self.chat, "/api/docs": self.add_doc, "/api/docs/delete": self.delete_doc}.get(self.path)
        if not route:
            return self.fail(404, "Not found")
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self.fail(415, "Send JSON.")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= MAX_BODY:
                self.close_connection = True
                return self.fail(413, "That is too large. Files can be up to 10 MB.")
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.fail(400, "Bad request.")
        route(body)

    def add_doc(self, body):
        try:
            self.reply(200, sources.add_doc(body.get("name", ""), body.get("data")))
        except ValueError as ex:
            self.fail(422, str(ex))

    def delete_doc(self, body):
        self.reply(200, sources.delete_doc(body.get("id")))

    def chat(self, body):
        """Server-sent events, one small JSON object each: see grounded.answer for the kinds."""
        try:
            messages = [{"role": m["role"], "content": str(m["content"])} for m in body["messages"]
                        if m["role"] in ("system", "user", "assistant")]
            if messages[-1]["role"] != "user":
                raise ValueError
            temperature = min(2.0, max(0.0, float(body.get("temperature", 0.7))))
            max_tokens = min(32768, max(16, int(body.get("max_tokens") or 2048)))
        except (KeyError, IndexError, TypeError, ValueError):
            return self.fail(400, "Bad request.")
        reg = registry.load()
        docs, web = body.get("docs") is True, body.get("web") is True
        if docs and not sources.list_docs():
            return self.fail(409, "Documents is on, but none are added yet. Add one, or turn Documents off.")
        if docs or web:
            events = grounded.answer(reg, messages, docs, web, temperature, max_tokens)
        else:
            events = ({"done": p} if k == "done" else {"think" if k == "think" else "delta": p} for k, p in
                      chat.stream(reg, messages, temperature=temperature, max_tokens=max_tokens))
        opened = False

        def send(event):
            nonlocal opened
            if not opened:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                opened = True
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
            self.wfile.flush()

        try:
            while True:
                try:
                    event = next(events)
                except StopIteration:
                    return
                except (OSError, ValueError, RuntimeError, http.client.HTTPException) as ex:
                    down = not isinstance(ex, urllib.error.HTTPError) and isinstance(ex, urllib.error.URLError)
                    msg = "The model is not running. Start it with: llm chat" if down else chat.error_text(ex)
                    return send({"error": msg}) if opened else self.fail(503 if down else 502, msg)
                send(event)
        except OSError:
            pass  # Stop was pressed or the tab closed
        finally:
            events.close()  # closes the model connection, which cancels generation


def is_ours(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as r:
            return json.loads(r.read()).get("app") == APP_ID
    except (OSError, ValueError, AttributeError):
        return False


def ensure(reg):
    """Make sure the page is being served. Returns (url or None, message)."""
    port = reg["settings"]["chat_port"]
    url = f"http://127.0.0.1:{port}/"
    if launcher.port_open(port):
        return (url, "already open") if is_ours(port) else \
            (None, f"Port {port} is used by another program. Change chat_port in settings.json.")
    os.makedirs(launcher.LOGS, exist_ok=True)
    with open(os.path.join(launcher.LOGS, "chat.log"), "a", encoding="utf-8") as lf:
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--port", str(port)], stdout=lf,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=registry.ROOT,
                             **launcher.detached())
    for _ in range(50):
        if p.poll() is not None:
            break
        if launcher.port_open(port) and is_ours(port):
            launcher.write_state(pid_chat=p.pid)
            return url, "started"
        time.sleep(0.2)
    if p.poll() is None:
        p.kill()
    return None, "The chat page did not start (logs/chat.log)."


def main():
    ap = argparse.ArgumentParser(description="Browser chat for the local model")
    ap.add_argument("--port", type=int, default=8970)
    srv = ThreadingHTTPServer(("127.0.0.1", ap.parse_args().port), Handler)  # loopback only, on purpose
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    main()
