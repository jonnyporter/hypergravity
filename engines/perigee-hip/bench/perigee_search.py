"""Evaluate passage selection independently from generated answers.

Decode the same ledger as perigee_context. A source hit means every
required line reached the model. The stricter answer grade also requires
the exact requested reply. Optional full attention runs use the same file,
questions, model and effort but no excerpt instruction or search budget.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import time

import fetch
from perigee_context import inventory, KEYS
from perigee_duel import append, DATE, digest, ENGINE, MuseDecoder, SEED
from perigee_native import command, require, serve
from perigee_tokens import tokenizer
import runtime


def ledger(exe, size, log):
    decoder = MuseDecoder(fetch.ROOT/fetch.MODEL)
    with tokenizer(exe,log) as call:
        def encode(text, chat, special):
            r = call(text,chat,special)
            require(r["roundtrip"], "invalid tokenizer roundtrip")
            return r["ids"]
        cases, positions = inventory(encode,decoder,size)
    raw = b"".join(map(decoder.pieces.__getitem__,cases["B"])).decode()
    text = raw[raw.index("Read this dispatch log."):raw.index("\nWhich release code does")]
    require(all(text.count(c)==1 for c in KEYS.values()), "incorrect inventory text")
    return text, positions


def questions(text, seed, count):
    # Require the exact source line, even where two bays happen to agree.
    for zone, code in KEYS.items():
        label = f"Inventory note for zone {zone}. The release code is {code}."
        prompt = (f"Which release code does the inventory note for zone {zone} specify? "
                  "Return only the release code for that zone, without extra text.")
        yield "note", prompt, code, [label]
    records = re.findall(r"^(Dispatch (\d{6}) \| depot \d{3} .*? \| bay (\d{2}))$", text, re.M)
    samples = random.Random(seed).sample(records, count*3)
    for row, number, bay in samples[:count]:
        yield ("dispatch",f"Which bay is listed for dispatch {number}? Return only its two-digit bay number.",
               bay,[row])
    for i in range(count,count*3,2):
        (a,x,bay1),(b,y,bay2) = samples[i:i+2]
        question = (f"Which bays are listed for dispatch {x} and dispatch {y}, in that order? "
                    "Give only the two two-digit bay numbers separated by a comma without spaces.")
        yield "pair", question, f"{bay1},{bay2}", [a,b]
    yield ("absent","Which release code does the inventory note for zone Z specify? "
           "Return only its code or UNKNOWN if it is missing.","UNKNOWN",[])


def evidence(meta, data, needed, budget):
    require(0 < meta["source_tokens"] <= budget and meta["document_bytes"]==len(data),
            "invalid token budget or document length")
    last = 0
    selected = []
    for s in meta["sources"]:
        a,b = s["begin"],s["end"]
        require(last<=a<b<=len(data) and 1<=s["first_line"]<=s["last_line"],"invalid span")
        require(data.count(b"\n",0,a)+1==s["first_line"] and data.count(b"\n",0,b)+1==s["last_line"],
                "invalid source line numbers")
        selected.append(data[a:b].decode())
        last = b
    return int(all(any(key in segment for segment in selected) for key in needed)) if needed else ""


def request(protocol, i, q, fulltext, effort, inference):
    msg = dict(id=i,cmd="answer" if inference else "search",prompt=fulltext+"\n\n"+q if fulltext else q,
               effort=effort,temperature=0,seed=SEED,session="one",max_tokens=768)
    start = time.perf_counter_ns()
    protocol.send(msg)
    meta = None
    if not fulltext:
        meta = protocol.receive()
        require(meta.get("id")==i and meta["event"]=="sources", f"missing sources {meta}")
    if not inference:
        return meta,{}, "", (time.perf_counter_ns()-start)/1e6
    done,text,_ = protocol.result(i,"done")
    elapsed = (time.perf_counter_ns()-start)/1e6
    # Every question starts without a live conversation.
    protocol.send(dict(id=10000+i,cmd="forget",slot="one"))
    protocol.result(10000+i,"forgotten")
    require(done["kept"]==0,"unexpected reuse on a cold question")
    return meta, done, text.strip(), elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe",type=Path,default=ENGINE/"bin/perigee.exe")
    parser.add_argument("--tokenizer",type=Path,help="Trial executable in tokenizer-only mode")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--size",type=int,default=1047552)
    parser.add_argument("--budget",type=int,default=256)
    parser.add_argument("--count",type=int,default=6,help="Cases per dispatch and pair task")
    parser.add_argument("--coverage",type=int,default=64,help="Extra untimed-model selection cases per task")
    parser.add_argument("--rounds",type=int,default=2)
    parser.add_argument("--effort",choices=["low","medium"],default="low")
    parser.add_argument("--seed",type=int,default=20261126)
    parser.add_argument("--full",action="store_true",help="Also run fresh full reads for short ledgers")
    parser.add_argument("--plan-only",action="store_true",help="CPU plans for the primary questions")
    args = parser.parse_args()
    if not (4096<=args.size<=1047552 and 64<=args.budget<=16384 and 0<=args.count<=32
            and 1<=args.rounds and 0<=args.coverage<=1000
            and (not args.full or (args.size<=30720 and not args.plan_only))):
        parser.error("invalid size, count, budget, rounds or full-read size")
    trial = args.tokenizer or args.exe.with_name("perigee_trial.exe")
    env = runtime.environment("rocm-10.0")
    sha = digest(args.exe)
    args.output.mkdir(parents=True,exist_ok=False)
    text, positions = ledger(trial,args.size,args.output/"tokenizer.log")
    data = text.encode("utf8")
    primary = list(questions(text,args.seed,args.count))
    extra = list(questions(text,args.seed+1,args.coverage))[3:-1]
    (args.output/"settings.json").write_text(json.dumps(dict(vars(args),positions=positions,
        tokenizer_sha256=digest(trial),ledger_bytes=len(data),ledger_sha256=hashlib.sha256(data).hexdigest(),
        exe_sha256=sha,date=DATE),default=str,indent=2),encoding="utf-8")
    # Persist line numbers so an offline reader can independently check
    # every hit, even if two records have the same answer.
    wanted={line for *_,needed in primary+extra for line in needed}
    lines={s:i for i,s in enumerate(text.splitlines(),1) if s in wanted}
    require(set(lines)==wanted,"missing inventory line")

    def proof(needed,meta):
        return dict(required='/'.join(str(lines[s]) for s in needed),
                    ranges='|'.join(f"{s['first_line']}-{s['last_line']}"
                                    for s in (meta or {}).get('sources',())))

    with tempfile.TemporaryDirectory() as folder:
        doc = Path(folder)/"ledger.txt"
        doc.write_bytes(data)
        flags = ["--document",doc,"--search-tokens",args.budget]
        if args.plan_only:
            for i,(case,q,_,needed) in enumerate(primary):
                params = ["--plan","--date",DATE,"--effort",args.effort,"--prompt",q]
                start = time.perf_counter_ns()
                meta = json.loads(subprocess.check_output(command(args.exe,*params,*flags),env=env,timeout=20))
                elapsed = (time.perf_counter_ns()-start)/1e6
                row = dict(case=case,i=i,coverage=evidence(meta,data,needed,args.budget),
                           setup_ms=meta["index_ms"],search_ms=meta["search_ms"],tokens=meta["source_tokens"],
                           input=meta["input_tokens"],launch_ms=round(elapsed,3))
                append(args.output/"plans.csv",row)
                print(row,flush=True)
            return
        modes = ["selected","full"] if args.full else ["selected"]
        for r in range(args.rounds):
            for mode in (modes if r%2==0 else modes[::-1]):
                full = mode=="full"
                start = time.perf_counter_ns()
                with serve(args.exe,env,Path(folder),*(() if full else flags)) as (p,info):
                    launch = round((time.perf_counter_ns()-start)/1e6,3)
                    for i,(label,q,expected,needed) in enumerate(primary):
                        meta,done,answer,ms = request(p,i,q,text if full else "",args.effort,True)
                        covered = (int(bool(needed)) if needed else "") if full else evidence(meta,data,needed,args.budget)
                        ok = answer==expected and done["why"]=="stop"
                        row = dict(mode=mode,round=r+1,case=label,i=i,coverage=covered,grade="exact" if ok else "wrong",
                                   expected=expected,answer=answer[:128],why=done["why"],ready_ms=launch,
                                   index_ms=info.get("index_ms",0),search_ms=meta["search_ms"] if meta else 0,
                                   source_tokens=meta["source_tokens"] if meta else "",read=done["read"],
                                   ttft_ms=done["ttft_ms"],written=done["written"],wall_ms=round(ms,3),exe_sha256=sha,**proof(needed,meta))
                        append(args.output/"samples.csv",row)
                        print(r+1,mode,label,i,covered,row["grade"],row["read"],row["wall_ms"],flush=True)
                    if not r and not full:
                        for i,(label,q,_,needed) in enumerate(extra):
                            meta,_,_,ms = request(p,i,q,"",args.effort,False)
                            append(args.output/"coverage.csv",dict(case=label,i=i,coverage=evidence(meta,data,needed,args.budget),
                                   search_ms=meta["search_ms"],source_tokens=meta["source_tokens"],wall_ms=round(ms,3),
                                   **proof(needed,meta)))
                        print("Extra selection questions",len(extra),flush=True)


if __name__=="__main__":
    main()
