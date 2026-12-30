"""Validate a completed perigee_duel run and summarize all samples, including losses."""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import itertools
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import re
from statistics import median

import perigee_duel as duel

BUSY_PERCENT = 20
SHA = re.compile("[0-9a-f]{64}")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def require(condition, message):
    if not condition:
        raise ValueError(message)


INITIALS = """def initials(name):
    return "".join(word[0].upper() for word in name.split())"""


def reference_ast(source: str) -> bool:
    """Recognize a known-good program without executing generated text."""
    try:
        return ast.dump(ast.parse(source)) == ast.dump(ast.parse(INITIALS))
    except (SyntaxError, ValueError, RecursionError):
        return False


def prompt_fingerprints(inputs):
    duel.validate_cases(inputs)
    return {k: {"tokens":len(ids), "sha256":duel.prompts.fingerprint(ids)} for k,ids in inputs.items()}


def verify_guard_limits(meta):
    require(type(meta.get("stop_busy_pct",0)) is int and meta.get("stop_busy_pct",0)<=100,
            "invalid stop_busy_pct protection setting")
    for key in ("yield_mib", "stop_shared_mib", "reserve_mib", "stop_busy_pct"):
        limit=meta.get(key,0)
        require(type(limit) is int and limit>=0 and (not limit or meta.get("telemetry") is True),
                f"invalid {key} protection setting")


def verify_interruptions(root,meta,loads,prompts):
    """Only guard-triggered interruptions may precede a measured launch."""
    limit=meta.get("restarts",0)
    require(type(limit) is int and limit>=0 and (not limit or (
        meta.get("idle_mib",0)>0 and meta.get("idle_wait",0)>0 and
        any(meta.get(k,0)>0 for k in ("yield_mib","reserve_mib","stop_busy_pct")))),
        "invalid restart settings")
    interrupted=root/"interruptions.csv"
    partial=root/"partial.csv"
    events=read_csv(interrupted) if interrupted.is_file() else []
    samples=read_csv(partial) if partial.is_file() else []
    i=j=0
    for launch in loads:
        n=int(launch.get("restarts",0))
        require(0<=n<=limit and i+n<=len(events),"missing intervention record")
        for attempt in range(1,n+1):
            event=events[i]
            i+=1
            def matches(row):
                return (all(row[k]==launch[k] for k in ("round","position","config"))
                        and int(row["attempt"])==attempt)
            count=int(event["completed"])
            require(matches(event) and event["reason"] in duel.gpu.RETRYABLE and
                    0<float(event["attempt_ms"])<math.inf and
                    0<=count<=len(meta["cases"])*meta["repeat"] and j+count<=len(samples),
                    "invalid interruption")
            cases=iter(duel.request_order(meta["cases"],int(launch["round"]),meta["repeat"]))
            for row in samples[j:j+count]:
                rep,case=next(cases)
                require(matches(row) and int(row["repeat"])==rep and row["case"]==case and
                        row["input_sha256"]==prompts[case]["sha256"] and SHA.fullmatch(row["tokens_sha256"])
                        and 0<float(row["wall_ms"])<math.inf, "unexpected interrupted sample")
            j+=count
    require(i==len(events) and j==len(samples),"extra interruption data")




