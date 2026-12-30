# Four prompts on a MacBook Pro

The [engine trials](../../docs/reviews/perigee-other-runtimes.csv) and [local requests](../../docs/reviews/perigee-local-requests.csv) used a MacBook Pro (Mac16,6) with an M4 Max, 14 CPU cores, 32 GPU cores, 36 GB unified memory and macOS 27.2.1. We used Hypergravity build 19. Build 20 changed voice input. The [Metal verification trials](../../docs/plan/perigee-metal-tree.md) use a separate method and a draft model.

## What the numbers mean

Each total adds four unrounded median durations. We warmed each task once, timed it three times and requested 128 tokens with greedy decoding. The tasks were `code`, `tools`, `math` and `long` from [nanoattention.py](../nanoattention.py). Run one engine at a time. Some Swift compilation overlapped testing and the timings varied, especially on the last LM Studio pass. Repeat in both orders on an idle machine before drawing conclusions from small differences.

| Test | First total | Second total | Evidence |
| --- | --- | --- | --- |
| Glimmer 1.5 30B MLX 4-bit, model calls | Perigee 39.999 s | MLX LM 0.32.2 44.238 s | Same token outputs |
| Qwen2.5 0.5B Instruct Q4_K_M, server timings | Bundled 1.664 s | Standalone llama.cpp 8210 1.685 s | Same token outputs |
| Glimmer, complete local requests | Perigee test adapter 35.830 s | LM Studio 0.4.32+3, MLX runtime 1.17.0, 36.329 s | Reply text differed on the first three tasks. LM Studio finished those tasks sooner. |
| Qwen, complete local requests | Bundled 2.118 s | Ollama 0.40.26 2.103 s | Same text. Treat as close. |

The MLX pair used identical model files. The GGUF pair used one file. Bundled means Hypergravity’s llama.cpp at 7b923e6. It does not measure Perigee MLX. Windows uses the separate GGUF path. These trials cover no Windows devices.

## Repeat the engine trials

Run from the project root. Use Python 3.13 with the helper dependencies. Set `HELPER` to the app’s Resources/helper folder, `GLIMMER` to the MLX folder, `INT4` to the original tokenizer folder and `QWEN` to the GGUF. Use the same 0.33.0 MLX runtime with an isolated MLX LM 0.32.2 environment. Export `PYTHONPATH="$PWD/server"`.

```sh
server/.venv/bin/python bench/local/compare.py perigee "$GLIMMER" --tokenizer "$INT4" --helper "$HELPER"
"$MLX_LM_PYTHON" bench/local/compare.py mlx-lm "$GLIMMER" --tokenizer "$INT4"
server/.venv/bin/python bench/local/compare.py bundled-direct "$QWEN" --server "$HELPER/engines/llama-server"
server/.venv/bin/python bench/local/compare.py llama.cpp "$QWEN" --server "$(command -v llama-server)"
```

The MLX clock includes synchronization and the Python calls required to collect tokens. The GGUF clock adds the server’s prompt and generation times. Hashes cover compact JSON token arrays. Perigee rejects unequal repeats before recording a single hash for all three. We also recorded an exploratory `bundled` run with history proposals. Repetition favored reuse and the math output differed. It is excluded from the primary tables.

## Repeat the local requests

Use separate local services with no draft model and a 2,048 token context. Open the [LM Studio text completion endpoint](https://lmstudio.ai/docs/developer/rest/endpoints) with the Glimmer model under a temporary identifier. Import the same GGUF into an isolated [Ollama server](https://docs.ollama.com/api/generate) using a local Modelfile. Use only a loopback address. The test client sends raw text without a chat template. The response clock includes HTTP and JSON parsing, excluding model load. Use the ports and model names for your services.

```sh
server/.venv/bin/python bench/local/services.py 'LM Studio' "$LM_IDENTIFIER" 1234
server/.venv/bin/python bench/local/services.py Ollama "$OLLAMA_MODEL" 42733
server/.venv/bin/python bench/local/loopback.py Bundled "$HELPER" "$QWEN"
server/.venv/bin/python bench/local/loopback.py Perigee "$HELPER" "$GLIMMER"
```

Each process writes CSV to standard output. Unload the temporary identifier and stop only services you started. Perigee uses a test HTTP wrapper around its model with a fresh cache per request. Bundled uses its own raw completion server. These are outside the chat UI. Requests rotate through four tasks for one warmup round and three timed rounds. All four services returned 128 output tokens per request. The Glimmer raw requests omit the initial special token used by the engine harness. The CSV hashes cover returned UTF-8 text. Neither token rates reported by a service nor agreement of response hashes establishes general accuracy.
