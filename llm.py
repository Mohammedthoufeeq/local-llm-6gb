"""
llm - run a local model on a small GPU.

  llm                    menu
  llm chat [model]       start the model if needed and open the chat page
  llm talk               chat in the terminal          llm ask "question"
  llm up [model] [mode]  start the model               llm stop
  llm status             what is running               llm models
  llm pull <link>        download a .gguf              llm doctor
  llm bench              speed of the running model    llm quality [security]   test tasks
  llm optimise [model]   find the fastest GPU/RAM split for a mixture-of-experts model

Modes: chat (1x16K) · think (1x32K, reasoning) · long (1x64K) · agents (2x32K)
Models: any part of the name works, e.g. 3b, qwen. Also: smallest, largest.
"""
import argparse
import json
import sys
import webbrowser

from llmkit import bench, chat, launcher, registry, tools, ui, webchat

c = ui.c


def running(reg):
    """State of the running model, or {} when nothing is ready."""
    st = launcher.status(reg)
    return st["state"] if st["model"] == st["guard"] == "ready" else {}


def show_status(reg):
    s, live = reg["settings"], running(reg)
    if live:
        e = reg["models"].get(live["model"], {})
        print(f"  Model  {c('● ready', 'green')}  {c(e.get('label', live['model']), 'bold')}  "
              f"{live['mode']} {live['slots']}x{live['per_slot'] // 1024}K")
        print(f"  API    http://127.0.0.1:{s['public_port']}/v1   key: see settings.json")
    else:
        print(f"  Model  {c('○ stopped', 'gray')}")
    if launcher.port_open(s["chat_port"]) and webchat.is_ours(s["chat_port"]):
        print(f"  Chat   http://127.0.0.1:{s['chat_port']}/")


def list_models(reg):
    ui.title("MODELS")
    rows = [[e["label"], f"{e['meta']['size_gb']} GB", "MoE" if e["meta"]["moe"] else "dense",
             e.get("speed", {}).get("decode", "-"), e.get("quality", "-"), fn] for fn, e in registry.usable(reg)]
    if rows:
        ui.table(rows, ["model", "size", "type", "tok/s", "tasks", "file"])
    else:
        ui.info(f"no .gguf files in {registry.models_dir(reg)}. Try: llm pull <link>")


def start(reg, fn, mode, ctx=None):
    p = launcher.plan(reg, fn, mode, ctx)
    ui.title(f"STARTING  {reg['models'][fn]['label']}  ·  {mode}")
    for w in p["why"]:
        ui.info(w)
    ui.info(f"{p['slots']} x {p['per_slot'] // 1024}K context, KV cache {p['kv']}"
            + (f", about {p['est_vram_mb']} MB VRAM" if p["est_vram_mb"] else ""))
    with ui.Spinner("loading") as sp:
        ok, msg = launcher.start(reg, p, lambda line: sp.update("loading · " + line))
    (ui.ok if ok else ui.err)(msg)
    if not ok:
        ui.hint("log: logs/model.log")
    return ok


def pick(reg, query=None):
    fn = registry.find(reg, query)
    if not fn:
        ui.err(f"no model matches '{query}'. See: llm models" if query else "no models yet. Try: llm pull <link>")
    return fn


def ensure_model(reg, query=None):
    """One rule for every chat command: reuse the running model, otherwise start one."""
    live = running(reg)
    fn = pick(reg, query) if query or not live else live["model"]
    if not fn:
        return False
    if live and live["model"] == fn:
        return True
    mode = reg["settings"]["default_mode"]
    return start(reg, fn, mode if mode in ("chat", "think", "long") else "chat")


def open_chat(reg, query=None, browser=True):
    if not ensure_model(reg, query):
        return False
    url, msg = webchat.ensure(reg)
    if not url:
        ui.err(msg)
        return False
    ui.ok(f"chat page {msg}: {url}")
    if browser:
        webbrowser.open(url)
    return True


def do_stop():
    ui.ok("stopped: " + (", ".join(launcher.stop(chat=True)) or "nothing was running"))


def do_bench(reg):
    live = running(reg)
    if not live:
        return ui.err("no model is running. Start one: llm up")
    with ui.Spinner("measuring") as sp:
        r = bench.measure(reg, live["slots"], sp.update)
    reg["models"][live["model"]]["speed"] = r
    registry.save(reg)
    ui.ok("  ".join(f"{k} {v}" for k, v in r.items()))
    return True


def do_quality(reg, tasks="everyday"):
    live = running(reg)
    if not live:
        return ui.err("no model is running. Start one: llm up")
    with ui.Spinner(f"{tasks} tasks") as sp:
        res = bench.quality(reg, live["model"], sp.update, tasks)
    for name, good, text in res:
        print("  " + (c("PASS", "green") if good else c("FAIL", "red")) + f"  {name}"
              + ("" if good else c("   " + " ".join(text.split())[:90], "gray")))
    ui.ok(f"{sum(g for _, g, _ in res)}/{len(res)}")
    return True