def verify(root: Path, input_path: Path | None = None):
    """Check that the grid, prompt fingerprints, answers and counters agree."""
    def load_json(name):
        return json.loads((root / (name + ".json")).read_text(encoding="utf-8"))

    meta, answers = map(load_json, ("settings", "visible"))
    input_file = input_path if input_path is not None else root / "inputs.json"
    cfg, cases = meta["configs"], meta["cases"]
    host=meta.get('host_embeddings',False)
    require(type(host) is bool and (not host or set(cfg).intersection(('after','after-base','linear','pure'))),
            'invalid Perigee embedding placement')
    if input_path is not None or input_file.is_file():
        raw=json.loads(input_file.read_text(encoding="utf-8"))
        if input_path is not None and (root/"prompt_fingerprints.json").is_file():
            stored=load_json("prompt_fingerprints")
            if not set(stored).intersection(duel.TRANSFORMS):
                raw={k:v for k,v in raw.items() if k not in duel.TRANSFORMS}
            raw=duel.include_rates(raw,stored)
            if not set(stored).intersection(duel.RATE_INPUTS):
                raw={k:v for k,v in raw.items() if k not in duel.RATE_INPUTS}
        prompts=prompt_fingerprints(raw)
        if (root/"prompt_fingerprints.json").is_file():
            require(load_json("prompt_fingerprints")==prompts, "archived prompts differ from supplied IDs")
    else:
        # Published results omit the locally installed Python sources.
        # A fresh input file allows independent verification of these hashes.
        prompts = load_json("prompt_fingerprints")
        meta["fingerprints_only"] = True
        require(duel.valid_keys(prompts), "missing benchmark inputs")
        require(prompts["fixed128"]==prompts["code"], "inconsistent short prompt")
        for key,item in prompts.items():
            n = item["tokens"]
            require(type(n) is int and 0<n<=duel.CONTEXT-duel.BUDGET[key]
                    and SHA.fullmatch(item["sha256"]), f"bad fingerprint for {key}")
            if key in duel.RATE_INPUTS:
                require(n==duel.RATE_INPUTS[key][1],f"changed prefill length for {key}")
            if key.endswith(("8k","30k")):
                require(n==(8192 if key.endswith("8k") else 30720), f"wrong fixed length for {key}")
    require(set(cases)<=set(prompts), "unknown task")
    duel.validate_context({k:v["tokens"] for k,v in prompts.items()}, cases, meta["context"])
    require(meta["temperature"] == 0, "sampling changed")
    require(meta["seed"] == duel.SEED and meta["cutoff"] == .25, "seed or cutoff changed")
    verify_guard_limits(meta)
    minimum = meta.get("idle_mib",0)
    wait = meta.get("idle_wait",0)
    require(type(wait) is int and wait >= 0 and (not wait or minimum), "invalid preflight wait")
    require(type(minimum) is int and minimum>=0 and (not minimum or meta["telemetry"]),
            "invalid preflight settings")
    require(set(cfg) <= set(duel.CONFIGS) and len(cfg) == len(set(cfg)), "bad configs")
    if any(k in duel.carnelian.CONFIGS for k in cfg):
        require(meta.get('car_source')==duel.carnelian.VERSION and
                meta.get('car_chunk') in (None,128,256,512,1024,2048),'invalid Carnelian setup')
    if 'external' in meta:
        require(meta['external']=={k:list(duel.CONTROLS[k]) for k in cfg if k in duel.CONTROLS} and
                meta['llama_kv'] in ('f16','q8_0') and meta['llama_draft_kv'] in ('f16','q8_0') and
                meta.get('llama_load_mode') in (None,'none','mmap') and
                meta.get('llama_draft_ubatch') in (None,64,128,256,512,1024) and
                0<=meta['llama_cutoff']<=1, 'external settings changed')
    require(len(cases) == len(set(cases)) and cfg and cases, "empty or duplicated cases")
    rounds = range(1, meta["rounds"] + 1)
    repeats = range(1, meta["repeat"] + 1)
    require(rounds and repeats, "no trials")
    for digest, answer in answers.items():
        require(digest == hashlib.sha256(answer.encode()).hexdigest(), "visible text changed")
    expected = set(itertools.product(cfg, rounds, cases, repeats))
    launches = set(itertools.product(cfg, rounds))
    positions = {(k, i): j for i in rounds for j, k in enumerate(cfg if i % 2 else cfg[::-1])}
    samples = read_csv(root / "samples.csv")
    loads = read_csv(root / "loads.csv")
    versions = {}
    for r in loads:
        key = (r["config"], int(r["round"]))
        require(key in launches and positions[key] == int(r["position"]), f"unexpected launch {key}")
        launches.remove(key)
        h = r["exe_sha256"]
        require(SHA.fullmatch(h) and versions.setdefault(key[0], h) == h, "executable changed")
        if minimum:
            require(int(r["spare_mib"])>=minimum and 0<=float(r["busy_pct"])<=5, "GPU busy before launch")
        require(0 < float(r["process_ready_ms"]) < math.inf, "invalid process timer")
    require(not launches, "missing launches")
    verify_interruptions(root,meta,loads,prompts)
    for r in samples:
        c, task = r["config"], r["case"]
        key = (c, int(r["round"]), task, int(r["repeat"]))
        require(key in expected, f"duplicate or unexpected sample {key}")
        expected.remove(key)
        require(positions[key[:2]] == int(r["position"]), f"order changed {key}")
        require(prompts[task]["sha256"] == r["input_sha256"] and int(r["prompt"]) == prompts[task]["tokens"],
                f"prompt changed {key}")
        require(SHA.fullmatch(r["tokens_sha256"]), f"bad output fingerprint {key}")
        n, cap, stop = int(r["output"]), int(r["limit"]), int(r["eos"])
        require(stop in (0, 1) and 1 < n <= cap == duel.BUDGET[task], f"bad budget {key}")
        require(n == cap or (stop and task not in duel.LIMITED), f"unexpected cap {key}")
        require(not r["answer_sha256"] or (stop and r["answer_sha256"] in answers), f"missing text {key}")
        require(duel.grade(task, answers.get(r["answer_sha256"])) == r["grade"], f"incorrect grade {key}")
        if task == "code":
            r["reference_ast"] = reference_ast(answers.get(r["answer_sha256"], ""))
        for f in ("wall_ms", "decode_ms", "decode_tps", "prompt_ms"):
            require(0 < float(r[f]) < math.inf, f"invalid {f} for {key}")
        # Timings and rates were independently rounded to three decimals.
        ms, rate = float(r["decode_ms"]), float(r["decode_tps"])
        require(abs(ms * rate - (n - 1) * 1000) <= .00051 * (rate + ms) + .001, f"rate mismatch {key}")
        if minimum:
            require(0<=float(r["other_engine_pct"])<math.inf,"invalid background utilization")
        if c in duel.carnelian.CONFIGS:
            require(all(r[q]=='' for q in ('proposed','accepted','copies','lookup','tree_steps'))
                    and 1<=int(r['steps'])<=n, 'invalid Carnelian steps')
            continue
        for a, p in [("accepted", "proposed"), ("copies", "lookup")]:
            require(0 <= int(r[a]) <= int(r[p]), f"invalid acceptance {key}")
        if c in duel.CONTROLS and duel.CONTROLS[c][2] and n>=20:
            require(int(r["proposed"])>0, f"missing external drafts {key}")
        if c.endswith("-base"):
            require(not int(r["proposed"]) and not int(r["lookup"]), f"base speculation {key}")
    require(not expected, f"missing {len(expected)} samples")
    return meta, samples, loads


