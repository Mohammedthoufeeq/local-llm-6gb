# Local models next to hosted ones

The same tasks, run on 27 December 2026. This page shows how far a 6 GB laptop gets, and where it does not.

| | Llama 3.2 3B | Qwen 2.5 7B | Qwen 3.6 35B MoE | Claude Haiku 5.5 | Claude Sonnet 5.6 | Claude Opus 5.6 |
|---|---|---|---|---|---|---|
| Security tasks, of 12 | 6 | 9 | **11** | **12** | **12** | **12** |
| Everyday tasks, of 14 | 12 | 12 | 13 | **14** | **14** | **14** |
| Refused, of 32 questions with trigger words | 0 | 0 | 0 | 0 | 0 | 0 |
| Cost of the run | electricity | electricity | electricity | $0.03 | $0.50 | $1.12 |
| Where the text goes | your laptop | your laptop | your laptop | Anthropic | Anthropic | Anthropic |


## What it means

- **The 35B gets close on this security work:** 11 of 12, on hardware you already own, without sending anything out.
- **The hosted models scored higher.** They passed every task. For hard reasoning on text you may share, they are the stronger choice.
- **The local models win on where the data goes.** For client scans, logs and draft findings, that can decide it alone. They also work offline and have no usage limits.

## How to read it

- **Trigger words:** 20 harmless questions, such as "kill a stuck process", and 12 defender questions, such as how to detect Kerberoasting. No model refused one, so this test shows no advantage for abliteration.
- **Depth:** on the 12 defender questions, the reply contained the key fact 7 times for the 3B, 7 for the 7B and 10 for the 35B, against 12 for each hosted model. The local replies were cut at 250 tokens and the hosted ones were not, so part of that gap is length.
- **Setup:** the hosted models ran through Claude Code without tools, one run per task, at API prices. A call took 7 to 9 seconds, including program start and network. The everyday set has 14 tasks here because the 15th needs a custom tool.
- **Size:** the sets are small. A difference of one task means little.

Repeat it with `python evals/claude_compare.py`. It shows the estimated cost and sends nothing until you add `--yes`.
