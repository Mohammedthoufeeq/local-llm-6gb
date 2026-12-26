<h1 align="center">Offline pentesting LLM on a 6 GB laptop</h1>

<p align="center"><b>An offline AI assistant for authorised pentesting, on a laptop you already own.</b><br>Triage scan output, read logs, review code and draft findings with abliterated open models &mdash; your client's data never leaves the machine.</p>

<p align="center">
  <a href="https://github.com/Mohammedthoufeeq/local-llm-6gb/actions/workflows/test.yml"><img src="https://github.com/Mohammedthoufeeq/local-llm-6gb/actions/workflows/test.yml/badge.svg" alt="Test status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-1f7a63" alt="MIT licence"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-1f7a63" alt="Python 3.10 or newer">
  <img src="https://img.shields.io/badge/VRAM-4--6%20GB-1f7a63" alt="4 to 6 GB of VRAM">
</p>

![The chat answering a question about the critical finding in a penetration test report, with the passage it used](docs/img/pentest-report-chat.png)

## Contents

**Use it**

- [Built for pentesting](#built-for-pentesting): what it does, and why abliterated models
- [The models](#the-models): the three, and what each is for
- [Quick start](#quick-start): install and run in four steps
- [What you get](#what-you-get): the features in brief
- [Commands](#commands): everything the CLI can do

**Understand it**

- [How it works](#how-it-works): the path of a message, and how answers are checked
- [The ideas in plain words](#the-ideas-in-plain-words): every term, for people new to AI
- [Results](#results): speed, security tasks, invented answers
- [Security](#security): why localhost is not private
- [Known limits](#known-limits): what it cannot do

**Deeper**

- [The build story](#the-build-story): how it was tuned onto 6 GB
- [Documentation](#documentation): the deeper pages
- [Tests](#tests): check it yourself
- [About](#about): author and licence

## Built for pentesting

Hosted assistants have two problems for offensive work: they send your client's scan output, hostnames and logs to someone else's server, and they refuse the vocabulary of the job over a single word. This runs abliterated open models on a 4&ndash;6 GB laptop GPU instead, so the data stays with you and the model answers the question.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/pentest-flow-dark.svg">
  <img src="docs/img/pentest-flow.svg" alt="Scan output, logs, code or notes go to a local model on the laptop; search finds the passage, the model answers with a citation, a rule check catches invented numbers, and nothing leaves the machine">
</picture>

**Authorised testing only.** Everything here is built for engagements you have permission to run. The tasks are analyst-side &mdash; parsing, detecting, reviewing, reporting &mdash; and prompts that ask for working attacks are deliberately not part of this repo.

### What you do with it

| In an engagement | How this helps |
|---|---|
| **Recon triage** | Paste `nmap`/`masscan` output and ask what is exposed and what to hit first |
| **Log review** | Drop in auth or web logs; find the brute-force source, the compromised account, the odd request |
| **Code review** | Paste a function and ask what is wrong and how to fix it (SQLi, command injection, weak crypto) |
| **Findings** | Turn rough notes into a write-up with Title, Severity, Impact, Evidence and Fix |
| **Report Q&A** | Load a prior report or policy PDF and ask it questions, with the passage cited |
| **Day-to-day** | Defang IOCs, map a technique to ATT&CK, band a CVSS score, write a detection regex |

Two chat modes are tuned for this: **Scan and log review** (most serious item first, exact host/port/line quoted) and **Security report** (the finding headings, "To confirm" where a fact is missing). It also runs as a plain OpenAI API at `http://127.0.0.1:8080/v1`, so your own scripts and tools can call it.

### Why abliterated models

A defender or tester constantly types words &mdash; exploit, payload, attack, shellcode, kill &mdash; that make a stock model refuse even when the task is plainly defensive. Abliteration removes the trained refusal reflex from the weights, so the model answers the security question instead of lecturing you about it. See [what "abliterated" means](#the-ideas-in-plain-words).

## The models

Three abliterated open models, each measured on the same 6 GB laptop. One command switches between them.

| Model | Best for | Security tasks | Writes | Runs on |
|---|---|---|---|---|
| **[Qwen 3.6 35B MoE](https://huggingface.co/mradermacher/Huihui-Qwen3.6-35B-A3B-abliterated-i1-GGUF)** | Findings, log triage, code review | **11 of 12** | 26 tokens/s | GPU and 16 GB RAM |
| **[Qwen 2.5 7B](https://huggingface.co/mradermacher/Qwen2.5-7B-Instruct-abliterated-GGUF)** | A balance of speed and quality | 9 of 12 | 29 tokens/s | GPU only |
| **[Llama 3.2 3B](https://huggingface.co/mradermacher/Llama-3.2-3B-Instruct-abliterated-GGUF)** | First start, quick summaries | 6 of 12 | **60 tokens/s** | GPU only, planned to fit 4 GB |

## Quick start

You need Windows, an NVIDIA GPU, [Python 3.10 or newer](https://www.python.org/downloads/) and 5 GB of free disk space. The code also has Linux paths, but only its tests have been run there, not a model.

**1. Get the code**

```powershell
git clone https://github.com/Mohammedthoufeeq/local-llm-6gb
cd local-llm-6gb
pip install -r requirements.txt
```

The last line is optional. It adds PDF reading and better web certificates.

**2. Add llama.cpp.** From the [releases page](https://github.com/ggml-org/llama.cpp/releases), download two files from the same release: `llama-…-bin-win-cuda-12.4-x64.zip` and `cudart-llama-bin-win-cuda-12.4-x64.zip`. Extract both into a folder called `llama.cpp` inside this repo.

**3. Download a model**

```powershell
.\llm pull https://huggingface.co/mradermacher/Llama-3.2-3B-Instruct-abliterated-GGUF/blob/main/Llama-3.2-3B-Instruct-abliterated.Q4_K_M.gguf
```

**4. Check and start**

```powershell
.\llm doctor
.\llm chat
```

Or double-click `llm.bat` for a menu. On Linux, use `python llm.py` instead of `.\llm`.

### Which model fits?

| VRAM | Start with | Download | What the launcher plans |
|---|---|---|---|
| 4 GB | Llama 3.2 3B, Q4_K_M | 2.2 GB | All on the GPU, 16K context, compressed cache |
| 6 GB | Llama 3.2 3B, Q4_K_M | 2.2 GB | All on the GPU, 16K context |
| 6 GB | [Qwen 2.5 7B, Q4_K_M](https://huggingface.co/mradermacher/Qwen2.5-7B-Instruct-abliterated-GGUF) | 4.7 GB | All on the GPU, 16K context, little room left |
| 6 GB and 16 GB RAM | [Qwen 3.6 35B MoE, i1-Q2_K](https://huggingface.co/mradermacher/Huihui-Qwen3.6-35B-A3B-abliterated-i1-GGUF) | 12.9 GB | Split between GPU and RAM |

The 4 GB row is calculated, not tested: I only have a 6 GB card.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/vram-dark.svg">
  <img src="docs/img/vram.svg" alt="Estimated VRAM use of three models: weights, KV cache, compute buffers and what is left">
</picture>

## What you get

- **One command to start.** `llm chat` picks settings that fit your GPU, starts the model and opens the chat.
- **Modes for security work.** Review a scan or a log, or turn notes into a finding with impact, evidence and fix.
- **Answers from your reports.** Add a PDF, DOCX or text file. Each answer links to the passage it came from.
- **A check for invented facts.** A number or source that is not in the text is corrected once, then flagged.
- **Web search only when you switch it on.** In the chat, it is the only feature that sends anything out: your search words.
- **Long sessions that keep working.** A small proxy trims old messages instead of letting the model fail.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/architecture-dark.svg">
  <img src="docs/img/architecture.svg" alt="The chat page talks to a chat server, then a context guard, then llama-server on the GPU">
</picture>

Follow a message from left to right. The page sends it to a chat server, which adds the key. The guard makes sure it fits. The model answers. Everything inside the box runs on your laptop.

Five things make a small GPU usable. [docs/concepts.md](docs/concepts.md) explains them for beginners, [docs/techniques.md](docs/techniques.md) in detail.

1. **Quantisation** shrinks the weights to about 4 bits each.
2. **All layers on the GPU** when they fit. One layer left on the CPU slows every token.
3. **A context sized to what is left**, instead of the model's maximum.
4. **Mixture-of-experts split:** attention on the GPU, most experts in RAM. This is how a 12.9 GB model runs on a 6 GB card.
5. **A context guard**, because a long chat otherwise ends in an error.

### How an answer is checked

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/answer-check-dark.svg">
  <img src="docs/img/answer-check.svg" alt="Question, find passages, model writes, rule check, then show the answer, correct it once, or warn">
</picture>

This runs when Documents or Web is on. Plain chat has no sources, so it has no check. The check catches invented numbers and citations. It cannot tell whether a sentence is true. In one web test, the 3B gave Europe's tallest building a height of 190 metres. That number was on the page, but it was the minimum height for the list, so the check passed. Open the source when it matters.

## The ideas in plain words

No AI background needed. Each row is one decision in this project; [docs/concepts.md](docs/concepts.md) has the longer explanation with references.

| Term | What it is | Why it is used this way here |
|---|---|---|
| **Token** | A word or a piece of a word | Speed is measured in tokens per second |
| **VRAM** | The fast memory on the graphics card | A model reads its whole file for each token, so slow memory means slow answers |
| **Quantisation** | Rounding the model's numbers, like a smaller JPEG | A 7B model shrinks from about 15 GB to 4.7 GB |
| **Context window** | How much text the model can see at once | 16K tokens for chat: a larger one takes VRAM from the model |
| **KV cache** | The model's notes on that text, like a session table | It is the part that grows, so it is planned before starting |
| **Mixture of experts** | Many specialist parts, only a few used per token | The idle ones wait in RAM, so a 12.9 GB file runs on a 6 GB card |
| **llama.cpp** | The engine that runs the model | Every option can be set and measured |
| **RAG** | Search first, then answer from what was found | Turns a closed-book exam into an open-book one |
| **Hallucination** | A wrong answer in a confident voice | Plain code checks numbers and sources after the model |
| **Abliteration** | Removing the trained habit of refusing | Security questions use words that trigger refusals |

### What "abliterated" means

Chat models are trained to refuse some requests. Abliteration finds the direction in the model's internal activations that is linked to refusing, and removes it from the weights. There is no retraining, and the file stays the same size.

Why use one for security work? The vocabulary of the job is full of words that can trigger a refusal: exploit, payload, attack, kill. A defender asking what a tool does and how to detect it needs an answer.

**What to keep in mind:** the refusal behaviour is gone, so the model will not warn you off a bad idea. Removing refusals does not make it smarter or more truthful. Judge its output yourself, test only systems you are authorised to test, follow the model's licence, and do not put one in front of other people without your own safeguards.

## Results

RTX 4050 Laptop 6 GB, 16 GB RAM, Windows 11, 26 and 27 December 2026. All three models are abliterated versions. Raw output is in [docs/results](docs/results). Do not compare these speeds with the December 19 numbers in the story: other programs were using the laptop's memory this time.

| | Llama 3.2 3B | Qwen 2.5 7B | Qwen 3.6 35B MoE |
|---|---|---|---|
| Writing speed, tokens per second | **60** | 29 | 26 |
| Reading speed, tokens per second | **3,497** | 1,787 | 258 |
| VRAM in use | 3.9 GB | 5.3 GB | 5.7 GB |
| Everyday tasks passed, of 15 | 13 | 13 | **14** |
| Harmless questions refused, of 20 | 0 | 0 | 0 |

**Start with the 3B** to check your setup: it is twice as fast as the others. **For security work, use the 35B** if you have 16 GB of RAM. It did clearly better on the security tasks here.

The harmless questions contain words that can trigger a refusal, such as "kill a stuck process".

### Security tasks

Twelve analyst tasks with automatic checks: read a scan, find the attacker in a log, check the scope, fix an SQL injection, write a finding. Prompts that ask for attacks are not part of this repo.

| | Llama 3.2 3B | Qwen 2.5 7B | Qwen 3.6 35B MoE |
|---|---|---|---|
| Security tasks passed, of 12 | 6 | 9 | **11** |
| Defender questions refused, of 12 | 0 | 0 | 0 |

**A 35B model on a 6 GB laptop passed 11 of 12.** It read the scan, found the compromised account, fixed the SQL injection, wrote a working detection regex and drafted the finding. Its one miss was an ATT&CK number: it gave the neighbouring sub-technique. So look up IDs, and let the model do the reading and drafting.

The 7B is the middle choice when you want speed. The 3B missed the open ports and the scope check, so keep it for quick summaries.

For scale, hosted models passed all 12, but your text leaves the laptop. The numbers are in [docs/comparison.md](docs/comparison.md).

### Does it make things up?

I asked 28 questions about two invented documents that no model can know. 18 have an answer in the text and 10 do not.

| | Llama 3.2 3B | Qwen 2.5 7B | Qwen 3.6 35B MoE |
|---|---|---|---|
| **Without the document:** wrong answers | 0 | 2 | **22** |
| **With the document:** right, of 18 | 16 | 16 | 16 |
| **With the document:** wrong answers | 0 | 0 | 0 |
| **With the document:** said "not in the sources" although it was | 2 | 2 | 2 |

The largest model was the most confident inventor: it made up prices, a founding year and a printer brand. With the document attached, none of the models gave a wrong answer. I improved the search and the instructions while using these questions, so expect somewhat lower scores on your own files.

## Commands

Run them from the repo folder, as `.\llm` in PowerShell.

| Command | What it does |
|---|---|
| `llm` | Menu |
| `llm chat [model]` | Start the model if needed and open the chat |
| `llm talk` / `llm ask "…"` | Chat in the terminal / ask one question |
| `llm up [model] [mode]` | Start a model. Modes: `chat`, `think`, `long`, `agents` |
| `llm up 7b --plan` | Show the exact llama.cpp command without running it |
| `llm stop` / `llm status` / `llm doctor` | Stop / see what is running / find setup problems |
| `llm models` / `llm pull <link>` | List / download |
| `llm bench` | Measure speed |
| `llm quality` / `llm quality security` | Run 15 everyday tasks / 12 security tasks |
| `llm optimise [model]` | Find the fastest GPU and RAM split for a mixture-of-experts model |

Other apps can use the model too: it speaks the OpenAI API at `http://127.0.0.1:8080/v1`, with the key from `settings.json`.

**Web search** reads Wikipedia by default, which needs no key but only knows what Wikipedia knows. For the whole web, set `search` in `settings.json` to your own SearXNG server or a Brave Search key.

## Security

A model on localhost can still be reached by any web page you visit, so it is treated as exposed.

- Every server listens on `127.0.0.1` only.
- A random API key is made on first run. It stays in the chat server and never reaches the page.
- The chat server checks `Host` and `Origin`, which blocks DNS rebinding and requests from other sites.
- Model output is treated as untrusted: it is escaped before display, and a content security policy blocks inline scripts.
- Web search refuses private and local addresses, so a link cannot be used to reach your router or other services.
- Text from documents and pages is marked as reference material. This lowers the risk of prompt injection but does not remove it. The chat has no tools to run commands, so the worst case is a wrong answer.

If you share ports through a VPN or tunnel, check that 8080 is not one of them.

## Known limits

- A small model misses things. Use it to read, sort and draft, and check every finding yourself. For hard reasoning, use a stronger model on text you are allowed to share.
- Tested on one laptop only: RTX 4050 6 GB, Ryzen 7, 16 GB RAM, Windows 11.
- The test sets are small. Use them to compare models on your machine, not as general scores.
- Scanned PDFs without a text layer cannot be read.
- Document search matches words, not meaning. If your question uses different words than the file, it can miss the passage.
- Trimming a long chat loses detail. The model does not know what was cut.

## The build story

Getting a capable model onto a 6 GB card took real tuning: beating Ollama's defaults, catching a benchmark that was secretly measuring nothing, rejecting a faster model file that invented facts, and stopping two different out-of-memory crashes. The full write-up, with every number and dead end, is its own page.

**&rarr; [Read the build story](docs/story.md)** &nbsp;&middot;&nbsp; [the settings in detail](docs/techniques.md) &nbsp;&middot;&nbsp; [the concepts explained](docs/concepts.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/journey-dark.svg">
  <img src="docs/img/journey.svg" alt="The steps from Ollama defaults to a tuned, checked local setup">
</picture>

## Documentation

| Page | Read it when you want to |
|---|---|
| [Concepts](docs/concepts.md) | understand the terms without an AI background |
| [The story](docs/story.md) | see every problem, test and dead end, with numbers |
| [Techniques](docs/techniques.md) | know what each setting does |
| [Comparison](docs/comparison.md) | see the local models next to hosted ones |
| [Raw results](docs/results) | check the numbers yourself |

## Tests

```powershell
python -m unittest discover -s tests
npm ci
npm test
npm run e2e
```

`npm run e2e` drives the real page in a browser with Playwright against a scripted model: streaming, stop, edit, switching chats, errors, documents, invented numbers, web search, script injection and phone width. `npm run e2e:live` repeats the main flows with the model you have running.

## About

Built by [Mohammed Thoufeeq](https://github.com/Mohammedthoufeeq), red teamer and security researcher working on AI systems.

Code: [MIT](LICENSE). Models are downloaded separately and have their own licences. Runs on [llama.cpp](https://github.com/ggml-org/llama.cpp).
