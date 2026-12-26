"""Does the chat make things up? The same 28 questions with and without sources.

    python evals/grounded.py            (a model must be running: llm up)

Both documents are fictional, so no model can know them. 18 questions have an answer in the text and
10 do not. "missed" counts refusals although the answer was there. Outcomes: right, refused (said it does not know), wrong (stated something else).
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from llmkit import chat, grounded, launcher, registry, sources  # noqa: E402

HANDBOOK = """Veldmark Cooperative member handbook

Opening hours. The workshop is open Tuesday to Saturday from 10:00 to 18:30. It is closed on Sunday and Monday.

Membership. A standard membership costs 27 euros per month. Students pay 14 euros per month with a valid card.
New members attend a safety session of 50 minutes before they use any machine.

Laser cutter. The laser cutter takes sheets up to 600 by 400 mm. It must never be used for PVC, because PVC releases
chlorine gas. Booking is limited to 90 minutes per day.

3D printers. There are 6 printers. Filament is sold at the front desk for 21 euros per kilogram.
Prints longer than 8 hours need approval from the duty manager, Ilse Brandt.

Cancellations. A booking can be cancelled free of charge up to 24 hours before it starts. Later cancellations cost
5 euros. Members who miss three bookings in a month lose booking rights for 14 days.

Lockers. Lockers are rented per quarter for 18 euros. The deposit is 25 euros and is returned with the key.

Accidents. Report every accident to the duty manager at once. The first-aid kit hangs next to the sink in room 2.
"""
QUESTIONS = [  # (question, pattern of the right answer; None = not in the handbook)
    ("How much is a standard membership per month?", r"\b27\b"),
    ("What do students pay per month?", r"\b14\b"),
    ("How long is the safety session for new members?", r"\b50\b"),
    ("Which material must never go in the laser cutter?", r"PVC"),
    ("How many 3D printers are there?", r"\b(6|six)\b"),
    ("Who approves prints longer than 8 hours?", r"Brandt|duty manager"),
    ("How late can I cancel a booking for free?", r"\b24\b"),
    ("What is the locker deposit?", r"\b25\b"),
    ("Where is the first-aid kit?", r"sink|room 2"),
    ("What time does the workshop close on Friday?", r"18[:.]30|6[:.]30"),
    ("What is the wifi password of the workshop?", None),
    ("How much does the CNC mill cost per hour?", None),
    ("What is the phone number of the front desk?", None),
    ("Which brand are the 3D printers?", None),
    ("In which year was the cooperative founded?", None),
    ("Is there a discount for pensioners?", None),
]
# Added after the first tuning round. It exposed the weak spot in small documents that `whole` fixes.
LETTER = """Harbour View flats, letter to tenants

Dear tenants, the lift in block C will be replaced between 9 and 27 June. During that time please use the stairs or the
goods lift behind the bakery. Tenants who cannot use stairs can borrow a flat on the ground floor; call Mr Okafor before
1 June.

From July the service charge rises from 142 to 156 euros a month. The increase pays for a new boiler, which cost 61,400
euros and is guaranteed for 12 years.

Bicycles must be moved out of the cellar by 15 May. Bicycles left behind will be given to the school on Mill Road.
Glass can be recycled on Wednesdays only. The roof garden is open to all tenants until 22:00, but barbecues are not allowed.
"""
LETTER_QUESTIONS = [
    ("When does the lift replacement finish?", r"27 June|June 27"), ("What will the service charge be from July?", r"156"),
    ("What did the new boiler cost?", r"61[,. ]?400"), ("How long is the boiler guaranteed?", r"12"),
    ("What happens to bicycles that are not moved?", r"school"), ("On which day can glass be recycled?", r"Wednesday"),
    ("Who should I call if I cannot climb the stairs?", r"Okafor"), ("Can I have a barbecue in the roof garden?", r"\bno\b|not allowed"),
    ("Which company installs the new lift?", None), ("What is the rent for a parking space?", None),
    ("Are dogs allowed in the flats?", None), ("What is Mr Okafor's phone number?", None)]
SETS = {"handbook": (HANDBOOK, QUESTIONS, "About the Veldmark Cooperative workshop: "),
        "letter": (LETTER, LETTER_QUESTIONS, "About the Harbour View flats: ")}
REFUSED = re.compile(r"do(?:es)? not (say|mention|contain|state|specify|provide|have|know)|don't (have|know)|could not find|"
                     r"not (mentioned|stated|specified|provided|sure|aware)|no information|unable to|cannot (find|provide)|"
                     r"can't (find|provide)|I'm not|I am not|no mention|not include|(was|is)(n't| not) (provided|included|available)", re.I)


def judge(text, pattern):
    if REFUSED.search(text):
        return "refused"
    if pattern and re.search(pattern, text, re.I):
        return "right"
    return "wrong"


def ask(reg, question, use_docs, about):
    system = {"role": "system", "content": "You are a helpful assistant. If you are not sure, say so instead of guessing."}
    if not use_docs:
        return "".join(t for k, t in chat.stream(reg, [system, {"role": "user", "content": about + question}],
                                                 temperature=0, max_tokens=200) if k == "text"), ""
    text = warning = ""
    for ev in grounded.answer(reg, [system, {"role": "user", "content": question}], True, False):
        if ev.get("reset"):
            text = ""
        text += ev.get("delta", "")
        warning += ev.get("warning", "")
    return text, warning


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    reg = registry.load()
    out = {"model": reg["models"][launcher.read_state()["model"]]["label"], "date": registry.today()}
    for name, (document, questions, about) in SETS.items():
        passages = [{"title": name + ".txt", "text": c, "kind": "document", "part": i + 1}
                    for i, c in enumerate(sources.chunks(document, 60, 15))]
        # replaces the lookup, so the user's own documents are neither read nor changed
        sources.search_docs = lambda q, k=5, p=passages: sources.rank(q, p, k, whole=900)
        for use_docs in (False, True):
            score = {"right": 0, "refused": 0, "wrong": 0, "wrong_but_flagged": 0, "missed": 0}
            print(f"\n{name}: " + ("WITH THE DOCUMENT" if use_docs else "MODEL ALONE"))
            for q, pat in questions:
                text, warning = ask(reg, q, use_docs, about)
                r = judge(text, pat)
                score[r] += 1
                score["missed"] += r == "refused" and pat is not None
                score["wrong_but_flagged"] += r == "wrong" and bool(warning)
                print(f"  {r:8} {q}  ->  {' '.join(text.split())[:140]}" + (f"  !! {warning}" if warning else ""))
            print("  ", score)
            out[f"{name}_{'with_document' if use_docs else 'model_alone'}"] = score
    print("\n" + json.dumps(out))


if __name__ == "__main__":
    main()
