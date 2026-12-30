# Perigee on the Radeon RX 7900 XTX

[Reproduce the runs](PERIGEE-BENCH.md) · [Download the measurements](results/perigee-7900xtx.zip) · [Run Perigee](../README.md)

On the RX 7900 XTX, Perigee completed eight exact file edits in **23.45 seconds** on average. The faster tested Carnelian mode took **39.96 seconds**. That is **1.70× the throughput**, or **41.3% less time**, with identical correct answers in all 32 pairs. The gain depends on the task. On 64 math problems, Perigee finished sooner and Carnelian got one more answer right.

These are development measurements from 29–30 December 2026 UTC. The archive records a binary digest for each engine where available. Several builds were tested as the engine changed. The named studies below identify the source of each result. Repeated passes of the same prompts measure repeatability on this computer. They do not measure variation across all possible tasks.

## Windows performance at a glance

These measurements use Muse Glimmer 1.5 30B Q4_K on one RX 7900 XTX. A queue keeps several answers in progress at the same time. Its combined rate is higher than the rate a person sees in one chat.

| Work on this PC | Result | How to read it |
|---|---:|---|
| A mix of writing, code, math and data | **137.8 tokens/s** | 32 sampled responses with DFlash, each capped at 320 tokens |
| Prose and Python | **162.9 and 196.5 tokens/s** | Two greedy prompts with DFlash at 32K. The prose is ungraded. |
| Eight exact edits | **23.45 s** | Four warm passes at 32K. Every answer exact. |
| 32 arithmetic questions | **9.50 s** | Eight active at once, DFlash on. All engines gave the same 31 correct integers and the same one wrong answer. |
| 256 field extractions | **38.07 s** | Constrained memory, automatic scheduling, all exact in both passes |
| All 1,319 GSM8K problems | **96.59% correct** | 1,274 exact final numbers, 64 at a time, 287.79 seconds with weights loaded |

The timer for a single response counts generated tokens after the first, including reasoning. Queue time includes processing prompts and all completions with the model already loaded. The comparison tables identify the binary and configuration for each test. There is no one multiplier across workloads.

## Windows 0.1.0 and Carnelian

The benchmark executable `c11c75f436` uses the Perigee engine source in Windows 0.1.0. The packaged executable has its own interface and hash. Both engines received the same input token IDs, a 32,768-token context, FP16 cache, greedy decoding and up to 15 draft tokens. Perigee used DFlash, tree verification, text lookup and pinned input tables. Carnelian ran with DFlash alone and with suffix lookup enabled. Each request starts with a warm model and no reusable prompt. Time includes prompt processing, generation and the local exchange of messages.

### Four passes per engine

The two launch orders were reversed, with two repetitions per launch. The table gives mean seconds per complete set. The time saved column uses the quicker of the two Carnelian settings on that set.

| Work | Perigee | Carnelian, DFlash | Carnelian, DFlash + suffix | Time saved | Correct per configuration |
|---|---:|---:|---:|---:|---:|
| Eight exact edits | **23.45 s** | 39.96 s | 70.06 s | 41.3% | 32/32 |
| Six structured tasks | **10.38 s** | 14.84 s | 15.45 s | 30.1% | 24/24 |

The four Perigee edit passes in `study-site-transform` took 23.42, 23.53, 23.38 and 23.46 seconds. Perigee completed all 32 requests sooner than each control, with identical visible answers. Perigee averaged 586.1 generated tokens/s on this copy-heavy task. That rate includes reasoning and is specific to these edits.

In `study-site-outcomes`, all 24 responses per configuration passed the task checks. Perigee finished first on every pair. Twenty visible answers out of 24 were identical to each control. The remaining answers used different formatting. These examples informed development. The [website export](../../../docs/benchmarks/0.1.0/README.md) includes every timed request in these two studies.

### Math at low effort

Each configuration answered the same 64 GSM8K questions twice in `study-site-math`, one request at a time. The time covers the full set with the model loaded. Counts describe a single pass. Both passes had the same scores.

| Engine | Mean time | Correct per pass | Correct per minute |
|---|---:|---:|---:|
| Perigee | **56.23 s** | 61/64 | 65.1 |
| Carnelian, DFlash | 76.45 s | **62/64** | 48.7 |
| Carnelian, DFlash + suffix | 84.28 s | 61/64 | 43.4 |

Carnelian with DFlash alone got one more answer right. Two passes of the same examples cannot establish a general accuracy difference. See the full test set below for a separate Perigee result.

### Single-prompt and longer-input checks

The next table uses the earlier two-configuration runs with the same trial binary. Carnelian used DFlash with suffix prediction off. In those two-pass checks, Perigee finished 16/16 paired edits and 12/12 structured tasks first. The file edit used here is also a repeated-text workload.

| Work | Perigee | Carnelian | Check |
|---|---:|---:|---|
| Eight edits, time per set | **23.69 s** | 39.88 s | 16/16 pairs had the same correct text |
| Six structured tasks, time per set | **10.61 s** | 14.89 s | Both 12/12 correct, 10/12 identical texts |
| Python function | **1.71 s** | 2.42 s | Same code, syntax and signature checked |
| Edit a client file | **3.87 s** | 6.54 s | Exact text |
| Write prose | **2.25 s** | 4.15 s | Different lengths, no quality grade |
| Read 4,096 tokens and generate 128 | **3.49 s** | 3.89 s | Fixed length |
| Read 16,384 tokens and generate 128 | **11.81 s** | 13.72 s | Fixed length |

