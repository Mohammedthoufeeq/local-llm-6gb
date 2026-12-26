"""Plan, start and stop the model server and the context guard.

    clients -> :8080 ctxguard -> :8079 llama-server

plan() is pure arithmetic over model facts, so it can be unit-tested without a GPU.
"""
import ctypes
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

from . import registry

ROOT = registry.ROOT
LOGS = os.path.join(ROOT, "logs")
STATE = os.path.join(ROOT, "state.json")
GUARD = os.path.join(ROOT, "llmkit", "ctxguard.py")
WINDOWS = os.name == "nt"
COMPUTE_MB = 600   # CUDA context + compute buffers, measured on an RTX 4050

MODES = {
    # key: (slots, context per slot, thinking, description)
    "chat":   (1, 16384, False, "1 x 16K - everyday chat, quickest replies"),
    "think":  (1, 32768, True, "1 x 32K - reasoning on (for models that support it)"),
    "long":   (1, 65536, False, "1 x 64K - long documents"),
    "agents": (2, 32768, False, "2 x 32K - two requests at once, for tools and scripts"),
}


def quiet():
    """Popen/run kwargs that avoid flashing a console window."""
    return {"creationflags": 0x08000000} if WINDOWS else {}


def detached():
    return {"creationflags": 0x08000000 | 0x00000200} if WINDOWS else {"start_new_session": True}


def server_bin(reg):
    return os.path.join(registry.resolve_dir(reg["settings"]["llama_dir"]),
                        "llama-server.exe" if WINDOWS else "llama-server")