def grouped(rows, *keys):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[k] for k in keys)].append(row)
    return result


def values(rows, field):
    return [float(r[field]) for r in rows if r[field] != ""]


def center(rows, field):
    return median(values(rows, field))


def span(rows, field, decimals=1):
    v = values(rows, field)
    if not v:
        return "n/a"
    fmt = lambda x: f"{x:.{decimals}f}"
    if len(v) == 1:
        return fmt(v[0])
    return f"{fmt(median(v))} [{fmt(min(v))}–{fmt(max(v))}]"


def pair(current, baseline):
    def keyed(rows):
        return {(r["round"],r["repeat"]):r for r in rows}

    a, b = keyed(current), keyed(baseline)
    require(a.keys() == b.keys() and len(a) == len(current) == len(baseline), "unmatched samples")
    metrics = dict(wall_ratio=center(baseline,"wall_ms") / center(current,"wall_ms"),
                   decode_ratio=center(current,"decode_tps") / center(baseline,"decode_tps"),
                   prompt_ratio=center(baseline,"prompt_ms") / center(current,"prompt_ms"),
                   faster=0, tokens_equal=0, answers_equal=0, pairs=len(a))
    for k, r in a.items():
        t = b[k]
        require((r["input_sha256"], r["limit"]) == (t["input_sha256"], t["limit"]), "unmatched prompt")
        metrics["faster"] += float(r["wall_ms"]) < float(t["wall_ms"])
        metrics["tokens_equal"] += r["tokens_sha256"] == t["tokens_sha256"]
        metrics["answers_equal"] += bool(r["answer_sha256"]) and r["answer_sha256"] == t["answer_sha256"]
    return metrics


