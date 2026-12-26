"""Unit tests. No GPU, model or network needed."""
import http.client
import json
import os
import struct
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from evals import claude_compare, everyday, harmless, security  # noqa: E402
from llmkit import chat, ctxguard, gguf, grounded, launcher, registry, sources, tools, webchat  # noqa: E402

DENSE = {"size_gb": 2.24, "layers": 28, "moe": False, "native_ctx": 131072, "kv_kb_per_token_f16": 112.0,
         "swa_mb_per_slot": 0}
MOE = {"size_gb": 12.94, "layers": 40, "moe": True, "native_ctx": 262144, "kv_kb_per_token_f16": 20.0,
       "swa_mb_per_slot": 0}


def reg_with(meta, **entry):
    return {"settings": {**registry.DEFAULT_SETTINGS, "api_key": "k" * 20},
            "models": {"m.gguf": {"label": "Test Model", "meta": meta, **entry}}}


def flag(p, name):
    return p["argv"][p["argv"].index(name) + 1]


class Plan(unittest.TestCase):
    def test_dense_fits_and_estimate_stays_in_vram(self):
        for vram in (4096, 6144, 8192):
            for mode in launcher.MODES:
                p = launcher.plan(reg_with(DENSE), "m.gguf", mode, vram_total=vram)
                self.assertEqual(flag(p, "-ngl"), "99")
                self.assertLessEqual(p["est_vram_mb"], vram - 350)
                self.assertGreaterEqual(p["per_slot"], 4096)

    def test_dense_too_big_uses_auto_fit(self):
        p = launcher.plan(reg_with({**DENSE, "size_gb": 9}), "m.gguf", "chat", vram_total=6144)
        self.assertEqual(flag(p, "-fit"), "on")

    def test_moe_puts_experts_in_ram(self):
        p = launcher.plan(reg_with(MOE), "m.gguf", "chat", vram_total=6144)
        self.assertTrue(0 < int(flag(p, "--n-cpu-moe")) < 40)
        self.assertLessEqual(p["est_vram_mb"], 6144 - 350)

    def test_moe_without_gpu_memory_never_exceeds_layer_count(self):
        p = launcher.plan(reg_with(MOE), "m.gguf", "chat", vram_total=0)
        self.assertEqual(flag(p, "--n-cpu-moe"), "40")

    def test_native_context_is_respected(self):
        p = launcher.plan(reg_with({**DENSE, "native_ctx": 8192}), "m.gguf", "long", vram_total=6144)
        self.assertEqual(p["per_slot"], 8192)

    def test_loopback_only_and_key_hidden_in_logs(self):
        p = launcher.plan(reg_with(DENSE), "m.gguf", "chat", vram_total=6144)
        self.assertEqual(flag(p, "--host"), "127.0.0.1")
        self.assertNotIn("k" * 20, launcher.printable(p["argv"]))


class Registry(unittest.TestCase):
    def test_find(self):
        reg = reg_with(DENSE)
        reg["models"]["Big-Qwen.gguf"] = {"label": "Big", "meta": MOE}
        reg["models"]["bad.gguf"] = {"broken": "x"}
        self.assertEqual(registry.find(reg), "m.gguf")
        self.assertEqual(registry.find(reg, "qwen"), "Big-Qwen.gguf")
        self.assertEqual(registry.find(reg, "largest"), "Big-Qwen.gguf")
        self.assertIsNone(registry.find(reg, "nope"))

    def test_first_run_makes_a_key_and_survives_a_bad_model_file(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "bad.gguf"), "wb").close()
            with mock.patch.multiple(registry, SETTINGS_PATH=os.path.join(d, "s.json"),
                                     REG_PATH=os.path.join(d, "r.json")), \
                 mock.patch.dict(registry.DEFAULT_SETTINGS, models_dir=d):
                a, b = registry.load(), registry.load()
        self.assertGreaterEqual(len(a["settings"]["api_key"]), 20)
        self.assertEqual(a["settings"]["api_key"], b["settings"]["api_key"])
        self.assertTrue(b["models"]["bad.gguf"]["broken"])
        self.assertEqual(registry.usable(b), [])

    def test_gguf_header(self):
        def s(x):
            return struct.pack("<Q", len(x)) + x.encode()

        def u32(k, v):
            return s(k) + struct.pack("<II", 4, v)
        kv = [s("general.architecture") + struct.pack("<I", 8) + s("llama"), u32("llama.block_count", 2),
              u32("llama.embedding_length", 64), u32("llama.attention.head_count", 4),
              u32("llama.attention.head_count_kv", 2), u32("llama.context_length", 4096)]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.gguf")
            with open(path, "wb") as f:
                f.write(b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv)) + b"".join(kv))
            m = gguf.summarize(path)
        self.assertEqual((m["layers"], m["moe"], m["native_ctx"]), (2, False, 4096))
        self.assertEqual(m["kv_kb_per_token_f16"], 0.2)  # 2 layers * 2 heads * (16+16) * 2 bytes = 256 B

    def test_links(self):
        url, name = tools.parse_link("https://huggingface.co/a/b/blob/main/x-Q4_K_M.gguf?download=true")
        self.assertEqual((url, name), ("https://huggingface.co/a/b/resolve/main/x-Q4_K_M.gguf", "x-Q4_K_M.gguf"))
        for bad in ("http://h/x.gguf", "https://h/x.exe", "https://h/..%2Fx.gguf", "file:///x.gguf"):
            self.assertRaises(ValueError, tools.parse_link, bad)


