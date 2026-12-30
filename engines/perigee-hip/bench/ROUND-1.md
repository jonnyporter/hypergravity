# Initial 25-minute checkpoint on the RX 7900 XTX

**No valid Muse samples were available at this checkpoint.** The 25-minute window began at 03:48:50 UTC on
December 28, 2026. The local model search found Qwen and Nomic files. No
Glimmer 1.5 target or DFlash-2 draft was available locally. The two official
downloads did not finish in the window.

| Runtime | DFlash-2 settings | Muse runs | Verified on this PC |
|---|---|---:|---|
| LM Studio, selected Vulkan 2.90.0 | Skipped | 0 | No loaded models. The CLI advertised Simple and MTP drafting, with no explicit DFlash-2 option. Setup stopped within five minutes. |
| llama.cpp b13741 Vulkan | 0, 5, 10, 15 planned | 0 | Vulkan0 detected the RX 7900 XTX. A separate Nomic embedding check passed. |
| llama.cpp b13741 ROCm 10.0 | 0, 5, 10, 15 planned | 0 | ROCm0 detected gfx1100 after adding the existing hipBLAS libraries to the child process. The same embedding check passed. |

There is no winner. Prompt processing, generation, edit correctness,
follow-up latency, peak Muse VRAM, layer residency, actual KV settings and
draft acceptance all remain unmeasured. A requested setting is not a result.

## What was checked

- Both Windows release ZIPs matched their published SHA-256 digests. Both
  local help outputs list `draft-dflash2` and `--spec-draft-n-max`.
- The ROCm archive alone reported no GPU. The server checks used the
  existing AMD libraries without changing Windows PATH or modifying llama.cpp.
- A 137M Nomic embedding model produced 768 values on both loopback servers.
  Each log recorded 13 of 13 layers on the GPU. Those counts apply only to
  Nomic. Both processes exited and the listening ports closed.
- Windows GPU counters showed light desktop and ChatGPT rendering. About
  2.37 GiB of dedicated memory was in use after the servers exited. There
  was no exclusive GPU measurement window.
- An offline tokenizer check using the Muse vocabulary and template metadata
  produced 8,192 and 30,720 input tokens for the long tasks. The edit took
  308 input tokens and the canonical follow-up took 440, including the same
  prefix. The runner checks lengths and input hashes again before comparison.
- The prepared controls are a 32,768-token slot, f16 keys and values for
  both models, medium reasoning, 512 output tokens at most, a fixed seed of
  19770423 and temperatures of 0.0 for code and edits and 1.0 for prose.

## Evidence

Local evidence stays outside Git in the sibling `hypergravity-runtime`
directory. The files `logs/smoke-vulkan.log` and `logs/smoke-rocm-10.0.log`
record the embedding checks. Each backend folder has its own `help.txt`.
Transfer logs and range files are separate from verified model files.

See the [protocol](README.md) for the measurement design and checks.
The owner subsequently asked to continue the comparison and Windows build.
This document preserves what was available at the original time limit.

## Transfer checkpoint

Both transfers paused at this point. These counts exclude unfilled gaps and
the overlap needed on resumption. Neither partial had passed a full SHA-256
check.

| File | Resumable bytes | Total bytes |
|---|---:|---:|
| `Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` | 5,055,221,760 | 15,686,273,440 |
| `dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` | 1,241,600,000 | 1,883,980,192 |
| **Total** | **6,296,821,760** | **17,570,253,632** |

The header metadata identifies the 30B Muse Glimmer 1.5 INT4 target and the
2.8B DFlash-2 assistant. Both full digests are required before the benchmark.
All 17 local checks passed. No provider requests were made for the checks.
