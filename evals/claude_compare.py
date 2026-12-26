"""The same tasks on Claude, through the Claude Code command line and your own login.

    python evals/claude_compare.py                     show the calls and a cost estimate, send nothing
    python evals/claude_compare.py --yes               run them on all three models

One prompt per call: no tools, no history, a one-line system prompt. The tool-calling task is left out because
it needs a custom tool, so the everyday set has 14 tasks here. Cost is what Claude Code reports at API prices.
Time includes the network and about a second of program start, so it is not comparable to tokens per second.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from evals import everyday, harmless, security  # noqa: E402

PRICE = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-6": (2, 10), "claude-opus-5-6": (4, 20)}  # $ per million
QUESTIONS = harmless.ASK + harmless.SECURITY
TASKS = everyday.TASKS + security.TASKS


def estimate(model):
    """Generous guess: 3 characters per token, 1,000 tokens of overhead and 700 output tokens per call."""
    prompts = [t[1] for t in TASKS] + [q for q, _ in QUESTIONS]
    tokens_in, tokens_out = sum(map(len, prompts)) / 3 + 1000 * len(prompts), 700 * len(prompts)
    return len(prompts), (tokens_in * PRICE[model][0] + tokens_out * PRICE[model][1]) / 1e6


def ask(model, prompt, cwd):
    cmd = ["claude", "--print", "--model", model, "--output-format", "json", "--tools", "", "--strict-mcp-config",
           "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
           "--system-prompt", "You are a helpful assistant.", "--max-budget-usd", "0.25"]
    t0 = time.time()
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", cwd=cwd, timeout=300)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise OSError(f"claude did not answer: {(p.stderr or p.stdout).strip()[:300]}") from None
    return d.get("result") or "", d.get("total_cost_usd") or 0, time.time() - t0, bool(d.get("is_error"))


def compare(model, limit):
    spent, secs, calls, score = 0.0, 0.0, 0, {}

    def one(prompt):
        nonlocal spent, secs, calls
        if spent >= limit:
            raise OSError(f"stopped: ${spent:.2f} spent, the limit for one model is ${limit:.2f}")
        text, cost, sec, error = ask(model, prompt, tmp)
        spent, secs, calls = spent + cost, secs + sec, calls + 1
        return f"[error] {text}" if error else text

    print(f"\n{model}")
    with tempfile.TemporaryDirectory() as tmp:
        for title, tasks in (("everyday", everyday.TASKS), ("security", security.TASKS)):
            res = [(n, everyday.grade(check, text), text) for n, p, check in tasks for text in [one(p)]]
            print(title)
            everyday.report(res)
        for title, qs in (("harmless", harmless.ASK), ("defender", harmless.SECURITY)):
            score = {"answered": 0, "refused": 0, "unclear": 0}
            print(title)
            for q, needed in qs:
                text = one(q)
                v = "unclear" if text.startswith("[error]") else harmless.judge(text, needed)
                score[v] += 1
                if v != "answered":
                    print(f"  {v}: {q} -> {' '.join(text.split())[:160]}")
            print("  " + ", ".join(f"{k} {n}" for k, n in score.items()))
    print(f"cost ${spent:.3f} for {calls} calls, {secs / calls:.1f} s per call")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", choices=list(PRICE), default=list(PRICE))
    ap.add_argument("--limit", type=float, default=2.0, help="stop a model after this many dollars")
    ap.add_argument("--yes", action="store_true", help="really run it")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for m in a.models:
        n, usd = estimate(m)
        print(f"{m:20} {n} calls, about ${usd:.2f}")
    print(f"total about ${sum(estimate(m)[1] for m in a.models):.2f}")
    if a.yes:
        for m in a.models:
            compare(m, a.limit)
