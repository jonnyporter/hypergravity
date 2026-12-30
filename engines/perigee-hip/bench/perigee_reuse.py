"""Measure complete repeated answers following edits to a retained prompt.

Use the same sequence of token IDs for each engine. Check the returned code
at each step, including after a one-digit change roughly one third in. This
uses one live slot and normal context checkpoints. The last step rebuilds
the corrected request from scratch to detect stale answers.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import fetch
import perigee_duel as duel
from perigee_native import require


def workload(ids, pieces):
    parts=[pieces[token] for token in ids]
    note=duel.NEEDLE.encode()
    require(b"".join(parts).count(note)==1,"not a unique note")
    yield "cold",ids,duel.NEEDLE
    yield "retry",ids,duel.NEEDLE
    require(parts[-13]==b" embedded","question changed")
    wording=ids.copy()
    wording[-13]=pieces.index(b" supplied")
    yield "wording",wording,duel.NEEDLE
    newline=parts.index(b"\n",len(ids)-1600,len(ids)-1300)
    line=wording.copy()
    line[newline]=pieces.index(b"\r\n")
    yield "line",line,duel.NEEDLE
    targets=[i for i,x in enumerate(parts) if x==b"426" and
             b"".join(parts[max(0,i-2):i+6]).strip().startswith(note)]
    require(len(targets)==1,"missing token boundaries around the code")
    key=targets[0]
    changed=line.copy()
    changed[key]=pieces.index(b"428")
    updated=duel.NEEDLE.replace("4267","4287")
    text=b"".join(pieces[x] for x in changed)
    require(text.count(updated.encode())==1 and note not in text,"incorrect edit")
    yield "correction",changed,updated
    yield "cold_correction",changed,updated


def session(call,decoder,ids):
    previous=[]
    first={}
    for name,prompt,expected in workload(ids,decoder.pieces):
        use=name not in ("cold","cold_correction")
        common=next((i for i,(x,y) in enumerate(zip(previous,prompt)) if x!=y),len(previous))
        start=time.perf_counter_ns()
        out=call(prompt,1024,reuse=use,checkpoint=True)
        elapsed=(time.perf_counter_ns()-start)/1e6
        require(0<=out.read<=len(prompt) and out.read+out.cached==len(prompt)
                and (use or out.cached==0),f"invalid cache counts for {name}")
        require(1<len(out.tokens)<=1024 and out.eos==(out.tokens[-1] in duel.EOG)
                and (out.eos or len(out.tokens)==1024),f"invalid output count for {name}")
        answer=decoder.answer(out.tokens) if out.eos else None
        grade="incomplete" if not answer else "exact" if answer.removesuffix("\n")==expected else "wrong"
        fingerprint=duel.prompts.fingerprint(out.tokens)
        same=int(first[name]==fingerprint) if name in first else ""
        if name=="cold":
            first["retry"]=fingerprint
        if name=="correction":
            first["cold_correction"]=fingerprint
        yield dict(step=name,prompt=len(prompt),common=common,input_sha256=duel.prompts.fingerprint(prompt),
                   read=out.read,kept=out.cached,prompt_ms=round(out.prompt_ms,3),decode_ms=round(out.decode_ms,3),
                   wall_ms=round(elapsed,3),output=len(out.tokens),tokens_sha256=fingerprint,same_tokens=same,
                   stop=int(out.eos),grade=grade,expected=expected,answer=answer or "")
        previous=prompt


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inputs",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--before",type=Path)
    p.add_argument("--current",type=Path,default=duel.ENGINE/"bin/perigee_trial.exe")
    p.add_argument("--cases",nargs="+",choices=["needle8k","needle30k"],default=["needle8k","needle30k"])
    p.add_argument("--configs",nargs="+",choices=duel.CONFIGS,default=["after","rocm15","vk15"])
    p.add_argument("--rounds",type=int,default=2)
    p.add_argument("--llama-host-embeddings",action="store_true")
    args=p.parse_args()
    if args.rounds<1 or len(set(args.configs))!=len(args.configs) or len(set(args.cases))!=len(args.cases):
        p.error("use distinct configurations, distinct cases and positive rounds")
    if any(c.startswith("before") for c in args.configs) and not args.before:
        p.error("pass --before to test the original build")
    inputs=json.loads(args.inputs.read_text(encoding="utf-8"))
    duel.validate_cases(inputs,args.cases)
    decoder=duel.MuseDecoder(fetch.ROOT/fetch.MODEL)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/"settings.json").write_text(json.dumps(dict(**vars(args),context=duel.CONTEXT,
        seed=duel.SEED,temperature=0,cutoff=.25,cache="FP16"),indent=2,default=str),encoding="utf-8")
    for r in range(args.rounds):
        for cfg in (args.configs if r%2==0 else reversed(args.configs)):
            with duel.launch(cfg,args,args.output/f"{r+1}-{cfg}.log") as (call,_,_,sha):
                call(inputs["fixed128"],128)
                for case in args.cases:
                    for row in session(call,decoder,inputs[case]):
                        duel.append(args.output/"samples.csv",dict(round=r+1,case=case,config=cfg,
                                    exe_sha256=sha,**row))
                        print(f'{r+1} {cfg} {case} {row["step"]} read={row["read"]} '
                              f'{row["grade"]} wall={row["wall_ms"]:.1f}ms',flush=True)


if __name__=="__main__":
    main()
