# Thinkingless on Radeon

The Thinkingless adapter reduced reasoning tokens by **33.6%** and elapsed time by **32.5%** on 144 held-out arithmetic questions. It answered one fewer question correctly than the unmodified model. This is one experiment on an adapted Perigee trial. Hypergravity 0.1.0 ships without the adapter and its loader.

| Muse Glimmer 1.5 30B Q4_K | Exact answers | Reasoning tokens | All output tokens | Sum of request times | Median |
|---|---:|---:|---:|---:|---:|
| Base | 141 of 144 | 95,252 | 103,896 | 532.99 s | 2.49 s |
| Thinkingless | 140 of 144 | 63,237 | 71,925 | 359.86 s | 1.76 s |
| Control adapter | 140 of 144 | 95,494 | 103,968 | 537.58 s | 2.58 s |

Thinkingless finished sooner in 132 pairs. It fixed one incorrect answer and lost two correct answers. One response hit the output limit. Reasoning counts exclude the visible answer and control tokens. Compare total request time and accuracy together. Shorter responses alone tell us little about how quickly the engine generates each token.

## How it was measured

- One Windows 11 machine with an AMD Radeon RX 7900 XTX. The trial applied a rank-one edit with DFlash enabled, host embeddings and a 16,384-token context.
- GSM8K test split shuffled with seed 19770423. The first 16 questions were reserved for a pilot. The following 144 were divided into six blocks of 24. Each block used a different ordering of the three configurations. All three saw the same input for a given ID.
- One run per question per configuration, xHigh effort, temperature 0.6, top-p 0.95, top-k 20, seed 1729, maximum 4,096 output tokens. The timer covers each request after loading. Model loading is excluded.
- The [adapter revision](https://huggingface.co/Ash-Eriga/Muse-Glimmer-1.5-30B-Thinkingless-GGUF/tree/93d5594a93cd716aa70d5c0f8b9ae901c3b9fb3c), model file, configuration and file hashes identify the experiment. The date in the configuration is the fixed prompt date.

Download the [432 request records](paired.csv) and [trial settings](trial.json). Match pairs on `id` and `input_sha256`. Sum `wall_ms` or `reasoning` within each configuration before computing reductions. The archive contains hashes in place of generated text. This data package omits model files and the experimental binary.

This test uses a single seed and math dataset. It does not establish equal accuracy, test coding or general reasoning, or reproduce the author’s published scores. Keep it separate from the low-effort [engine comparisons](../../README.md).
