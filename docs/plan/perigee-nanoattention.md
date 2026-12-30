# Perigee and nanoattention on the same Mac

## Results on 29 December 2026

On the 32-core GPU M4 Max, build 18 finished the four Glimmer workloads in **11.08 seconds** against **12.38 seconds** for nanoattention v0.3.92. That is 10.5% less time for this particular mix of inputs. The long prompt accounts for the entire net advantage. Across just the three short prompts nanoattention took 6.23 seconds and Perigee took 6.36 seconds.

The two engines agreed on every output token in each 128-token comparison. These are the medians from controlled pass C, including prompt processing and generation but excluding loading.

| Glimmer 1.5 30B INT4 | Input tokens | Build 17 seconds | Build 18 seconds | nano seconds | Build 17 tok/s | Build 18 tok/s | nano tok/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Python | 50 | 2.431 | 2.627 | 2.251 | 61.3 | 58.0 | 68.0 |
| JSON tool calls | 77 | 1.651 | 1.668 | 1.909 | 117.0 | 118.5 | 104.6 |
| Math | 31 | 2.186 | 2.068 | 2.073 | 64.1 | 67.6 | 67.2 |
| Inventory | 898 | 4.897 | 4.718 | 6.149 | 81.2 | 86.2 | 99.9 |
| All four | 1,056 | 11.165 | 11.081 | 12.382 | 75.8 | 76.8 | 81.4 |

The last row sums the four medians for total time. The generation rate divides the 508 tokens after the four first tokens by the sum of median decode times. The 5 ms math difference is small compared with run-to-run noise. Python remains slower on Perigee. The 0.084 second difference between the two Perigee totals is too small to establish an overall improvement. Details are in the [individual samples](../reviews/perigee-nanoattention.csv).

| Time to first token | Build 17 | Build 18 | nanoattention |
| --- | ---: | ---: | ---: |
| Python | 359 ms | 426 ms | 375 ms |
| JSON tool calls | 566 ms | 596 ms | 685 ms |
| Math | 205 ms | 192 ms | 183 ms |
| Inventory | 3,329 ms | 3,245 ms | 4,878 ms |

The host ran macOS 27.2.1 on AC power with 36 GiB of memory. The Glimmer thermal readings in A through C were nominal. Pass A is the original build 17 comparison. During pass B a separate Swift compilation used several cores and both engines slowed down. Those numbers are retained for inspection and excluded from the table. Pass C waited for low compiler load before each trial. The samples taken during its Glimmer trials detected no compiler CPU. The system swap-out counter rose by 0.19 GB during the nanoattention Python trial and stayed flat in the other Glimmer trials. The Mac was in normal use, so these measurements cannot resolve small differences.

### Nanbeige control

The smaller model uses a separate tokenizer, two passes in opposite engine order and no DFlash2 helper. Build 17 failed before generation.

| Nanbeige4.3 3B oQ8e, Python prompt | Build 18 tok/s | nano tok/s | Build 18 seconds | nano seconds |
| --- | ---: | ---: | ---: | ---: |
| A, nanoattention first | 43.5 | 37.8 | 3.126 | 3.785 |
| C, Perigee first | 45.0 | 42.6 | 2.928 | 3.246 |

Each engine produced its own repeatable 128-token response. The first 108 tokens matched across engines. The next token differed, so this is throughput on matching inputs and weights with different output tails. It is not an equal-output win. The first nano run logged an automatic fallback to ungated decoding.

### Isolating the FP16 change

Pass D loaded Glimmer and the assistant once through the production loader. Only the helper's candidate search switched between the exact full sort from build 17 and the grouped search from build 18. Each task had a warmup pair and four measured pairs, alternating which implementation ran first. The same 128 output tokens and verification step counts were observed with either selection method.

