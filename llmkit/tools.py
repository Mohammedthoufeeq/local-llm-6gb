"""Model download and the doctor check."""
import os
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request

from . import launcher, registry, ui, webchat


def parse_link(url):
    """Return (download url, safe file name) for an https link to a .gguf, else raise ValueError."""
    url = url.strip().strip('"')
    u = urllib.parse.urlparse(url)
    if u.scheme != "https":
        raise ValueError("Use an https link.")
    name = urllib.parse.unquote(u.path.rsplit("/", 1)[-1])
    if not re.fullmatch(r"[\w.+-]+\.gguf", name, re.I):
        raise ValueError("That link does not point to a .gguf file.")
    if u.hostname in ("huggingface.co", "hf.co"):
        url = url.split("?")[0].replace("/blob/", "/resolve/")
    return url, name


def pull(reg, link):
    """Resumable download into the models folder. Returns the file name or None."""
    try:
        url, name = parse_link(link)
    except ValueError as ex:
        ui.err(str(ex))
        return None
    folder = registry.models_dir(reg)
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, name)
    part = dest + ".part"
    if os.path.exists(dest):
        ui.warn(f"{name} is already downloaded.")
        return name
    done = os.path.getsize(part) if os.path.exists(part) else 0
    req = urllib.request.Request(url, headers={"User-Agent": "local-llm-6gb"})
    if done:
        req.add_header("Range", f"bytes={done}-")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            if r.status != 206:
                done = 0
            size = int(r.headers.get("Content-Length") or 0)
            total = size + done
            if size > shutil.disk_usage(folder).free - 2e9:
                ui.err(f"Not enough disk space for {size / 1e9:.1f} GB.")
                return None
            t0, begin = time.time(), done
            with open(part, "ab" if done else "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    done += len(b)
                    rate = (done - begin) / max(time.time() - t0, 0.1) / 1e6
                    print(f"\r  {name[:40]}  {done / 1e9:.2f}/{total / 1e9:.2f} GB  {rate:.0f} MB/s   ", end="")
        print()
    except (OSError, KeyboardInterrupt) as ex:
        print()
        ui.err(f"download stopped ({ex or 'cancelled'}). Run the same command again to resume.")
        return None
    if total and done != total:
        ui.err("The download is incomplete. Run the same command again to resume.")
        return None
    os.replace(part, dest)
    ui.ok(f"saved {name}")
    return name


def doctor(reg):
    ui.title("DOCTOR")
    s, good = reg["settings"], True

    def check(cond, yes, no, fix):
        nonlocal good
        if cond:
            return ui.ok(yes)
        good = False
        ui.err(no)
        ui.hint("fix: " + fix)

    check(os.path.exists(launcher.server_bin(reg)), "llama-server found", "llama-server is missing",
          "download llama.cpp (README, step 2)")
    g = launcher.gpu()
    check(g, f"GPU: {g[2]}, {g[0]} MB, {g[1]} MB in use" if g else "", "no NVIDIA GPU found",
          "install or update the NVIDIA driver")
    check(registry.usable(reg), f"{len(registry.usable(reg))} model(s) ready", "no models found",
          "llm pull <link to a .gguf>")
    bad = [fn for fn, e in reg["models"].items() if e.get("broken")]
    check(not bad, "all model files are readable", "unreadable: " + ", ".join(bad), "delete and download again")
    st = launcher.status(reg)
    if st["state"]:
        check(st["model"] == st["guard"] == "ready", "model and guard are running",
              f"model is {st['model']}, guard is {st['guard']}", "llm stop, then llm chat")
    else:
        ui.info("model is stopped")
        for k in ("model_port", "public_port"):
            check(not launcher.port_open(s[k]), f"port {s[k]} is free", f"port {s[k]} is used by another program",
                  f"close it, or change {k} in settings.json")
    c = s["chat_port"]
    check(not launcher.port_open(c) or webchat.is_ours(c), f"port {c} is fine for the chat page",
          f"port {c} is used by another program", "change chat_port in settings.json")
    return good
