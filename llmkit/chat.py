"""Terminal chat: `llm talk` and `llm ask "..."`."""
import json
import time
import urllib.error
import urllib.request

from . import ui


def stream(reg, messages, think=None, **options):
    """Yield ('think'|'text', piece), then ('done', {tokens, tps, finish})."""
    s = reg["settings"]
    req = urllib.request.Request(
        f"http://127.0.0.1:{s['public_port']}/v1/chat/completions",
        json.dumps({"model": "local", "messages": messages, "stream": True,
                    "stream_options": {"include_usage": True}, **options,
                    **({} if think is None else {"chat_template_kwargs": {"enable_thinking": think}})}).encode(),
        {"Content-Type": "application/json", "Authorization": f"Bearer {s['api_key']}"})
    info = {"tokens": 0, "tps": 0, "finish": None}
    with urllib.request.urlopen(req, timeout=1800) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data: {"):
                continue
            d = json.loads(line[6:])
            if d.get("error"):
                raise RuntimeError(d["error"].get("message", "server error"))
            if d.get("usage"):
                info["tokens"] = d["usage"].get("completion_tokens", 0)
            if d.get("timings"):
                info["tps"] = d["timings"].get("predicted_per_second", 0)
            for ch in d.get("choices") or []:
                info["finish"] = ch.get("finish_reason") or info["finish"]
                delta = ch.get("delta") or {}
                if delta.get("reasoning_content"):
                    yield "think", delta["reasoning_content"]
                if delta.get("content"):
                    yield "text", delta["content"]
    if not info["finish"]:
        raise RuntimeError("The model stopped before the reply was finished.")
    yield "done", info


def error_text(ex):
    if isinstance(ex, urllib.error.HTTPError):
        try:
            return json.loads(ex.read())["error"]["message"]
        except (ValueError, KeyError, TypeError):
            return f"HTTP {ex.code}"
    return str(getattr(ex, "reason", ex))


def answer(reg, history):
    """Print one reply. On success it is appended to history; on failure the question is removed."""
    text, thinking, t0 = "", False, time.time()
    print(ui.c("\n  llm › ", "bold", "cyan"), end="", flush=True)
    try:
        for kind, piece in stream(reg, history):
            if kind == "done":
                note = " · hit the length limit" if piece["finish"] == "length" else ""
                print(ui.c(f"\n  [{piece['tokens']} tokens · {piece['tps']:.0f} tok/s · "
                           f"{time.time() - t0:.1f}s{note}]", "gray"))
                break
            if kind == "think":
                print(ui.c(piece, "gray"), end="", flush=True)
                thinking = True
                continue
            if thinking:
                print("\n\n  ", end="")
                thinking = False
            text += piece
            print(piece, end="", flush=True)
    except KeyboardInterrupt:
        print(ui.c("  [stopped]", "yellow"))
    except (OSError, ValueError, RuntimeError) as ex:
        print()
        ui.err(f"request failed: {error_text(ex)}")
    if not text:  # keep user/assistant turns alternating, some chat templates require it
        history.pop()
        return False
    history.append({"role": "assistant", "content": text})
    return True


def talk(reg):
    ui.title("TERMINAL CHAT   /reset = new chat · /exit = leave · Ctrl+C = stop a reply")
    history = []
    while True:
        try:
            q = input(ui.c("\n  you › ", "bold", "green")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if q in ("/exit", "/quit", "/q"):
            return
        if q == "/reset":
            history.clear()
            ui.info("new chat")
        elif q:
            history.append({"role": "user", "content": q})
            answer(reg, history)
