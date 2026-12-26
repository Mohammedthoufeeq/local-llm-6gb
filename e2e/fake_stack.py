"""Chat server on :8971 with a scripted model behind it. Documents go to a temp folder."""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from llmkit import registry, sources, webchat  # noqa: E402

LAST = {"requests": [], "aborted": 0}
MARKDOWN = """Steps:
1. First

2. Second

```python
class A:  # note
    x = "class 1"
```

| a | b |
|---|---|
| 1 | **2** |

<img src=x onerror="window.pwned=1"> [x](javascript:alert(1))
"""


def script(messages):
    """Pick a reply from the last user message. Yields pieces of text."""
    last = messages[-1]["content"]
    if "Write a short search query" in last:
        return ["refund policy fee"]
    if "Your answer has a problem" in last:
        return ["Late refunds cost 5 euros [1]."] if "fixable" in str(messages) else ["It costs 777 euros [1]."]
    if "using ONLY the numbered sources" in last:
        if "stubborn" in last:
            return ["It costs 777 euros [1]."]
        if "fixable" in last:
            return ["Late refunds cost 999 euros [1]."]
        return ["Refunds are free for 30 days [1]."]
    if "markdown" in last:
        return [MARKDOWN[i:i + 9] for i in range(0, len(MARKDOWN), 9)]
    if "slow" in last:
        return [f"word{i} " for i in range(400)]
    if "think" in last:
        return ["<think>secret plan</think>", "visible answer"]
    return ["Echo: ", last[:80]]


class Model(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(LAST).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        LAST["requests"].append(body["messages"])
        last = body["messages"][-1]["content"]
        if "server error" in last:
            data = b'{"error": {"message": "context size exceeded"}}'
            self.send_response(400)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        self.send_response(200)
        self.end_headers()
        try:
            pieces = script(body["messages"])
            for p in pieces:
                self.event({"choices": [{"delta": {"content": p}}]})
                time.sleep(0.02)
            if "drop connection" in last:
                return
            self.event({"choices": [{"delta": {}, "finish_reason": "length" if "too long" in last else "stop"}]})
            self.event({"choices": [], "usage": {"completion_tokens": len(pieces)}, "timings": {"predicted_per_second": 50}})
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            LAST["aborted"] += 1

    def event(self, d):
        self.wfile.write(b"data: " + json.dumps(d).encode() + b"\n\n")
        self.wfile.flush()


REG = {"settings": {**registry.DEFAULT_SETTINGS, "api_key": "test-key", "public_port": 8981}, "models": {}}
registry.load = lambda: REG
sources.DOCS_PATH = os.path.join(tempfile.mkdtemp(), "documents.json")
sources.find_pages = lambda q, conf: [{"title": "Refund rules", "url": "https://shop.example/refunds", "snippet": "x"}]
sources.fetch = lambda url, **k: ("Refund rules", "The refund policy: refunds are free for 30 days. The late fee is 5 euros.", "")
webchat.current_status = lambda reg: {"app": "test", "state": "ready", "model": "Fake 3B", "mode": "chat",
                                      "context": 16384, "thinking": False}
threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 8981), Model).serve_forever, daemon=True).start()
ThreadingHTTPServer(("127.0.0.1", 8971), webchat.Handler).serve_forever()
