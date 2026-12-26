# From "just use Ollama" to a tuned 6 GB laptop

This is the long version: what I tried, what the numbers said, and why. New to terms such as KV cache or quantisation? Read [concepts.md](concepts.md) first. The settings are explained in [techniques.md](techniques.md).

The laptop: RTX 4050 with 6 GB of VRAM (46 W limit), Ryzen 7 7445HS, 16 GB of single-channel DDR5, Windows 11. Tests ran from November to December 2026. **Compare speeds only within one table.** The laptop's free RAM and open programs changed between sessions, and that changes the result.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/journey-dark.svg">
  <img src="img/journey.svg" alt="The steps from Ollama defaults to a tuned, checked local setup">
</picture>

## 1. Why local at all

Security work produces text that should not travel: scan output, client hostnames, logs with usernames, draft findings. Pasting it into a hosted model means a third party receives it, and your contract may not allow that. A model on the laptop avoids the question. The price is a small GPU, and everything below is about paying as little of that price as possible.

## 2. Ollama first

**Problem.** Ollama is the usual way to start, and it works in minutes. But on a 6 GB card I wanted to decide where each layer, each expert and each megabyte of cache goes, and I wanted to know what the defaults cost.

**What I tried.** The same two models in Ollama with its defaults, then directly in llama.cpp's `llama-server`, both fully on the GPU:

    -ngl 99 -fa on -c 4096 -np 3 -t 6 -tb 12 -b 2048 -ub 512 --jinja -rea off

**What the numbers said** (19 December):

| Model | Ollama defaults | llama.cpp, tuned | Gain | llama.cpp, 3 requests at once |
|---|---|---|---|---|
| Llama 3.2 3B | 56.0 tok/s | 77.4 tok/s | +38% | 195.4 tok/s in total |
| Qwen 2.5 7B | 23.6 tok/s | 38.8 tok/s | +64% | 101.2 tok/s in total |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/ollama-vs-tuned-dark.svg">
  <img src="img/ollama-vs-tuned.svg" alt="Tokens per second: 3B 56.0 against 77.4, 7B 23.6 against 38.8">
</picture>

**Why it works.** The two setups differed in batch size, in the KV cache (8-bit in Ollama, 16-bit in mine) and in the extra process Ollama runs around the model. I changed these together, so I cannot say how much each one gave. I also did not tune Ollama, so this shows what its defaults cost, not the best it can do.

## 3. The sweep that measured nothing

**Problem.** The most capable model I wanted, a 35B mixture of experts, is a 12.9 GB file. It cannot fit in 6 GB. llama.cpp can leave the experts of some layers in system RAM with `--n-cpu-moe`. The question was how many.

**What I tried.** A script that restarted the server with 36, 33, 32 and 36 layers in RAM and timed each one.

**What the numbers said.** Speeds between 14.9 and 16.8 tokens per second. It looked as if the setting hardly mattered. But the VRAM column was **4,591 MiB in every row**. Moving layers onto the GPU must use more VRAM, so the flag had never reached the server. All four rows were the same configuration, and the differences were noise.

**The fix.** Start the server directly instead of through the wrapper, and repeat 36 at the end as a control:

| Expert layers in RAM | VRAM | One request | Three requests, total |
|---|---|---|---|
| 36 | 4,591 MiB | 15.6 tok/s | 25.6 tok/s |
| 34 | 5,147 MiB | 16.2 tok/s | 28.1 tok/s |
| 32 | 5,703 MiB | 21.6 tok/s | 33.2 tok/s |
| 30 | 5,857 MiB | 20.5 tok/s | 37.8 tok/s |
| 36 again | 4,591 MiB | 17.3 tok/s | 25.9 tok/s |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/split-sweep-dark.svg">
  <img src="img/split-sweep.svg" alt="Speed rises as fewer expert layers stay in RAM, until video memory runs out">
</picture>

These runs used the 35B file with a draft head, which section 4 later rejects.

**The lesson.** Log a second value that must change when your setting changes. The two control rows also show the noise: 15.6 and 17.3 for the same settings, so the small gap between 32 and 30 for one request means nothing.

**Why the split works.** The model has 35 billion weights but uses about 3 billion per token. Attention runs for every token, so it stays in VRAM. Most experts are idle at any moment, so they can wait in RAM. The remaining limit is memory bandwidth, about 45 GB/s here, not processor cores.

## 4. The faster file that made things up

**Problem.** Several files of similar size could run on this laptop. The fastest one is only useful if its answers are right.

**What I tried.** A gate before any file was accepted: 10 factual questions and 2 tool calls, checked by rules.