The grouped path won 8 of 16 pairs. The median paired change in decode speed was −0.10%. Thermal pressure rose during the sustained test. Restricting the comparison to the five pairs with nominal readings at both ends gave +0.14%. The isolated lookup is cheaper, but this experiment does not establish an end-to-end speedup. The bulk of the cost remains in verifying the proposed tokens.

In the CSV, pass D labels describe the selection method within one Perigee worker. A thermal value of −1 means the measurement is unavailable. The two SHA-256 columns cover compact JSON arrays of integer input and output IDs, respectively. For nano-glimmer the final reported token stream applies to the set of repeats.

## Method

Use the published nanoattention v0.3.92 executables from the linked announcement and the Perigee implementation in Hypergravity 0.1.0 build 17 as baselines. Use the ignored `.build/nano-bench` folder for temporary downloads and private logs. Do not change personal model files, app settings or simulator state.

1. Verify the release files and check each engine against the actual checkpoints available on this Mac. Match weights, draft model if used, input IDs, temperature, token budget and concurrency. Document unsupported combinations.
2. Run one engine at a time. Measure prompt processing and decode separately where available, warm up, repeat and check thermal state. Separate compute measurements from process launch and end-to-end response time.
3. Compare generated tokens and test useful output. If a gap is real, inspect the fast path, test a targeted improvement and compare again against both baselines. Retain changes only with evidence and tests.
4. Record exact results, caveats and reproduction steps here.


## Initial findings

The machine is an M4 Max with 32 GPU cores and 36 GiB on AC power. The main case uses DFlash2. The control uses greedy decoding without a helper. The posted results from a different chip are not a baseline here.

Hypergravity build 17 could not finish prefill on Nanbeige and Flint. Their language modules accept the request for one row of logits and still return a row per prompt token. The first-token selector consequently tried to convert several values to a single token. A six-row unit test reproduced this. Keep the last row only for prefill, keeping all verification rows. Both real checkpoints generated text after the change.

On Glimmer, the cost increases sharply after eight verification rows. Forcing the largest block hurt code and math. Testing separate Metal matrix products on both major feed-forward shapes did not show a reliable win. A prototype that merged equal weight groups saved about 831 MB, but changed the layout required by the Neural Engine path. Keep these experiments outside the app. Evaluate the grouped candidate search on FP16, where a full vocabulary sort was still in use.


## Reproduction

