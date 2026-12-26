# The concepts, for technical people who do not work with AI

You know servers, memory and networks, but not language models? Start here. Each entry says what the thing is, why this project chose it, and where to read more. The entries build on each other, so read from the top.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/architecture-dark.svg">
  <img src="img/architecture.svg" alt="The chat page talks to a chat server, then a context guard, then the model on the GPU">
</picture>

## The basics

### Model, weights and tokens

A language model is a very large file of numbers, the **weights**, plus a small program that multiplies them. It reads text as **tokens**, which are words or pieces of words, and writes one token at a time. Each new token is a guess based on everything before it.

That explains two things you will notice. Speed is measured in tokens per second. And a model does not look facts up: it continues the text in a likely way, which can be wrong and still sound certain.

"3B", "7B" and "35B" are the number of weights in billions. More weights usually means better answers and always means more memory.

*Reference: [Attention Is All You Need](https://arxiv.org/abs/1706.03762), the paper behind this kind of model.*

### Why the graphics card matters

To write one token, a normal model reads all of its weights once. So the limit is usually not how fast the chip calculates, but how fast memory can deliver the file. Think of streaming a 4.7 GB file from start to end for every word.

Graphics memory (**VRAM**) is several times faster than laptop RAM. That is why everything here is about fitting into 6 GB of VRAM.

**Our choice:** a model that fits completely comes first. A bigger one that spills into slow RAM has to earn it.

### Reading and writing are different speeds

The model can process your prompt many tokens at a time, but it must write its answer one by one. On this laptop the 3B reads about 3,500 tokens per second and writes 60.

**Our choice:** we measure both. For reports and logs, reading speed often decides how long you wait.

## Making it fit

### Quantisation

Weights are normally stored with 16 bits each. **Quantisation** rounds them to fewer bits, like saving a photo as a smaller JPEG. The file shrinks, and a little precision is lost.

A 7B model needs about 15 GB at 16 bits and 4.7 GB at about 4 bits.

**Our choice:** `Q4_K_M`, about 4 bits, for models that fit. Two bits (`Q2_K`) only for the 35B, because nothing larger would fit in this laptop's memory.

**Why not always 2 bits?** Too much rounding damages answers. One 2-bit file here failed 4 of 12 checks. The version that passed was made with an **importance matrix**: a record of which weights matter most, so those are rounded more carefully.

*References: [quantisation in llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/quantize/README.md), [importance matrix](https://github.com/ggml-org/llama.cpp/blob/master/tools/imatrix/README.md), [the GGUF file format](https://github.com/ggml-org/ggml/blob/master/docs/gguf.md).*

### Context window and KV cache

The **context window** is how much text the model can see at once: your question, the chat so far and any document passages. What falls outside does not exist for the model.

For each token in the window it keeps notes, so it does not have to reread everything for the next word. These notes are the **KV cache**. It works like a session table in a firewall: it saves work, but every entry takes memory.

**Our choice:** 16,384 tokens for chat, not the maximum the model supports. A bigger table would take VRAM from the model itself, and that slows every word.

*Reference: [PagedAttention](https://arxiv.org/abs/2309.06180) explains how much memory this cache takes.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/vram-dark.svg">
  <img src="img/vram.svg" alt="Estimated VRAM use of three models: weights, KV cache, compute buffers and what is left">
</picture>

### Flash attention

**Attention** is the step where the model compares the current token with the earlier ones. Flash attention gives the same mathematical result with fewer trips to memory.

**Our choice:** always on. It saves memory without changing the method.

*Reference: [FlashAttention](https://arxiv.org/abs/2205.14135).*

### Mixture of experts

Most models use all weights for every token. A **mixture of experts** is split into many small specialist parts, and a router picks a few for each token. Think of a help desk with many teams, where each ticket goes to only a few.

The 35B model here uses about 3 billion of its 35 billion weights per token. The other experts can wait in slower RAM.

**Our choice:** the parts needed for every token stay in VRAM, and most experts stay in RAM. This is how a 12.9 GB file runs on a 6 GB card. The price is slow reading of long prompts.

*Reference: [the sparsely-gated mixture-of-experts paper](https://arxiv.org/abs/1701.06538).*

### Speculative decoding

A small helper guesses the next few tokens, and the main model checks them together. Correct guesses save time, wrong ones cost time.

**Our choice:** not used. The file with this helper was faster but gave wrong facts. The likely cause is how that file was compressed, not the technique.

*Reference: [Fast Inference from Transformers via Speculative Decoding](https://arxiv.org/abs/2211.17192).*

## Running it

### Ollama and llama.cpp

**llama.cpp** is the engine that loads the file and does the calculations. **Ollama** is an easy way to download and run models. It is a good start, and it has settings of its own for context size, parallel requests and cache type.

**Our choice:** llama.cpp directly. We wanted to set and measure every option, including where each expert layer lives. With Ollama's defaults, the same models ran slower here. We did not test a tuned Ollama.

*References: [llama.cpp server options](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md), [Ollama FAQ](https://docs.ollama.com/faq).*

### Context guard

A long chat eventually no longer fits the context window, and the server refuses the request. The **context guard** is a small proxy in front of the model that shortens old messages first.

**Our choice:** a proxy instead of a change to the chat page, so every program that uses the model is protected.

## Trusting the answer

### Hallucination

The model gives a wrong answer in a confident voice. It is not lying: producing likely text is all it does.

Size does not fix this. In our test, the largest model invented the most.

### Answering from documents (RAG)

**Retrieval-augmented generation** means: search first, then let the model answer from what was found. It turns a closed-book exam into an open-book one.

**Our choice:** a classic word search called **BM25**, the same family of ranking that search engines have long used. The popular alternative, *embeddings*, matches meaning, but needs a second model in memory. BM25 needs none, and it is good at exact strings such as hostnames, ports and CVE numbers. Its weakness: it can miss a passage that uses different words.

After that, plain code checks that every number and source in the answer is really in the text.

*References: [the RAG paper](https://arxiv.org/abs/2005.11401), [BM25](https://en.wikipedia.org/wiki/Okapi_BM25).*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/answer-check-dark.svg">
  <img src="img/answer-check.svg" alt="Find passages, write, check by rule, then show, correct once, or warn">
</picture>

### Prompt injection

A model cannot reliably tell your instructions from instructions hidden in a document. It is similar to SQL injection: data gets treated as a command. The difference is that there is no complete fix yet.

**Our choice:** limit the damage. The chat has no tools that run commands, so a hidden instruction can cause a wrong answer but cannot start a program.

*Reference: [Not what you've signed up for](https://arxiv.org/abs/2302.12173), on indirect prompt injection.*

### Guardrails and abliteration

**Guardrails** are the trained habit of refusing some requests. Researchers found that refusing is largely linked to one direction in the model's internal numbers. **Abliteration** removes that direction from the weights, without new training.

**Our choice:** abliterated models, because security questions are full of words such as "exploit" and "payload" that can trigger a refusal even when the purpose is defence.

**What you give up:** the model no longer warns you about a bad idea, so the judgement is yours. Use it only for work you are authorised to do.

*References: [Refusal in Language Models Is Mediated by a Single Direction](https://arxiv.org/abs/2406.11717), [a practical explanation](https://huggingface.co/blog/mlabonne/abliteration).*

## Reading a launch command

`llm up 35b --plan` prints the full command for your laptop. These are the parts that matter most:

| Option | In plain words |
|---|---|
| `-ngl 99` | Put all layers on the graphics card |
| `--n-cpu-moe 26` | But keep the experts of 26 layers in normal RAM |
| `-c 16384` | Reserve a context window of 16,384 tokens |
| `-np 1` | Serve one conversation at a time |
| `-fa on` | Use flash attention |
| `--cache-ram 512` | Keep at most 512 MB of old prompts in RAM |

Next: [the full story](story.md), or [the settings in detail](techniques.md).
