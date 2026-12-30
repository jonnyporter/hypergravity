# Muse on the Radeon RX 7900 XTX

**Use ROCm0 with DFlash-2, a maximum of 10 draft tokens and a 0.25 probability cutoff.** This balances long prompts and editing with responsive follow-ups. The 15-token setting wins on file-edit throughput and short replies. The 10-token setting does better on both long prompts. Only two trials per case were requested, so small differences may be noise.

The first [25-minute checkpoint](ROUND-1.md) ended while the files were downloading. After the go-ahead to continue, both Meta LFS SHA-256 checks and both llama.cpp archive checks passed. LM Studio’s installed Vulkan 2.90.0 CLI did not show a way to enable DFlash-2 within five minutes. There is no LM Studio speed estimate.

## Matched long prompts and file editing

These are means of two measured requests per task on December 28, 2026. Throughput is in tokens per second. The first two rates measure prompt processing for 8,192 and 30,720 tokens of real text. Code, prose and edit measure generation including reasoning. The follow-up measures time to the first generated token. Peak dedicated GPU memory is the sampled maximum. Acceptance pools the server's accepted and proposed counts across all four tasks and both trials.

| Backend | Draft | 8K pp | 30K pp | Code | Prose | Edit | Exact edits | Follow-up ms | Peak GiB | Accepted |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| vulkan | 0 | 877.7 | 755.4 | 47.3 | 46.4 | 47.2 | 2 of 2 | 303.4 | 16.13 | Off |
| vulkan | 5 | 854.8 | 742.4 | 50.4 | 81.0 | 97.9 | 2 of 2 | 329.5 | 18.49 | 60.8% (2368 of 3894) |
| vulkan | 10 | 856.0 | 744.1 | 35.0 | 56.8 | 95.5 | 2 of 2 | 328.8 | 18.46 | 41.7% (2461 of 5899) |
| vulkan | 15 | 853.3 | 720.1 | 49.4 | 64.6 | 116.2 | 2 of 2 | 327.3 | 18.53 | 32.5% (2672 of 8212) |
| rocm-10.0 | 0 | 1099.7 | 1049.2 | 44.3 | 43.4 | 44.9 | 2 of 2 | 270.9 | 16.31 | Off |
| rocm-10.0 | 5 | 1076.0 | 1022.9 | 95.6 | 111.0 | 133.9 | 2 of 2 | 294.9 | 18.94 | 63.6% (2325 of 3654) |
| rocm-10.0 | 10 | 1074.1 | 1022.1 | 98.7 | 119.5 | 175.5 | 2 of 2 | 288.3 | 18.94 | 44.5% (2494 of 5604) |
| rocm-10.0 | 15 | 965.7 | 913.4 | 85.8 | 89.4 | 193.7 | 2 of 2 | 320.3 | 18.99 | 29.9% (2560 of 8553) |

The 512-token ceiling ended all 16 long code requests and all 16 long prose requests. Zero long code answers and four long prose answers reached the visible channel. Treat these rates as throughput under a fixed workload. All 16 edits and 16 follow-ups finished within the limit. Each edit matched the target file exactly. The app allows 4,096 output tokens for everyday chat.

## Complete short replies

The second set uses real 182-token code and 172-token prose prompts with identical sampling controls. All 32 replies reached the visible channel and finished below 512 tokens. Completion alone does not grade their quality.

| Backend | Draft | Code t/s | Prose t/s | Completed | Accepted |
|---|---:|---:|---:|---:|---:|
| rocm-10.0 | 0 | 44.7 | 44.0 | 4/4 | Off |
| rocm-10.0 | 5 | 96.5 | 75.2 | 4/4 | 41.2% |
| rocm-10.0 | 10 | 104.2 | 76.7 | 4/4 | 26.7% |
| rocm-10.0 | 15 | 105.6 | 83.9 | 4/4 | 20.4% |
| vulkan | 0 | 47.5 | 49.0 | 4/4 | Off |
| vulkan | 5 | 76.1 | 69.1 | 4/4 | 46.6% |
| vulkan | 10 | 58.3 | 39.1 | 4/4 | 23.5% |
| vulkan | 15 | 63.0 | 42.2 | 4/4 | 18.1% |

## Built-in server options on ROCm

The edit and long code tests below hold the draft maximum at ten. Proposed counts sum the two code trials. A higher cutoff reduces the number of proposals, which can raise acceptance while slowing generation.

| Minimum probability | Code t/s | Edit t/s | Code accepted / proposed |
|---:|---:|---:|---:|
| 0 | 94.7 | 170.6 | 779 / 2,403 |
| 0.25 | 101.1 | 169.3 | 793 / 2,128 |
| 0.50 | 94.0 | 170.3 | 748 / 1,371 |
| 0.75 | 79.8 | 166.2 | 672 / 856 |

* Both slot trials saved, erased and restored 8,523 tokens in 485,044,036 bytes. Saving averaged 1.155 s, restoring 0.462 s. First token averaged 0.398 s after restore, 0.362 s warm, and 7.754 s cold. The server reused 8,187 prompt tokens after restoring and 8,193 warm. The app keeps a warm server briefly and persists conversation text. It leaves disk KV snapshots off.
* Prompt lookup with `ngram-simple` at 8/32/1 produced two exact edits at 93.1 t/s, accepting 496 of 768 proposed tokens. Speculation off gave two exact edits at 44.8 t/s. DFlash-2 was faster still. No llama.cpp patches were used.

## Evidence and limits

* Both builds are b13741, commit `96585a55b`. The [measurement protocol](README.md) lists hashes, filenames, flags and workload construction. Both used the same GGUF, fixed medium reasoning (rendered strength 32), 512 output tokens, seed 19770423, temperature 0 for code and editing, 1 for prose, and the same sampling parameters.
* Both ran with a single 32,768-token slot, flash attention and f16 keys and values for target and draft. Server logs show all 53/53 target layers and, when enabled, 6/6 draft layers on the selected GPU, including the embedding overrides. Model buffers were 14,947.08 MiB and 1,784.23 MiB. No CPU model or KV buffer was permitted. Windows also accounts for some shared driver and staging memory.
* The Windows desktop stayed active. Across retained long runs the highest sampled desktop 3D load was 9.535%, and the highest other engine average was 0.753%. GPU exclusivity cannot be guaranteed between samples. Attempts with excessive competing activity and incomplete pairs were excluded. Seven complete pairs fit the timed measurement round after setup. The last ROCm 15 pair was repeated separately after the timed round.
* [64 long, editing and follow-up measurements](samples.csv) and [32 shorter measurements](replies.csv) include prompt hashes, token counts, timing, memory, acceptance and completion. The local runtime stores full logs under `logs/20261228T065136Z`, `logs/20261228T071308Z`, `logs/replies-20261228T072531Z` and `logs/tune-20261228T071558Z`. Model outputs and logs stay outside Git.