Use the signed executables from [nanoattention v0.3.92](https://github.com/justrach/nanoattention/releases/tag/v0.3.92) and retain their adjacent shader files. The two nano archives used for timing have SHA-256 digests `dd338ced1169eace7478da5ac6c8f63ed3ffbbc13592d62426e419f690df330e` for nano-glimmer and `0809f680e731fd76ad85ba21b5f3af5145ac3ec3b03ce19c3323e6d9db19764f` for nano. The local comparison ran those CLIs in a network-denied sandbox with read-only model access. The benchmark takes local paths and does not install anything.

| Variable | Local folder or executable |
| --- | --- |
| `INT4` | [meta-models/Muse-Glimmer-1.5-30B-INT4](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-INT4/tree/a40eef960bfbb0afd41ced4ba1fc168f46d968bf) |
| `MLX` | lmstudio-community/Muse-Glimmer-1.5-30B-MLX-4bit |
| `DRAFT` | [meta-models/Muse-Glimmer-1.5-30B-INT4-assistant](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-INT4-assistant/tree/1966a87abdb368b106ae19d1382667ecf6d0b928) |
| `SMALL` | [mlx-community/Nanbeige4.3-3B-oQ8e](https://huggingface.co/mlx-community/Nanbeige4.3-3B-oQ8e/tree/cd9625f370381244ce95937add04ee2fbd9d3290) |
| `GLIMMER`, `NANO` | Absolute executable paths for nano-glimmer and nano respectively, or local sandbox wrappers |

From the repository root, use the helper environment with the installed engine packages. For build 17, put the `server` directory from `4f0b157ff1ed2a063669a60180caca726cdac4ed` first on `PYTHONPATH`. Keep the same harness and engine dependencies. Launch only one trial at a time. Alternate which engine starts first across prompts.

```sh
export PYTHONPATH="$PWD/server:$PWD/bench:/Applications/Hypergravity.app/Contents/Resources/helper/engines/mlx"
py="$PWD/server/.venv/bin/python"
"$py" bench/glimmer_weights.py "$INT4" "$MLX"
"$py" bench/nanoattention.py code --model "$MLX" --draft "$DRAFT" --tokenizer "$INT4"
"$py" bench/nanoattention.py code --model "$INT4" --draft "$DRAFT" --nano "$GLIMMER"
"$py" bench/nanoattention.py code --family nanbeige --model "$SMALL"
"$py" bench/nanoattention.py code --family nanbeige --model "$SMALL" --nano "$NANO"
```

Repeat the Glimmer commands with `tools`, `math` and `long`. Use `product`, `call`, `function` and `stock` to check answers with the supplied Glimmer chat template. These checks use the reference tokenizer and the low reasoning setting with no date inserted. Decode only through the first end-of-turn token. Do not run generated code.

The weight check reads the safetensors headers and compares the language and output weights, excluding vision. The published format stores 4-bit weights in bytes, with one scale and offset for every 256 weights. The MLX format stores the same packed bytes in 32-bit words. Each scale appears four times in groups of 64. The corresponding FP16 biases equal the FP16 rounding of scale times offset. All 418 packed matrices, 836 scale and offset tensors and 209 remaining language tensors matched. The two implementations still differ in kernel arithmetic and can disagree on a close token. Nanbeige uses precisely the same files for both engines.

## What the numbers measure

- Passes A through C use the production model, cache, writer, and default speculation cost estimates. They construct the model directly. Add `--worker-load` for the production loader, including its tokenizer, grammar and memory wiring. Each request starts with a fresh conversation. No persisted calibration, prefix reuse between requests, project context or screen interaction is included. MLX was 0.33.0 and mlx-vlm was 0.8.6.
- Use one request at a time, a 2,048-token context, identical input IDs, greedy generation and 128 output tokens. Glimmer uses the same DFlash2 assistant on both sides. nano-glimmer uses its default tree and history path with the optional ANE pass disabled. Perigee keeps its normal automatic hardware selection, including possible Neural Engine use on long prompts. This compares engines as configured, not isolated GPU kernels.
- Exclude loading, tokenization, HTTP, streaming UI and the first warmup. Prompt time runs through token one. Decode speed uses the remaining 127 tokens. Each total is the median of three individual prompt-plus-decode times. Perigee synchronizes MLX before timing, at token one, and at completion. The comparison uses the nano executables' native timing boundaries.
- The short raw prompts deliberately omit chat formatting to compare engine throughput. They do not grade task completion. The long input elicits continued inventory rows instead of the requested calculation on both engines. The 128-token cap also cuts off parts of the short answers. Separate chat checks assess correctness.
- The nano-glimmer CLI returns one final token stream per set of repeats. Compare it to every measured Perigee stream. The Nanbeige CLI internally checks that every greedy repeat matches its warmup. Its workload file requires a decode array, but greedy mode feeds each prediction back and ignores those placeholder values.


## Where the difference comes from

The [nano-glimmer decode loop](https://github.com/justrach/nanoattention/blob/v0.3.92/fire/glimmer/main.fire) proposes a small tree of alternatives with DFlash2. At default settings, the large model checks eight rows at a time and accepts the matching branch. The [Metal kernels](https://github.com/justrach/nanoattention/blob/v0.3.92/src/glimmer/mg_kernels_m4.metal) reuse packed 4-bit weights across rows. The [dispatch code](https://github.com/justrach/nanoattention/blob/v0.3.92/fire/glimmer/engine_step.fire) batches commands and combines several operations. The observed speed difference cannot be assigned to any single one of those techniques without an ablation.

Perigee chooses a single path from a helper, earlier text or project context. Its target model verifies every proposed token. It can use longer blocks when a repeated structure makes them worthwhile. In the first pass, it checked 11 blocks for the JSON output against nanoattention's 18. For Python it needed 28 against 26. For math both used 26, so reducing the cost of each check matters even with equally good guesses.

The next experiment should compare the cost of the same eight-row verification on identical prefixes. Preserve the input layout used by the Neural Engine. Check the complete proposed path and the committed cache after each rejected branch before enabling any tree in the app. Measure against fresh held-out chat requests as well as the fixed token streams here.

### Changes in build 18

- Keep the final score row at the prefill boundary even when a model ignores `logits_to_keep`. Keep every row for speculative verification. This fixes the first-token failure on Flint v1.1 and Nanbeige4.3.
- Extend the existing grouped top-k search to FP16 on Metal. Find the best score per group of 64 tokens, keep the winning groups and any partial group, then sort only their candidates. Sorting groups back into token order preserves the tie break. The full sort remains available for other types, CPU, small inputs and requests above 64 candidates.
- With seven FP16 rows of 202,048 scores and top 16, the isolated lookup took 631.8 microseconds with a full sort and 66.6 microseconds with the grouped path. For one row it took 288.7 and 78.0 microseconds. For 15 rows it took 1,517.8 and 78.1 microseconds. These are medians of 11 alternating batches, each timed over 12 evaluations with the same synthetic input and exact ID and score comparisons. The measurements exclude the model forward pass. Most generation time is spent elsewhere.
- The native nano Flint path returned `NonFiniteLogits` twice with the installed 4-bit Flint conversion. No speed comparison is valid for that checkpoint. The installed Inkling conversion was also excluded because the weight layout was unsupported.

### Answer quality

In a separate check using the Glimmer chat template, both engines matched through the first end-of-turn token. They returned 703 for 37 × 19, returned the requested JSON move call with the exact source and destination, wrote the equivalent of `max(low, min(high, x))` for the inclusive clamp function, and totaled the four stock counts as 244. The full responses through that boundary used 49, 100, 102 and 63 tokens, respectively. These were synthetic requests. No tool was called and no file was moved.

### Tests with real tokenizers

The initial MLX run passed 649 tests and skipped the five optional template checks. Supplying local tokenizers revealed that the examples still covered only 12 of the 31 current tools. The coverage assertion now runs even without a local tokenizer. With the complete examples and all five tokenizer fixtures, the final MLX suite passed all 655 tests, including the 64 grammar tests. These check the serialization and recognition of tool calls without running any actions.

To repeat with the installed MLX packages on `PYTHONPATH`, set `HYPERGRAVITY_TEST_TOKENIZERS` to a directory containing `muse_glimmer`, `qwen3_5`, `gemma4`, `flint` and `inkling2`. Each folder needs a trusted `tokenizer.json` and `chat_template.jinja`. This run used Glimmer 1.5 30B, Qwen3.8 27B with model type `qwen3_5`, Gemma 4 31B, Flint v1.1 and Inkling 2 Mini.

```sh
cd server
.venv/bin/python -m pytest -q tests/test_mlx*.py
```

### Packaged Mac check

Built Hypergravity 0.1.0 build 18 with an Apple Development identity. The packaged copies of `best.py` and `machine.py` matched the tested source byte for byte. A separate process for each model used the signed helper's own Python interpreter, bundled packages, and production loader. Each generated twice. Glimmer matched the 49-token reference through the answer 703, Nanbeige matched the first 32 reference tokens, and Flint matched its first 24. The app passed deep strict signature verification again afterward. No UI or network requests were involved in those checks.

The signed candidate is in `.build/verified-18/Hypergravity.app`. The installation in Applications was left at build 17. Six temporary weight files downloaded solely for this comparison were verified against their published hashes again and removed, reclaiming 22.2 GB. The user's existing model library was unchanged.