In `study-app-transform`, Perigee took 23.80 and 23.58 seconds. Carnelian took 39.93 and 39.82. Perigee finished first in 16 of 16 pairs. Its combined decode rate was 580.3 tokens/s against 337.3. In `study-app-outcomes`, Perigee finished first in 12 of 12 pairs. The event lists used different formatting and passed the same data check. These synthetic tasks also informed development.

For individual prompts the table gives the median of four requests per engine. In `study-app-decode`, the median rates for Perigee and Carnelian were 196.5 and 137.1 tokens/s on Python, 552.0 and 287.3 on the file edit, and 162.9 and 115.4 on prose. The prose outputs contained 341 and 445 tokens respectively, so output length contributed to the time difference. The 128-token cap on the short control gave 210.8 and 174.4 tokens/s.

In `study-app-prefill`, the two engines reported prompt times of 2.81 and 2.87 seconds at 4K and 11.20 and 12.11 seconds at 16K. The 4K difference is small, and the engines time setup differently. The results give little reason to choose one engine solely for reading a 4K prompt.

Every paired run passed the activity checks. Peak shared GPU memory reached 1,015 MiB for Perigee and 892 MiB for Carnelian. Attempts to rerun the other engines under this desktop load exceeded the memory guard. The earlier five-engine panel below keeps those comparisons together.

### What the packaged app returned

[Sixteen local service measurements](windows-0.1.0.csv) used the portable Windows app's own Python runtime, service and `perigee.exe` (`eb7111c6f2`). A disposable profile found the installed target and assistant automatically. It selected Perigee, loaded a 32K context, streamed answers with low reasoning effort and unloaded the model. Each of four short questions ran once per load. The helper setting went on, off, off, on. The second half reversed prompt order.

| Median | Helper on | Helper off |
|---|---:|---:|
| Load model, two starts per setting | 3.80 s | 3.67 s |
| First visible text, eight answers | 204 ms | 994 ms |
| Completed answer, eight answers | **219 ms** | **1,143 ms** |
| Peak dedicated memory across runs | 17.41 GiB | 15.57 GiB |

Both settings gave eight correct responses. The answer digests agreed for each question across all four loads. The checks require two exact arithmetic results, an exact ticket ID and a Python function with the expected syntax tree. The app could retain common prefixes. Response times exclude model load and UI rendering. This short test covers service integration. Use the longer tests below to estimate everyday speed.

On a fresh profile, enable **Settings → Models → Use helper models** and reload Muse to use DFlash. This PC already has both model files. Leave the helper off to save GPU memory.

## Earlier five-engine comparison on eight exact edits

`study-transform` ran each engine twice, reversing the engine order in the second round. Each pass contained the same eight requests. All 80 visible results matched the requested edits. Time starts with a warm process and an empty prompt cache on every request. It includes prompt processing, generation and local transport. Times in brackets give the faster and slower complete passes.

| Engine | Seconds per pass | Exact | Perigee time saved | Perigee wins | Generated tokens/s |
|---|---:|---:|---:|---:|---:|
| Perigee, trial `679ed68750` | **26.62** [26.51–26.73] | 16/16 | — | — | **506.6** |
| Carnelian, 15 proposals | 40.26 [40.22–40.30] | 16/16 | 33.9% | 15/16 | 333.6 |
| Original Perigee | 43.94 [43.70–44.17] | 16/16 | 39.4% | 16/16 | 287.9 |
| RDNA-FAST, 15 proposals | 50.61 [49.57–51.66] | 16/16 | 47.4% | 16/16 | 273.0 |
| llama.cpp b13802 ROCm, 15 proposals | 50.98 [48.92–53.04] | 16/16 | 47.8% | 16/16 | 267.3 |

Perigee completed the set at 1.51× Carnelian's rate, 1.90× RDNA-FAST's and 1.91× llama.cpp's. The two shipping runs split between Perigee and Carnelian. Their median times were within 21 ms. That particular task is too close to call. Every other edit favored Perigee in both rounds.

The rates count all tokens after the first, including hidden reasoning and end markers, divided by total decode time. Identical answers did not require identical token streams. Over 16 requests Perigee generated 22,422 tokens including first tokens, Carnelian 23,634, RDNA-FAST 23,497 and llama.cpp 23,623. Perigee both generated fewer tokens and processed them faster.

The engine can propose text by matching the source, inferring a repeated substitution or extending a sequence of numbered records. The target model checks the proposals in blocks and supplies the first correction. These cases deliberately exercise these capabilities. They are synthetic tasks, and the same fixtures were also used during optimization.

### What changed inside Perigee

In `study-rewrites2`, we ran the same binary with the repeated substitution predictor on and off for timeout, rename, paths and units. Each of the four tasks ran twice per setting. Every answer was correct, and all 7,576 output tokens per setting matched in order. With the predictor off, the target took 312 and 311 steps to finish the four tasks. With it on, the target took **85 steps in each pass**. The target accepted 6,624 proposed tokens from the new predictor over both passes.

In `study-verifiers`, the 200-row JSON request took 395 and 397 steps without the series predictor. Allowing the engine to check up to 256 rows of tokens per step cut that to **50 steps** each time. The 6,162 output tokens matched across every setting. Larger verification blocks also cost more per step, so these work counts are not speedup ratios. Both studies predate the background activity checks.

In `study-edit-compact-old` and `study-edit-compact-new`, two later builds ran the same edits with an 8,192-token context and pinned input tables. Both used a greedy verification limit of 512 rows. The later build shrinks a block near a likely endpoint and restarts from a small block after a mismatch. The prompt can suggest a format, including leading zeroes. Only the target can accept a token or end the answer.