def gpu():
    """(total_mb, used_mb, name) or None."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total,memory.used,name",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True,
                             timeout=10, **quiet()).stdout.strip().splitlines()[0]
        t, u, n = [x.strip() for x in out.split(",", 2)]
        return int(t), int(u), n
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


# ------------------------------------------------------------------ planning
def plan(reg, fn, mode, ctx=None, vram_total=None):
    """Turn model facts + a mode into a llama-server command, with the reasons in plain English."""
    e = reg["models"][fn]
    m = e["meta"]
    s = reg["settings"]
    slots, per_slot, thinking, _ = MODES[mode]
    per_slot = int(ctx or per_slot)
    why = []
    native = m.get("native_ctx") or 32768
    if per_slot > native:
        why.append(f"context capped to the model's native {native // 1024}K")
        per_slot = native

    if vram_total is None:
        g = gpu()
        vram_total = g[0] if g else 0
    vram = vram_total - s["vram_reserve_mb"]
    size_mb = m["size_gb"] * 1e9 / 1048576
    tuned = e.get("tuned", {})
    swa_mb = m.get("swa_mb_per_slot", 0)

    def kv_mb(kind, total, n):
        return (total * m["kv_kb_per_token_f16"] / 1024 + swa_mb * n) * (0.53 if kind == "q8_0" else 1.0)

    args, est = [], None
    if not m["moe"]:
        weights = size_mb * 0.93
        kv = tuned.get("kv", "f16")
        free = vram - COMPUTE_MB - weights
        if free >= kv_mb("q8_0", 4096, 1):
            if kv == "f16" and kv_mb("f16", slots * per_slot, slots) > free:
                kv = "q8_0"
                why.append("KV cache stored as q8 so the context fits (about half the memory of f16)")
            while slots > 1 and kv_mb(kv, slots * 8192, slots) > free:
                slots -= 1
            wanted = per_slot
            while per_slot > 4096 and kv_mb(kv, slots * per_slot, slots) > free:
                per_slot -= 1024
            if per_slot != wanted:
                why.append(f"context reduced to {per_slot // 1024}K per slot to stay inside VRAM")
            args += ["-ngl", "99", "-fit", "off"]
            why.append(f"{m['size_gb']} GB dense model: every layer on the GPU")
            est = weights + kv_mb(kv, slots * per_slot, slots) + COMPUTE_MB
        else:
            args += ["-fit", "on", "--fit-ctx", str(slots * per_slot)]
            why.append("dense model does not fit in VRAM: llama.cpp splits layers between GPU and CPU (slower)")
    else:
        kv = tuned.get("kv", "f16")
        per_layer = size_mb * 0.94 / max(m["layers"], 1)
        need = kv_mb(kv, slots * per_slot, slots)
        if "n_cpu_moe" in tuned:
            extra = need - kv_mb(kv, tuned.get("ctx_total", slots * per_slot), slots)
            ncm = tuned["n_cpu_moe"] + max(0, int(-(-extra // per_layer)))
            why.append(f"MoE: measured best is {tuned['n_cpu_moe']} expert layers in RAM")
        else:
            ncm = m["layers"] - int((vram - COMPUTE_MB - need - size_mb * 0.06) // per_layer)
            why.append("MoE: number of expert layers in RAM is estimated (run `llm optimise` to measure)")
        ncm = max(0, min(m["layers"], ncm))
        why.append(f"attention on the GPU, experts of {ncm}/{m['layers']} layers in system RAM")
        args += ["-ngl", "99", "--n-cpu-moe", str(ncm), "-fit", "off"]
        est = size_mb * 0.06 + (m["layers"] - ncm) * per_layer + need + COMPUTE_MB

    total = slots * per_slot
    args += ["-c", str(total), "-np", str(slots)]
    if slots > 1:
        args += ["--kv-unified", "--kv-unified-per-slot", str(per_slot)]
    if kv != "f16":
        args += ["--cache-type-k", kv, "--cache-type-v", kv]
    n = os.cpu_count() or 8
    # llama-server keeps old prompts in system RAM, up to 8 GB by default. On a 16 GB laptop that
    # ended in "bad allocation" after a few dozen questions, so it is capped here.
    args += ["--cache-ram", "512", "--ctx-checkpoints", "4"]
    args += ["-fa", "on", "-t", str(max(2, n // 2)), "-tb", str(n), "-b", "2048", "-ub", "512",
             "--jinja", "-rea", "on" if thinking else "off", "--alias", "local",
             "--host", "127.0.0.1", "--port", str(s["model_port"]), "--api-key", s["api_key"]]
    return {"model": fn, "mode": mode, "slots": slots, "per_slot": per_slot, "ctx_total": total, "kv": kv,
            "thinking": thinking, "why": why, "est_vram_mb": int(est) if est else None,
            "argv": [server_bin(reg), "-m", os.path.join(registry.models_dir(reg), fn)] + args}


def printable(argv):
    """Command line with the API key hidden, safe for logs and screenshots."""
    argv = list(argv)
    if "--api-key" in argv:
        argv[argv.index("--api-key") + 1] = "<hidden>"
    return subprocess.list2cmdline(argv)


# ------------------------------------------------------------------ processes
def health(port, key):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/health", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            return "ready" if r.status == 200 else "loading"
    except urllib.error.HTTPError as ex:
        return "loading" if ex.code == 503 else "down"
    except (OSError, ValueError):
        return "down"


def port_open(port):
    with socket.socket() as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _command_of(pid):
    """Command line of pid, or "" if it has ended or cannot be read."""
    cmd = (["powershell", "-NoProfile", "-Command",
            f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"]
           if WINDOWS else ["ps", "-p", str(int(pid)), "-o", "args="])
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace", **quiet()).stdout


def alive(pid):
    if WINDOWS:
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k.CloseHandle(ctypes.c_void_p(h))
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _kill(pid, needle):
    """Kill pid only if it is still the program we started (Windows reuses PIDs).
    Raises OSError if that cannot be checked, for example when the laptop is out of memory."""
    if not pid or not alive(pid):
        return False
    for _ in range(3):
        cmd = _command_of(pid)
        if cmd.strip():
            break
        time.sleep(1)
    else:
        if alive(pid):
            raise OSError(f"Could not check process {pid}, so it was not stopped. Close other programs and try again.")
        return False
    if needle not in cmd:
        return False
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, **quiet())
    else:
        os.kill(pid, signal.SIGTERM)
    return True


def read_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_state(**changes):
    st = {**read_state(), **changes}
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2)


def stop(chat=False):
    """Stop what this tool started. Other llama-server processes are left alone."""
    st = read_state()
    done = []
    if _kill(st.get("pid_model"), "llama-server"):
        done.append("model")
    if _kill(st.get("pid_guard"), "ctxguard"):
        done.append("guard")
    if chat and _kill(st.get("pid_chat"), "webchat"):
        done.append("chat page")
    keep = {} if chat else {k: v for k, v in st.items() if k == "pid_chat"}
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(keep, f)
    if "model" in done:
        time.sleep(1.5)  # the driver needs a moment to hand the VRAM back
    return done


ERRORS = [
    (r"out of memory|failed to allocate", "Not enough GPU memory. Use a smaller model or context (--ctx 8192)."),
    (r"unknown model architecture|failed to load model|error loading model",
     "llama.cpp could not load this file: corrupt download, or the model is newer than your llama.cpp."),
    (r"address already in use|couldn't bind|bind.*failed", "The port is taken by another program."),
]


def diagnose(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            tail = f.read()[-6000:]
    except OSError:
        tail = ""
    return next((msg for pat, msg in ERRORS if re.search(pat, tail, re.I)), "The model server exited.")


def _last_line(path):
    with open(path, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 2000))
        lines = f.read().decode("utf-8", "replace").split("\n")
    return " ".join(next((x for x in reversed(lines) if x.strip()), "").split())[:70]


def start(reg, p, progress=None):
    """Start model, then guard. Returns (ok, message). Leaves nothing running on failure."""
    s = reg["settings"]
    if not os.path.exists(p["argv"][0]):
        return False, f"llama-server not found at {p['argv'][0]} - see README, step 2."
    os.makedirs(LOGS, exist_ok=True)
    stop()
    for name in ("model_port", "public_port"):
        if port_open(s[name]):
            return False, f"Port {s[name]} is used by another program. Close it or change {name} in settings.json."
    mlog = os.path.join(LOGS, "model.log")
    with open(mlog, "w", encoding="utf-8") as lf:
        lf.write("CMD: " + printable(p["argv"]) + "\n\n")
        lf.flush()
        mp = subprocess.Popen(p["argv"], stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              cwd=ROOT, **detached())
    gp, ok = None, False
    try:
        t0 = time.time()
        while health(s["model_port"], s["api_key"]) != "ready":
            if mp.poll() is not None:
                return False, diagnose(mlog)
            if time.time() - t0 > 600:
                return False, "Model was not ready after 10 minutes."
            if progress:
                progress(_last_line(mlog))
            time.sleep(0.5)
        with open(os.path.join(LOGS, "guard.log"), "a", encoding="utf-8") as gf:
            gp = subprocess.Popen([sys.executable, GUARD, "--listen", f"127.0.0.1:{s['public_port']}",
                                   "--upstream", f"http://127.0.0.1:{s['model_port']}"],
                                  stdout=gf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  cwd=ROOT, **detached())
        t1 = time.time()
        while health(s["public_port"], s["api_key"]) != "ready":
            if gp.poll() is not None or time.time() - t1 > 15:
                return False, "The context guard did not start (logs/guard.log)."
            time.sleep(0.2)
        write_state(model=p["model"], mode=p["mode"], slots=p["slots"], per_slot=p["per_slot"],
                    ctx_total=p["ctx_total"], thinking=p["thinking"], pid_model=mp.pid, pid_guard=gp.pid,
                    started=time.strftime("%Y-%m-%d %H:%M:%S"))
        ok = True
        return True, f"ready in {int(t1 - t0)}s"
    finally:
        if not ok:  # error, timeout or Ctrl+C: do not leave an orphan holding the VRAM
            for proc in (gp, mp):
                if proc and proc.poll() is None:
                    proc.kill()


def status(reg):
    s, st = reg["settings"], read_state()
    running = bool(st.get("pid_model"))
    return {"state": st if running else {},
            "model": health(s["model_port"], s["api_key"]) if running else "down",
            "guard": health(s["public_port"], s["api_key"]) if running else "down"}
