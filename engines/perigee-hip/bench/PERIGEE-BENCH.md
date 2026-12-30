# Reproduce the Perigee measurements

[Results and interpretation](PERIGEE-RESULTS.md) | [Local test files](README.md#pinned-files)

Run the following in PowerShell from this benchmark directory. Use one experiment at a time. The tools start local child processes and loopback servers. Logs and prompt IDs stay under the chosen output directory. Avoid concurrent 3D or inference workloads, and use the same display arrangement and power settings for every run. Long-context, queue and reference runs can take hours in total.

## Inspect the published measurements

These checks use Python 3.11+ and its standard library. They work without a GPU or a model load.

```powershell
python -m unittest discover -s .
python .\perigee_archive.py .\results\perigee-7900xtx.zip
python .\perigee_archive.py .\results\perigee-7900xtx.zip --list
python .\perigee_archive.py .\results\perigee-7900xtx.zip --activity | ConvertFrom-Csv | Format-Table
python .\perigee_archive.py .\results\perigee-7900xtx.zip --activity --study study-transform | ConvertFrom-Csv
python .\perigee_archive.py .\results\perigee-7900xtx.zip --study study-transform
python .\perigee_archive.py .\results\perigee-7900xtx.zip --study study-fp-perigee --table basalt.csv | ConvertFrom-Csv
```

The checker reads the ZIP directly and leaves no extracted files. The archive contains measured CSVs, settings and visible answers for the paired comparisons. It excludes the local Python library, raw token streams, model files and process logs. A SHA-256 manifest detects changed files. The checker also recomputes paired grades and decode rates, validates request counts, reconciles batch summaries with individual results and checks reuse counters on full reads. A fingerprint proves agreement with recorded inputs only when checked against the actual token IDs. Supply a regenerated `inputs.json` below to make that check.

Use `--activity` to see which comparisons ran while other applications occupied the GPU. It covers paired requests, queues, GSM8K and Basalt workloads. Add `--study` to select one. The export reports the maximum background load on one physical GPU engine over each measured interval, together with the range of shared GPU memory peaks. Paired comparisons use memory per launch. Queue counters cover the process. Basalt counters cover each timed interval. The review applies to a configuration across the whole study. Missing counters are flagged.

For timing comparisons we require every measured interval to stay below 20% mean activity on the busiest competing GPU engine, with peak shared GPU memory below 1,024 MiB and a range under 512 MiB. These thresholds screen for interference. They cannot identify who used the desktop, establish that the model was paged out or rule out all noise.

## Prepare the binaries

Use a Windows gfx1100 machine with a compatible AMD HIP toolchain, Windows SDK, MSVC C++ headers, Windows ICU and enough local memory. The tests use the two model files pinned in [fetch.py](fetch.py) and the ROCm and Vulkan builds pinned in [runtime.py](runtime.py). Keep the original ZIPs for verification. The `hypergravity-runtime` directory should be next to the checkout. Set `PERIGEE_RUNTIME` to select a different folder. This guide assumes the files have already been provisioned. No measurement command downloads model files.

```powershell
$engine = if (Test-Path ..\perigee\trial.cpp) { Resolve-Path ..\perigee } else { Resolve-Path .. }
$rt = python -c "import runtime; print(runtime.RUNTIME)"
$base = Join-Path $rt ("runs-" + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Path $base | Out-Null
$model = python -c "import fetch; print(fetch.ROOT / fetch.MODEL)"
$draft = Join-Path (Split-Path $model) ('dflash-' + (Split-Path -Leaf $model))
$env:PATH = python -c "import runtime; print(runtime.environment('rocm-10.0')['PATH'])"
& "$engine\build.ps1" -Target all
& "$engine\bin\perigee_tests.exe" $model $draft
& "$engine\bin\perigee_bench.exe" $model --check
python .\perigee_native.py --live
# Alternative when the desktop needs more VRAM
python .\perigee_native.py --live --host-embeddings
& "$engine\build_reference.ps1" -OutputDirectory "$base\reference" -CompareLookup
$before = Join-Path $base 'reference\perigee_trial.exe'
```

The reference builder exports the original engine from local Git history. It uses revision `540f0ef74e0965ee152b52358832992cbe6aaedc` in the standalone tree and `038917bcf7c43e1e73dfaa4ff3b224a33697503b` in the monorepo. Only the measurement adapter, build flags and executable manifest come from the working tree. `-CompareLookup` also builds a CPU check against the original lookup implementation. For detached source copies, run this step from the corresponding Git checkout.

The native checks cover CPU allocation plans, malformed files, UTF-8, tool calls, cancellation, stop strings, retries and snapshot integrity. The GPU checks compare small computations with independent references, including double-precision attention, sliding windows, tree branches, quantized KV and private histories. Close any other instance holding the model before live GPU tests.

### Check the fused feed-forward calculation

Run this smaller GPU experiment in isolation. It does not load the full model. The benchmark takes the real gate and up projection weights from layers 0, 12, 25, 38 and 51 and uses a fixed seed for the input activations. It compares each FP16 output against the corresponding separate operations before timing. There are 28 paired samples per width. Each pair alternates which implementation runs first, with five warmup launches before each measurement. The first five widths use the verifier path and the two largest widths use the prompt path.

```powershell
$probe = New-Item -ItemType Directory -Path "$base\study-gates"
& "$engine\bin\perigee_bench.exe" $model --gates | Set-Content -Path "$probe\gates.csv" -Encoding ascii
if ($LASTEXITCODE) { throw "The gate check failed." }
Import-Csv "$probe\gates.csv" | Group-Object rows | Select-Object Name,Count
```

Each timing is the average microseconds per launch sequence in that half of the pair. A split sample includes the separate activation kernel. Compute the saving as `100 * (1 - fused_us / split_us)` per pair, then take the median per width. The number of checked channels is repeated on all rows of a width. Count it once. Weight loading and the exact comparisons are outside the timed section. A microbenchmark cannot predict the speedup of a whole request.

### Standalone projection check

Run `& "$engine\bin\perigee_bench.exe" $model --projections` to compare the production 32-column matrix kernel with the 16-column candidate. It checks all 16 × 6,656 outputs at each of two input widths for layers 0, 5, …, 50. A mismatched bit fails the run. Each width produces 40 pairs. Calculate the median of `100 * (1 - narrow_us / wide_us)` for each input width. The output projection and feed-forward down projection have input widths 4,096 and 19,968 respectively. The engine keeps the original path because the paired complete requests were tied. The test executable accepts `--help` and honors `PERIGEE_RUNTIME` if the model path is omitted.

## Matched comparisons

Preparation uses the same local llama.cpp b13741 executable, template and tokenizer, with CPU-mapped weights, no repacking and no GPU offload. The preparation subprocess has `HIP_VISIBLE_DEVICES=-1`. A no-device message in this log is expected. Its model load should report `offloaded 0/53 layers`. This setting is local to tokenization. Timed GPU workers use their normal device options.

Each paired launch gets the same unmeasured 128-token warmup. A fresh `inputs.json` includes the editing tasks, the structured tasks and the prompt-length controls even if the first comparison runs only two workloads. The first command creates all prompt IDs with the local llama.cpp reference tokenizer. It also verifies file and archive digests. Later runs reuse those IDs. The paired tasks use seed 19770423, temperature zero, medium effort, date 2026-12-28 and 32,768 context positions. Keep the same CPython installation when reproducing the long prompts. The recorded one was 3.11.4.

```powershell
python .\perigee_duel.py --verify --before $before --output "$base\study-base" --configs before-base after-base rocm-base vk-base --cases fixed128 code --rounds 2 --repeat 3 --telemetry
$ids = Join-Path $base 'study-base\inputs.json'
python .\perigee_archive.py .\results\perigee-7900xtx.zip --inputs $ids
python .\perigee_duel.py --before $before --inputs $ids --output "$base\study-hybrid" --configs before after rocm5 rocm10 rocm15 vk5 vk10 vk15 --cases fixed128 code prose edit client --rounds 2 --repeat 3 --telemetry
python .\perigee_duel.py --inputs $ids --output "$base\study-resident" --configs after rocm10 rocm15 vk10 vk15 --cases fixed128 code prose edit client --llama-host-embeddings --rounds 2 --repeat 2 --telemetry
python .\perigee_duel.py --before $before --inputs $ids --output "$base\study-heldout" --configs before after rocm15 vk15 --cases extract join ledger events routes patch --llama-host-embeddings --rounds 2 --repeat 2 --telemetry
python .\perigee_report.py "$base\study-hybrid" --output "$base\summary.md"
```

- Use fresh directory names on each run. Stop on any nonzero exit. If Windows performance counters are unavailable, omit `--telemetry` and report missing memory samples.
- `before` runs the original hybrid planner with its historical default of 10, which could expand to 15. `after` uses the updated hybrid planner with a 15-token ceiling. The target confirms every proposed token. The numbers on external configurations are maximum DFlash draft lengths.
- All four base modes omit the draft and disable lookup. For ablations use `after-base pure linear after` to test the target alone, linear DFlash alone, DFlash with text lookup and the full tree with lookup. `rocm-lookup` and `vk-lookup` use llama.cpp prompt lookup without the helper.
- The shared model is Q4_K. All full-attention KV in this grid is FP16. The lower-memory llama.cpp control puts the input embedding table in host memory and keeps transformer layers and KV on the GPU. Model placement is checked from launch logs. The active GPU, server build, driver and level of desktop memory use matter.
- Round two reverses engine order. A seeded shuffle changes task order within each repetition. All paired requests start with zero cached input. Wall time covers the request and returned tokens over JSON Lines or local HTTP. Engine prompt times have different instrumentation. Decode rate is `(output_tokens - 1) / decode_seconds`. Counts include model reasoning and termination. The reported rate is distinct from time to a visible, correct answer.
- `fixed128`, `code8k` and `prose30k` are throughput tests. The code task checks its syntax and signature and compares the entire syntax tree with a reference. The text task still needs human review. Edits must be complete, terminate normally and reproduce the full expected file after CRLF normalization and at most one trailing newline difference. The six held-out tasks use the independent checks in [perigee_tasks.py](perigee_tasks.py).

### Greedy requests with input tables in system memory

Use the same token bank `$ids` as above. `after-base` disables drafting and lookup. `after` enables both. Interpreting a request that reaches its cap requires a separate answer check.

```powershell
$compact = @('--inputs', $ids, '--host-embeddings', '--prefill-chunk', 1024, '--telemetry', '--yield-mib', 8192, '--reserve-mib', 1536, '--stop-busy-pct', 20, '--idle-wait', 90, '--repeat', 1, '--stop-shared-mib', 1024, '--restarts', 2)
python .\perigee_duel.py @compact --output "$base\study-compact-focus" --context 8192 --idle-mib 18550 --configs after-base linear pure after --cases code prose edit client fixed128 --rounds 2
python .\perigee_duel.py @compact --output "$base\study-edit-host32" --context 32768 --idle-mib 18680 --configs after --cases timeout rename paths units storage shipping schedule badges --rounds 2
python .\perigee_duel.py @compact --output "$base\study-structured-host32" --context 32768 --idle-mib 18680 --configs after --cases extract join ledger events routes patch --rounds 2
```

## Additional engines on the same card

Use separate clean checkouts of [RDNA-FAST v1.2.16](https://github.com/serrynaimo/RDNA-FAST/tree/f4005fc5147c2f33e1ec85c7961bb82bf2212ef4) and [Carnelian v2026.12.15](https://github.com/android-imdad/Carnelian/tree/efc077c9c56449efb5ed4a1ab2e0df322d9572dc). Both local controls use TheRock ROCm 10.2.0 for Windows gfx110X. The tested archive `therock-dist-windows-gfx110X-all-10.2.0.tar.gz` has SHA-256 `c83ed503b77ab8aa72116d5c9236cdec387d2c7ebf4dbde8bcd90676f7e458e1`. Keep the build output outside the checkouts. Use CMake 3.31 and Ninja for RDNA-FAST. The build helper includes an isolated compatibility header for MSVC 14.29. All three engines use the same Meta Muse Glimmer 1.5 INT4 Q4_K target and DFlash-2 draft. The [RDNA-FAST deployment recipe](https://github.com/serrynaimo/RDNA-FAST/blob/f4005fc5147c2f33e1ec85c7961bb82bf2212ef4/docs/models/muse-glimmer-1.5.md) also supports NVFP4. The published RX 7900 XT numbers use NVFP4, different prompts and temperature 1. They belong in a separate comparison.

```powershell
$lab = Join-Path $rt 'perigee-lab'
$env:PERIGEE_RDNA_BUILD = Join-Path $lab 'rd-build'
$env:PERIGEE_ROCM102 = Join-Path $lab 'rocm102'
foreach ($phase in 'configure','build','version') {
    & .\build_rdna_fast.ps1 -Source "$lab\rdna-fast-1216" -OutputDirectory $env:PERIGEE_RDNA_BUILD -Rocm $env:PERIGEE_ROCM102 -Phase $phase
}
& .\build_carnelian.ps1 -Source "$lab\carnelian-1215" -OutputDirectory "$lab\car102" -Rocm $env:PERIGEE_ROCM102
$car = Join-Path $lab 'car102\strata-glimmer.exe'
foreach ($dll in 'amdhip64_7.dll','amd_comgr.dll','rocm_kpack.dll') {
    Copy-Item -LiteralPath "$env:PERIGEE_ROCM102\bin\$dll" -Destination (Split-Path $car)
}
python .\perigee_duel.py --inputs $ids --output "$base\study-resident-set" --carnelian $car --llama-host-embeddings --rounds 2 --repeat 2 --configs after car15-pure car15 rdna15 rocm-new15 --cases fixed128 code prose edit client rate4k --car-chunk 2048 --prefill-chunk 1024 --yield-mib 4096
python .\perigee_duel.py --before $before --inputs $ids --output "$base\study-transform" --carnelian $car --llama-host-embeddings --rounds 2 --repeat 1 --configs before after car15-pure rdna15 rocm-new15 --cases timeout rename paths units storage shipping schedule badges --car-chunk 2048 --prefill-chunk 1024 --yield-mib 4096
python .\perigee_duel.py --before $before --inputs $ids --output "$base\study-outcomes" --carnelian $car --llama-host-embeddings --rounds 2 --repeat 2 --configs before after car15-pure rdna15 rocm-new15 vk-new15 --cases extract join ledger events routes patch --car-chunk 2048 --prefill-chunk 1024 --yield-mib 4096
python .\perigee_duel.py --inputs $ids --output "$base\study-prefill-max" --carnelian $car --llama-host-embeddings --rounds 2 --repeat 2 --configs after car15-pure rdna15 rocm15 --cases rate4k rate16k --car-chunk 2048 --prefill-chunk 1024 --yield-mib 4096
python .\perigee_duel.py --inputs $ids --output "$base\study-rdna-max" --rounds 2 --repeat 2 --cases fixed128 code prose edit client rate4k --configs after rdna15 rdna15-mix --llama-host-embeddings --prefill-chunk 1024 --llama-cutoff 0 --llama-kv q8_0 --llama-ubatch 2048 --yield-mib 4096
python .\perigee_duel.py --before $before --inputs $ids --output "$base\study-long" --carnelian $car --llama-host-embeddings --rounds 2 --repeat 1 --configs before after rdna15 car15-pure rocm15 --cases code8k prose30k needle8k needle30k --car-chunk 2048 --prefill-chunk 1024 --yield-mib 4096
python .\perigee_duel.py --inputs $ids --output "$base\study-ngram" --configs after rocm-lookup vk-lookup --rounds 2 --repeat 2 --cases edit client code prose --yield-mib 4096
python .\perigee_duel.py --inputs $ids --output "$base\study-ablation" --configs after-base pure linear after --cases fixed128 code prose edit client --rounds 2 --repeat 2 --yield-mib 4096
```

The RDNA-FAST runner uses one active request, loopback only, no image projector or disk prompt cache, GPU keepalive of 2 seconds, a 2,048-token logical batch, a 256-token draft microbatch and a greedy draft. Default target KV is FP16. Try `--llama-kv q8_0 --llama-ubatch 2048 --llama-cutoff 0` in a separate directory to measure the effect of KV precision, physical batch size and draft cutoff together. Use `--llama-draft-kv q8_0` for a separate draft quantization test. The `--llama-` flags also apply to any other llama.cpp control in the command.

Carnelian receives the same raw IDs through its native stdio protocol. `car15` allows suffix lookup, `car15-pure` isolates DFlash and `car-base` uses only the target. The reported prompt interval includes setup time. Wall-clock measurements include transport and output parsing. Prompt and decode times use each engine's counters. A completed answer is judged separately from speed. In a fixed-token test, compare rate and first-token latency, even if a run has no completed answer.

The optional upstream [b13802 distribution](https://github.com/ggml-org/llama.cpp/releases/tag/b13802) goes in `$rt\llama-b13802` with the ZIPs and extracted `rocm-10.0` and `vulkan` subdirectories. `rocm-new15` and `vk-new15` select them. `vk-lms15` uses the Vulkan llama.cpp 2.90.0 executable from an existing LM Studio installation. [runtime.py](runtime.py) checks the pinned files. That test covers the bundled server alone. Application settings and the full LM Studio client can have different performance.

### Compare the Windows engine with Carnelian

Use the current trial executable and the same input bank and Carnelian binary as above. These four commands reproduce the 32K measurements. Run each in a quiet period. Check the exit status after each one. In particular, a run interrupted for memory pressure cannot be counted as a slow completion.

```powershell
$appPair = @('--inputs', $ids, '--current', "$engine\bin\perigee_trial.exe", '--carnelian', $car,
    '--configs', 'after', 'car15-pure', '--context', 32768, '--host-embeddings', '--llama-host-embeddings',
    '--car-chunk', 2048, '--prefill-chunk', 1024, '--telemetry', '--rounds', 2, '--restarts', 1,
    '--idle-mib', 20600, '--idle-wait', 150, '--yield-mib', 6144, '--reserve-mib', 1536,
    '--stop-busy-pct', 20, '--stop-shared-mib', 1024)
python .\perigee_duel.py @appPair --output "$base\study-app-decode" --repeat 2 --cases fixed128 code edit client prose
python .\perigee_duel.py @appPair --output "$base\study-app-transform" --repeat 1 --cases timeout rename paths units storage shipping schedule badges
python .\perigee_duel.py @appPair --output "$base\study-app-prefill" --repeat 2 --cases rate4k rate16k
python .\perigee_duel.py @appPair --output "$base\study-app-outcomes" --repeat 1 --cases extract join ledger events routes patch
```

### Repeat the four passes and both Carnelian modes

Use the same inputs. The original edit and data runs used the prompt banks in `pilot-transform` and `study-heldout`. The benchmark archive's `--inputs` option reconstructs the bank used by the commands here. The comparison includes suffix lookup on and off. For math, set `$math` to the pinned GSM8K test file described below.

```powershell
$site = @('--inputs', $ids, '--current', "$engine\bin\perigee_trial.exe", '--carnelian', $car,
    '--configs', 'after', 'car15-pure', 'car15', '--context', 32768, '--host-embeddings', '--llama-host-embeddings',
    '--car-chunk', 2048, '--prefill-chunk', 1024, '--telemetry', '--rounds', 2, '--repeat', 2, '--restarts', 2,
    '--idle-mib', 20600, '--idle-wait', 150, '--yield-mib', 6144, '--reserve-mib', 1536,
    '--stop-busy-pct', 20, '--stop-shared-mib', 1024)
python .\perigee_duel.py @site --output "$base\study-site-transform" --cases timeout rename paths units storage shipping schedule badges
python .\perigee_duel.py @site --output "$base\study-site-outcomes" --cases extract join ledger events routes patch
python .\perigee_math.py --file $math --current "$engine\bin\perigee_trial.exe" --carnelian $car --car-chunk 2048 --configs after car15-pure car15 --effort low --rounds 2 --count 64 --limit 1024 --host-embeddings --perigee-context 32768 --telemetry --idle-mib 20600 --idle-wait 120 --yield-mib 6144 --reserve-mib 1536 --stop-busy-pct 20 --output "$base\study-site-math"
python .\perigee_sampling.py --current "$engine\bin\perigee_trial.exe" --rounds 2 --context 8192 --prefill-chunk 1024 --host-embeddings --telemetry --yield-mib 8192 --idle-mib 18550 --reserve-mib 1536 --stop-busy-pct 20 --idle-wait 130 --output "$base\study-release-sampling"
```

Run `python publish.py --check` to verify the [website data](../../../docs/benchmarks/0.1.0/README.md) against the checked-in archive and service CSV. It requires only the Python standard library. Run `python publish.py --out PATH` to write another copy. New measurements belong in a separate versioned dataset with the new executable fingerprints.

### Run the packaged Windows service

The following check uses the final package's own helper, an empty profile in a temporary directory and the existing model library. It leaves the current user's settings alone. It requires Windows GPU counters and checks the selected engine, context fit, model choice, final answers, resource use and clean unload in four fresh loads. It tests the service directly, with no desktop automation or HTTP transport. Start in this benchmark directory. Set `$package` to the portable release folder. For another build, supply its verified engine digest.

```powershell
$package = 'C:\Developer\Hypergravity Windows\0.1.0'
$smoke = (Resolve-Path .\perigee_windows_smoke.py).ProviderPath
$digest = 'eb7111c6f28566f0fb763c93847bb99ce7b8587a1f28c5392bd2e2e01250cd43'
$csv = Join-Path $base 'windows-smoke.csv'
Push-Location -LiteralPath (Join-Path $package 'server')
try {
    & .\hypergravity-helper.exe -I -B -X utf8 -u $smoke --engine-sha256 $digest --csv $csv
    if ($LASTEXITCODE) { throw "Windows service check failed" }
} finally {
    Pop-Location
}
Import-Csv $csv | Select-Object pass_id,draft,case,correct,visible,total,ready_ms
```

The [recorded CSV](windows-0.1.0.csv) uses milliseconds for ready_ms, ttft, visible and total. The engine reports the first generated token in ttft. The service measures first visible text and the complete response separately. The output column contains a digest of the stripped visible response, and n includes hidden tokens. The service may reuse a common prompt prefix.

### Short and 4,096-token prompts with drafting disabled

Run these controls with the same input IDs. Each engine gets a fresh worker in each round. Change `$base` to an empty location before repeating a study. The `--llama-host-embeddings` option is specific to the llama.cpp and RDNA-FAST controls. `--host-embeddings` places Perigee's input tables in host memory on the current build only.

```powershell
$pair = @('--inputs',$ids,'--rounds',2,'--repeat',2,'--context',8192,'--car-chunk',2048,'--prefill-chunk',1024,
          '--telemetry','--idle-mib',18500,'--idle-wait',90,'--reserve-mib',2304,'--yield-mib',8192,
          '--stop-busy-pct',20,'--stop-shared-mib',1024,'--restarts',2,'--cases','fixed128','rate4k')
python .\perigee_duel.py @pair --output "$base\study-base-8k-car" --carnelian $car --configs after-base car-base
python .\perigee_duel.py @pair --output "$base\study-base-8k-rdna" --llama-host-embeddings --llama-load-mode none --configs after-base rdna-base
python .\perigee_duel.py @pair --output "$base\study-base-8k-rocm" --llama-host-embeddings --llama-load-mode none --configs after-base rocm-new-base
```

## Basalt workloads and verifier windows

The [Basalt engine](https://basaltllm.com/engine/) targets NVIDIA Blackwell. Only its published inputs are reused on Radeon. Point `$fixtures` at [the pinned token files](https://github.com/jesdga95/basalt/tree/d9dec2364a243bd201a44deaf15a6493f5c48374/data/bench/museglimmer). `perigee_basalt.py` checks four digests before dispatch. It does not upload results. Use [the individual RTX 5090 submission](https://github.com/jesdga95/basalt/blob/d9dec2364a243bd201a44deaf15a6493f5c48374/docs/community/runs/muse-glimmer-1.5-30b/6c6304b0154f.json) for a cross-system reference.

```powershell
$fixtures = Join-Path $lab 'basalt-data'
python .\perigee_basalt.py --fixtures $fixtures --rounds 2 --cache q8 --prefill-chunk 1024 --output "$base\study-basalt"
python .\perigee_basalt.py --fixtures $fixtures --cache fp16 --align-context --prefill-chunk 1024 --cases conv struct prose pp16 --telemetry --rounds 2 --output "$base\study-fp-perigee"
python .\perigee_basalt.py --fixtures $fixtures --cache fp16 --align-context --backend rdna15 --llama-host-embeddings --llama-ubatch 512 --cases conv struct prose pp16 --telemetry --rounds 2 --output "$base\study-fp-rdna"
python .\perigee_basalt.py --fixtures $fixtures --cache fp16 --align-context --backend car15-pure --carnelian $car --car-chunk 2048 --cases conv struct prose pp16 --telemetry --rounds 2 --output "$base\study-fp-carnelian"
python .\perigee_variants.py --fixtures $fixtures --inputs $ids --cases struct edit client patch --windows 0 32 64 128 256 --rounds 2 --output "$base\study-verifiers"
```

Each decode group uses one newly loaded process. Conversation and prose sample at 0.6 with top-k 20 and top-p 0.95, capped at 1,200 tokens each. Structured output is greedy with an 8,192-token cap. An independent grader requires a complete array with 200 records in order, matching key order, values, types and final delimiter. Review-only prompts carry no correctness grade. Each long prompt gets its own process and four fresh nonce tokens. These vary by seed and differ from the public run. The two prompts have 16,546 and 65,698 tokens. Local decode counts tokens after the first. The public submission and local runs can differ in timing boundaries, precision, drivers, sampler, reply length and hardware. No speed ratio here isolates a software effect across machines.

Verifier experiments alternate a seeded shuffle and its reverse within one process. The window value is the maximum allowed, including the anchor. Zero disables decimal and cyclic prediction on structured output. Text copying always uses at least the original 32-row ceiling. The `different` count compares raw sequences with the first configuration encountered for that case, which may differ from the smallest one. Check the answer grades as well as the token hashes.

The smaller allocation below produced the Q8 comparison in the results. Both rounds use the same prompt IDs. Sampling uses a different fixed seed per round. The final prefill task uses just one answer token, so it has no decode rate.

```powershell
python .\perigee_basalt.py --fixtures $fixtures --cache q8 --prefill-chunk 512 --telemetry --rounds 2 --yield-mib 8192 --stop-shared-mib 1024 --idle-mib 18640 --idle-wait 90 --reserve-mib 1536 --stop-busy-pct 20 --host-embeddings --output "$base\study-basalt-q8"
```

### Compare the amount of work per step

The following run uses one loaded model. It alternates the order of the 256- and 512-token verification limits within each pair of rounds. Check the token hashes, total steps, strict row grades and wall times in `variants.csv` together. The larger window is only used for greedy series prediction. The settings for prompt copying and sampled text are independent.

```powershell
python .\perigee_variants.py --fixtures $fixtures --cases struct --windows 256 512 --rounds 4 --prefill-chunk 1024 --telemetry --idle-mib 20000 --idle-wait 150 --yield-mib 4096 --output "$base\study-blocks"
```

Use `--host-embeddings` on the Perigee duel, fixture or variant runner to test a smaller VRAM allocation. This places sparse tables in pinned system RAM. Report this setting alongside the memory readings. Pinned allocations count toward shared memory and can bring it close to the 1 GiB review threshold.

### Repeat the JSON comparison alone

Keeping JSON in a separate study avoids mixing its activity samples with unrelated long reads. Each repetition is a fresh launch. Use the same prompt, cap, FP16 cache and 66,048-token allocation on all four engines. A common set of limits keeps the GPU available to other applications. The larger memory floor on the two llama.cpp builds accounts for the separate draft model.

```powershell
$jsonRun = @('--fixtures', $fixtures, '--rounds', '3', '--align-context', '--cache', 'fp16', '--cases', 'struct', '--telemetry', '--yield-mib', '4096', '--stop-shared-mib', '1024', '--idle-wait', '150')
python .\perigee_basalt.py @jsonRun --idle-mib 19700 --prefill-chunk 1024 --output "$base\study-json-perigee"
python .\perigee_basalt.py @jsonRun --idle-mib 19700 --backend car15-pure --carnelian $car --car-chunk 2048 --output "$base\study-json-carnelian"
python .\perigee_basalt.py @jsonRun --idle-mib 20600 --backend rdna15 --llama-host-embeddings --llama-ubatch 512 --llama-load-mode none --output "$base\study-json-rdna"
python .\perigee_basalt.py @jsonRun --idle-mib 20600 --backend rocm-new15 --llama-host-embeddings --llama-ubatch 512 --llama-load-mode none --output "$base\study-json-llama"
```

In each `basalt.csv`, check the grade and `correct_rows` before comparing rates. For the full task use `elapsed_ms`, the same client-side interval around each engine’s request and response including the prompt. A faster decode rate can still lose on wall time if the model produced more tokens.

### Optional shared sampling

```powershell
python .\perigee_sampling.py --rounds 2 --yield-mib 4096 --output "$base\study-sampling"
python .\perigee_sampling.py --rounds 2 --context 8192 --prefill-chunk 1024 --host-embeddings --telemetry --yield-mib 8192 --idle-mib 18550 --reserve-mib 1536 --stop-busy-pct 20 --idle-wait 90 --output "$base\study-real-sampling"
python .\perigee_basalt.py --fixtures $fixtures --rounds 4 --cache q8 --prefill-chunk 1024 --gumbel --cases conv prose --telemetry --output "$base\study-gumbel"
```

Each sampling run rotates three modes on 16 mixed prompts per round using different seeds in each round. Each triplet uses identical input tokens, seed and temperature. All runs cap generation at 320 tokens with top-k 20 and top-p 0.95. Compare the two Gumbel modes to isolate the change to the drafter. The independent mode gives the target the new sampler and leaves the drafter alone. The coupled mode also ranks tree proposals using the same per-token draws at 0.7 of the target temperature. The third mode uses the original cumulative distribution sampler. A fixed seed gives different output streams between the two sampling methods. Numerical differences in the target across verification layouts can also tip very close choices.

Compare total output tokens after the first divided by total decode time. Count matching output digests, changes and early stops separately. This measures sample throughput. It does not score the quality of open-ended responses. The optional second command applies the coupled mode to two community prompts. Keep the unmodified community run as the primary comparison.

## Accuracy, state and responsiveness

```powershell
python .\perigee_tokens.py --before $before --output "$base\study-tokens"
python .\perigee_fidelity.py --before $before --inputs $ids --output "$base\study-fidelity" --configs before after-base pure linear after rocm15 vk15 --external
python .\perigee_context.py quality --inputs $ids --extended --output "$base\quality"
python .\perigee_context.py depth --output "$base\depth"
python .\perigee_startup.py --output "$base\study-startup"
python .\perigee_startup.py --rounds 3 --context 8192 --host-embeddings --telemetry --idle-mib 18560 --idle-wait 90 --yield-mib 8192 --reserve-mib 1536 --stop-busy-pct 20 --output "$base\study-first-visible"
python .\perigee_sessions.py --inputs $ids --before $before --output "$base\study-sessions"
python .\perigee_rewind.py --inputs $ids --before $before --output "$base\study-rewind" --cases code8k prose30k
python .\perigee_reuse.py --inputs $ids --before $before --output "$base\study-reuse" --configs before after rocm15 vk15 --llama-host-embeddings
python .\perigee_switch.py --output "$base\study-switch"
python .\perigee_documents.py --output "$base\study-doc"
```

Teacher forcing scores known next tokens using the full vocabulary. Report top-choice agreement relative to FP16, loss and perplexity separately from retrieval accuracy. The fidelity experiment instead replays each engine’s generated sequence through a reference scorer. An external scorer checks the ROCm top 16 without publishing model reasoning. Different sequences give different denominators and cannot establish a quality ranking.

The session script includes a one-token latency probe and checks whether a changed seed reproduces a fresh sample. The reuse script grades full answers on the same active slot after an exact retry, wording change, line ending change and one-digit correction in the source. Its final request rereads the changed document from scratch. The switch and document experiments include RAM and explicit on-disk reuse. The latter writes snapshots in a temporary directory.

## Context capacity and evidence selection

```powershell
python .\perigee_context.py retrieval --context 131072 --cache fp16 --lengths 130048 --branches --telemetry --output "$base\span-fp16"
python .\perigee_context.py retrieval --context 262144 --cache q8 --lengths 261120 --branches --telemetry --output "$base\span-q8"
python .\perigee_context.py retrieval --context 524288 --cache q6 --lengths 523264 --branches --telemetry --output "$base\span-q6"
python .\perigee_context.py retrieval --context 1048576 --cache q4 --host-embeddings --lengths 1047552 --branches --telemetry --output "$base\span-1m"
python .\perigee_search.py --size 1047552 --count 12 --rounds 2 --coverage 256 --output "$base\study-search"
python .\perigee_search.py --full --size 8192 --count 2 --rounds 2 --coverage 12 --output "$base\study-search-small"
python .\perigee_code_search.py --cpu --qualified --count 300 --budget 128 --output "$base\study-method-128"
python .\perigee_code_search.py --cpu --qualified --count 300 --budget 512 --output "$base\study-method-512"
python .\perigee_code_search.py --cpu --skip-paraphrases --count 200 --budget 512 --output "$base\study-method-named"
python .\perigee_code_search.py --budget 512 --challenge --output "$base\study-code-final"
python .\perigee_code_search.py --budget 2048 --challenge --output "$base\study-code-final-wide"
python .\perigee_code_search.py --budget 512 --challenge --paraphrases-only --expand --output "$base\study-code-expanded"
```

The CPU code tests start one persistent `--search-only` process with GPU visibility disabled. They check that each excerpt matches the original bytes, including its line labels. The median request includes transport and excludes index construction, which has its own column. `--qualified` chooses Python class methods whose names occur in at least three method definitions, with just one occurrence of the exact class and method pair. The test holds out the second half of the pool after a fixed shuffle. It requires both lines for a full hit. Use the same Python installation for comparisons and compare the corpus and query hashes. The recorded runs used CPython 3.11. A smaller installation may require a smaller count.

For a restart test, add `--persist` to a single-length retrieval run and specify a fresh output directory. This writes `trial.pkv` after the last original question and before any edit. At a million tokens, budget roughly 4 GB of disk space. In a second process pass the source directory to `--resume` with the same length, model files, draft and cache format. Specify a different output directory. For example

```powershell
python .\perigee_context.py retrieval --context 1048576 --cache q4 --host-embeddings --lengths 1047552 --persist --telemetry --output "$base\saved-span"
python .\perigee_context.py retrieval --context 1048576 --cache q4 --host-embeddings --lengths 1047552 --resume "$base\saved-span" --repeat 3 --telemetry --output "$base\fresh-process"
```

A resumed run loads the saved state once per repetition. Record load time separately from the subsequent question. The preceding question must match the original token fingerprint. The cache stores the synthetic prompt and activations. The portable archive omits it. For instrumented runs `residency.csv` records large allocation changes and peaks by phase at roughly 200 ms sampling intervals. The phase boundary is the last client-side prompt progress event. A sample can miss a shorter phase. Shared memory includes intentionally mapped host buffers as well as any Windows paging.

For the CPU-only documentation lookup, the script selects the first ten words of a real function docstring. A missing declaration counts as a miss even if another matching declaration appears. Different items can have the same question. To check for overlap, group or filter by `query_sha256` in `samples.csv`. We exclude the prompts used during development by removing hashes present in `study-method-named-c` when reporting the held-out subset. Use `--seed 8967 --count 512 --skip-paraphrases --cpu` to regenerate all 512 identifier cases and all 512 documentation cases on Python 3.11.4. The script also verifies retrieved text against the corpus.

```powershell
foreach ($size in 64,128,512) {
    python .\perigee_code_search.py --cpu --skip-paraphrases --count 512 --seed 8967 --budget $size --output "$base\study-compact-$size"
}
python .\perigee_code_search.py --cpu --skip-paraphrases --count 512 --seed 8967 --budget 512 --output "$base\study-compact-b"
```

### Check the machine before timing

Run this when the model is unloaded. The second command uses the same GPU allocation settings as the planned launch. It only reads metadata and counters.

```powershell
python .\gpu.py --summary --seconds 3
& "$engine\run.ps1" --plan --ctx 32768 --prefill-chunk 1024 | python .\gpu.py --plan
```

`spare_mib` is the minimum available dedicated GPU memory during the sample. `busy_pct` is the highest mean utilization of one physical engine from other processes after excluding desktop composition. `quiet` means at most 5% on this measure. `headroom_mib` subtracts the estimated device allocation. A negative value warns that the allocation may exceed available VRAM. A positive value cannot guarantee placement. The operating system, other applications and temporary allocations can all change the result. These commands print aggregate data only.

For runs with enough measurements, the comparison report also shows wall times for identical inputs, output tokens and reported work counts at below 10% and at least 20% background activity. It requires two observations per group. No repeat is removed from the main table.

Review GPU placement and competing workloads before quoting a speedup. The report keeps raw wall times and grades but omits ratios for configurations with at least 1 GiB peak shared GPU memory, a 512 MiB spread across launches, or at least 20% mean activity by other processes on one GPU engine during a timed request. These review thresholds are conservative. Shared memory includes intentional allocations. A different GPU engine can be busy without slowing inference. If any request lacks an activity reading or any launch lacks a shared memory measurement, the report also withholds ratios for that configuration. The archive’s `--activity` view uses the same rules.

For shorter workloads, `perigee_duel.py --context 8192` caps the allocation equally for every engine. The default is 32,768. The script refuses runs where the warmup or any selected prompt plus its full output budget would exceed the allocation. Keep results with different allocations separate.

For a quieter start, pass `--idle-mib 19800 --idle-wait 120` to `perigee_duel.py` or `perigee_basalt.py`. Before allocating the model, it waits up to two extra minutes for nine consecutive samples with enough free VRAM and at most 5% average background activity per engine. No other process is stopped.

Use `--yield-mib 4096` with `perigee_duel.py`, `perigee_basalt.py` or `perigee_context.py retrieval` to protect other work on Windows. This enables telemetry and stops the current test subprocess if another process holds at least 4 GiB of dedicated GPU memory for two seconds. When `--idle-mib` is also enabled on a paired, Basalt or queue run, an allocation at this limit blocks launch even if that other process is idle. The default is to stop the run and leave the incomplete data in its own directory.

Paired comparisons, Basalt fixtures, queues and dense retrieval also accept `--reserve-mib 1280 --stop-busy-pct 20`. These options release only the benchmark worker if available VRAM stays below 1.25 GiB or if another workload uses at least 20% of a physical GPU engine for two consecutive seconds. The reserve uses the adapter counter because process allocations can overlap. These checks limit sustained interference. A shorter spike can still change a request time.

For paired comparisons, add `--restarts 2` to allow up to two new attempts per engine per round. This requires both `--idle-mib` and `--idle-wait` and at least one of `--yield-mib`, `--reserve-mib` or `--stop-busy-pct`. The runner checks for a quiet interval again, reloads the engine, warms it up and repeats the entire launch in the original request order with the same seed. `interruptions.csv` records why each attempt stopped. `partial.csv` holds timings and hashes for completed requests within interrupted attempts, if any. These never count toward published results. Completed launches are kept regardless of grades or timings. A worker's own shared memory cutoff, a preflight timeout or another error ends the study. Use a fresh directory for a new run.

The paired and Basalt runners also support `--stop-shared-mib 1024`. They will release the measured worker if that process uses at least 1 GiB of shared GPU memory for two consecutive seconds. The counter covers the worker's entire lifetime, including loading. This optional cutoff can save a long wait when placement makes a speed comparison unusable. The archive review still flags even a brief peak above the threshold. Leave the cutoff disabled for memory and capacity studies.

Dense retrieval reads every position and reserves 1,024 for generation. The ledger contains three named records at different depths. Branches change the text, change the answer itself and restore an earlier snapshot. Large RAM snapshots require additional physical memory.

Indexed retrieval ranks excerpts from the same ledger. Only those excerpts and the question go into the model. A hit means the selected source ranges contain the requested evidence. A correct answer is a separate check. The code experiment uses the exact line of a function definition as the target. It tests literal function names, ten-word docstring openings and questions omitting the function name. Search can miss evidence. Do not use this experiment to claim full-context processing speed.

## Independent request queues

To investigate a failure in a particular queue position, add `--reverse-jobs` to the batch runner and choose a new output directory. It preserves each prompt, expected answer, seed and budget. Item indices follow the new submission order.

The batch and math runners accept `--telemetry` on Windows. Add `--idle-mib 19000 --idle-wait 90 --yield-mib 4096` to check the card before each timed worker and end just that worker if another process keeps allocating at least 4 GiB for two seconds. If interrupted, use a new output directory. These flags also enable telemetry.

`gpu_samples` counts counter readings with a local allocation for that worker. This covers model loading and generation. It excludes the separate prompt verification process. `peak_dedicated_mib` and `peak_shared_mib` belong to that worker. `peak_adapter_mib` covers the card. `other_engine_pct` is the highest mean activity across physical engines after excluding the worker and the desktop compositor’s 3D work. Brief spikes can still affect one request. Avoid drawing speed comparisons when this reaches 20%, shared memory reaches 1 GiB or shared memory varies by 512 MiB across launches of a configuration. A measurement with no counter columns has unknown background load.

```powershell
python .\perigee_batch.py --cases tags fields fixed --count 64 --configs batch32 batch64 hybrid serial rocm32 rocm64 vk32 vk64 --rounds 2 --output "$base\study-batch"
python .\perigee_batch.py --cases shared --count 16 --configs batch16 hybrid rocm16 vk16 --rounds 2 --output "$base\study-shared"
python .\perigee_batch.py --cases mixed --count 16 --configs batch16 hybrid rocm16 vk16 --rounds 2 --output "$base\study-mixed"
```

The batch and parallel controls use the target alone. `hybrid` runs one request at a time with the helper. `serial` does the same without drafting. Each case starts a new process. Queue time excludes startup and shutdown. Wall time includes both. The aggregate rate uses all generated tokens divided by queue time. Per-request elapsed times run from the start of the queue, so the first completion, median completion and throughput answer different questions. A passing fixed request must reach its token cap. No answer quality is implied by that case.

Use `--cache-prompt` to allow llama.cpp to reuse prefixes from each worker slot. The default measures requests with slot reuse disabled. Cached input token counts are recorded per request. Perigee batches always share common prefix tokens and the hybrid worker can reuse the current conversation.

### Stress the private page pool with a resident draft model

The first queue has separate records for every request. The second adds a common prefix. The two rounds run once with drafting first and once with it last. Look for positive `peak_pages`, zero `different` and matching `output_sha256` across both settings. A `peak_pages` count of zero indicates the prompts fit into the flat allocation. The 23-record control did that on this card. The 34-record test required the page table. The jobs use a fixed 48-token cap and do not grade content.

```powershell
python .\perigee_variants.py --cases private shared-private --private-records 34 --batch-draft --width 8 --batch-pool 4352 --host-embeddings --context 4096 --rounds 2 --telemetry --idle-mib 18624 --idle-wait 120 --yield-mib 8192 --reserve-mib 1536 --stop-busy-pct 20 --output "$base\study-pages-fast"
```

## Direct llama.cpp library control

For a queue-to-queue comparison, the optional C++ driver calls the installed [llama.cpp b13741](https://github.com/ggml-org/llama.cpp/tree/96585a55b40f7262bffabb0093e13ed3de24f4e7) DLLs. Build it once. The first command below fetches seven small headers and checks their digests. To use a local checkout, replace `--download` with `--source <checkout>`. An existing header directory can be verified without either option.

```powershell
$headers = Join-Path $base 'llama-b13741'
python .\llama_headers.py $headers --download
& "$engine\build.ps1" -Target control -LlamaHeaders $headers
python .\perigee_labels.py --configs direct32 direct64 librocm64b128 librocm32b512 librocm64b512 librocm64b1024 libvk64b512 --rounds 2 --output "$base\study-library"
```

To compare four lanes with backend token selection, run the following command after building the library control. The context and placement flags here only change Perigee's worker.

```powershell
python .\perigee_batch.py --cases fields fixed --count 4 --rounds 2 --configs draft4 librocm4b512s --verify-inputs --control "$engine\bin\llama_queue.exe" --telemetry --perigee-context 4096 --host-embeddings --yield-mib 8192 --idle-mib 18600 --reserve-mib 1536 --stop-busy-pct 20 --idle-wait 90 --output "$base\study-four-compact"
```

The naming convention is `lib` followed by the backend, the number of active requests, `b` and the microbatch limit. For example, `librocm64b512` means 64 concurrent requests with up to 512 rows per dispatch. For generation only, the optional final `s` requests experimental backend greedy sampling. Without that suffix the driver scans all returned logits on the CPU. Direct label selection always looks at only eligible letters after a full vocabulary projection. Perigee can skip most of that projection.

The control verifies the pinned ZIP, four installed DLLs and actual GPU and KV placement. It uses the target alone with the same pretokenized prompts, temperature zero, full-size FP16 sliding windows, flash attention enabled, host input embeddings and one unified cache. All requests share one evaluated common prefix. Slots are recycled after the end token or output limit. Queue time includes the common prefix, excludes model initialization and uses no HTTP. The control receives input IDs before timing. Perigee reads UTF-8 job text. Wall times include process startup and teardown. Keep the HTTP timings separate because those calls use the llama.cpp server scheduler and can include slot matching.

## Fixed-label workloads

```powershell
python .\perigee_labels.py --configs direct64 direct16 generate64 rocm16 vk16 --rounds 2 --output "$base\study-labels"
python .\perigee_labels.py --configs direct64 rocm4 rocm8 vk4 vk8 --cache-prompt --rounds 2 --output "$base\study-labels-reuse"
python .\perigee_labels.py --configs direct64 rocm8 vk8 --cache-prompt --swa-full --rounds 2 --output "$base\study-labels-swa"
python .\perigee_worker.py --rounds 2 --width 8 --output "$base\study-worker"
python .\perigee_labels.py --configs direct64 review64 generate64 --rounds 2 --output "$base\study-review"
```

The worker study partitions each pass into 12 incoming groups of eight. Both modes use Perigee with the same labels and job order at a context of 1,024. The fresh mode launches the CLI for every group. The resident mode processes one group at a time over a single `--batch-stdio` process. Measure total time including all startup, transport and shutdown costs, then report individual group latencies separately. The executable stays loaded between requests in the resident mode. This comparison is for intermittent arrivals. A preassembled queue needs only one CLI process.

Add `--swa-full` to the labeling or queue benchmark to allocate the full sliding-window cache on the external controls. A request with `--cache-prompt` can still reread the entire prompt. Inspect `cached` in the per-item CSV to check actual reuse.

The bundled fixture contains 96 synthetic support messages in four languages. Each pass processes the same items. The second pass reverses both the label order and configuration order. Direct scoring compares letter logits after a forced assistant header. The ROCm and Vulkan controls receive the same direct prefix over loopback and generate a single token restricted to valid letters. Standard generation includes any hidden reasoning and must stop with the right letter. Review requests full generation when the largest normalized score is below 0.80. This cutoff was chosen after examining the synthetic fixture. The raw data show the initial decision, final decision, invalid outcomes and number of requests sent for review.

Use the [TREC 10 test file from Li and Roth](https://cogcomp.seas.upenn.edu/Data/QA/QC/) for an independent zero-shot task. The script checks its SHA-256 before loading all 500 English questions in file order. The labels describe the [six broad answer types](https://cogcomp.seas.upenn.edu/Data/QA/QC/definition.html). The file stays out of the repository.

```powershell
$trec = Join-Path $base 'TREC_10.label'
if (-not (Test-Path -LiteralPath $trec)) {
    Invoke-WebRequest -Uri 'https://cogcomp.seas.upenn.edu/Data/QA/QC/TREC_10.label' -OutFile $trec
}
python .\perigee_labels.py --trec $trec --configs direct64 review64 generate64 --rounds 2 --output "$base\study-trec"
```

## Supervised classification

Use the original [Li and Roth training set](https://cogcomp.seas.upenn.edu/Data/QA/QC/) and the [PolyAI BANKING77 training and test files](https://github.com/PolyAI-LDN/task-specific-datasets/tree/master/banking_data). BANKING77 is credited to PolyAI and its authors under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The scripts verify file hashes. No source messages are stored in the results.

```powershell
$training = Join-Path $base 'train_5500.label'
$bankTrain = Join-Path $base 'banking-train.csv'
$bankTest = Join-Path $base 'banking-test.csv'
if (-not (Test-Path -LiteralPath $training)) {
    Invoke-WebRequest -Uri 'https://cogcomp.seas.upenn.edu/Data/QA/QC/train_5500.label' -OutFile $training
}
if (-not (Test-Path -LiteralPath $bankTrain)) {
    Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/PolyAI-LDN/task-specific-datasets/master/banking_data/train.csv' -OutFile $bankTrain
}
if (-not (Test-Path -LiteralPath $bankTest)) {
    Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/PolyAI-LDN/task-specific-datasets/master/banking_data/test.csv' -OutFile $bankTest
}
& "$engine\build.ps1" -Target text
python .\perigee_learn.py --train $training --test $trec --dev --layers 8 12 16 20 24 --output "$base\learning-dev"
python .\perigee_learn.py --train $training --test $trec --layers 16 --rounds 2 --output "$base\study-learn"
python .\perigee_learn.py --train $training --test $trec --cpu --rounds 5 --output "$base\study-cpu-trec"
python .\perigee_learn.py --banking --train $bankTrain --test $bankTest --layers 16 --rounds 2 --output "$base\study-bank"
python .\perigee_learn.py --banking --train $bankTrain --test $bankTest --cpu --rounds 5 --output "$base\study-cpu-bank"
```

The scripts lowercase each text and keep only ASCII letters and digits to check for overlap and duplicates. They discard normalized matches to test inputs, conflicting labels, empty keys and duplicate training keys. This leaves 5,365 of 5,452 training questions and 9,941 of 10,003 banking requests. All original test examples remain. The optional development run uses 1,536 training examples and a different 512 for validation, all from the cleaned training split. Each reported test run fits once, then scores repeated passes on the same items. Macro F1 gives each class equal weight.

Perigee uses centered, normalized residual features and ridge regression with penalty 0.08 and 48 conjugate-gradient iterations. The control uses only the CPU, with word unigrams, adjacent word pairs and 3–5 character fragments, TF-IDF weights and one linear support vector machine per label. Both controls see identical labeled examples. Compare training and prediction separately. Include initialization time when evaluating a one-off workload. These are task-specific trained systems. The prompt-only results above require no labeled training set.

## Arithmetic on the public GSM8K test split

The [OpenAI GSM8K repository](https://github.com/openai/grade-school-math) supplies 1,319 word problems. The script checks the file digest, shuffles once using seed 19770423 and uses the first 64 for the repeated comparison. The full run includes those 64 questions. Treat the two samples as overlapping. Use the same Python version for identical ordering.

```powershell
$math = Join-Path $base 'gsm8k-test.jsonl'
if (-not (Test-Path -LiteralPath $math)) {
    Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/openai/grade-school-math/master/grade_school_math/data/test.jsonl' -OutFile $math
}
python .\perigee_math.py --file $math --before $before --configs before after rocm15 vk15 batch64 --count 64 --rounds 2 --output "$base\study-math-sample"
python .\perigee_math.py --file $math --configs batch64 --output "$base\study-math"
```

The model receives the question and a short output instruction with no examples. Scoring requires a stop token and a final visible line of the form `#### N`. The grader ignores standard thousands separators. A different number, malformed line, empty result or truncation counts as an error. The 1,024-token budget includes reasoning. The score checks the number alone and cannot establish whether public examples were in training.

All runs use greedy decoding and low effort. Single-request engines receive the same token IDs with prompt reuse disabled. The llama.cpp controls keep input embeddings on the host. The batch runs target-only with shared prompt prefixes. Queue time starts after initialization. Wall time includes startup and shutdown. The archive retains the problem index, expected and predicted integer, grade, token counts, timings and digests. It excludes the prompts and generated explanations.

## Repeated prefixes, long documents and private output pages

```powershell
python .\perigee_sections.py --section 4096 --lengths 30720 --cache fp16 --insert --rebuild --output "$base\study-sections"
python .\perigee_links.py --records 384 --count 3 --configs full sections literal linked --section 4096 --rounds 2 --output "$base\study-links-small"
python .\perigee_links.py --records 19388 --count 8 --seed 123067 --configs literal linked --rounds 2 --output "$base\study-links-large"
python .\perigee_batch.py --cases folders --configs batch16 group16 hybrid librocm16b512 --count 16 --rounds 2 --verify-inputs --output "$base\study-folders"
python .\perigee_batch.py --cases tags fields --count 256 --configs batch64 batch128 batch256 --batch-pool 65536 --rounds 2 --verify-inputs --output "$base\study-wide"
python .\perigee_pool.py --output "$base\study-pool"
```

Run the library build above before `study-folders`. The local queue runner can also take `--control` to select a different `llama_queue.exe`. The `s` suffix on a library configuration requests the llama.cpp backend's greedy sampler. Both paths use the full sliding-window allocation. The unsuffixed path selects the best logit on the CPU. Use `carbatch16` or `carbulk16` with `--carnelian $car` to compare against Carnelian's two scheduling policies. Both use the same native protocol. Add `--direct-answer` only in a separate run with compatible configurations. This changes the prompt by forcing the final message header, which bypasses the model's normal reasoning step. The input check recomputes CRC32C on little-endian token IDs at the command boundary. It detects formatting drift between the engine and the control tokenizer.

A grouped run reorders jobs to share longer prefixes. Review results in the original index order. The `folders` test uses interleaved groups. The pool test forces a 32-request worker through a 4,352-token private allocation, comparing every output ID under two sampling modes and two KV precisions. The prefix has separate storage. A tight allocation can increase latency as requests wait for free pages.

The section test permits local attention during ingestion. It checks edited and moved sections against an independently rebuilt section cache. This changes the model's view of the document, so full causal reading remains a separate control. The link test follows interleaved records with known ground truth. Each group contains four questions of increasing depth and a paired lookup. `literal` and `linked` feed the model selected text under the same excerpt budget. Compare coverage of the supporting lines and exact answers, and charge for constructing the search index. A one-million-token source searched for evidence is a different workload from processing the whole source with the model.

## CPU classification and optional review on the GPU

```powershell
$text = Join-Path $engine 'bin\perigee_text.exe'
python .\perigee_learn.py --train $training --test $trec --lexical --rounds 8 --output "$base\study-text-trec"
python .\perigee_learn.py --banking --train $bankTrain --test $bankTest --lexical --rounds 8 --output "$base\study-text-bank"
python .\perigee_learn.py --train $training --test $trec --cascade $text --gpu-fraction 0.5 --text-weight 0.25 --rounds 2 --output "$base\study-route-trec"
python .\perigee_learn.py --banking --train $bankTrain --test $bankTest --cascade $text --gpu-fraction 0.2 --text-weight 0.25 --rounds 2 --output "$base\study-route-bank"
```

The built-in `perigee_text` classifier and the optional third-party `--cpu` control use different features and solvers. The CPU/GPU combination sends a fraction of the least certain examples to the trained GPU classifier and combines its scores with the text scores. The runner checks the review count and ordering. Training, loading and inference should be compared separately.

## Queue scheduling and optional retries

```powershell
python .\perigee_variants.py --cases math sample --file $math --width 64 --rounds 2 --output "$base\study-scheduler"
python .\perigee_math.py --file $math --configs batch64 batch128 --batch-pool 65536 --verify-inputs --output "$base\study-math-wide"
python .\perigee_math.py --file $math --configs batch64 carbatch64 librocm64b512 librocm64b512s --carnelian $car --count 64 --rounds 2 --verify-inputs --output "$base\study-math-controls"
```

For small queues use separate directories for the default scheduler and the optional shared draft. The on/off pairs within each variants run share one resident model configuration. That means the draft-enabled run pays to maintain helper state even when proposals are disabled. Use the other two commands for end-to-end timing against the target-only queue and direct library controls.

```powershell
foreach ($n in 2,4,8) {
    python .\perigee_variants.py --cases sample math --file $math --width $n --rounds 2 --output "$base\study-micro$n"
    python .\perigee_variants.py --cases sample math --file $math --width $n --rounds 2 --batch-draft --output "$base\study-draft$n"
}
python .\perigee_math.py --file $math --count 8 --rounds 2 --configs batch8 draft8 batch4 draft4 after librocm8b512s libvk8b512s --verify-inputs --telemetry --yield-mib 4096 --idle-mib 19000 --idle-wait 90 --output "$base\study-math-eight"
python .\perigee_batch.py --cases fields fixed --count 4 --rounds 2 --configs batch4 draft4 hybrid librocm4b512 libvk4b512s --verify-inputs --telemetry --yield-mib 4096 --idle-mib 19000 --idle-wait 90 --output "$base\study-batch-four"
python .\perigee_batch.py --cases fields fixed --count 4 --rounds 2 --configs draft4 librocm4b512s --verify-inputs --telemetry --yield-mib 4096 --idle-mib 19000 --idle-wait 90 --output "$base\study-batch-four-alt"
```

The scheduling test uses the same loaded executable and alternates the option to speculate into idle rows. It rejects changes to any greedy or sampled output ID. The larger arithmetic comparison can change reduction order as width changes. Use `problems.csv` to see changes in correctness, truncation and length for each problem.

To test the optional voting utility, obtain `train.jsonl` from the same GSM8K directory. For example, run `python .\perigee_vote.py --file "$base\gsm8k-train.jsonl" --train --count 128 --parallel 32 --ctx 2048 --fraction 0.25 --samples 5 --output "$base\vote-dev"`. The first pass is greedy. The selected problems get four more attempts. Both newly correct and newly incorrect answers count. Keep policy selection on the training split. Charge all five attempts to the run.

### Check the Windows release settings

Use the direct ROCm control built above. The worker keeps input tables in system memory. Set the memory guards to match the free memory on this PC. The measurements below used Windows GPU counters.

```powershell
$guard = @('--telemetry', '--host-embeddings', '--yield-mib', '8192', '--idle-mib', '18550', '--reserve-mib', '1536', '--stop-busy-pct', '20', '--idle-wait', '90')
$control = "$engine\bin\llama_queue.exe"
python .\perigee_batch.py --cases fields fixed --count 8 --rounds 2 --configs batch8 draft8 librocm8b512s --batch-pool 4352 --verify-inputs --control $control --perigee-context 4096 @guard --output "$base\study-eight-compact"
python .\perigee_math.py --file $math --count 32 --rounds 2 --configs draft8 batch8 librocm8b512s --batch-pool 4352 --verify-inputs --control $control --perigee-context 2048 @guard --output "$base\study-math-small-block"
python .\perigee_batch.py --cases tags fields --count 256 --configs batch256 --batch-pool 24576 --rounds 2 --verify-inputs --perigee-context 4096 @guard --output "$base\study-width-admit"
```

`study-width-compact` used the preceding scheduler with `--configs batch64 batch128 batch256`. Both original 256-job studies waited for 18,000 MiB of free memory. The command here uses a higher safety margin. Check `scheduled_width` and `paused_rows` in `batches.csv` to distinguish the limit requested by the caller from the number of jobs the scheduler admitted. The fixed-length workload grades length alone.

## Export an archive

To pack an offline copy of selected experiments, use a new destination with `python .\perigee_archive.py "$base\archive.zip" --pack "$base\study-base" "$base\study-hybrid"`. All source experiments must be complete. Omit the `.zip` extension to produce a directory for local analysis. Disk snapshots are opt-in. A million-token Q4 run with `--persist` can leave a `trial.pkv` file over 4 GB. When the corresponding `--resume` run has finished, the archive only needs the CSVs, settings and comparison inputs. Keep personal document caches separate from benchmark output.