| Workload | Earlier build | Updated build |
|---|---:|---:|
| Descending shipping codes | 3.87 s | **2.92 s** |
| CSV schedule | 3.22 s | **2.39 s** |
| SQL inserts | 3.38 s | **2.90 s** |
| Timeout replacement | **3.94 s** | 4.05 s |
| All eight edits | 26.17 s | **24.09 s** |

All 16 answers on each build were exact, with identical token sequences across builds. Total time fell by 8.0%. The two complete passes of the updated build took 24.02 and 24.15 seconds. The earlier build ran first, with two passes before the update. The busiest other engine stayed under 4.3% and peak shared memory measured 1,014.6 MiB for both builds. The smaller context and host placement differ from the multi-engine test above.

With a 32,768-token context and pinned input tables, the same updated build completed the eight edits in **24.26 and 24.27 seconds** (`study-edit-host32`). It matched every output token from `study-transform` over 16 requests. It was faster on 14 of them. Its aggregate decode rate was 564.5 tokens/s. The comparison above retains the versions timed against each other.

## Earlier comparison on six structured requests

`study-outcomes` covers extraction, joining records, reconciling a ledger, tracking the last event for each job, looking up replica databases and patching text. The table takes the median of four complete passes. An exact grade uses the task's comparison rule. For example, equivalent event data can be serialized in different ways.

| Engine | Seconds per pass | Range | Correct |
|---|---:|---:|---:|
| Perigee, trial `679ed68750` | **11.38** | 11.26–11.39 | 24/24 |
| Original Perigee | 14.79 | 14.76–15.02 | 24/24 |
| Carnelian, 15 proposals | 15.03 | 14.96–15.24 | 24/24 |

Perigee saved 24.3% of the elapsed time against Carnelian. All 24 paired requests favored Perigee. The answer hashes agreed on 20. The four event lists passed the structured check with different bytes. RDNA-FAST and both llama.cpp backends also scored 24/24. Their launches exceeded the memory or activity thresholds below.

A later 8,192-token run with pinned input tables, `study-compact-structured`, scored 24/24 in 10.68 seconds per pass. Each of the four passes took between 10.64 and 10.69 seconds.

The same build ran `study-structured-host32` at 32,768 tokens with the tables in system memory. It finished in 10.72 seconds per pass, scored 24/24, and matched all 24 earlier token sequences. Both the build and memory placement changed from `study-outcomes`.

## How fast does a single answer arrive?

### Sampled responses

The 0.1.0 trial binary completed the same schedule in `study-release-sampling` with an 8,192-token context. The default cumulative distribution sampler generated **137.8 tokens/s** over 32 capped replies. Independent Gumbel sampling generated 141.4 tokens/s and coupled sampling generated 145.3. The test includes hidden tokens. A different sampling method changes the seeded stream. These rates carry no grade for answer quality.

The following table is the earlier development run. In `study-real-sampling`, we timed 16 prompts twice with different seeds. Each trial generated 320 tokens with top-k 20, top-p 0.95 and temperature 0.6, 0.8 or 1.0. The input and settings for each trial were identical across samplers. This tests sustained generation. All responses reached the cap, so the test gives no completion or accuracy score.

| Prompt group | Requests per sampler | Median generated tokens/s with the standard sampler |
|---|---:|---:|
| Writing | 10 | 104.8 |
| Code | 8 | 113.9 |
| Math | 6 | 154.5 |
| Data and repeated edits | 8 | 192.3 |
| All prompts | 32 | 134.3 |

The middle half of request speeds ranged from 105.4 to 165.2 tokens/s with the standard sampler. The overall rate below divides the total number of tokens after the first in each response by total generation time. Request time also includes prompt processing and local transport.

| Sampler | Overall tokens/s | Time for 32 requests | Verification steps |
|---|---:|---:|---:|
| Cumulative distribution, standard | 131.5 | 84.03 s | 2,405 |
| Gumbel, independent drafts | 134.9 | 82.11 s | 2,309 |
| Gumbel, shared draws | 140.7 | 78.95 s | 2,234 |

Shared draws finished sooner in 25 of 32 pairs against each other sampler. Both Gumbel settings produced identical tokens on 29 of 32 requests. Changing the order of verification can affect close floating-point decisions. The cumulative and Gumbel samplers produce different seeded text. Shared draws remain optional. All 96 measurements stayed within the activity and memory limits below.

### Greedy responses

`study-compact-focus` used an 8,192-token context, an empty cache for each request and a 1,024-token prompt block. As in the sampling study, the worker kept its input tables in system memory. Values are medians of two passes. The first mode uses the target alone. The second enables DFlash, tree proposals and prompt lookup.

| Request | Target alone, tokens/s | Full engine, tokens/s | Total time with full engine | Check |
|---|---:|---:|---:|---|
| Prose | 51.4 | 158.3 | 2.31 s | Same 341 tokens, quality ungraded |
| Python | 51.5 | 191.2 | 1.76 s | Syntax and function signature |
| Short edit | 51.0 | 427.4 | 1.07 s | Exact, same 345 tokens |
| Client file edit | 50.3 | 529.6 | 4.02 s | Exact, same 1,611 tokens |
| Fixed length | 51.7 | 195.4 | 0.82 s | 128-token cap |

The client file took 33.01 seconds with only the target. For that case, the complete request was 8.2 times as fast with the full engine. Both Python responses passed the syntax check, with 296 and 305 tokens respectively. The test does not run the generated code.

## Generation without a draft model

These runs isolate the target model. Each pair used an 8,192-token context, FP16 cache and greedy decoding with lookup and drafting off. Each worker handled both prompts twice per round. The second round reversed launch order, giving four measurements per cell. Every answer hit the 128-token cap. A fixed length makes timing comparable, and provides no grade for answer quality.

