"""Measure launch, internal first token, visible answer and complete request.

Alternate ordinary and warmed processes. Between requests, explicitly
forget the chat so only an exact match with the built-in header can be
reused. Report launch time separately as well as launch through answer.
No attempt is made to evict the GGUF from the operating system file cache.
"""
import argparse
import json
from pathlib import Path
import tempfile
import time

from perigee_duel import DATE, ENGINE, SEED, append, digest
from perigee_native import require, serve
import runtime
import gpu


QUESTIONS = (
    ("What is 2 plus 3? Reply with a single digit.", "5"),
    ("What is 3 times 2? Reply with a single digit.", "6"),
    ("What is 9 minus 5? Reply with a single digit.", "4"),
    ("What is 1 plus 7? Reply with a single digit.", "8"),
)


def ask(client, i, question, expected, effort, header):
    order = dict(cmd="answer", id=i, session="single", prompt=question, temperature=0,
                 seed=SEED, effort=effort, max_tokens=512)
    start = time.perf_counter_ns()
    client.send(order)
    first_visible = None
    pieces = []
    while True:
        event = client.receive()
        require(event.get("id")==i, "wrong request id")
        kind = event["event"]
        if kind=="text" and event["delta"]:
            if first_visible is None:
                first_visible = (time.perf_counter_ns()-start)/1e6
            pieces.append(event["delta"])
        if kind=="done":
            break
        require(kind not in ("error", "call"), f"invalid reply {event}")
    elapsed = (time.perf_counter_ns()-start)/1e6
    answer = "".join(pieces).strip()
    require(event["kept"]==header and event["read"]>0, "stale or missing header")
    require(0<event["ttft_ms"]<=elapsed+.1, "inconsistent first-token time")
    client.send(dict(id=100+i,cmd="forget",slot="single"))
    client.result(100+i,"forgotten")
    ok = event["why"]=="stop" and answer==expected
    return dict(question=i, effort=effort, expected=expected, answer=answer[:100], why=event["why"],
                grade="exact" if ok else "wrong", kept=header, read=event["read"], written=event["written"],
                ttft_ms=event["ttft_ms"], restore_ms=event["restore_ms"],
                visible_ms=round(first_visible,3) if first_visible is not None else "",
                wall_ms=round(elapsed,3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe",type=Path,default=ENGINE/"bin/perigee.exe")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--rounds",type=int,default=4)
    parser.add_argument("--host-embeddings",action="store_true")
    parser.add_argument("--context",type=int,choices=(4096,8192,32768),default=32768)
    gpu.queue_flags(parser)
    args = parser.parse_args()
    gpu.queue_options(parser,args)
    if args.rounds<1:
        parser.error("--rounds must be positive")
    env = runtime.environment("rocm-10.0")
    sha = digest(args.exe)
    args.output.mkdir(parents=True)
    (args.output/"settings.json").write_text(
        json.dumps(dict(rounds=args.rounds,exe_sha256=sha,date=DATE,seed=SEED,questions=QUESTIONS,
                        model="Muse Glimmer 1.5 Q4_K",context=args.context,host_embeddings=args.host_embeddings,
                        telemetry=args.telemetry,idle_mib=args.idle_mib,idle_wait=args.idle_wait,
                        yield_mib=args.yield_mib,reserve_mib=args.reserve_mib,stop_busy_pct=args.stop_busy_pct),indent=2),encoding="utf-8")
    with tempfile.TemporaryDirectory() as folder:
        for r in range(args.rounds):
            for warm in ([False,True] if r%2==0 else [True,False]):
                flags = ["--warm-prefix"] if warm else []
                if args.host_embeddings:
                    flags.append('--host-embeddings')
                flags.extend(('--ctx',args.context))
                with gpu.measurement(telemetry=args.telemetry,idle_mib=args.idle_mib,
                                     idle_wait=args.idle_wait,yield_mib=args.yield_mib) as (monitor,before), \
                        gpu.yield_when_busy(monitor,args.yield_mib,**gpu.pressure_limits(args)) as attach:
                    start = time.perf_counter_ns()
                    with serve(args.exe,env,Path(folder),*flags,on_start=attach) as (client,info):
                        launch_ms = (time.perf_counter_ns()-start)/1e6
                        header = info["warmed_tokens"]
                        require((header>0)==warm, "server did not honor --warm-prefix")
                        for i, (question,expected) in enumerate((*QUESTIONS,QUESTIONS[0])):
                            # The final request deliberately changes effort.
                            matched = i<len(QUESTIONS)
                            mark=time.perf_counter()
                            row = ask(client,i,question,expected,"medium" if matched else "low",
                                      header if matched else 0)
                            row.update(round=r+1,mode="warm" if warm else "plain",ready_ms=round(launch_ms,3),
                                       launch_to_done_ms=round(launch_ms+row["wall_ms"],3) if not i else "",
                                       exe_sha256=sha)
                            row.update(gpu.interval(monitor,client.child.pid,mark,before))
                            append(args.output/"samples.csv",row)
                            print(r+1,row["mode"],i,row["grade"],row["ready_ms"],row["ttft_ms"],
                                  row["visible_ms"],row["wall_ms"],flush=True)


if __name__=="__main__":
    main()
