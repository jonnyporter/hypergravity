# Perigee on the Radeon RX 7900 XTX

**Eight exact file edits took 23.45 seconds with Perigee and 39.96 seconds with Carnelian.** Both engines returned the same correct files in 32 of 32 paired requests. This is 41.3% less elapsed time for Perigee, or 1.70 times as many sets per unit of time.

Use that comparison with the workload and GPU named. Results vary by task. The faster of the two tested Carnelian settings used DFlash without suffix matching.

## Same PC, same prompts

Each time is the mean number of seconds to finish a full warm set. The first two rows use four passes over the same prompts across two launches, in opposite engine order. The last row uses two passes. Repeating a prompt measures timing variation and does not increase the number of unique tasks.

| Warm set | Perigee trial | Carnelian DFlash | Carnelian DFlash with suffix matching | Correct per pass in the same order |
|---|---:|---:|---:|---|
| Eight exact file edits | 23.45 s | 39.96 s | 70.06 s | 8, 8, 8 |
| Six structured tasks | 10.38 s | 14.84 s | 15.45 s | 6, 6, 6 |
| 64 GSM8K questions | 56.23 s | 76.45 s | 84.28 s | 61, 62, 61 |

Perigee finished the structured tasks in 30.1% less time. Twenty of the 24 answers matched the faster Carnelian setting byte for byte. All passed the task checks. On math, Carnelian answered one more question correctly on each pass. Perigee returned 65.1 correct answers per minute and Carnelian returned 48.7. The math run used low effort, one question at a time and a 1,024-token output limit.

The machine ran Windows 11 build 26300 with driver 32.0.32031.5009, an RX 7900 XTX with 24 GiB, a Ryzen 7 5700X3D and 64 GiB of memory. The target was Muse Glimmer 1.5 30B INT4 Q4_K, with a DFlash-2 2.8B Q4_K helper. The paired tests used a 32,768-token context, FP16 cache, greedy decoding and up to 15 draft tokens. Carnelian was version 2026.12.15. Service startup, model loading and desktop rendering are outside those timers. The data includes peak shared memory and activity from other GPU engines.

## Generation speed

- With the default sampler, Perigee generated **137.8 tokens per second** across 16 mixed prompts and two seeds. Each response was capped at 320 tokens and includes reasoning. This test measured speed only.
- A single Python prompt repeated four times reached a median 196.5 tokens per second, compared with 137.1 for Carnelian. The check covered syntax and the requested signature. A prose prompt reached 162.9 and 115.4 respectively. Prose quality was ungraded and lengths differed.
- Exact edits reuse much of the input and can run much faster. Their rates would overstate the speed of ordinary text generation.

## Earlier comparison with five engines

This separate trial used an earlier Perigee binary. All 80 edits passed. Keep all five times together when comparing them.

| Engine | Mean seconds per eight edits |
|---|---:|
| Perigee, earlier trial | 26.62 |
| Carnelian DFlash | 40.26 |
| Original Perigee | 43.94 |
| RDNA-FAST 1.2.16 | 50.61 |
| llama.cpp b13802 on ROCm | 50.98 |

The Basalt entries in the JSON point to community reports for RTX 5080 and 5090 systems. GPU, operating system, model format, cache and measurement method differ. Keep these reports out of same-machine rankings.

## Windows app check

The packaged 0.1.0 service completed four short prompts twice in each configuration. The median warm request took 219 ms with the helper and 1,143 ms without it. All 16 answers were correct. Median time to the first visible text was 204 ms and 994 ms. Loading took 3.80 and 3.67 seconds respectively. Peak dedicated memory use was 17.41 and 15.57 GiB. These short checks verify the packaged service. They do not predict speed for longer conversations.

A second run after rebuilding the installers returned the same 16 answers. It took 218 ms with the helper and 1,130 ms without it. The time to first visible text was 203 ms and 984 ms. The JSON keeps the two runs separate under `windows_service` and `windows_service.repeat`.

The comparison harness and the installed app use distinct executables. Their SHA-256 values are under `engine` in the JSON. The helper is optional. Turn on **Use helper models** in **Settings → Models** and reload Muse to use it.

## Files and verification

- [benchmarks.json](benchmarks.json) contains all headline metrics, trials, settings, machine details, model hashes and source links.
- [comparisons.csv](comparisons.csv) and [samples.csv](samples.csv) contain 11 summary rows and 304 individual requests from the timed edit, task and prompt studies.
- [math.csv](math.csv) contains six complete passes. [sampling.csv](sampling.csv) contains 96 requests in three sampling modes. [windows-0.1.0.csv](windows-0.1.0.csv) and [windows-0.1.0-repeat.csv](windows-0.1.0-repeat.csv) each contain 16 service checks.
- The [full measurement archive](../../../engines/perigee-hip/bench/results/perigee-7900xtx.zip) contains 143,557 records across 136 studies. Follow the [reproduction instructions](../../../engines/perigee-hip/bench/PERIGEE-BENCH.md) and see the [detailed results](../../../engines/perigee-hip/bench/PERIGEE-RESULTS.md).
- The separate [Thinkingless experiment](experiments/thinkingless/README.md) used an experimental adapter and a different sampling protocol. It is outside the app comparison.

From the project root, use Python 3.12 to check these exports against the measured data.

```sh
python engines/perigee-hip/bench/publish.py --check
```

The schema version is 1. The JSON includes more precision than the displayed numbers. Use `mean_seconds` for a complete set and `median_decode_tps` for a single prompt. For a fixed workload, time saved is one minus the Perigee time divided by the baseline time. Throughput ratio is the baseline time divided by the Perigee time.