| Pair and engine | Decode after 182 tokens | Decode after 4,096 tokens | Read 4,096 tokens | Total time at 4,096 |
|---|---:|---:|---:|---:|
| Perigee vs Carnelian | **52.11** | **50.23** | **1,489** | **5.282 s** |
| Carnelian | 30.70 | 28.04 | 1,418 | 7.419 s |
| Perigee vs RDNA-FAST | **51.94** | **50.28** | **1,476** | **5.313 s** |
| RDNA-FAST | 44.91 | 44.50 | 992 | 6.985 s |
| Perigee vs llama.cpp | **51.82** | **50.20** | **1,483** | **5.289 s** |
| llama.cpp b13802 ROCm | 44.38 | 43.39 | 1,003 | 7.014 s |

Rates are median tokens per second. Total time includes reading the prompt and local transport. Perigee's decode rate was 15.7% higher than RDNA-FAST's on the short prompt and 13.0% higher on the long one. For the long prompt, all eight Perigee and RDNA-FAST outputs had the same token hash. Every Perigee run finished within 5.32 seconds, compared with 6.96–7.01 seconds for RDNA-FAST. Outputs differed in the other pairs. These results apply to the tested Windows builds and settings.

The archive names are `study-base-8k-car`, `study-base-8k-rdna` and `study-base-8k-rocm`. All three used Perigee trial `a329522037`. The busiest nonworker engine averaged at most 6.01% during any timed request. No launch restarted. Two Vulkan configurations hit the 1 GiB shared memory guard during loading and did not complete.

## Basalt's public prompts on different GPUs

