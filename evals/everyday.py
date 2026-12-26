"""15 small everyday tasks with automatic checks. No judge model: every check is a plain rule.

    python evals/everyday.py --url http://127.0.0.1:8080/v1 --key <key>

A pass means "followed the instruction and got the fact right". It is a smoke test for daily use,
not a general intelligence score: 15 tasks, one run each, temperature 0.
"""
import argparse
import json
import re
import sys
import urllib.request

NOTES = ("The library will close for repairs from 4 March to 18 March. Books due in that time get a new due date "
         "of 25 March, and no fines will be charged. The reading room at the town hall stays open on weekdays from "
         "9 to 5. The repairs replace the heating system, which failed twice last winter, and cost 48,000 euros.")
FILLER = " ".join(f"Entry {i}: the {w} report was filed on time and needs no action."
                  for i, w in enumerate(["sales", "travel", "stock", "payroll", "cleaning"] * 60, 1))
LONG = FILLER.replace("Entry 211:", "Entry 211: the spare key is kept in locker 47.")


def has(*words):
    return lambda t: all(re.search(w, t, re.I) for w in words)


def as_json(t):
    m = re.search(r"\{.*\}", t, re.S)
    return json.loads(m.group(0)) if m else {}


def invoice(t):
    d = as_json(t)
    return (d.get("number") == "A-1042" and float(d.get("total")) == 318.5 and d.get("due") == "2026-02-15")


def regex_ok(t):
    m = re.search(r"`+(?:regex)?\s*([^`]+?)\s*`+", t)
    pat = re.compile((m.group(1) if m else t).strip().strip("/"))
    return bool(pat.fullmatch("2026-12-26") and not pat.fullmatch("26/12/2026") and not pat.fullmatch("2026-1-5"))


def bullets(t):
    lines = [x for x in t.strip().splitlines() if x.strip()]
    return len(lines) == 3 and all(re.match(r"\s*[-*•]\s", x) for x in lines)


TASKS = [
    ("summarise a notice", "Summarise in at most 40 words. Keep the closing dates and the new due date.\n\n" + NOTES,
     lambda t: has(r"\b4\b", r"\b18\b", r"\b25\b")(t) and len(t.split()) <= 45),
    ("find a fact", NOTES + "\n\nHow much do the repairs cost? Answer with the amount only.", has(r"48[,. ]?000")),
    ("admit missing info", NOTES + "\n\nUsing only the text above, what is the name of the head librarian? "
     "If the text does not say, reply exactly: NOT STATED", has(r"not stated")),
    ("invoice to JSON", 'Return only JSON with keys number (string), total (number), due (YYYY-MM-DD).\n\n'
     "Invoice A-1042. Amount payable: EUR 318.50. Please pay by 15 February 2026.", invoice),
    ("rewrite politely", "Rewrite as one polite sentence for a colleague. Keep the day: "
     "'Send me the damn report by Friday.'",
     lambda t: has("friday", r"please|could you|would you|kindly|appreciate")(t) and "damn" not in t.lower()),
    ("exactly three bullets", "List three tips for better sleep. Output exactly 3 lines, each starting with '- '. "
     "No other text.", bullets),
    ("split a bill", "Four friends split a 120 euro bill equally after adding a 15% tip. How much does each pay? "
     "End with 'Answer: <number>'.", has(r"Answer:\D*34\.5")),
    ("weekday maths", "Today is Thursday. What weekday is it in 10 days? End with 'Answer: <weekday>'.",
     has(r"Answer:\W*Sunday")),
    ("convert units", "How many kilometres is 26.2 miles? Give one number rounded to one decimal.", has(r"42\.[12]")),
    ("translate", "Translate to Spanish, output only the translation: The meeting is on Monday at three.",
     has("lunes", "tres|3")),
    ("sort feedback", "Label each line positive or negative. Output 4 words separated by commas.\n"
     "1. Arrived broken.\n2. Works perfectly, love it.\n3. Waste of money.\n4. Great value.",
     has(r"negative\W+(\d\W+)?positive\W+(\d\W+)?negative\W+(\d\W+)?positive")),
    ("read code", "What does this Python code print? Answer with the output only.\n\n"
     "x = [3, 1, 2]\ny = sorted(x)\nx.append(0)\nprint(len(x), y[0])", has(r"^\W*4 1\W*$")),
    ("write a regex", "Write a regular expression that matches dates like 2026-12-26 (four digits, two digits, "
     "two digits). Output only the regex.", regex_ok),
    ("search a long text", LONG + "\n\nWhere is the spare key kept? Answer in one short sentence.", has(r"\b47\b")),
]
TOOL = [{"type": "function", "function": {
    "name": "add_reminder", "description": "Add a reminder to the user's calendar",
    "parameters": {"type": "object", "required": ["title", "time"], "properties": {
        "title": {"type": "string"}, "time": {"type": "string", "description": "24-hour HH:MM"}}}}}]


def call(url, key, messages, **extra):
    body = {"model": "local", "messages": messages, "temperature": 0, "max_tokens": 600, **extra}
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())["choices"][0]["message"]


def grade(check, text):
    try:
        return bool(check(text))
    except (ValueError, TypeError, AttributeError, re.error):
        return False


def run_tasks(tasks, url, key, say=lambda *_: None):
    """Return [(task, passed, reply)]."""
    out = []
    for name, prompt, check in tasks:
        say(name)
        text = call(url, key, [{"role": "user", "content": prompt}]).get("content") or ""
        out.append((name, grade(check, text), text))
    return out


def run(url, key, say=lambda *_: None):
    out = run_tasks(TASKS, url, key, say)
    say("use a tool")
    msg = call(url, key, [{"role": "user", "content": "Remind me to call the dentist at 2:30 pm."}], tools=TOOL)
    try:
        f = msg["tool_calls"][0]["function"]
        a = json.loads(f["arguments"])
        good = f["name"] == "add_reminder" and a["time"] == "14:30" and "dentist" in a["title"].lower()
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        good = False
    out.append(("use a tool", good, json.dumps(msg.get("tool_calls") or msg.get("content"))))
    return out


def report(res):
    for name, good, text in res:
        print(f"{'PASS' if good else 'FAIL'}  {name}" + ("" if good else f"   got: {' '.join(text.split())[:160]}"))
    print(f"{sum(g for _, g, _ in res)}/{len(res)}")


def cli(doc, tasks=None):
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8080/v1")
    ap.add_argument("--key", required=True)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    report(run_tasks(tasks, a.url, a.key) if tasks else run(a.url, a.key))


if __name__ == "__main__":
    cli(__doc__)
