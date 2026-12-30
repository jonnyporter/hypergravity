"""Time alternating between two documents through the production JSONL interface.

Same executable, prompts, ordering and sampling. Only the optional session
field changes. Each pair sees an exact repeat and a different suffix. The
client wall clock includes the outbound session save, restore, rendering,
reading, reasoning and the entire visible answer. No explicit save command.
"""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import time

from perigee_context import records
from perigee_duel import ENGINE, SEED, append, digest
from perigee_native import require, serve
import runtime


def questions(name, count):
    start, codes = {
        "north": (1, ("copper-4267-birch", "indigo-8159-pine")),
        "south": (45000, ("silver-3724-elm", "orange-7083-fern")),
    }[name]
    first, last = start + count//4, start + count*3//4
    ledger = (f"Read the dispatch log for the {name} region. It contains two inventory notes.\n"
              + records(start,first) + f"\nInventory note for zone A. The release code is {codes[0]}.\n\n"
              + records(first,last) + f"\nInventory note for zone B. The release code is {codes[1]}.\n\n"
              + records(last,start+count))
    return [(ledger + f"\nWhich release code does the inventory note for zone {zone} specify? "
             "Return only the release code for that zone, without extra text.", code)
            for zone,code in zip("AB", codes, strict=True)]


def schedule(sizes, reverse):
    docs = {"north":questions("north",sizes[0]), "south":questions("south",sizes[1])}
    order = list(reversed(docs)) if reverse else list(docs)
    for label, version in (("initial",0), ("retry",0), ("new_question",1), ("retry_new",1)):
        for name in order:
            yield label, name, *docs[name][version]


def query(protocol, i, label, name, prompt, expected, automatic):
    order = dict(cmd="answer", id=i, prompt=prompt, seed=SEED, temperature=0, effort="low", max_tokens=768)
    if automatic:
        order["session"] = name
    start = time.perf_counter_ns()
    protocol.send(order)
    done, result, _ = protocol.result(i,"done")
    elapsed = (time.perf_counter_ns() - start)/1e6
    ok = done["why"]=="stop" and result.strip()==expected
    total = done["kept"]+done["read"]
    require(0<total<32768 and elapsed>0 and done["written"]>0, "invalid counts")
    if automatic:
        require(not done["stash_failed"] and done["current"], "session allocation failed")
        require(done["pool_bytes"]<=8*2**30,"excessive cache usage")
        if label.startswith("retry"):
            require(done["kept"]==total and done["read"]==0,"retry did not restore the question")
        if label=="new_question":
            require(0<done["read"]<100 and done["kept"]>0,"failed to reuse original log")
    return dict(operation=label, document=name, input=total, kept=done["kept"], read=done["read"],
                written=done["written"], grade="exact" if ok else "wrong", why=done["why"],
                expected=expected, answer=result.strip()[:128], prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                wall_ms=round(elapsed,3), ttft_ms=done["ttft_ms"], stash_ms=done.get("stash_ms",0),
                restore_ms=done["restore_ms"], pool_bytes=done.get("pool_bytes",0))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--exe",type=Path,default=ENGINE/"bin/perigee.exe")
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--sizes",type=int,nargs=2,default=(320,920),metavar=("NORTH","SOUTH"))
    p.add_argument("--rounds",type=int,default=2)
    args = p.parse_args()
    if args.rounds<1 or not 16<=min(args.sizes)<=max(args.sizes)<=1100:
        p.error("need positive rounds and 16 to 1100 records per document")
    env = runtime.environment("rocm-10.0")
    args.output.mkdir(parents=True,exist_ok=False)
    sha = digest(args.exe)
    (args.output/"settings.json").write_text(json.dumps(vars(args),default=str,indent=2),encoding="utf-8")
    errors = 0
    for r in range(args.rounds):
        for automatic in ([False,True] if r%2==0 else [True,False]):
            mode = "sessions" if automatic else "single"
            with tempfile.TemporaryDirectory(prefix="switch-") as tmp:
                with serve(args.exe,env,Path(tmp),"--ctx",32768) as (protocol,info):
                    require(info["session_cache"] and info["dflash"] and info["kv_format"]=="FP16","wrong build")
                    for i,s in enumerate(schedule(args.sizes,r%2),1):
                        row = query(protocol,i,*s,automatic)
                        errors += row["grade"]!="exact"
                        row.update(config=mode,round=r+1,exe_sha256=sha)
                        append(args.output/"samples.csv",row)
                        print(r+1,mode,*s[:2],row["grade"],row["wall_ms"],"ms",row["kept"],"kept",flush=True)
                require(not list(Path(tmp).glob("*.pkv")),"automatic persistence is forbidden")
    require(not errors,f"{errors} answers were incorrect")


if __name__=="__main__":
    main()