Perigee ran the [published token IDs](https://github.com/jesdga95/basalt/tree/d9dec2364a243bd201a44deaf15a6493f5c48374/data/bench/museglimmer) from the [Basalt project](https://github.com/jesdga95/basalt) locally in `study-basalt-q8`. The other columns come from individual community submissions for [an RTX 5080](https://github.com/jesdga95/basalt/blob/d9dec2364a243bd201a44deaf15a6493f5c48374/docs/community/runs/muse-glimmer-1.5-30b/c56da8e3f9e5.json) and [an RTX 5090](https://github.com/jesdga95/basalt/blob/d9dec2364a243bd201a44deaf15a6493f5c48374/docs/community/runs/muse-glimmer-1.5-30b/6c6304b0154f.json). The numbers compare complete systems. There is no same-card Basalt test here.

| Workload, tokens/s | Perigee, RX 7900 XTX | Basalt, RTX 5080 | Basalt, RTX 5090 |
|---|---:|---:|---:|
| Conversation | 134.3 | 204.5 | 366.9 |
| 200 JSON records | 1,131.2 | 1,016.7 | 2,047.9 |
| Prose | 97.1 | 148.7 | 263.2 |
| Read 16,546 input tokens | 1,339.7 | 4,228.5 | 13,048.9 |
| Read 65,698 input tokens | 1,222.4 | 3,593.0 | 9,791.1 |

Perigee took a median **5.66 seconds** from request to response for the JSON task. Both runs produced all 200 rows correctly in 6,162 generated tokens. The conversation runs generated 1,117 and 1,200 tokens. The second reached its cap. The prose runs ended at 1,136 and 674 tokens. These two open-ended tasks have no automatic correctness grade. The 65,698-token request tests prompt processing, with only one output token in each pass.

Perigee used Windows, Q4_K, Q8 full-attention cache, 512-token prompt blocks and host input tables. The process used up to 16,966 MiB of dedicated and 1,015 MiB of shared GPU memory. The busiest other engine averaged at most 6.05% on any measured request. The 5080 submission used Linux, Basalt 0.12.0, STQ_PAIR1 weights and INT8 cache. The 5090 submission used Linux, Basalt 0.11.0, NVFP4 and INT8 cache. Perigee reports tokens after the first over decode time. The community records do not supply complete output hashes or the per-request timestamps needed to normalize grading and timer boundaries. The difference cannot be attributed to the engines alone.

## How desktop activity changes the result

`study-rdna` had identical repeated Perigee requests at different levels of background GPU activity. The table compares medians for two runs under 10% and two at or above 20% on the busiest other physical GPU engine. Input IDs, output IDs, binary and verification counts matched within each row.

| Request | Low activity | High activity | Observed difference |
|---|---:|---:|---:|
| Client file edit, 82 verification steps | 4.249 s | 4.455 s | +4.9% |
| 4,096 input tokens, 22 steps | 3.589 s | 3.778 s | +5.3% |

This small observational sample cannot identify the cause or supply a correction factor. Memory placement can change by much more. In `study-outcomes` RDNA-FAST peaked at 83 MiB of shared GPU memory on one launch and 1,868 MiB on the other. Both launches gave correct answers. Shared allocations alone cannot establish that paging occurred.

For paired speed comparisons we flag an engine's whole configuration if any timed request averaged at least 20% background activity on one physical engine, if peak shared GPU memory reached 1 GiB or if that peak varied by at least 512 MiB across launches. Counters exclude the measured process and the Windows compositor's own 3D work. Other GPU engines can overlap. The same rule applies when a reading is missing. The archive retains flagged samples. Timings without these counters serve as diagnostics.

For the eight edits, the highest request average was 10.38% for Perigee, 7.73% for Carnelian, 4.79% for RDNA-FAST and 4.34% for llama.cpp. Perigee’s slower pass took 26.73 s. Even the fastest competing pass took 40.22 s. For these particular edits, the observed spread within each engine was much smaller than the difference between engines.

## Small queues

Queue time includes processing the common prefix and all answers. The worker already has the weights. Process time also includes starting and closing the worker. The direct [llama.cpp b13741](https://github.com/ggml-org/llama.cpp/tree/96585a55b40f7262bffabb0093e13ed3de24f4e7) control uses the ROCm library without HTTP and receives pretokenized prompts. Perigee starts from text. All rows use greedy sampling. Each number is the median of two passes in opposite engine orders.

| Workload | Engine and settings | Queue | Process | Correct |
|---|---|---:|---:|---:|
| Four field extractions | Perigee, four lanes with DFlash | **1.40 s** | 5.07 s | 8/8 |
| | Perigee, four lanes without DFlash | 2.26 s | 5.79 s | 8/8 |
| | llama.cpp, four lanes, CPU selection | 4.60 s | 21.06 s | 8/8 |
| Eight arithmetic questions | Perigee, eight lanes with DFlash | **2.61 s** | 6.47 s | 16/16 |
| | Perigee, eight lanes without DFlash | 3.50 s | 6.96 s | 16/16 |
| | llama.cpp, eight lanes, backend selection | 5.81 s | 22.09 s | 16/16 |

In `study-batch-four`, each distinct field extraction had the same visible answer and 490 tokens per pass in total. In `study-math-eight`, the same eight questions were selected by a fixed shuffle of the public [GSM8K test set](https://github.com/openai/grade-school-math). Perigee generated 987 tokens and llama.cpp generated 998. The score requires a completed answer with the correct integer on its final line. This small study measures latency. The full test split is more useful for estimating accuracy.

There is a memory tradeoff. On the eight-question queue, peak dedicated memory was 17.86 GiB with drafting, 15.87 GiB without and 15.53 GiB for the llama.cpp control. The separate Vulkan control solved the questions but used over 2 GiB of shared GPU memory. Its speed is excluded.

Within a single worker, `study-draft2`, `study-draft4` and `study-draft8` alternated drafting on and off for sampled and greedy requests. All 12 comparisons matched the full token sequence for every job. The two-request sampled case needed 54 verification steps with drafting and 280 without. These trials used a fixed model and seed. A different batch shape can change floating-point rounding, particularly on close decisions.

A separate run, `study-four-compact`, compared a 4,096-token Perigee worker with host input tables against the same llama.cpp library using backend token selection. All eight field results per engine were exact. Median queue times were 1.35 s and 4.45 s respectively. A separate throughput test generated four 128-token responses in 1.69 s and 4.30 s. These fixed-length requests measure throughput alone.

### Eight requests under a tight memory limit

Each request read 34 private dispatch records and emitted 48 tokens. The second task also began with 48 records shared by all eight jobs. The worker reserved 4,352 private KV rows across the queue and used a 4,096-token context, host input tables, FP16 and eight lanes. Two runs per setting reversed the order of drafting on and off. All settings and both builds generated identical token IDs within each task. The fixed 48-token sample tests scheduling, with no claim that the answer was complete.

| Prompt and decoding mode | Earlier scheduler | Updated scheduler | Time saved | Target steps |
|---|---:|---:|---:|---:|
| Private, drafting | 9.017 s | **5.234 s** | 42.0% | 182 → 25 |
| Shared and private, drafting | 9.869 s | **6.159 s** | 37.6% | 180 → 35 |
| Private, drafting off | 9.451 s | 6.577 s | 30.4% | 208 → 96 |
| Shared and private, drafting off | 10.499 s | 7.508 s | 28.5% | 208 → 96 |

A job already owns its prompt pages. The updated scheduler reserves room for the remaining output, and starts narrow queues with up to one extra page's worth of tokens per job. Peak use went from 56 to 60 pages within the same budget. Rows waiting for another page went from 617 to zero with drafting. Both builds used 16,871 MiB of dedicated GPU memory and 1,015 MiB of shared memory, including the pinned input tables. The busiest other engine stayed below 4.4% per request. The builds ran in separate sessions, so use the work counts alongside the times.

See `study-pages-active` and `study-pages-fast` in the archive. The shorter 23-record control in `study-pages-draft` did not need the page table.

## Eight active requests

These runs used a 4,352-row pool and pinned input tables on Perigee. The comparison used the llama.cpp b13741 ROCm library directly, with backend selection and a 512-token batch. It had no HTTP overhead. Queue times are medians of two passes in opposite orders. Both studies checked prompt IDs before timing.

| Work | Perigee with DFlash | Perigee alone | llama.cpp | What matched |
|---|---:|---:|---:|---|
| Eight field extractions | **1.80 s** | 2.73 s | 4.95 s | 16/16 exact per engine |
| Eight 128-token completions | **2.18 s** | 3.12 s | 4.69 s | Length only |
| 32 GSM8K problems | **9.50 s** | 14.66 s | 37.68 s | 31/32 correct on each pass |

The extraction and fixed-length runs in `study-eight-compact` used a 4,096-token context. The arithmetic run in `study-math-small-block` used the updated scheduler, a 2,048-token context and a fixed shuffle of GSM8K. Every engine returned the same 32 final integers in both passes, including the same wrong answer. With DFlash the two passes took 9.42 and 9.59 seconds, compared with 37.73 and 37.64 seconds for llama.cpp. That is **3.96×** the rate on this queue. With startup and shutdown included the medians were 13.17 and 52.64 seconds. The draft used 16.43 GiB of dedicated GPU memory at peak, compared with 14.78 GiB for the control. Both stayed below 1 GiB of shared GPU memory.

## Large queues on a fixed memory budget

A caller can submit 256 requests without knowing how many attention-cache pages each request will need. With a 24,576-row pool, the earlier scheduler could fill every slot before the longer requests had room to finish. The updated scheduler estimates room from prompt lengths and a reserve for generation, runs up to 128 jobs at a time in this test, and packs only ready jobs into each GPU call.

| 256 requests per pass | Earlier, 256 slots | Earlier, manually limited to 128 | Updated, 256 requested | Exact with new scheduler |
|---|---:|---:|---:|---:|
| Extract fields | 94.10 s | 38.01 s | **38.07 s** | 512/512 |
| Assign tags | 21.61 s | 18.28 s | **18.14 s** | 512/512 |

The two field passes took 37.88 and 38.27 seconds. Together they averaged **2.47×** the rate of the old 256-slot setting. The median number of times a row waited for room fell from 64,803 to 467. The update matched the manually tuned setting within 0.2%. The win is automatic scheduling under pressure. All 1,024 visible answers matched the earlier 256-slot runs and the earlier 128-slot runs by SHA-256. Generation lengths varied slightly.

These are separate runs on the same PC with 4,096 tokens per request, host input tables, a shared prefix and no draft. See `study-width-compact` and `study-width-admit`. A single intermediate pass (`study-width-fold`) took 46.59 seconds on fields after packing ready jobs but before the width estimate was added. It is useful for diagnosing the change only.

## Answer quality on larger datasets

### Arithmetic

With 64 concurrent requests, Perigee answered **1,274 of 1,319 GSM8K questions correctly (96.59%)**. It gave 44 wrong integers and ran out of space once. The full pass in `study-math` took 287.79 seconds with the worker loaded or 292.49 seconds from launch. The engine generated 229,535 tokens, giving 797.6 tokens/s across all requests and 265.6 correct answers per minute. A single conversation will have a lower rate.

In `study-math-sample`, 64 of those questions were repeated in a smaller experiment. The original and updated Perigee and the 64-request Perigee queue each scored 61/64. Both llama.cpp DFlash backends scored 62/64. No full-test accuracy comparison follows from a one-question difference on that subset. These earlier runs lack complete desktop activity counters.

### Classification

If a task only needs one of a few labels, Perigee can score those labels directly. For 96 synthetic support tickets, direct scoring got 95 right in 1.53 s. Sending three or four uncertain items to generation raised this to 96 in 5.98 s. Generating every answer gave 96 in 10.47 s. These are median queue times for two label orders in `study-review`.

The tradeoff depends on the data. On the 500 [TREC](https://cogcomp.seas.upenn.edu/Data/QA/QC/) questions, direct scoring got 396 and 374 correct in the two label orders. Selective review got 455 and 465. Full generation got 457 and 465. The prompt and label order matter. See `study-trec`.

With labeled training data, the CPU classifier uses words, pairs of words and character fragments. The GPU classifier reads 16 layers of Muse and learns a linear classifier on those features. A third method sends the least certain CPU predictions to the GPU for a second score.

| Test set | CPU | GPU | CPU with GPU review | Sent to GPU |
|---|---:|---:|---:|---:|
| TREC, 6 classes | 453/500 | 487/500 | 487/500 | 250/500 |
| [BANKING77](https://github.com/PolyAI-LDN/task-specific-datasets/tree/master/banking_data), 77 classes | 2,806/3,080 | 2,763/3,080 | 2,877/3,080 | 616/3,080 |

On BANKING77, review recovered a net 71 correct classifications over the CPU and 114 over the GPU. It also takes more time than CPU scoring alone. In a running process, the CPU returned all 3,080 labels in 6.25 ms, including compact input and output. The combined queue took 2.83 s and the GPU queue took 13.09 s. These are diagnostic timings from separate studies. They exclude fitting and initialization. Training input was deduplicated and filtered against the test text, as described in the [benchmark guide](PERIGEE-BENCH.md#supervised-classification).

The packed CPU models reduced the two saved files from 3,710,084 to 1,657,083 bytes on TREC and from 12,138,813 to 2,509,919 bytes on BANKING77. The predictions stayed the same. Packing mainly saves storage. For example, on TREC median compact round-trip time changed from 0.59 to 0.64 ms. The CPU runs used ten passes each. See `speed-trec-jsonFast`, `speed-trec-packed27`, `speed-bank-jsonFast`, `speed-bank-packed27`, `study-learn`, `study-bank`, `mix-trec` and `mix-bank`.

## Finding evidence with the CPU

Use `--search-only` to find code or text while leaving the GPU available. It returns excerpts and source locations. The following tests started a persistent process with GPU visibility disabled, indexed 3,535,594 bytes of CPython source and then asked one question at a time. The timer includes sending the question and receiving the JSON and excerpts. The harness also checked the returned text against its source offsets. A hit here means finding the requested lines.

| Task | Token limit | Old index | New index | Old median | New median |
|---|---:|---:|---:|---:|---:|
| Class and method, 300 queries | 128 | 97/300 | **300/300** | 1.584 ms | **0.139 ms** |
| Same 300 queries | 512 | 258/300 | **300/300** | 2.280 ms | **0.134 ms** |
| Unique function name, 200 queries | 512 | 200/200 | 200/200 | 2.102 ms | **0.164 ms** |
| Ten-word documentation quote, 200 queries | 512 | 200/200 | 200/200 | 2.418 ms | **0.180 ms** |

The 128-token test uses Python methods with common names such as `read`. Every name occurs on at least three methods. Each exact class and method pair occurs once. The two versions used identical questions from a held-out half of 633 candidate pairs. With the new index, the median excerpt used 51 tokens, down from 122. The old index found the method alone 124 times. A full hit requires the class too. Searching by exact spelling and indentation can resolve these names without ranking every line.

Starting the process cost 226–326 ms across these studies, including 30–39 ms to index the source. The new index generally added 5–8 ms to construction. Long-tail latency remains an issue for quotes. The 95th percentile was 4.50 ms with the new index and 4.27 ms with the old one.

Use `study-method-128-a` and `-b`, `study-method-512-a` and `-b`, and `study-method-named-a` and `-c`. The original index was run inside the new CPU-only wrapper for parity. The named study includes the later quote lookup change. A unique adjacent declaration can shorten the excerpt considerably. Inspect the returned lines when a complete function body is needed.

### Repeated quotations and short excerpts

A later test exposed a problem with lines of documentation that differ only by an operator. The word index could treat `a > b` and `a >= b` as equal. Perigee now checks spelling and punctuation when several locations match the words. When several signatures share an opening sentence, it tries to fit them together before ranking the rest of the file.

In 512 documentation lookups with a 512-token budget, both builds found the target definition in every request on both passes. Each pass used 500 distinct question strings. The same quotation can refer to different functions, so locating the target does not guarantee a unique answer. The median latency changed little, from 0.140 to 0.137 ms. The 95th percentile fell from **2.275 to 0.164 ms**. Total time for one pass averaged 186.19 ms before and 72.94 ms after. The sum of excerpt lengths fell from 55,310 to 38,171 tokens.

For a second check we removed requests with a question string from `study-method-named-c`. This left 325 lookups and 322 distinct queries per pass. The 95th percentile was 1.968 ms before and 0.164 ms after. All passed. These are CPU timings from separate launches of the same Python corpus. Other activity and clock speed can affect the time. The 95th percentile uses the nearest rank across the two passes.

| Source budget | Previous search | Updated search | Studies |
|---|---:|---:|---|
| 512 tokens | 512/512 | 512/512 | `study-quote-old`, `study-quote-old2`, `study-compact-512`, `study-compact-b` |
| 128 tokens | 505/512 | 512/512 | `study-quote-small-old`, `study-compact-128` |
| 64 tokens | 477/512 | 508/512 | `study-docs-tiny-old`, `study-compact-64` |

The shorter budgets each used one pass. At the smallest limit, repeated descriptions and long signatures can still exceed the budget. For an explicit question about symbol names, the result may contain only the matching declaration lines. Use the returned source locations for more context.

### When the question has no literal match

A separate 48-question test asked for functions indirectly. Literal ranking found the target on 15 questions. Asking Muse for search terms first raised that to 38. Median latency by group went from roughly 3 ms to 0.82–0.87 seconds. With automatic expansion, 39 of 48 other questions located the right definition. See `study-code-final`, `study-code-plus` and `auto-ambiguous`. These are source coverage tests on one language.

On a synthetic 1,047,552-token ledger, `study-search-final` selected up to 256 source tokens per request. It found all required lines on 512 coverage checks and answered 56/56 questions correctly across two passes, including two absent-key questions. Median response time on single record lookups was 506 ms and on record pairs was 649 ms. These tasks use distinctive keys. A search can miss evidence, and this result does not measure reading a million tokens with attention.

## Continuations and cached work

| Experiment | Result | Interpretation |
|---|---|---|
| `study-sessions`, 8,192-token retry | 49.35 → **2.07 ms** | One-token request. The new engine kept all 8,192 input tokens. |
| Same session, change 16 tokens | 70.10 → **27.01 ms** | One-token request after the edit. |
| Same edit after restoring RAM | 66.24 → **27.09 ms** | The save and restore themselves got slightly slower, from 32.34 and 18.13 ms to 34.25 and 19.39 ms. |
| `study-startup`, 16 medium-effort requests per mode | 161.65 → **32.30 ms** to first token | Preparing the common header helped a running process. Launch to completion for the first request stayed around 5.66 seconds. |
| `study-worker`, twelve groups of eight | 51.44–56.34 → **6.64–6.87 seconds** | Keeping one worker alive avoided eleven reloads. Both paths classified 95/96 correctly per pass. |

These are earlier diagnostic timings without the full desktop activity checks. Session trials used four repetitions. Seeded code and prose requests reproduced their tokens on all eight unchanged retries. Changing the seed changed the sequence on all eight. First-token latency may include hidden reasoning. In the header test, time to visible text moved from 891 to 751 ms for medium effort, with little benefit at a different effort.

In `study-first-visible`, a running 8K worker answered all 30 arithmetic requests correctly. Across the 12 matching medium-effort requests per mode, median time to the first internal token was 162 ms with the ordinary header and 32 ms with the prepared one. The first visible text appeared at 901 ms and 769 ms. Preparation moves work into startup. The median time from launch through the first complete reply was 4.47 s and 4.54 s. The prepared mode used 1,025.1 MiB of shared memory, just above the review threshold. Treat these as diagnostic timings.

## Correctness checks and limits

Tokenization, next-token agreement and task grades answer different questions.

- In `study-tokens`, 476/476 encoded sequences matched the reference tokenizer and round-tripped, including nine chat prompts. A separate check of the updated build in `study-tokens-current` also matched all 167,575 token IDs and recovered the input text. The original engine round-tripped the strings but matched only 101 token sequences. This stress corpus includes long runs of identical characters and multilingual text. An extreme 65,536-space string took 15.75 ms to encode, down from 67.33 seconds. Ordinary prompts do not show a gain of that size.
- In `study-fidelity`, the external llama.cpp ROCm scorer replayed each engine's chosen history one position at a time for four tasks. It ranked 2,598 of 2,602 updated Perigee tokens first (99.85%) and placed the other four within the top 16. The original engine scored 2,708 of 2,716 (99.71%). The histories and lengths can differ. Small changes in floating-point order can move close choices across a decision boundary.
- These checks do not prove equivalent answers for arbitrary prompts. In particular, tests capped at an output length measure throughput. A completed chat response or a passing generated program needs separate grading.

## Feed-forward kernel timing

The engine can combine two partial matrix products and apply the feed-forward gate in the same GPU kernel. This removes a trip through GPU memory. In `study-gates-real` the fused version was faster in **182 of 196 pairs**. The benchmark used real Q4_K weights from layers 0, 12, 25, 38 and 51. The order alternated within each set of 28 timing pairs. All **202,874,880** FP16 output values checked across the five layers and seven block sizes matched the two-stage calculation bit for bit.

| Input rows | Faster pairs out of 28 | Median time saved in this calculation |
|---:|---:|---:|
| 16 | 27 | 2.08% |
| 32 | 28 | 7.66% |
| 64 | 28 | 4.19% |
| 128 | 24 | 3.45% |
| 256 | 28 | 2.09% |
| 512 | 26 | 4.31% |
| 1,024 | 21 | 4.77% |

The percentage is the median of the individual paired reductions. This benchmark measures one part of a transformer layer. Whole requests also spend time in attention, other matrix products, token selection and orchestration.

### Why a faster kernel stayed in the benchmark

In `study-projections` two 16-row matrix products checked 2,342,912 FP16 outputs against the original calculation across 11 layers, with no differing bits. Each narrowed projection beat the original in 37 of 40 timing pairs. The median time reductions were 7.4% and 6.1%. A second measurement with the standalone benchmark, `study-proj-release`, found smaller reductions of 5.7% and 2.8%.

In a separate development check of complete requests, each implementation won 16 of 32 pairs and both generated identical tokens. The total time difference was under 0.1%. The shipping engine keeps the existing 32-column projection. Only the GPU benchmark includes the experimental 16-column version.

## Machine and comparison method

- AMD Radeon RX 7900 XTX, 24 GiB, gfx1100. Ryzen 7 5700X3D, 64 GiB system memory. Windows build 26300, driver 32.0.32031.5009. Python 3.11.4.
- The local runs use the same [Muse Glimmer 1.5 30B](https://dev.meta.ai/docs/muse-glimmer/deploy) Q4_K target. DFlash runs add the matching 2.8B assistant. [Model hashes](fetch.py) and [engine launch settings](runtime.py) are pinned. The original engine comes from `540f0ef74e0965ee152b52358832992cbe6aaedc` in the Blood checkout or `038917bcf7c43e1e73dfaa4ff3b224a33697503b` in the monorepo.
- For both exact suites, all engines received identical token IDs, output caps and a 32,768-token context. Sampling was greedy with medium reasoning, seed 19770423 and a fixed chat date. The cache used FP16. An untimed 128-token request preceded measurement. All engines ran separately. Model load and warmup are excluded from the suite times.
- Perigee used hybrid verification and a 1,024-token prompt block. The original planner requested 10 DFlash tokens and could grow to 15. [Carnelian](https://github.com/android-imdad/Carnelian/tree/efc077c9c56449efb5ed4a1ab2e0df322d9572dc) used a 2,048-token block, 15 DFlash proposals and suffix prediction disabled. [RDNA-FAST v1.2.16](https://github.com/serrynaimo/RDNA-FAST/tree/f4005fc5147c2f33e1ec85c7961bb82bf2212ef4) and [llama.cpp b13802](https://github.com/ggml-org/llama.cpp/releases/tag/b13802) ran with 15 proposals and host embeddings. These settings were chosen for local performance and fit. Transport is a persistent local pipe for Perigee and Carnelian, and loopback HTTP for llama.cpp and RDNA-FAST.
- Peak dedicated memory in `study-transform` was 17.55 GiB for Perigee, 17.73 GiB for Carnelian, 17.50 GiB for RDNA-FAST and 17.64 GiB for llama.cpp. Carnelian also used up to 892 MiB of shared memory. Process readiness depended on the file cache and on how much initialization each engine performed before reporting ready.

## Inspect the data

The ZIP contains **136 studies and 143,557 records**, including load records, throughput tests and repeated measurements. Its SHA-256 is `c38c26575ae8474d219c5e54fd74dc198ac18d85759975bcd4d687ca877febe4`. The [Windows service CSV](windows-0.1.0.csv) and [repeat](windows-0.1.0-repeat.csv) are separate. The repeat used the rebuilt desktop package after a Git compatibility message changed. All 16 answers matched the original run. Median warm completion was 218 ms with the helper and 1,130 ms without it.

Run the following commands from this directory with Python 3.11 or later. No model or GPU is needed.

```powershell
python .\perigee_archive.py .\results\perigee-7900xtx.zip
python .\perigee_archive.py .\results\perigee-7900xtx.zip --list
python .\perigee_archive.py .\results\perigee-7900xtx.zip --activity --study study-app-transform | ConvertFrom-Csv | Format-Table
python .\perigee_archive.py .\results\perigee-7900xtx.zip --study study-app-transform
python .\perigee_archive.py .\results\perigee-7900xtx.zip --study study-outcomes --table loads.csv | ConvertFrom-Csv
```

The archive includes visible replies for the paired tasks and fingerprints of the underlying token sequences. To recompute the input fingerprints from scratch, follow [the reproduction guide](PERIGEE-BENCH.md). A hash can establish equality with a recorded sequence. It cannot independently judge the truth of an answer.
