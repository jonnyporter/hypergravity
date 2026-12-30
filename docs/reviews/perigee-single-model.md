# Perigee with one model on an M4 Max

December 30, 2026. MacBook Pro (Mac16,6), Apple M4 Max with 14 CPU cores and 32 GPU cores, 36 GB unified memory, macOS 27.2.1. Hypergravity 0.1.0 build 20 and LM Studio 0.4.32+3 loaded the same 4-bit Glimmer 1.5 30B files. Perigee used Apple MLX 0.33.0. LM Studio's runtime package 1.17.0 contained Apple MLX 0.32.5.

The target is 20% less time on each prompt. The target column is 80% of LM Studio's elapsed time. A lower total cannot establish a win on every prompt. This is a fixed-length latency test. Different replies can take different paths through the model. Matching replies here say nothing about correctness on new tasks.

## Text lookup, no assistant

The Perigee worker can recognize repeated phrases within a single request. It checks several proposed tokens in one pass. Perigee started each request with an empty cache. LM Studio used its own cache policy. The test had no extra model, prior answers, examples from other requests or project files. LM Studio ran without a draft. Both sides had a three-second pause between requests in orders C and D.

| Prompt | Perigee | LM Studio | Less time | 20% target | Reply text |
| --- | ---: | ---: | ---: | ---: | --- |
| Python | 5.327 s | 6.630 s | 19.6% | 5.304 s | Differed |
| JSON tool calls | 3.521 s | 6.795 s | 48.2% | 5.436 s | Differed |
| Math | 5.629 s | 6.459 s | 12.9% | 5.168 s | Differed |
| Inventory | 5.494 s | 11.101 s | 50.5% | 8.881 s | Matched |
| Total | 19.972 s | 30.986 s | 35.5% | 24.789 s | |

Perigee met the target on two of the four prompts. The total difference was 11.014 seconds. For Python, cutting another 23 milliseconds would have met this sample's threshold. That small gap can reverse between runs. Math needed another 461 milliseconds. Inventory accounted for just over half the overall time saved. These are results for four particular prompts, including highly repetitive outputs.

The lookup and direct Perigee modes returned identical token IDs for each of the 24 timed requests in each mode. One excluded Python warmup in order C followed the same alternate token sequence as the DFlash2 runs. The selection of verification blocks can change with timing. A match here does not guarantee bitwise agreement on other runs. LM Studio returned text and counts, so only text could be compared across the two applications.

## Direct control

Here we disabled both text lookup and helper models in Perigee. Both engines ran without an assistant. There were no pauses between requests in orders A and B.

| Prompt | Perigee | LM Studio | Less time | 20% target | Reply text |
| --- | ---: | ---: | ---: | ---: | --- |
| Python | 6.328 s | 6.899 s | 8.3% | 5.519 s | Differed |
| JSON tool calls | 6.548 s | 6.993 s | 6.4% | 5.594 s | Differed |
| Math | 6.178 s | 6.526 s | 5.3% | 5.220 s | Differed |
| Inventory | 9.186 s | 12.104 s | 24.1% | 9.683 s | Matched |
| Total | 28.240 s | 32.521 s | 13.2% | 26.017 s | |

Perigee met the target on one of the four prompts. The total difference was 4.281 seconds.

## Optional helper

In the same A and B orders, we also allowed text lookup and loaded DFlash2. This compares two configurations of Perigee. The timing includes both changes. The one-model lookup trials used different pauses, so do not subtract them to estimate the effect of the helper alone.

| Prompt | Accelerated | Direct | Token IDs |
| --- | ---: | ---: | --- |
| Python | 2.408 s | 6.328 s | Differed |
| JSON tool calls | 2.096 s | 6.548 s | Matched |
| Math | 2.352 s | 6.178 s | Matched |
| Inventory | 4.626 s | 9.186 s | Matched |
| Total | 11.483 s | 28.240 s | |

This configuration used 59.3% less total time. The split on Python prevents claiming identical output across all four tasks.

## Run order and variation

Each process warmed all four prompts and repeated them in three timed rounds. Tables above use six measurements per prompt, adding the four medians before rounding. This table sums the three-run medians in each process. Thermal pressure is the highest sampled macOS thermal pressure level for the process. Every process started at level 0. Timing includes loopback requests and excludes model loading and the chat interface.

