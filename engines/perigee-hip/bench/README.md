# Muse measurement protocol

See the [Perigee-HIP results](PERIGEE-RESULTS.md) and [reproduction guide](PERIGEE-BENCH.md)
for the native engine, matched llama.cpp comparisons, cache accuracy and request queues.

These scripts are local test equipment for the Windows experiment. They do not
install anything or change a system setting. The Swift project is not an input.

## Pinned files

The runtime folder is next to the Git folder. The two Windows x64 archives came
from the same [llama.cpp release](https://github.com/ggml-org/llama.cpp/releases/tag/b13741).
The checksums below are the SHA-256 digests from the GitHub release API.

| Folder | Archive | SHA-256 |
|---|---|---|
| `vulkan` | `llama-b13741-bin-win-vulkan-x64.zip` | `8e1d647036d8b755c55bcba6d0fd826a0cfed07acfe918573f5dd42f0866b615` |
| `rocm-10.0` | `llama-b13741-bin-win-rocm-10.0-x64.zip` | `cca0ad564e328add05a1438f5e8f15c58fd6480f2b4dd8fcbf0d689c7f92b77f` |

Each archive sits directly in `../hypergravity-runtime` and expands into the
folder shown. The executables report build 13741, commit `96585a55b`.
The ROCm ZIP lacks hipBLAS. This PC has compatible device discovery and a
working embedding check with the locally cached AMD 7.2.0 development wheels.
Only ROCm child processes get those library paths. Both validated Muse runs and the live Blood app use this setup. See the
[measured results and tradeoffs](RESULTS.md).

The [Meta release](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/tree/916bf4e6737f6e99751310a7d4c569f21da516aa)
supplies the two files under `../hypergravity-runtime/models`. The LFS
SHA-256 values and exact byte lengths are pinned in [fetch.py](fetch.py).

| Role | File | Bytes |
|---|---|---:|
| Target | `Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` | 15,686,273,440 |
| DFlash-2 | `dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` | 1,883,980,192 |

## Local commands

Run from the Git root in a Windows session with access to GPU performance
counters. A normal launch never fetches a model. Transfers are separate and
use HTTP byte ranges. Run one transfer process at a time.

| Command | Effect |
|---|---|
| `python bench/fetch.py --status` | Inspect local progress without network access. File length alone can include unfilled ranges. |
| `python bench/fetch.py --draft-first` | Resume both official files, check their SHA-256 values and rename verified downloads. Add `--seconds N` for a timed pause. |
| `python bench/runtime.py` | Verify release digests, devices and flags, then check each server using LM Studio’s bundled Nomic embedding model. |
| `python bench/measure.py --seconds 1480` | Check the complete model hashes, then start one server at a time for the eight configurations. The timer includes preflight. |
| `python bench/report.py RUN_FOLDER` | Read the timestamped run folder printed above and produce a Markdown table. |

## Fixed controls

Both local `llama-server --help` outputs advertise the same switches. The
server command for every run is written at the top of its local log.

- Offline on `127.0.0.1` with a temporary port, one slot, no web UI,
  same-origin access, no vision projector and no external agent tools.
- `--ctx-size 32768 --cache-type-k f16 --cache-type-v f16 --flash-attn on`.
  Automatic fitting is off. Device selection is explicit, GPU layers are set
  to all and token embedding weights are assigned to that GPU.
- Zero means `--spec-type none` without a second model. The other runs use
  `--spec-type draft-dflash2 --spec-draft-model FILE --spec-draft-ngl all`
  and `--spec-draft-n-max` of 5, 10 or 15. The draft uses the same device
  and f16 K and V. No synthetic acceptance or dynamic cutoff is requested.
- Medium reasoning is checked against the rendered template. Every request
  has a 512-token ceiling, seed 19770423, top-k 64, top-p 0.95 and min-p 0.
  Temperature is 1.0 for prose and 0.0 for everything else.

## Two passes per configuration

The script combines each prompt-processing test with generation, so the
code speed is at 8,192 input tokens and prose speed at 30,720. Each count
includes the Muse chat template. The source text is tokenized without
interpreting special strings. No padding is repeated. The runner compares
the hash of every input token sequence across backends.

| Request | Input | Recorded result |
|---|---|---|
| Edit | [session_list.py](fixtures/session_list.py) and an instruction to insert two lines | Decode speed, wall time and comparison with the expected complete file. The answer is never executed. |
| Follow-up | The same edit conversation with the canonical correct response, then a short question | Time from sending the request to the first streamed token, including any reasoning. A reused prefix must be reported. |
| Code | Installed CPython standard library source and a wrapping task | Cold input tokens per second and output tokens per second |
| Prose | Installed Python language reference and a short writing task | Cold input tokens per second and output tokens per second |

The fixed follow-up history keeps the input identical even if the actual
edit differs. Only the follow-up uses ordinary in-slot prefix reuse. No slot
is saved to disk or restored. The separate optimization experiments remain
outside this round.

## Evidence and exclusions

The script reads layer counts, buffer placement, actual slot length and KV types
from the server log, then compares each logged draft ratio and both counts with
the response timings. Missing evidence, reduced context, partial offload,
unexpected prompt reuse and inconsistent counts invalidate a configuration.

Windows PDH samples the Radeon by its DXGI identifier about every 200 ms.
Peak GiB means sampled total dedicated memory including the desktop and load
phase. The raw rows also keep process-local dedicated and shared allocations.
Short peaks between samples can be missed. The shared allocation guard is
512 MiB. The dedicated allocation must cover at least 98% of the logged model
buffers. These are screening checks. Inspect the raw logs and background
activity before declaring a result GPU-only.

The monitor records all Radeon engines. It rejects other application activity
at 2% per engine or compute activity above 0.05%. Windows Desktop Window
Manager showed 6.4–7.8% on the 3D engine in the pre-run idle checks. Only its
3D counter, matched by PID from Windows tasklist, has a separate 10% limit.
A compute counter for the same process would still fail at 0.05%. Keep this
compositor activity visible in results. These are desktop measurements.
The harness never shuts down another application.

The report uses arithmetic means across two runs, the highest sampled peak,
and total accepted divided by total proposed draft tokens. Rows missing any
of the eight requests are marked incomplete. Raw logs, generated answers,
`samples.jsonl` and any `excluded.jsonl` remain outside Git.

## Built-in optimization trials

After the comparison, run `python bench/tune.py BACKEND N` with a backend name from `vulkan` or `rocm-10.0` and a positive tested draft length. Use `--tests slots`, `--tests lookup` or `--tests cutoff` to isolate a test. Only the slot and lookup trials accept zero. These trials leave the pinned server binaries untouched.

| Trial | Input and comparison | Checks |
|---|---|---|
| Slots | An 8,192-token edit prefix and a fixed follow-up. Compare a warm turn, a cold turn and a turn after save, erase and restore on slot zero. | Verify matching token counts, bytes on disk, erased state and actual reported reuse. Record the restore request separately from first-token latency. Temporary files hold only synthetic test state and standard-library text. |
| File lookup | The same short edit with speculation off, then `--spec-type ngram-simple --spec-ngram-simple-size-n 8 --spec-ngram-simple-size-m 32 --spec-ngram-simple-min-hits 1`. | Check file equality, accepted tokens, wall time and generation speed. No draft model is loaded. |
| Draft cutoff | The edit and the 8,192-token code task with `--spec-draft-p-min` set to 0, 0.25, 0.5 and 0.75. | Cross-check proposed and accepted counts in the logs, compare latency and speed, and check whether the length of the proposed drafts changes. |

Every trial repeats twice. Look under `../hypergravity-runtime/logs/tune-*` for the per-request data, server logs, slot responses and any exclusions. The app does not write user KV snapshots to this directory.