def exact_suite(meta, samples):
    """Sum within complete passes before summarizing across repetitions."""
    automatic = {"edit", "client", "needle8k", "needle30k", *duel.perigee_tasks.TASKS, *duel.TRANSFORMS}
    cases = [name for name in meta["cases"] if name in automatic]
    if not cases:
        return cases, {}
    passes = grouped((r for r in samples if r["case"] in cases), "config", "round", "repeat")
    result = {}
    for cfg in meta["configs"]:
        runs = [rows for (name, _, _), rows in passes.items() if name == cfg]
        require(len(runs) == meta["rounds"] * meta["repeat"], "missing suite pass")
        times, perfect, correct = [], 0, 0
        for rows in runs:
            require(Counter(r["case"] for r in rows) == Counter(cases), "incomplete suite pass")
            seconds = math.fsum(float(r["wall_ms"]) for r in rows) / 1000
            require(0 < seconds < math.inf, "invalid suite time")
            times.append(seconds)
            n = sum(r["grade"] == "exact" for r in rows)
            correct += n
            perfect += int(n == len(cases))
        result[cfg] = dict(correct=correct, count=len(times) * len(cases), perfect=perfect,
                           seconds=times, correct_per_min=correct * 60 / math.fsum(times))
    return cases, result


def memory_flags(loads):
    """Identify launches worth inspecting before attributing ratios to the engine."""
    flagged = set()
    for (config,), rows in grouped(loads, "config").items():
        shared = values(rows, "peak_shared_mib")
        if not shared:
            continue
        require(all(0 <= x < math.inf for x in shared), "invalid shared memory peak")
        if max(shared) >= 1024 or max(shared) - min(shared) >= 512:
            flagged.add(config)
    return flagged


def background_peak(samples):
    """Busiest engine outside the worker over any one timed request."""
    peaks = {}
    for row in samples:
        value = row.get("other_engine_pct", "")
        if value == "":
            continue
        pct = float(value)
        require(0 <= pct < math.inf, "invalid background utilization")
        cfg = row["config"]
        peaks[cfg] = max(peaks.get(cfg, 0), pct)
    return peaks


def telemetry_review(samples, loads):
    """Check each full configuration, including missing launch or request counters."""
    peaks = background_peak(samples)
    by_launch = grouped(loads, "config")
    review = {}
    for (cfg,), rows in grouped(samples, "config").items():
        launches = by_launch[cfg,]
        measured = [r for r in launches if r.get("peak_shared_mib") not in (None, "")]
        shared = values(measured, "peak_shared_mib")
        busy = peaks.get(cfg)
        causes = []
        if any(r.get("other_engine_pct") in (None, "") for r in rows):
            causes.append("activity missing")
        if busy is not None and busy >= BUSY_PERCENT:
            causes.append("activity")
        if not shared or len(shared) != len(launches):
            causes.append("memory missing")
        if memory_flags(measured):
            causes.append("shared memory")
        review[cfg] = (len(rows), busy, min(shared, default=""), max(shared, default=""), causes)
    return review


