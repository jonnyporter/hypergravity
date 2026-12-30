# Four prompts on a MacBook Pro

The [engine trials](../../docs/reviews/perigee-other-runtimes.csv) and [local requests](../../docs/reviews/perigee-local-requests.csv) used a MacBook Pro (Mac16,6) with an M4 Max, 14 CPU cores, 32 GPU cores, 36 GB unified memory and macOS 27.2.1. We used Hypergravity build 19. Build 20 changed voice input. The [Metal verification trials](../../docs/plan/perigee-metal-tree.md) use a separate method and a draft model.

## Original exploratory trials

Each total adds four unrounded median durations. We warmed each task once, timed it three times and requested 128 tokens with greedy decoding. The tasks were `code`, `tools`, `math` and `long` from [nanoattention.py](../nanoattention.py). Run one engine at a time. Some Swift compilation overlapped testing and the timings varied, especially on the last LM Studio pass. The [paired follow-up](#one-model-and-an-optional-assistant) records both orders for Glimmer HTTP requests.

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

## One model and an optional assistant

The [results and limits](../../docs/reviews/perigee-single-model.md) cover the two controls and the individual task targets. The [follow-up measurements](../../docs/reviews/perigee-requests.csv) use the same M4 Max and build 20. These are requests to resident models on loopback, with the same raw prompts, 2,048 context, temperature zero, a 128-token cap and no parallel requests. The device was on mains power. We started each process at nominal thermal pressure after three quiet checks and watched compiler activity, thermal pressure and swap-outs while it ran. Perigee loaded the MLX packages in the installed app and used this checkout's worker. The wrapper measured wall time in the client. It includes tokenization, synchronization and reading the response. It excludes loading, drawing and chat templates.

We used the exact same Muse Glimmer 1.5 30B MLX 4-bit folder in both engines. Perigee used [Apple MLX 0.33.0](https://github.com/ml-explore/mlx/releases/tag/v0.33.0). LM Studio 0.4.32+3 used Apple MLX 0.32.5. The latter library version came from the installed Python package in the selected [LM Studio runtime](https://lmstudio.ai/docs/cli/runtime/runtime). Version 1.17.0 belongs to the runtime package. The selected loader routes this checkpoint's vision configuration to a batched vision model that rejects a draft. This observation applies to that installation and model.

| Order | First | Second | Third | Pause between requests |
| --- | --- | --- | --- | --- |
| a | Perigee with DFlash2 | LM Studio | Perigee direct | None |
| b | Perigee direct | LM Studio | Perigee with DFlash2 | None |
| c | Perigee with text lookup | LM Studio | | 3 seconds |
| d | LM Studio | Perigee with text lookup | | 3 seconds |

The direct control turns off both types of guesses. The app usually allows text lookup even with helper downloads off. In the lookup test the only source was the current prompt and its unfolding reply, with a fresh lookup, costs and KV cache on every request. No previous answers, project files or extra model were available. The model checks proposed tokens itself. In the accelerated test, Perigee also loaded the optional 1.75 GB [DFlash2 checkpoint](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-INT4-assistant) from revision `1966a87abdb368b106ae19d1382667ecf6d0b928`. The direct versus accelerated change includes both lookup and DFlash2. To attribute a gain to the assistant alone, keep lookup and the pause fixed on both sides.

For each table use only its two orders. After one four-prompt warmup per process, take the six timings per prompt across the two orders, average the middle two and add those medians before rounding. Score each task separately for the 20% goal. Perigee has to take at most 80% of its competitor's time. Report any text differences alongside that result. All trials hit the cap. Equal lengths alone cannot establish equivalent answers. Text hashes cover the returned UTF-8 bytes. Perigee also recorded SHA-256 of compact JSON token IDs. Blank fields indicate unavailable counters or token IDs from LM Studio.

### Repeat the paired trials

Start the LM Studio service on loopback and load only this checkpoint under a temporary identifier with context 2048 and no assistant for its turn, unloading it before using another engine. Keep the same file path throughout. Set the variables from the earlier instructions and set `ASSISTANT` to the pinned folder. Run the following commands in the order shown above. Set `PASS` to a, b, c or d and `PAUSE` to 0 or 3 as appropriate. Redirect only the named modes for that pass. Run each command from the project root.

```sh
export PYTHONPATH="$PWD/server:$PWD/bench"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
PY=server/.venv/bin/python
"$PY" bench/local/loopback.py Perigee "$HELPER" "$GLIMMER" --assistant "$ASSISTANT" >"${PASS}assist.csv" 2>"${PASS}assist.log"
"$PY" bench/local/loopback.py Perigee "$HELPER" "$GLIMMER" >"${PASS}direct.csv" 2>"${PASS}direct.log"
"$PY" bench/local/loopback.py Perigee "$HELPER" "$GLIMMER" --lookup --pause 3 >"${PASS}lookup.csv" 2>"${PASS}lookup.log"
"$PY" bench/local/services.py 'LM Studio' "$LM_IDENTIFIER" 1234 --pause "$PAUSE" >"${PASS}lms.csv" 2>"${PASS}lms.log"
```

After all ten processes finish, run `"$PY" bench/local/collate.py . >perigee-requests.csv`. It requires complete ordered trials, checks token counts and associates verification records with measured rows after dropping the four warmups per log. Keep the raw local logs out of a public export.

### Investigating the single-model limit

Run `"$PY" bench/local/perigee_probe.py "$HELPER" "$GLIMMER"` by itself. The script counts tensor payloads in the shard headers. It times lazy GPU evaluation for a forward pass at several row counts, then replays dense projections on synthetic activations. This isolates matrix work from attention, dependencies and cache management. The packing experiment groups the input projections in the first eight layers and checks output equality. It omits the cost of packing, splitting and assembling a full transformer. These timings cannot be presented as application speedups.

Run the same command with `--lookup` for a separate screen of two-token versus three-token matches. Each mode starts from a fresh cache and runs the full model on eight prompts. Four additional tasks check behavior beyond the original suite. Each sample runs once through 128 tokens without early stopping. Compare token hashes and matching prefixes before considering any further speed test. A difference on a single prompt warrants investigation.