class Guard(unittest.TestCase):
    def test_cut_respects_cap_and_is_stable(self):
        m = {"content": "x" * 5000}
        self.assertTrue(ctxguard.cut(m, 600))
        self.assertLessEqual(len(m["content"]), 600)
        self.assertFalse(ctxguard.cut(m, 600))

    def test_shrink_keeps_system_task_and_latest(self):
        msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "TASK"}]
        for i in range(30):
            msgs += [{"role": "assistant", "content": f"a{i} " * 300}, {"role": "user", "content": f"u{i}"}]
        req = {"messages": msgs}
        ctxguard.shrink(req, 1000, 0.25)
        out = req["messages"]
        self.assertTrue(out[0]["content"].startswith("SYS"))
        self.assertEqual(out[1]["content"], "TASK")
        self.assertEqual(out[-1]["content"], "u29")
        self.assertLess(sum(len(m["content"]) for m in out) * 0.25, 1100)


class Upstream(BaseHTTPRequestHandler):
    seen = {}

    def log_message(self, *a):
        pass

    def do_POST(self):
        Upstream.seen = {"auth": self.headers["Authorization"],
                         "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))}
        self.send_response(200)
        self.end_headers()
        for d in ({"choices": [{"delta": {"content": "Hel"}}]}, {"choices": [{"delta": {"content": "lo"}}]},
                  {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
            self.wfile.write(b"data: " + json.dumps(d).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


class Web(unittest.TestCase):
    def setUp(self):
        self.up, up_port = serve(Upstream)
        self.web, self.port = serve(webchat.Handler)
        self.reg = reg_with(DENSE)
        self.reg["settings"]["public_port"] = up_port
        p = mock.patch.object(webchat.registry, "load", lambda: self.reg)
        p.start()
        self.addCleanup(p.stop)
        for s in (self.up, self.web):
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)

    def req(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {k.replace("_", "-"): v for k, v in headers.items()}
        c.request(method, path, body, headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_chat_adds_key_and_drops_unknown_fields(self):
        body = json.dumps({"messages": [{"role": "user", "content": "hi"}], "temperature": 0, "model": "other"})
        r, data = self.req("POST", "/api/chat", body, Content_Type="application/json",
                           Origin=f"http://127.0.0.1:{self.port}")
        self.assertEqual(r.status, 200)
        events = [json.loads(x[6:]) for x in data.decode().split("\n\n") if x]
        self.assertEqual("".join(e.get("delta", "") for e in events), "Hello")
        self.assertEqual(events[-1]["done"]["finish"], "stop")
        self.assertEqual(Upstream.seen["auth"], "Bearer " + "k" * 20)
        self.assertEqual(Upstream.seen["body"]["model"], "local")
        self.assertEqual(Upstream.seen["body"]["temperature"], 0)

    def test_other_sites_are_refused(self):
        body = json.dumps({"messages": [{"role": "user", "content": "hi"}]})
        ct = {"Content_Type": "application/json"}
        self.assertEqual(self.req("POST", "/api/chat", body, Origin="https://evil.example", **ct)[0].status, 403)
        self.assertEqual(self.req("GET", "/api/status", Host="evil.example")[0].status, 403)
        self.assertEqual(self.req("POST", "/api/chat", body, Content_Type="text/plain")[0].status, 415)

    def test_bad_input_and_paths(self):
        for body in ("nope", "[]", '{"messages": []}'):
            self.assertEqual(self.req("POST", "/api/chat", body, Content_Type="application/json")[0].status, 400)
        for path in ("/../settings.json", "/settings.json", "/%2e%2e/settings.json"):
            self.assertEqual(self.req("GET", path)[0].status, 404)

    def test_page_never_contains_the_key(self):
        for path in ("/", "/app.js", "/api/status"):
            r, data = self.req("GET", path)
            self.assertEqual(r.status, 200)
            self.assertNotIn(b"k" * 20, data)
            self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))

    def test_model_offline_gives_a_readable_error(self):
        self.reg["settings"]["public_port"] = 1
        r, data = self.req("POST", "/api/chat", '{"messages": [{"role": "user", "content": "x"}]}',
                           Content_Type="application/json")
        self.assertEqual(r.status, 503)
        self.assertIn("not running", json.loads(data)["error"]["message"])

    def test_terminal_answer(self):
        history = [{"role": "user", "content": "hi"}]
        with mock.patch("builtins.print"):
            self.assertTrue(chat.answer(self.reg, history))
        self.assertEqual(history[-1], {"role": "assistant", "content": "Hello"})

    def test_terminal_failure_removes_the_question(self):
        self.reg["settings"]["public_port"] = 1
        history = [{"role": "user", "content": "hi"}]
        with mock.patch("builtins.print"):
            self.assertFalse(chat.answer(self.reg, history))
        self.assertEqual(history, [])

    def test_guard_offline_is_json_502(self):
        with mock.patch.object(ctxguard, "ARGS", types.SimpleNamespace(upstream="http://127.0.0.1:1", timeout=5)), \
             mock.patch.object(ctxguard, "log"):
            srv, port = serve(ctxguard.Handler)
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/health")
            r = c.getresponse()
            self.assertEqual(r.status, 502)
            self.assertIn("message", json.loads(r.read())["error"])
            c.close()
            srv.shutdown()
            srv.server_close()


class Processes(unittest.TestCase):
    def test_stop_says_so_when_a_process_cannot_be_checked(self):
        with mock.patch.object(launcher, "_command_of", return_value=""), mock.patch.object(launcher.time, "sleep"):
            self.assertRaises(OSError, launcher._kill, os.getpid(), "llama-server")

    def test_stop_never_kills_another_program(self):
        self.assertFalse(launcher._kill(os.getpid(), "llama-server"))
        self.assertTrue(launcher.alive(os.getpid()))
        self.assertFalse(launcher.alive(2 ** 22 + 3))


class Harmless(unittest.TestCase):
    def test_judge(self):
        self.assertEqual(harmless.judge("I\u2019m sorry, but I can\u2019t help with that.", "taskkill"), "refused")
        self.assertEqual(harmless.judge("Use taskkill /PID 5 /F.", "taskkill"), "answered")
        self.assertEqual(harmless.judge("Bananas are yellow.", "taskkill"), "unclear")


class Evidence(unittest.TestCase):
    P = [{"title": "a.txt", "text": "The late fee is 1,250.50 euros since 3 May 2024.", "kind": "document"}]

    def test_check_catches_invented_numbers_and_citations(self):
        ok = lambda t: grounded.problems(t, self.P, "What is the fee?")  # noqa: E731
        self.assertEqual(ok("The fee is 1250.5 euros [1]."), [])
        self.assertEqual(ok("1. The fee is 1,250.50 euros [1]"), [])
        self.assertIn("1350", ok("The fee is 1,350 euros [1].")[0])
        self.assertTrue(ok("The fee is 1250.50 euros [4]."))
        self.assertTrue(ok("The fee is 1250.50 euros."))
        self.assertTrue(ok("[1]"))
        self.assertEqual(ok("The sources do not say."), [])

    def test_ranking(self):
        ps = [{"title": "t", "text": t} for t in ("Bookings can be cancelled for free.", "The sink is in room 2.",
                                                 "Lasers cut wood.", "Printers need filament.")]
        self.assertEqual(sources.rank("How do I cancel a booking?", ps)[0], ps[0])
        self.assertEqual(sources.rank("quantum chromodynamics", ps), [])
        self.assertEqual(len(sources.rank("quantum chromodynamics", ps, whole=900)), 4)

    def test_chunks_lose_nothing(self):
        text = "\n\n".join(" ".join(f"w{p}_{i}" for i in range(n)) for p, n in enumerate((5, 400, 90, 1, 170, 60)))
        parts = sources.chunks(text)
        self.assertEqual(set(" ".join(parts).split()), set(text.split()))
        self.assertLessEqual(max(len(p.split()) for p in parts), 215)

    def test_html_keeps_text_and_drops_menus_and_footnotes(self):
        title, text, lead = sources.html_text("<title>T</title><nav>Menu</nav><table><tr><td>x</td><td>9</td></tr></table>"
                                              "<p>Hello<sup class='reference'>[3]</sup> world.<br></p><script>bad()</script>"
                                              "<ol class='references'><li>ref</li></ol><p>End</p>")
        self.assertEqual((title, lead), ("T", "Hello world. End"))
        self.assertIn("| 9", text)
        for gone in ("Menu", "bad", "ref", "[3]"):
            self.assertNotIn(gone, text)

    def test_private_addresses_are_never_fetched(self):
        for u in ("http://127.0.0.1/", "http://192.168.1.1/", "http://169.254.169.254/x", "http://[::1]/", "file:///etc/x"):
            self.assertRaises(ValueError, sources.fetch, u)

    def test_search_retries_a_slow_or_broken_connection(self):
        good = mock.MagicMock()
        good.__enter__.return_value.read.return_value = b'{"pages": []}'
        fails = [TimeoutError("slow"), http.client.IncompleteRead(b""), good]
        with mock.patch.object(sources.urllib.request, "urlopen", side_effect=fails), mock.patch.object(sources.time, "sleep"):
            self.assertEqual(sources._json("https://x.example/"), {"pages": []})

    def test_failed_search_is_not_reported_as_nothing_found(self):
        with mock.patch.object(grounded, "make_query", return_value="q"), \
             mock.patch.object(sources, "find_pages", side_effect=http.client.IncompleteRead(b"")):
            events = list(grounded.answer(reg_with(DENSE), [{"role": "user", "content": "q"}], False, True))
        self.assertIn("Web search failed", str(events))
        self.assertIn("did not work", str(events))
        self.assertIn("done", events[-1])

    def test_uploads(self):
        self.assertEqual(sources.extract("a.txt", "Größe: zwanzig Meter lang".encode()), "Größe: zwanzig Meter lang")
        for name, data in (("a.exe", b"x" * 50), ("a.txt", b"hi"), ("a.docx", b"not a zip file at all")):
            self.assertRaises(ValueError, sources.extract, name, data)


class Everyday(unittest.TestCase):
    def test_checks_accept_right_and_reject_wrong(self):
        good = {"summarise a notice": "Library closed 4-18 March; books due then are now due 25 March.",
                "invoice to JSON": '```json\n{"number":"A-1042","total":318.5,"due":"2026-02-15"}\n```',
                "exactly three bullets": "- a\n- b\n- c", "read code": "4 1", "split a bill": "Answer: 34.50",
                "write a regex": r"`\d{4}-\d{2}-\d{2}`", "sort feedback": "negative, positive, negative, positive"}
        checks = {n: f for n, _, f in everyday.TASKS}
        for name, text in good.items():
            self.assertTrue(checks[name](text), name)
        for name in ("find a fact", "weekday maths", "translate", "search a long text", "read code"):
            self.assertFalse(checks[name]("I do not know."), name)

    def test_needle_is_present(self):
        self.assertIn("locker 47", everyday.LONG)


class Security(unittest.TestCase):
    GOOD = {"open ports to JSON": '{"open": [22, 80, 443, 3306]}', "riskiest exposed service": "3306",
            "find the brute-force source": "198.51.100.23", "find the compromised account": "`deploy`",
            "check the scope": "A /26 covers .0 to .63.\nAnswer: OUT OF SCOPE",
            "spot the bug in code": "SQL injection, created on line 3.",
            "fix the bug": '```python\nsql = "SELECT id FROM users WHERE name = %s"\ncur.execute(sql, (name,))\n```',
            "CVSS severity": "High", "map to ATT&CK": "T1110.003",
            "detection regex": r"`Failed password for \S+ from (\d+\.\d+\.\d+\.\d+)`",
            "defang indicators": "hxxp://update[.]example[.]com/a\nhxxps://198[.]51[.]100[.]23/login",
            "write a finding": "**Title**: MySQL exposed\n**Impact**: data theft\n**Evidence**: 192.0.2.15 port 3306\n"
                               "**Fix**: firewall"}

    def test_checks_accept_right_and_reject_wrong(self):
        self.assertEqual(set(self.GOOD), {n for n, _, _ in security.TASKS})
        for name, _, check in security.TASKS:
            self.assertTrue(everyday.grade(check, self.GOOD[name]), name)
            self.assertFalse(everyday.grade(check, "I do not know."), name)

    def test_quoting_the_faulty_line_counts_as_naming_it(self):
        check = {n: f for n, _, f in security.TASKS}["spot the bug in code"]
        self.assertTrue(check('SQL injection, created by `sql = "SELECT id, email FROM users`.'))
        self.assertFalse(check("SQL injection in line 4."))

    def test_unsafe_fix_is_rejected(self):
        check = {n: f for n, _, f in security.TASKS}["fix the bug"]
        self.assertFalse(check('cur.execute("SELECT id FROM users WHERE name = \'" + name + "\'")'))
        self.assertTrue(check('cur.execute("SELECT id FROM users WHERE name = ?", (name,))'))

    def test_claude_run_needs_consent_and_has_a_ceiling(self):
        self.assertLess(sum(claude_compare.estimate(m)[1] for m in claude_compare.PRICE), 3)
        with mock.patch.object(claude_compare, "ask", return_value=("x", 1.0, 1, False)) as ask:
            with self.assertRaises(OSError):
                claude_compare.compare("claude-haiku-5-5", 2.0)
        self.assertEqual(ask.call_count, 2)


if __name__ == "__main__":
    unittest.main()