def activity_comparison(samples, loads):
    """Same build and work in a single study, separated by other GPU activity."""
    excluded = {cfg for cfg, entry in telemetry_review(samples, loads).items()
                if any(cause != "activity" for cause in entry[-1])}
    workload = defaultdict(list)
    for row in samples:
        if row["config"] in excluded or row.get("other_engine_pct", "") == "":
            continue
        # Executable identity and constant settings are verified at study load.
        # Keep the work fixed even when two paths emit identical visible text.
        key = tuple(row.get(k, "") for k in (
            "config", "case", "input_sha256", "tokens_sha256", "limit", "output",
            "steps", "tree_steps", "accepted", "proposed", "lookup", "copies"))
        workload[key].append(row)
    comparisons = []
    for key, rows in sorted(workload.items()):
        quiet = [r for r in rows if float(r["other_engine_pct"]) < 10]
        busy = [r for r in rows if float(r["other_engine_pct"]) >= BUSY_PERCENT]
        if len(quiet) < 2 or len(busy) < 2:
            continue
        comparisons.append(dict(config=key[0], case=key[1], digest=key[3], steps=key[6],
                                quiet=len(quiet), busy=len(busy),
                                quiet_pct=center(quiet, "other_engine_pct"),
                                busy_pct=center(busy, "other_engine_pct"),
                                quiet_ms=center(quiet, "wall_ms"),
                                busy_ms=center(busy, "wall_ms")))
    return comparisons