| File | Gate | One request |
|---|---|---|
| **Qwen 3.6 35B, i1-Q2_K (imatrix)** | **12/12** (11/12 in one run) | 31 to 33 tok/s |
| Qwen 3.6 35B, plain Q2_K with draft head | 8/12 | about 18% faster in my notes |
| Gemma 4 26B, Q3_K_XL | 12/12 | 14.2 tok/s |
| Gemma 4 26B, IQ4_XS | 12/12 | 12.9 tok/s |
| GPT-OSS 20B | 10/12 | 17.8 tok/s |
| Qwen 3.5 9B, security fine-tune | 11/12 | 17.3 tok/s |

**What the numbers said.** The plain Q2_K file was the fastest and invented facts. It was rejected. The security fine-tune did not beat the general 35B either.

**Why.** At two bits there is little precision to spend. An importance matrix records which weights matter on sample text and spends the precision there. Without it, the damage is spread evenly, and facts suffer first in this test.

## 5. Ideas that lost

- **Cache hot experts in VRAM.** A 3,000 MiB expert cache raised writing from 19.6 to 26.4 tokens per second. It also cut reading from 325 to 131. Reports and logs are long, so most of the waiting is reading. Rejected.
- **A bigger expert cache.** 3,800 MiB gave 13.0 tokens per second. It took the VRAM that whole layers use better. Rejected.
- **Longer draft guesses.** With the draft head, guessing 1 token ahead gave 20.8 tokens per second, against 18.9 for 2 and 19.3 for 3. More guesses were thrown away than they saved.
- **Rebooting and switching off visual effects.** No change in speed.

One trap: the first one or two requests after a start ran at about half speed (18 against 35). The benchmark now warms up first.

## 6. Context: enough, but not the maximum

**Problem.** The KV cache grows with every token of context, and it uses the same VRAM as the layers. Three slots of 21,800 tokens were also too small for requests of 23,000 to 24,000 tokens.

**What I tried.** Two slots of 32,768 tokens for scripts, and one slot of 16,384 for normal chat. If that does not fit, the launcher first stores the cache in 8 bits and only then shortens the context.

**Why it works.** One layer pushed to the CPU slows every token. A shorter context costs nothing until you need it.

## 7. The chat that died at 57,871 tokens

**Problem.** A long session grew to 57,871 tokens against a slot of 32,768. The server answered `exceed_context_size_error`, and the session was over.

**What I built.** A [context guard](../llmkit/ctxguard.py), a small proxy in front of the model. It counts with the model's own tokenizer, reserves room for the reply, shortens old messages, then drops the oldest turns. The system prompt, the first message and the latest turns are kept.

**What the numbers said.** The same request went through at 30,636 tokens.

**The limit.** Trimmed detail is gone, and the model does not know what was cut.

## 8. The crash halfway through a test

**Problem.** The 35B failed with `bad allocation` in the middle of a test run. Each prompt worked on its own.

**What I found.** llama-server keeps copies of old prompts in system RAM, up to 8 GB by default. With this model a copy took about 195 MB, so roughly 40 prompts used it all. On this laptop the experts live in the same RAM.

**The fix.** `--cache-ram 512 --ctx-checkpoints 4`. The run that had crashed then finished.

**A second bug behind it.** With no memory left, `llm stop` could not check which process it was about to stop. It reported success and left the model running. It now says that it could not check, and keeps its record so you can retry.

## 9. From 22 invented answers to none

**Problem.** For security work, a confident wrong port is worse than no answer. I asked 28 questions about two invented documents.

**What the numbers said.** Without the documents, the 35B gave 22 wrong answers. The 7B gave 2 and the 3B gave none, because they admitted not knowing. With the documents attached, all three gave 0 wrong answers and 16 of 18 right.

**Why it works.** Three layers, and only one of them is the model:

1. Search picks passages. If nothing matches, the chat says so and the model is never called.
2. The model must answer from those passages and cite them.
3. Plain code checks that every number and citation exists in the sources. A failure is corrected once, then shown with a warning.

**The limits.** I improved the search and instructions while using these questions, so expect lower scores on new files. The check cannot tell whether a sentence is true. In one web test, the 3B took a wrong number from the right page and passed.

## 10. Localhost is not private

**Problem.** Any website open in your browser can try to send requests to `127.0.0.1`. A local model that holds client notes is a target.

**What I built.** Loopback-only servers, a random key that never reaches the page, `Host` and `Origin` checks, escaped output with a content security policy, and a web search that refuses private addresses. The chat has no tools that run commands, so an instruction hidden in a document can cause a wrong answer but cannot start a program.

## What I would do next

Add a second memory stick. The 35B waits for RAM, and this laptop uses one channel. I expect that to be the biggest gain, but I have not tested it.
