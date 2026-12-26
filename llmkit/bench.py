"""Speed measurement and placement tuning, using llama-server's own timings."""
import concurrent.futures as cf
import json
import statistics
import time
import urllib.request

from evals import everyday, security

from . import launcher, registry

PROMPT = "Explain in about 150 words how a refrigerator keeps food cold."


def _chat(reg, content, max_tokens):
    s = reg["settings"]
    body = {"model": "local", "messages": [{"role": "user", "content": content}], "max_tokens": max_tokens,
            "temperature": 0, "cache_prompt": False}
    req = urllib.request.Request(f"http://127.0.0.1:{s['model_port']}/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": f"Bearer {s['api_key']}"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())


def measure(reg, parallel=1, say=lambda *_: None):
    """{'decode', 'prefill', 'aggN', 'vram_mb'}: tok/s, median of 3 runs after a warm-up."""
    say("warm-up")
    _chat(reg, PROMPT, 64)
    say("writing speed")
    res = {"decode": round(statistics.median(
        _chat(reg, PROMPT, 160)["timings"]["predicted_per_second"] for _ in range(3)), 1)}
    say("reading speed")
    long = "The quick brown fox checks the garden and writes down every visitor. " * 350
    res["prefill"] = round(statistics.median(
        _chat(reg, f"{i} {long}\nSummarise in 5 words.", 8)["timings"]["prompt_per_second"] for i in range(3)))
    if parallel > 1:
        say(f"{parallel} requests at once")
        t0 = time.time()
        with cf.ThreadPoolExecutor(parallel) as ex:
            outs = list(ex.map(lambda _: _chat(reg, PROMPT, 160), range(parallel)))
        res[f"agg{parallel}"] = round(sum(o["usage"]["completion_tokens"] for o in outs) / (time.time() - t0), 1)
    g = launcher.gpu()
    if g:
        res["vram_mb"] = g[1]
    return res


def quality(reg, fn, say=lambda *_: None, tasks="everyday"):
    s = reg["settings"]
    if tasks == "security":
        return everyday.run_tasks(security.TASKS, f"http://127.0.0.1:{s['public_port']}/v1", s["api_key"], say)
    res = everyday.run(f"http://127.0.0.1:{s['public_port']}/v1", s["api_key"], say)
    reg["models"][fn].update(quality=f"{sum(g for _, g, _ in res)}/{len(res)}", quality_on=registry.today())
    registry.save(reg)
    return res


def candidates(est, layers):
    """Placements to try, nearest to the estimate first."""
    out = []
    for n in (est, est - 1, est - 2, est + 1, est + 2):
        if 0 <= n <= layers and n not in out:
            out.append(n)
    return out


def tune(reg, fn, mode="chat", say=lambda *_: None):
    """MoE only: measure a few GPU/RAM splits and keep the fastest one that loads."""
    e = reg["models"][fn]
    base = launcher.plan(reg, fn, mode)
    i = base["argv"].index("--n-cpu-moe") + 1
    best, results, too_low = None, [], -1
    for n in candidates(int(base["argv"][i]), e["meta"]["layers"]):
        if n <= too_low:
            results.append((n, "skipped, needs more VRAM than a split that already failed"))
            continue
        p = {**base, "argv": list(base["argv"])}
        p["argv"][i] = str(n)
        say(f"{n} expert layers in RAM: loading")
        ok, msg = launcher.start(reg, p)
        if not ok:
            results.append((n, msg))
            if "memory" in msg:
                too_low = max(too_low, n)
            continue
        r = measure(reg, p["slots"], lambda t, n=n: say(f"{n} expert layers in RAM: {t}"))
        results.append((n, r))
        if best is None or r["decode"] > best[1]["decode"]:
            best = (n, r, p)
    if best:
        n, r, p = best
        e["tuned"] = {"n_cpu_moe": n, "kv": p["kv"], "ctx_total": p["ctx_total"]}
        e["speed"] = r
        registry.save(reg)
    return best, results
