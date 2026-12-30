"""Compare a prefix retry, RAM switch and seeded sampling on the same input IDs.

The timed JSONL round trip uses the trial executable on both sides. A
one-token request measures time to first token without a streaming client.
Explicit snapshot cost is reported separately. No sampled IDs are saved.
"""
import argparse
import json
import time
from pathlib import Path

import perigee_duel as duel


def session(run, ids, depth):
    def call(label, request, duration="wall_ms", reference=None):
        start = time.perf_counter_ns()
        r = run.exchange(request)
        external = (time.perf_counter_ns() - start) / 1e6
        if "error" in r:
            raise ValueError(f"{label}: {r['error']}")
        tokens = r.get("tokens", [])
        n = len(request.get("ids", []))
        if n:
            cold = not request["reuse"]
            if (r["kept"] + r["read"] != n or (cold and r["kept"]) or
                    min(r["kept"],r["read"]) < 0 or not 0 < len(tokens) <= request["limit"]):
                raise ValueError(f"Inconsistent counts in {label}")
            if r["eog"] != (tokens[-1] in duel.EOG):
                raise ValueError(f"Wrong EOS flag for {label}")
            if len(tokens) != request["limit"] and not r["eog"]:
                raise ValueError(f"Early termination in {label}")
        elif r.get("bytes",0) <= 0 or r["kept"] < 1:
            raise ValueError(f"Empty snapshot for {label}")
        if r[duration] < 0 or (len(tokens) > 1 and not r["decode_ms"] > 0):
            raise ValueError(f"Invalid timing for {label}")
        row = dict(
            operation=label, input=n, kept=r["kept"], read=r.get("read", 0), output=len(tokens),
            input_sha256=duel.prompts.fingerprint(request["ids"]) if n else "",
            tokens_sha256=duel.prompts.fingerprint(tokens) if n else "",
            identical=int(tokens == reference) if reference is not None else "",
            ttft_ms=r.get("ttft_ms", ""), engine_ms=r[duration], round_trip_ms=round(external,3),
            decode_tps=round((len(tokens)-1)*1e3/r["decode_ms"],3) if len(tokens)>1 else "",
            bytes=r.get("bytes", 0), seed=request.get("seed", ""), temperature=request.get("temperature",""),
        )
        return tokens, row

    def ask(key, count, reuse, temp=0, seed=duel.SEED):
        return dict(ids=ids[key], limit=count, reuse=reuse, checkpoint=True, seed=seed,
                    temperature=temp, draft=depth, cutoff=.25, hybrid=True, tree=True)

    run.exchange({"cmd":"reset"})
    # A matched first token, exact retry and partial rollback. Existing trailing
    # output forces honest prefix reconciliation. Save the entire live state.
    original, row = call("cold", ask("needle8k", 128, False))
    yield row
    _, row = call("retry", ask("needle8k", 1, True), reference=original[:1])
    yield row
    _, row = call("save", {"cmd":"save"}, "ms")
    yield row
    # Change 16 tokens at the end of a real prompt. This models a suffix edit
    # and intentionally makes no claim about the quality of the response.
    modified = ask("needle8k", 1, True)
    modified["ids"] = modified["ids"][:-16] + ids["code"][-16:]
    warm, row = call("suffix", modified)
    yield row
    # Touch a different prompt before restoring. Keep the pool intact.
    call("switch", ask("prose", 1, False))
    _, row = call("restore", {"cmd":"restore"}, "ms")
    yield row
    _, row = call("restored_suffix", modified, reference=warm)
    yield row
    for key in ("code", "prose"):
        a, row = call("sample_"+key, ask(key, 128, False, .8))
        yield row
        _, row = call("repeat_"+key, ask(key, 128, True, .8), reference=a)
        yield row
        b, row = call("reseed_"+key, ask(key, 128, True, .8, duel.SEED+1))
        row["changed_seed_changed_output"] = int(a != b)
        yield row
        _, row = call("fresh_"+key, ask(key, 128, False, .8, duel.SEED+1), reference=b)
        yield row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inputs", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--before", type=Path, required=True)
    p.add_argument("--current", type=Path, default=duel.ENGINE/"bin/perigee_trial.exe")
    p.add_argument("--rounds", type=int, default=2)
    p.add_argument("--repeat", type=int, default=2)
    args = p.parse_args()
    if min(args.rounds,args.repeat) < 1:
        p.error("Counts must be positive")
    ids = json.loads(args.inputs.read_text(encoding="utf-8"))
    duel.validate_cases(ids)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/"settings.json").write_text(json.dumps(vars(args), default=str,indent=2),encoding="utf-8")
    for r in range(1, args.rounds+1):
        for name in (["before", "after"] if r%2 else ["after","before"]):
            with duel.launch(name, args, args.output/f"{r:02}-{name}.log") as (run, _, _, sha):
                run(ids["code"],128)
                for n in range(1,args.repeat+1):
                    for row in session(run, ids, 10 if name=="before" else 15):
                        row.setdefault("changed_seed_changed_output", "")
                        row.update(config=name, round=r, repeat=n, exe_sha256=sha)
                        duel.append(args.output/"samples.csv", row)
                        print(f"{r} {name} {n} {row['operation']:16s}  {row['round_trip_ms']:9.3f} ms  "
                              f"{row['read']:4d} read  {row['decode_tps']}  {row['identical']}", flush=True)


if __name__ == "__main__":
    main()