| Order | Configuration | Sum | Peak thermal level | Peak compiler CPU | Change in swap-outs |
| --- | --- | ---: | ---: | ---: | ---: |
| A | Perigee DFlash2 | 11.568 s | 0 | 0.0% | 0.00 GB |
| A | LM Studio | 33.501 s | 2 | 0.0% | 0.00 GB |
| A | Perigee | 28.278 s | 2 | 0.0% | 0.00 GB |
| B | Perigee | 28.213 s | 2 | 0.0% | 0.00 GB |
| B | LM Studio | 30.818 s | 2 | 0.0% | 0.00 GB |
| B | Perigee DFlash2 | 11.453 s | 0 | 0.0% | 0.00 GB |
| C | Perigee lookup | 20.017 s | 2 | 0.0% | 0.00 GB |
| C | LM Studio | 31.079 s | 2 | 0.0% | 0.00 GB |
| D | LM Studio | 30.910 s | 2 | 0.0% | 0.00 GB |
| D | Perigee lookup | 19.951 s | 0 | 0.0% | 0.00 GB |

The original three-repeat trial overlapped a Swift build. It measured 35.830 seconds versus 36.329 seconds, with LM Studio quicker on three of four prompts. The repeat used the same direct path. Build 20 did not change that MLX worker. Differences between the trials cannot be attributed to a new engine optimization.

[120 individual measurements](perigee-requests.csv) · [Method and reproduction](../../bench/local/README.md#one-model-and-an-optional-assistant) · [Earlier requests](perigee-local-requests.csv) · [Separate comparison with nanoattention](../plan/perigee-metal-tree.md)

## What limited single-token generation

The 52 text layers and output head contain about 14.91 GB of tensor data including quantization parameters. We counted the payloads from the checkpoint headers, excluding the 0.76 GB input embedding table and 1.71 GB outside the text model. This estimate is different from the 17.4 GB folder size. It excludes cache traffic and other overhead.

Apple [lists 410 GB/s](https://support.apple.com/en-us/121553) for the 32-core GPU model of the M4 Max. Apple also [describes the bandwidth limit on token generation](https://machinelearning.apple.com/research/exploring-llms-mlx-m5). At that peak rate, streaming 14.91 GB once would take about 36.4 ms. That would mean 4.62 seconds for the 127 steps after the first token, before accounting for reading the prompt, attention or any other work. This is an optimistic estimate for one ordinary token at a time. It is not a hardware bound on all decoding methods.

We ran the [isolated probes](../../bench/local/perigee_probe.py) at nominal thermal pressure on this Mac. The projection replay used real weights and synthetic inputs. The step probes timed lazy GPU evaluation after preparing each graph on the 49-token Python prompt.

| Work | Median |
| --- | ---: |
| All dense projections, independent inputs | 40.26 ms |
| One token | 47.13 ms |
| Two positions | 48.29 ms |
| Four positions | 58.51 ms |
| Six positions | 59.43 ms |
| Eight positions | 59.73 ms |
| Eight positions with a branch mask | 59.74 ms |

The projection replay omits operations and dependencies in the full model. These values cannot be subtracted to get an exact overhead breakdown. Six positions cost 1.26 times as much as one. The model needs to accept enough extra tokens to cover the cost of checking guesses, discarding misses and updating its cache.

We tested packing the query, key, value and gate projections together and the feed-forward gate and up projections together across eight layers. Over 20 alternating-order samples, the selected operations took 4.025 ms separately and 4.065 ms packed. Results were equal on the test input. Even before including setup, splitting and memory costs, this provided no measured advantage. We left the app unchanged.

## Does shorter text matching help?

The [separate screen](perigee-lookup-probe.csv) ran eight raw prompts in three modes for 128 tokens per prompt. It used one sample per mode, switching which mode ran first. It included first-use overhead and reached thermal level 2. Use this screen for token checks and to identify promising follow-up experiments. The samples are unsuitable for a speed claim.

| Prompt | Extra tokens accepted with normal lookup | With two-token lookup |
| --- | ---: | ---: |
| Python | 26 | 26 |
| JSON tool calls | 70 | 69 |
| Math | 17 | 21 |
| Inventory | 78 | 77 |
| Swift | 6 | 8 |
| Translation | 0 | 0 |
| CSV formatting | 28 | 34 |
| Log diagnosis | 55 | 67 |

The existing three-token lookup produced all 1,024 of the direct tokens in this screen. The two-token alternative changed the Python sequence at position 74, counting from one. Its full Python output hash matched the alternate sequence from the helper trials. Neither a different sequence nor a matching one establishes answer quality. We left the two-token change out. A useful next test is a lower-cost two-row verification path on short matches, paired with repeated checks of the logits near the first disagreement.
