# How a 6 GB GPU runs these models

This page explains the settings. How I arrived at them, including the failed attempts, is in [story.md](story.md).

Everything here was measured on one laptop: RTX 4050 Laptop 6 GB (46 W limit), Ryzen 7 7445HS, 16 GB single-channel DDR5, Windows 11.

## 1. Where the memory goes

    VRAM = weights + KV cache + about 600 MB of compute buffers + your desktop

- **Weights** are the model file.
- The **KV cache** is the model's memory of the conversation. It grows with every token of context.
- The launcher reads layer count and cache size from the `.gguf` header and does this sum before starting. See it with `llm up 7b --plan`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/vram-dark.svg">
  <img src="img/vram.svg" alt="Estimated VRAM use of three models">
</picture>

## 2. Quantisation

A 7B model at 16 bits needs about 15 GB. At Q4_K_M it is 4.7 GB. Q4_K_M is a good default. Q2 loses more quality, and is only worth it when it lets you run a much larger model.

## 3. Keep every layer on the GPU

A dense model reads all of its weights for every token. VRAM is several times faster than laptop RAM, so a few layers on the CPU slow down everything. A smaller model that fits usually beats a larger one that does not.

Measured on 19 December 2026, tuned llama.cpp against Ollama with its defaults:

| Model | Ollama | llama.cpp | Gain |
|---|---|---|---|
| Llama 3.2 3B | 56.0 tok/s | 77.4 tok/s | +38% |
| Qwen 2.5 7B | 23.6 tok/s | 38.8 tok/s | +64% |

The runs of 26 December in the README are slower than these. The laptop had little free RAM and other programs were open. Compare numbers only within one session.

## 4. Size the context, then compress it

The model may support 128K tokens, but reserving that much memory pushes layers off the GPU. The launcher starts at 16K. If that does not fit, it stores the cache in 8 bits (`q8_0`, about half the memory), and only then makes the context shorter.

Flash attention (`-fa on`) is always on. It lowers memory use, and older llama.cpp versions required it for a compressed cache.

## 5. Mixture of experts: big model, small GPU

A mixture-of-experts model uses only a few "experts" per token. Qwen 3.6 35B has 35 billion weights but reads about 3 billion for each token. So the parts used every time stay in VRAM and most experts wait in RAM:

    -ngl 99 --n-cpu-moe 26      experts of 26 of the 40 layers in RAM, the rest on the GPU

A lower number is faster until VRAM runs out. In the December tests, going from 36 down to 30 raised the total speed of three requests at every step, from 25.6 to 37.8 tokens per second. A single request peaked at 32. `llm optimise` tries the values around the estimate and keeps the fastest.

The cost is slow reading: prompts are processed far slower than with a model that fits, so long documents take a while.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/split-sweep-dark.svg">
  <img src="img/split-sweep.svg" alt="Speed and VRAM with 36, 34, 32 and 30 expert layers in RAM">
</picture>

## 6. Several requests at once

llama.cpp can batch requests. Three at once with the 3B model gave 195 tokens per second in total, against 77 for one. Each request gets slower, but the total rises. This helps scripts, not a single chat, so chat mode uses one slot. `agents` mode uses two.

## 7. The context guard

**The problem.** Each chat has a fixed slot, for example 32,768 tokens. In testing, one request had grown to 57,871. llama-server rejects that with `exceed_context_size_error` and the chat stops.

**The fix.** [`llmkit/ctxguard.py`](../llmkit/ctxguard.py) sits in front of the model. It counts tokens with the model's own tokenizer, keeps room for the reply, and if needed:

1. shortens long old messages, keeping the start and the end,
2. drops the oldest turns, but keeps the system prompt, the first message and the latest turns,
3. as a last resort, shortens the newest messages.

That request went through at 30,636 tokens.

**What went wrong on the way:**

| Problem | Cause | Fix |
|---|---|---|
| Connection refused | The guard was running but the model was not | The guard starts only after the model is ready, and both stop if either fails |
| Broken stream after Stop | An error page was written into a reply that had already begun | A closed connection is treated as a stop, and the model stops too |
| The same text cut again and again | The "trimmed" note was not counted, so the text stayed over the limit | The note counts towards the limit |

## 8. Cap the hidden prompt cache in RAM

**The problem.** With the 35B model, the server failed with `bad allocation` partway through a test run. llama-server keeps copies of old prompts in system RAM, up to 8 GB by default. With this model each copy took about 195 MB, so roughly 40 questions filled it. On a 16 GB laptop that also holds the experts in RAM, there was nothing left.

**The fix.** The launcher passes `--cache-ram 512`, which limits the copies to 512 MB.

The low memory also broke `llm stop`: it could not check which program it was about to stop, so it reported success and left the model running. It now tells you when it cannot check, and keeps the record so you can try again.

## 9. Things that did not help or need care

- The first request after a start runs at about half speed. The benchmark does a warm-up first.
- If RAM is nearly full, a split model reads from disk and slows down a lot. Close the browser tabs you do not need.
- A 7B at 16K context leaves about 0.5 GB of VRAM. A game or a video call can push it over.