def do_optimise(reg, fn):
    if not reg["models"][fn]["meta"]["moe"]:
        ui.info("Dense model: there is no expert split to tune. The launcher already puts it on the GPU if it fits.")
        return start(reg, fn, "chat") and do_bench(reg)
    with ui.Spinner("optimising") as sp:
        best, results = bench.tune(reg, fn, say=sp.update)
    for n, r in results:
        print(f"  {n:>3} expert layers in RAM   " + (json.dumps(r) if isinstance(r, dict) else r))
    if not best:
        return ui.err("no split worked. See logs/model.log")
    ui.ok(f"fastest: {best[0]} expert layers in RAM")
    return start(reg, fn, "chat")


MENU = [("chat", "Chat in the browser", "starts the model if needed"), ("talk", "Talk in the terminal", ""),
        ("start", "Start or switch model", ""), ("xstop", "Stop everything", ""), ("models", "Models", ""),
        ("pull", "Pull a model", "paste a link to a .gguf"), ("bench", "Benchmark speed", ""),
        ("quality", "Quality: 15 everyday tasks", ""), ("security", "Quality: 12 security tasks", ""),
        ("optimise", "Optimise a model", ""),
        ("doctor", "Doctor", ""), ("exit", "Exit", "anything running keeps running")]


def menu():
    while True:
        reg = registry.load()
        ui.clear()
        ui.title("LOCAL LLM")
        show_status(reg)
        print()
        k = ui.menu(MENU)
        if k in (None, "exit"):
            return 0
        try:
            if k == "chat":
                open_chat(reg)
            elif k == "talk":
                if ensure_model(reg):
                    chat.talk(reg)
            elif k in ("start", "optimise"):
                fn = ui.menu([(f, e["label"], f"{e['meta']['size_gb']} GB") for f, e in registry.usable(reg)],
                             "Which model?") if registry.usable(reg) else pick(reg)
                if fn and k == "optimise":
                    do_optimise(reg, fn)
                elif fn:
                    mode = ui.menu([(m, m, v[3]) for m, v in launcher.MODES.items()], "Which mode?")
                    if mode:
                        start(reg, fn, mode)
            elif k == "xstop":
                do_stop()
            elif k == "models":
                list_models(reg)
            elif k == "pull":
                link = ui.ask("Link to the .gguf file")
                if link:
                    tools.pull(reg, link)
            else:
                {"bench": do_bench, "quality": do_quality, "security": lambda r: do_quality(r, "security"),
                 "doctor": tools.doctor}[k](reg)
        except KeyboardInterrupt:
            print(c("\n  cancelled", "yellow"))
        except OSError as ex:
            ui.err(str(ex))
        ui.pause()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        return menu()
    ap = argparse.ArgumentParser(prog="llm", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("chat")
    p.add_argument("model", nargs="?")
    p.add_argument("--no-browser", action="store_true")
    p = sub.add_parser("up")
    p.add_argument("model", nargs="?")
    p.add_argument("mode", nargs="?", choices=list(launcher.MODES))
    p.add_argument("--ctx", type=int, help="context per slot, in tokens")
    p.add_argument("--plan", action="store_true", help="show the command without starting")
    sub.add_parser("ask").add_argument("question", nargs="+")
    sub.add_parser("optimise", aliases=["optimize"]).add_argument("model", nargs="?")
    sub.add_parser("pull").add_argument("link")
    for name in ("talk", "stop", "status", "models", "bench", "doctor"):
        sub.add_parser(name)
    sub.add_parser("quality").add_argument("tasks", nargs="?", choices=("everyday", "security"), default="everyday")
    a = ap.parse_args(argv)
    try:
        return run(a)
    except OSError as ex:
        ui.err(str(ex))
        return 1


def run(a):
    reg = registry.load()

    if a.cmd == "chat":
        ok = open_chat(reg, a.model, not a.no_browser)
    elif a.cmd == "up":
        fn = pick(reg, a.model)
        mode = a.mode or reg["settings"]["default_mode"]
        ok = bool(fn)
        if fn and a.plan:
            p = launcher.plan(reg, fn, mode, a.ctx)
            for w in p["why"]:
                ui.info(w)
            print("  " + launcher.printable(p["argv"]))
        elif fn:
            ok = start(reg, fn, mode, a.ctx)
    elif a.cmd == "talk":
        ok = ensure_model(reg)
        if ok:
            chat.talk(reg)
    elif a.cmd == "ask":
        ok = ensure_model(reg) and chat.answer(reg, [{"role": "user", "content": " ".join(a.question)}])
    elif a.cmd == "optimise" or a.cmd == "optimize":
        fn = pick(reg, a.model)
        ok = fn and do_optimise(reg, fn)
    elif a.cmd == "pull":
        ok = tools.pull(reg, a.link)
    elif a.cmd == "stop":
        ok = do_stop() or True
    elif a.cmd == "status":
        ok = show_status(reg) or True
    elif a.cmd == "models":
        ok = list_models(reg) or True
    elif a.cmd == "quality":
        ok = do_quality(reg, a.tasks)
    else:
        ok = {"bench": do_bench, "doctor": tools.doctor}[a.cmd](reg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
