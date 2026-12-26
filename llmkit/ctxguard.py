"""
ctxguard.py - context-window guard proxy for llama-server (stdlib only).

Sits between clients (browser chat, scripts, agents) and llama-server. Every
/v1/chat/completions request is measured with the server's own chat template +
tokenizer; if it would not fit the slot (n_ctx - reply reserve), it is shrunk
BEFORE it reaches the model instead of failing with
"exceed_context_size_error":

  1. Big old tool outputs / messages are cut to head + tail (progressively).
  2. If still too big, whole old turns are dropped (assistant tool_calls are
     dropped together with their tool results, so the history stays valid);
     a note is added to the system prompt.
  3. Last resort: the newest messages are cut too.

The system prompt, the first user message (the task) and the latest turns are
kept. Everything else (other paths, streaming SSE) is passed through untouched.
Concurrency: llama-server already queues requests when all slots are busy, so
extra agents wait instead of failing - no extra queue needed here.

Usage:  python ctxguard.py [--listen 127.0.0.1:8080] [--upstream http://127.0.0.1:8079]
Log:    stdout, one line per trimmed request (sizes only, never message text).
"""
import argparse
import copy
import http.client
import json
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP = {"connection", "keep-alive", "transfer-encoding", "content-length",
       "proxy-connection", "upgrade", "te", "trailer", "host"}

ARGS = None
_nctx = {"v": None, "t": 0.0}
_lock = threading.Lock()


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + msg, flush=True)


# ---------------------------------------------------------------- upstream
def upstream_conn():
    u = urllib.parse.urlparse(ARGS.upstream)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return cls(u.hostname, u.port or (443 if u.scheme == "https" else 80), timeout=ARGS.timeout)


def upstream_json(method, path, body, auth):
    c = upstream_conn()
    try:
        h = {"Content-Type": "application/json"}
        if auth:
            h["Authorization"] = auth
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        data = r.read()
        if r.status != 200:
            raise RuntimeError(f"{path} -> {r.status}")
        return json.loads(data)
    finally:
        c.close()


def slot_ctx(auth):
    """Per-slot context size, cached 30 s (it changes when you restart the model)."""
    if ARGS.ctx:
        return ARGS.ctx
    with _lock:
        if _nctx["v"] and time.time() - _nctx["t"] < 30:
            return _nctx["v"]
    try:
        p = upstream_json("GET", "/props", None, auth)
        v = int(p["default_generation_settings"]["n_ctx"])
    except Exception as e:  # noqa: BLE001
        log(f"WARN cannot read /props ({e}); assuming 32768")
        v = 32768
    with _lock:
        _nctx.update(v=v, t=time.time())
    return v


def count_tokens(req, auth):
    """Exact prompt size using the server's own template + tokenizer."""
    body = {"messages": req["messages"]}
    if req.get("tools"):
        body["tools"] = req["tools"]
    try:
        prompt = upstream_json("POST", "/apply-template", body, auth)["prompt"]
        extra = 0
    except Exception:  # noqa: BLE001  (template refused tools etc.)
        prompt = upstream_json("POST", "/apply-template", {"messages": req["messages"]}, auth)["prompt"]
        extra = len(json.dumps(req.get("tools") or [])) // 3
    toks = upstream_json("POST", "/tokenize", {"content": prompt}, auth)["tokens"]
    return len(toks) + extra, len(prompt)


# ---------------------------------------------------------------- trimming
def text_of(m):
    c = m.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(p.get("text", "") for p in c if isinstance(p, dict))
    return ""


def msg_chars(m):
    n = len(text_of(m))
    if m.get("tool_calls"):
        n += len(json.dumps(m["tool_calls"]))
    return n


def cut(m, cap):
    """Keep head + tail of a message's text so it is at most ~cap chars."""
    c = m.get("content")
    if isinstance(c, list):  # flatten multi-part text (images are dropped from old msgs)
        c = text_of(m)
    if not isinstance(c, str) or len(c) <= cap:
        return False
    # The note counts towards cap. Otherwise the result is still "too long" and the next
    # pass cuts it again, nesting one note inside another.
    note = f"\n\n[... {len(c) - cap} chars trimmed by ctxguard to fit the model context ...]\n\n"
    room = max(cap - len(note), 2)
    head = int(room * 0.6)
    m["content"] = c[:head] + note + c[-(room - head):]
    return True


