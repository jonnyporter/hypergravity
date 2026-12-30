"""Build the 0.1.0 website tables from audited measurement files, without network access."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import statistics
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
VERSION = "0.1.0"
DEST = HERE.parents[2] / "docs" / "benchmarks" / VERSION
ARCHIVE = HERE / "results/perigee-7900xtx.zip"
APP = HERE / f"windows-{VERSION}.csv"
REPEAT = HERE / f"windows-{VERSION}-repeat.csv"
TRIAL = "c11c75f4368dcb23cdf054ac7e786a71d58bd828feda1f33a88a78aca084d556"
ENGINE = "eb7111c6f28566f0fb763c93847bb99ce7b8587a1f28c5392bd2e2e01250cd43"
LABELS = {
    "after": "Perigee",
    "car15-pure": "Carnelian · DFlash",
    "car15": "Carnelian · DFlash + suffix",
    "before": "Original Perigee",
    "rdna15": "RDNA-FAST 1.2.16",
    "rocm-new15": "llama.cpp b13802 · ROCm",
}
CANDIDATES = ("after", "car15-pure", "car15")
BASALT = "https://github.com/jesdga95/basalt/blob/d9dec2364a243bd201a44deaf15a6493f5c48374/docs/community/runs/muse-glimmer-1.5-30b/"
# Community hardware and formats differ. Keep the submitted numbers separate.
COMMUNITY = {
    "RTX 5080": ("c56da8e3f9e5", "Basalt 0.12.0 · Linux · STQ_PAIR1 · INT8", [204.5, 1016.7, 148.7, 4228.5, 3593.0]),
    "RTX 5090": ("6c6304b0154f", "Basalt 0.11.0 · Linux · NVFP4 · INT8", [366.9, 2047.9, 263.2, 13048.9, 9791.1]),
}


def check(ok, hint):
    if not ok:
        raise ValueError(hint)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


def as_csv(table):
    stream = io.StringIO(newline="")
    fields = list(dict.fromkeys(k for record in table for k in record))
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(table)
    return stream.getvalue()


def groups(table, *fields):
    result = defaultdict(list)
    for row in table:
        result[tuple(row[field] for field in fields)].append(row)
    return result


def med(table, name):
    return round(statistics.median(float(x[name]) for x in table), 3)


def active(table):
    activity = [float(r["other_engine_pct"]) for r in table]
    busy = max(activity)
    peak = [float(r.get("shared_mib") or r["peak_shared_mib"]) for r in table]
    check(all(0 <= n < 20 for n in activity) and all(0 <= n < 1024 for n in peak) and max(peak) - min(peak) < 512,
          "A comparison exceeded the background activity or shared-memory limit")
    return {"peak_shared_mib": max(peak), "max_other_gpu_pct": busy}


def rate(table):
    """Count generated tokens after the first over summed decode time."""
    check(all(int(r["output"]) > 1 and float(r["decode_ms"]) > 0 for r in table), "Missing decode time")
    return round(sum(int(r["output"]) - 1 for r in table) * 1000 / math.fsum(float(r["decode_ms"]) for r in table), 3)


def pass_stats(milliseconds):
    check(all(math.isfinite(t) and t > 0 for t in milliseconds), "Invalid elapsed time")
    # Keep ties at half a microsecond stable across Python versions.
    seconds = [Decimal(str(t)) / 1000 for t in milliseconds]
    return {
        "passes": len(milliseconds),
        "mean_seconds": float(round(statistics.mean(seconds), 6)),
        "pass_seconds": [float(round(t, 6)) for t in seconds],
    }


def paired(table, cases, passes, configs):
    """Fail if a task is missing, duplicated, ungraded or changed between engines."""
    check({r["config"] for r in table} == set(configs), "Unexpected engine set")
    shared = None
    output = []
    for config in configs:
        subset = [r for r in table if r["config"] == config]
        batches = groups(subset, "round", "repeat")
        check(len(batches) == passes and all(len(v) == cases for v in batches.values()), "Incomplete passes")
        check(all(r["grade"] == "exact" and r["answer_sha256"] for r in subset), "A task failed its check")
        keyed = {(r["round"], r["repeat"], r["case"]): r for r in subset}
        check(len(keyed) == len(subset), "Duplicate task in pass")
        check(len({r["case"] for r in subset}) == cases, "Unexpected task count")
        if shared is None:
            shared = keyed
        check(shared.keys() == keyed.keys() and all(
            r["input_sha256"] == shared[k]["input_sha256"] and r["limit"] == shared[k]["limit"]
            for k, r in keyed.items()), "Different prompts or token budgets")
        result = {
            "id": config, "engine": LABELS[config], "correct": len(subset), "requests": len(subset),
            "decode_tps": rate(subset), **active(subset),
            **pass_stats([math.fsum(float(r["wall_ms"]) for r in batch) for batch in batches.values()]),
        }
        if output:
            other = result["mean_seconds"]
            ours = output[0]["mean_seconds"]
            result.update(
                perigee_throughput_ratio=round(other / ours, 4),
                perigee_time_saved_pct=round((1 - ours / other) * 100, 3),
                perigee_faster_pairs=sum(float(shared[k]["wall_ms"]) < float(r["wall_ms"]) for k, r in keyed.items()),
                identical_visible_pairs=sum(shared[k]["answer_sha256"] == r["answer_sha256"] for k, r in keyed.items()),
            )
        output.append(result)
    return output


def math_runs(archive):
    study = "study-site-math"
    totals = rows(archive.read(f"{study}/math.csv"))
    detail = rows(archive.read(f"{study}/problems.csv"))
    grouped = groups(detail, "config", "round")
    check(len(totals) == len(grouped) == 6, "Missing math runs")
    results = []
    baseline = None
    for config in CANDIDATES:
        runs = [r for r in totals if r["config"] == config]
        check({r["round"] for r in runs} == {"1", "2"}, "Missing math pass")
        for run in runs:
            questions = grouped[config, run["round"]]
            inputs = {q["id"]: q["input_sha256"] for q in questions}
            if baseline is None:
                baseline = inputs
            check(inputs == baseline and len(inputs) == len(questions) == int(run["count"]) == 64, "Math prompts changed")
            check(sum(q["grade"] == "exact" for q in questions) == int(run["correct"]), "Math grade differs")
        scores = [int(r["correct"]) for r in runs]
        results.append({
            "id": config, "engine": LABELS[config], "problems_per_pass": 64, "correct_by_pass": scores,
            "correct_per_minute": round(60000 * sum(scores) / math.fsum(float(r["queue_ms"]) for r in runs), 3),
            **active(runs), **pass_stats([float(r["queue_ms"]) for r in runs]),
        })
    return results


def packaged(table):
    cases = {"addition", "code", "math", "copy"}
    expected = {(str(i), str(i in (0, 3)), case) for i in range(4) for case in cases}
    check({(r["pass_id"], r["draft"], r["case"]) for r in table} == expected, "Changed service workload")
    check(all(r["context"] == "32768" and r["host"] == "False" and int(r["gpu_samples"]) > 0
              and 0 < float(r["ttft"]) <= float(r["total"]) and 0 < float(r["visible"]) <= float(r["total"])
              and all(math.isfinite(float(r[k])) and float(r[k]) > 0 for k in ("ready_ms", "total", "n"))
              for r in table), "Invalid service conditions")
    check(len(table) == 16 and all(r["correct"] == "True" for r in table), "Incomplete app measurements")
    check(len(groups(table, "case")) == 4, "Missing app cases")
    for requests in groups(table, "case").values():
        check(len({r["output"] for r in requests}) == 1 and len({r["pass_id"] for r in requests}) == 4,
              "Answers changed between app loads")
    result = []
    for enabled in (True, False):
        subset = [r for r in table if r["draft"] == str(enabled)]
        loads = list(groups(subset, "pass_id").values())
        check(len(loads) == 2 and all(len(batch) == 4 for batch in loads), "Missing load or case")
        result.append({
            "helper": enabled, "correct": len(subset), "requests": len(subset),
            "median_load_ms": med([batch[0] for batch in loads], "ready_ms"),
            "median_first_token_ms": med(subset, "ttft"), "median_first_visible_ms": med(subset, "visible"),
            "median_complete_ms": med(subset, "total"),
            "peak_dedicated_gib": round(max(float(r["peak_dedicated_mib"]) for r in subset) / 1024, 3),
            **active(subset),
        })
    return result


def service_runs():
    first, repeat = (rows(file.read_bytes()) for file in (APP, REPEAT))

    def answers(table):
        return {(r["pass_id"], r["case"]): (r["output"], r["n"]) for r in table}

    check(answers(first) == answers(repeat), "Different answers in the service repeat")
    return {
        "source": APP.name, "sha256": sha(APP), "results": packaged(first),
        "repeat": {"source": REPEAT.name, "sha256": sha(REPEAT), "results": packaged(repeat)},
    }


def comparisons():
    with ZipFile(ARCHIVE) as archive:
        meta = json.loads(archive.read("archive.json"))
        def data(study, file="samples.csv"):
            return rows(archive.read(f"{study}/{file}"))

        def settings(study):
            return json.loads(archive.read(f"{study}/settings.json"))

        selected = []
        suites = []
        for study, title, size, passes, order in (
            ("study-site-transform", "Eight exact file edits", 8, 4, CANDIDATES),
            ("study-site-outcomes", "Six structured tasks", 6, 4, CANDIDATES),
            ("study-transform", "Earlier five-engine file edits", 8, 2,
             ("after", "car15-pure", "before", "rdna15", "rocm-new15")),
        ):
            table = data(study)
            selected.extend(dict(study=study, **row) for row in table)
            summary = paired(table, size, passes, order)
            loads = data(study, "loads.csv")
            for record in summary:
                hashes = {r["exe_sha256"] for r in loads if r["config"] == record["id"]}
                check(len(hashes) == 1 and len(next(iter(hashes))) == 64, "Inconsistent binary")
                record["binary_sha256"] = hashes.pop()
            if study != "study-transform":
                check(summary[0]["binary_sha256"] == TRIAL, "Unexpected trial binary")
            suites.append({
                "study": study, "title": title, "cases_per_pass": size,
                "build": "earlier" if study == "study-transform" else "release trial",
                "results": summary,
            })

        single = []
        for study in ("study-app-decode", "study-app-prefill"):
            table = data(study)
            selected.extend(dict(study=study, **row) for row in table)
            for (case, config), subset in groups(table, "case", "config").items():
                check(len(subset) == 4, "Single-prompt repeat count changed")
                single.append({
                    "study": study, "case": case, "engine": LABELS[config], "id": config,
                    "grade": subset[0]["grade"], "requests": len(subset), "median_output_tokens": med(subset, "output"),
                    "median_complete_ms": med(subset, "wall_ms"), "median_prompt_ms": med(subset, "prompt_ms"),
                    "median_decode_tps": med(subset, "decode_tps"), **active(subset),
                })

        sampling = []
        study = "study-release-sampling"
        sample_settings = settings(study)
        check(sample_settings["binary"] == TRIAL, "Unexpected sampler")
        for (mode,), subset in groups(data(study, "sampling.csv"), "mode").items():
            check(len(subset) == 32 and all(int(r["output"]) == 320 for r in subset), "Check token caps")
            sampling.append({
                "mode": mode, "requests": len(subset), "tokens_per_request": 320, "decode_tps": rate(subset),
                "total_seconds": round(math.fsum(float(r["wall_ms"]) for r in subset) / 1000, 4), **active(subset),
            })

        basalt = data("study-basalt-q8", "basalt.csv")
        context = []
        for index, case in enumerate(("conv", "struct", "prose", "pp16", "pp64")):
            field = "prefill_tps" if case.startswith("pp") else "decode_tps"
            subset = [r for r in basalt if r["case"] == case]
            check(len(subset) == 2, "Missing Basalt prompt")
            context.append({
                "case": case, "metric": field, "RX 7900 XTX": med(subset, field),
                **{gpu: entry[2][index] for gpu, entry in COMMUNITY.items()},
            })

        run = settings("study-site-transform")
        check(settings("study-site-math")["hashes"]["after"] == TRIAL, "Unexpected math binary")
        public = {
            "schema_version": 1, "version": VERSION, "measured_utc": ["2026-12-29", "2026-12-30"],
            "machine": {
                "gpu": "AMD Radeon RX 7900 XTX", "vram_gib": 24, "cpu": "AMD Ryzen 7 5700X3D",
                "ram_gib": 64, "os": "Windows 11", "os_build": 26300, "driver": "32.0.32031.5009",
            },
            "target": "Muse Glimmer 1.5 30B INT4 Q4_K", "draft": "DFlash-2 2.8B Q4_K",
            "models": [{"name": file, "size_bytes": values[0], "sha256": values[1]} for file, values in run["models"].items()],
            "engine": {"trial_sha256": TRIAL, "packaged_sha256": ENGINE},
            "archive": {"name": ARCHIVE.name, "sha256": sha(ARCHIVE),
                        "studies": len(meta["studies"]), "records": sum(meta["studies"].values())},
            "paired_method": {
                "context_tokens": run["context"], "temperature": run["temperature"], "cache": "FP16",
                "max_draft_tokens": 15, "carnelian_version": "2026.12.15", "carnelian_commit": run["car_source"],
                "unit": "Mean seconds for the whole warm set. Lower is faster.",
                "scope": "Single Windows machine. Repeats of the same prompts, with opposite engine order on the second launch.",
                "caveat": "The five-engine run used an earlier Perigee build. Do not combine timings from different studies.",
            },
            "suites": suites, "single_prompt": single,
            "math": {"study": "study-site-math", "corpus": "GSM8K", "effort": "low",
                     "token_limit": 1024, "results": math_runs(archive)},
            "sampling": {
                "study": study, "context_tokens": sample_settings["context"], "default_mode": "cdf",
                "note": "16 prompts with two seeds. Capped output, ungraded. Rate includes reasoning tokens.",
                "results": sorted(sampling, key=lambda x: x["mode"]),
            },
            "windows_service": service_runs(),
            "different_hardware": {
                "study": "study-basalt-q8", "comparable_as_engines": False,
                "note": "Individual system reports. Hardware, OS, weights, cache and measurement methods differ.",
                "local": "Perigee · Windows · Q4_K · Q8 cache",
                "community": {gpu: {"source": BASALT + e[0] + ".json", "runtime": e[1]} for gpu, e in COMMUNITY.items()},
                "results": context,
            },
        }
        summary_csv = [
            {**{"study": suite["study"], "build": suite["build"], "tasks_per_pass": suite["cases_per_pass"]},
             **{key: val for key, val in record.items() if key != "pass_seconds"},
             **{f"pass_{i}_seconds": t for i, t in enumerate(record["pass_seconds"], 1)}}
            for suite in suites for record in suite["results"]
        ]
        return {
            "benchmarks.json": json.dumps(public, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            "comparisons.csv": as_csv(summary_csv), "samples.csv": as_csv(selected),
            "math.csv": as_csv(data("study-site-math", "math.csv")),
            "sampling.csv": as_csv(data(study, "sampling.csv")), APP.name: APP.read_text(encoding="utf-8-sig"),
            REPEAT.name: REPEAT.read_text(encoding="utf-8-sig"),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if published data differs")
    parser.add_argument("--out", type=Path, default=DEST)
    args = parser.parse_args()
    if not args.check:
        args.out.mkdir(exist_ok=True, parents=True)
    for name, text in comparisons().items():
        path = args.out / name
        if args.check:
            check(path.read_bytes() == text.encode("utf-8"), f"Regenerate {name}")
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
        print(name, sha(path))


if __name__ == "__main__":
    main()