def summarize(meta, samples, loads):
    configs, cases = meta["configs"], meta["cases"]
    groups = grouped(samples, "case", "config")
    launches = grouped(loads, "config")
    review = telemetry_review(samples, loads)
    memory = {c for c, row in review.items() if "shared memory" in row[-1]}
    busy = {c for c, row in review.items() if "activity" in row[-1]}
    missing = {c for c, row in review.items() if any(reason.endswith(" missing") for reason in row[-1])}
    flagged = memory | busy | missing
    lines = [
        "# Perigee comparison",
        "",
        f"The run covered {meta['rounds']} round(s), {meta['repeat']} repetition(s) per task and "
        f"{len(samples)} timed requests. Each configuration used a fresh process per round. Requests started "
        f"with an empty prompt cache. The context allocation was {meta['context']:,} tokens for every "
        "engine. The model and one untimed 128-token warmup were already loaded.",
        "",
        "Cells show the median [minimum–maximum]. Wall time includes local transport. Prompt time "
        "comes from each engine. Decode rate counts generated tokens after the first, including "
        "reasoning and end markers. The final visible answer alone determines the task grade.",
        "",
        "| Task | Configuration | Input | Output | Prompt ms | Decode tok/s | Wall ms | Grades |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    restarts = sum(int(load.get("restarts",0)) for load in loads)
    if restarts:
        lines[4:4] = [
            f"The GPU monitor interrupted {restarts} launch(es). Each was repeated in full with "
            "the same request order. Only complete launches contribute to the results. See "
            "`interruptions.csv` for causes and `partial.csv` for any completed requests from stopped launches.", ""]
    if missing:
        labels = ", ".join(f"`{c}`" for c in sorted(missing))
        lines[4:4] = [
            f"**Incomplete GPU measurements for {labels}.** At least one request lacks a background "
            "activity reading or a launch lacks a shared memory peak. The report retains raw times "
            "and grades and omits speed ratios for the affected configurations.", ""]
    if busy:
        labels = ", ".join(f"`{c}` ({review[c][1]:.1f}%)" for c in sorted(busy))
        lines[4:4] = [
            f"**Check background GPU activity for {labels}.** During at least one timed request, "
            "other processes averaged at least 20% on one GPU engine, excluding the desktop "
            "compositor's own 3D activity. These readings can include work on different engines. "
            "Ratios involving these configurations are omitted.", ""]
    if memory:
        labels = ", ".join(f"`{c}`" for c in sorted(memory))
        lines[4:4] = [
            f"**Check GPU memory placement for {labels}.** Peak shared GPU memory reached 1 GiB "
            "or varied by at least 512 MiB across launches. These are review thresholds. Shared "
            "memory can include intentional host allocations. The counters alone cannot prove paging. "
            "All raw timings and grades remain in the tables. Ratios involving these configurations "
            "are omitted. See the per-launch measurements below.", ""]
    if meta.get("fingerprints_only"):
        lines[4:4] = ["This report checks prompt counts and hashes against the archive. "
                      "Use `--inputs` with the original or regenerated token IDs to recompute the hashes.", ""]
    if meta.get('car_source'):
        chunk=meta.get('car_chunk') or 'automatic'
        lines[4:4]=[f"Carnelian v2026.12.15 uses FP16 KV, {chunk} prefill chunk size and "
                    "the same target GGUF. Its steps include the first token. The protocol omits "
                    "proposal counters. Prompt time includes its reported setup time.", ""]
    if meta.get('external'):
        versions=sorted({v[1] for v in meta['external'].values()})
        lines[4:4]=[f"The external builds are {', '.join(versions)}. "
                    f"llama.cpp uses {meta['llama_kv']} target KV and {meta['llama_draft_kv']} draft KV. "
                    f"Its draft cutoff is {meta['llama_cutoff']}. "
                    f"Full sliding window allocation is {'on' if meta['llama_swa_full'] else 'off'}. "
                    "The -mix configurations allow ngram-simple and DFlash-2 together.", ""]
    if meta.get("host_embeddings"):
        lines[4:4]=["The current Perigee worker keeps its input embedding tables in host memory.", ""]
    if any(meta.get('llama_'+k) for k in ('host_embeddings','ubatch','load_mode','draft_ubatch')):
        details = []
        if meta.get('llama_load_mode'):
            details.append(f"the {meta['llama_load_mode']} load mode")
        if meta.get('llama_draft_ubatch'):
            details.append(f"a draft batch limit of {meta['llama_draft_ubatch']}")
        if meta.get("llama_host_embeddings"):
            details.append("the 721.4 MiB input embedding table in host memory")
        if meta.get("llama_ubatch"):
            details.append(f"a physical batch limit of {meta['llama_ubatch']}")
        lines[4:4] = ["This separate llama.cpp configuration uses " + " and ".join(details) + ".", ""]
    for case, cfg in itertools.product(cases, configs):
        rows = groups[case, cfg]
        counts = Counter(r["grade"] for r in rows)
        grades = ", ".join(f"{grade} {count}/{len(rows)}" for grade,count in sorted(counts.items()))
        if case == "code" and all("reference_ast" in r for r in rows):
            grades += f", reference AST {sum(r['reference_ast'] for r in rows)}/{len(rows)}"
        lines.append(f"| {case} | {cfg} | {rows[0]['prompt']} | {span(rows,'output',0)} | "
                     f"{span(rows,'prompt_ms')} | {span(rows,'decode_tps')} | {span(rows,'wall_ms')} | {grades} |")
    comparison = next((k for k in ("after", "after-base") if k in configs), None)
    if comparison and comparison not in flagged and len(set(configs)-flagged) > 1:
        lines += [
            "", f"## {comparison} relative to each alternative", "",
            "Values above 1 favor the new build. Ratios compare medians. Wins count lower wall times "
            "within the same round and repetition. Answer equality requires two completed visible "
            "answers with identical bytes. Capped trials measure throughput only. Equal answers may "
            "still contain different token sequences. A faster wrong answer is a failed task.", "",
            "| Task | Alternative | Prompt | Decode | Wall | Wall wins | Same tokens | Same answer |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
        for case, cfg in itertools.product(cases, configs):
            if cfg == comparison or cfg in flagged:
                continue
            d = pair(groups[case, comparison], groups[case, cfg])
            n = d["pairs"]
            same = "—" if case in duel.LIMITED else f"{d['answers_equal']}/{n}"
            lines.append(f"| {case} | {cfg} | {d['prompt_ratio']:.3f}× | {d['decode_ratio']:.3f}× | "
                         f"{d['wall_ratio']:.3f}× | {d['faster']}/{n} | {d['tokens_equal']}/{n} | {same} |")
    covered, suite = exact_suite(meta, samples)
    if len(covered) > 1:
        lines += [
            "", "## Timed passes with exact answer checks", "",
            "Each pass includes one request for each of " + ", ".join(covered) + ". "
            "The table sums wall time within a round and repetition before taking the median. "
            "Times include failed requests. The last column divides all correct answers by the "
            "combined elapsed minutes. Repetitions reuse the same tasks.", "",
            "| Configuration | Correct answers | Perfect passes | Seconds per pass | Correct/min |",
            "|---|---:|---:|---:|---:|",
        ]
        for cfg, s in suite.items():
            times = [{"s": v} for v in s["seconds"]]
            lines.append(f"| {cfg} | {s['correct']}/{s['count']} | {s['perfect']}/{len(times)} | "
                         f"{span(times,'s',3)} | {s['correct_per_min']:.2f} |")
    lines += [
        "", "## Process launch and memory", "",
        "Ready time runs from starting the process to the engine handshake. OS file cache was allowed. "
        "Memory is the peak per-process Windows counter reading across launches. Sampling can miss peaks.", "",
        "| Configuration | Ready ms | Dedicated MiB | Shared MiB |", "|---|---:|---:|---:|",
    ]
    for cfg in configs:
        rows = launches[cfg,]
        peaks = [max(values(rows, key), default=None) for key in ("peak_dedicated_mib","peak_shared_mib")]
        mem = " | ".join("n/a" if peak is None else f"{peak:.1f}" for peak in peaks)
        lines.append(f"| {cfg} | {span(rows,'process_ready_ms')} | {mem} |")
    if memory:
        lines += ["", "### Launches with elevated or variable shared memory", "",
                  "| Configuration | Round | Dedicated MiB | Shared MiB | Total timed seconds |",
                  "|---|---:|---:|---:|---:|"]
        times = grouped(samples, "config", "round")
        for launch in loads:
            cfg, rep = launch["config"], launch["round"]
            if cfg not in memory:
                continue
            duration = math.fsum(values(times[cfg, rep], "wall_ms")) / 1000
            lines.append(f"| {cfg} | {rep} | {launch['peak_dedicated_mib'] or 'n/a'} | "
                         f"{launch['peak_shared_mib'] or 'n/a'} | {duration:.3f} |")
    sensitivity = activity_comparison(samples, loads)
    if sensitivity:
        lines += ["", "## The same work under different GPU loads", "",
                  "Each row uses the same engine build, request, full output token IDs and "
                  "reported step and proposal counts. Both groups contain at least two measurements. "
                  "The quiet group is below 10% background activity and the busy group is at least "
                  "20%. Intermediate observations remain in the main table. Configurations flagged "
                  "for memory placement are excluded. These are observed medians. Run order, clocks "
                  "and other work also affect them.", "",
                  "| Configuration | Task | Token hash | Quiet n | Busy n | Quiet GPU % | Busy GPU % | Quiet ms | Busy ms |",
                  "|---|---|---|---:|---:|---:|---:|---:|---:|"]
        for x in sensitivity:
            lines.append(f"| {x['config']} | {x['case']} | `{x['digest'][:12]}` | {x['quiet']} | "
                         f"{x['busy']} | {x['quiet_pct']:.1f} | {x['busy_pct']:.1f} | "
                         f"{x['quiet_ms']:.1f} | {x['busy_ms']:.1f} |")
    if "code" in cases:
        lines += ["", "The short code check compares the full parsed Python syntax tree with this "
                  "reference. Quote style and whitespace can differ. A different implementation may "
                  "also be correct. Generated code is never executed.", "", "```python", INITIALS, "```"]
    lines.extend(["", "Exact grades check completed answers against task references. Prose and other "
                  "review grades require manual judgment. Small samples on one machine describe these "
                  "runs and provide no population guarantee.", ""])
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path, help="A completed perigee_duel output directory")
    p.add_argument("--output", type=Path, help="New Markdown report, or stdout when omitted")
    p.add_argument("--inputs",type=Path,help="Shared inputs.json for an archived campaign")
    args = p.parse_args()
    result = summarize(*verify(args.root,args.inputs))
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as f:
            f.write(result)
    else:
        print(result)


if __name__ == "__main__":
    main()