def shrink(req, budget, ratio):
    """Mutates req['messages'] until estimated tokens <= budget. Returns list of actions."""
    msgs = req["messages"]
    actions = []
    tools_chars = len(json.dumps(req.get("tools") or []))

    def est():
        return int((sum(msg_chars(m) for m in msgs) + tools_chars + 20 * len(msgs)) * ratio)

    # protected head: leading system msgs + first user msg (the task)
    head = 0
    while head < len(msgs) and msgs[head].get("role") in ("system", "developer"):
        head += 1
    if head < len(msgs) and msgs[head].get("role") == "user":
        head += 1
    keep_tail = 2  # newest messages are untouched in phases 1-2

    # phase 1: cut big middle messages, oldest first, with shrinking caps
    for cap in (12000, 6000, 3000, 1500, 600):
        if est() <= budget:
            return actions
        for i in range(head, max(head, len(msgs) - keep_tail)):
            if est() <= budget:
                break
            if cut(msgs[i], cap):
                actions.append(f"cut#{i}->{cap}")

    # phase 2: drop whole old turns (assistant+its tool results together)
    dropped = 0
    while est() > budget:
        start = head
        end = len(msgs) - keep_tail
        if start >= end:
            break
        j = start + 1
        while j < len(msgs) and msgs[j].get("role") == "tool":
            j += 1  # tool results belong to the preceding assistant turn
        if j > end:  # group would reach into the protected tail
            break
        dropped += j - start
        del msgs[start:j]
    if dropped:
        actions.append(f"dropped {dropped} old msgs")
        note = (f"\n\n[ctxguard: {dropped} earlier messages were removed to fit the model's "
                f"context window. Re-read files / re-run tools if you need that detail.]")
        if head and msgs[0].get("role") in ("system", "developer") and isinstance(msgs[0].get("content"), str):
            msgs[0]["content"] += note

    # phase 3: last resort - cut everything incl. the task and newest messages
    for cap in (8000, 4000, 2000, 1000):
        if est() <= budget:
            break
        for i in range(len(msgs)):
            if msgs[i].get("role") in ("system", "developer"):
                continue
            if cut(msgs[i], cap):
                actions.append(f"lastresort#{i}->{cap}")
    return actions


def guard(req, auth):
    n_ctx = slot_ctx(auth)
    out = req.get("max_tokens") or req.get("max_completion_tokens") or ARGS.reserve
    out = min(int(out), n_ctx // 4)
    budget = n_ctx - out - ARGS.margin
    tokens, chars = count_tokens(req, auth)
    if tokens <= budget:
        return req, None
    before = tokens
    new = copy.deepcopy(req)
    ratio = tokens / max(chars, 1)
    actions = []
    for _ in range(4):  # re-measure exactly; tighten the estimate if it was optimistic
        actions += shrink(new, budget, ratio)
        tokens, chars2 = count_tokens(new, auth)
        if tokens <= budget:
            break
        ratio *= tokens / max(budget, 1) * 1.05
    # if the client asked for more output than now fits, lower it
    room = n_ctx - tokens - ARGS.margin
    for k in ("max_tokens", "max_completion_tokens"):
        if new.get(k) and new[k] > room:
            new[k] = max(256, room)
    log(f"TRIM {before} -> {tokens} tokens (slot {n_ctx}, budget {budget}); "
        f"msgs {len(req['messages'])} -> {len(new['messages'])}; "
        f"{', '.join(actions[:6])}{' ...' if len(actions) > 6 else ''}")
    return new, before


# ---------------------------------------------------------------- proxy
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # close after each response -> simple streaming

    def log_message(self, fmt, *a):  # quiet default access log
        pass

    def do_GET(self):
        self.forward(None)

    def do_DELETE(self):
        self.forward(None)

    def do_OPTIONS(self):
        self.forward(None)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        if self.path.split("?")[0].rstrip("/").endswith("chat/completions") and body:
            try:
                req = json.loads(body)
                if isinstance(req.get("messages"), list):
                    new, before = guard(req, self.headers.get("Authorization"))
                    if before is not None:
                        body = json.dumps(new).encode()
            except Exception as e:  # noqa: BLE001 - never block a request because the guard failed
                log(f"WARN guard skipped: {e!r}")
        self.forward(body)

    def forward(self, body):
        c = upstream_conn()
        started = False
        try:
            h = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            if body is not None:
                h["Content-Length"] = str(len(body))
            c.request(self.command, self.path, body=body, headers=h)
            r = c.getresponse()
            started = True
            self.send_response(r.status, r.reason)
            for k, v in r.getheaders():
                if k.lower() not in HOP:
                    self.send_header(k, v)
            self.end_headers()
            while True:
                chunk = r.read1(65536)  # streams SSE tokens as they arrive
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except Exception as e:  # noqa: BLE001
            if started:
                # Headers are already out, so an error page would corrupt the stream. Usually
                # the client pressed Stop; closing upstream makes llama-server stop generating.
                if not isinstance(e, ConnectionError):
                    log(f"ERR stream {self.path}: {e!r}")
                return
            log(f"ERR upstream {self.path}: {e!r}")
            data = json.dumps({"error": {"message": "The model server is not reachable.", "code": 502}}).encode()
            try:
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass
        finally:
            c.close()


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--listen", default="127.0.0.1:8080", help="host:port or port (default 127.0.0.1:8080)")
    ap.add_argument("--upstream", default="http://127.0.0.1:8079", help="llama-server base URL")
    ap.add_argument("--ctx", type=int, default=0, help="force slot size (default: read /props)")
    ap.add_argument("--reserve", type=int, default=4096, help="tokens kept free for the reply when the request has no max_tokens")
    ap.add_argument("--margin", type=int, default=256, help="extra safety tokens")
    ap.add_argument("--timeout", type=int, default=1800, help="upstream timeout seconds")
    ARGS = ap.parse_args()
    host, _, port = ARGS.listen.rpartition(":")
    host = host or "127.0.0.1"
    srv = ThreadingHTTPServer((host, int(port)), Handler)
    srv.daemon_threads = True
    log(f"ctxguard listening on {host}:{port} -> {ARGS.upstream}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
