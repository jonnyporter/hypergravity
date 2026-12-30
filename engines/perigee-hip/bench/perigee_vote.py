"""Audit the optional batched vote on GSM8K. Keep prompts and completions local."""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
import time

import fetch
from perigee_batch import inputs, elapsed_ms
from perigee_duel import DATE, ENGINE, SEED, append, digest
from perigee_math import read_cases, INSTRUCTION, grade
from perigee_native import require
import prompts
import runtime

sys.path.insert(0,str(ENGINE))
import vote


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--file',type=Path,required=True)
    p.add_argument('--train',action='store_true')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--exe',type=Path,default=ENGINE/'bin/perigee.exe')
    p.add_argument('--count',type=int,default=1319)
    p.add_argument('--rounds',type=int,default=1)
    vote.options(p)
    args=p.parse_args()
    if (not 1<=args.count<=(7473 if args.train else 1319) or args.rounds<1 or
            not 1<=args.parallel<=256 or (args.batch_pool and not 4352<=args.batch_pool<=524288)
            or not 1024<=args.ctx<=1048576 or not 0<args.max_tokens<args.ctx):
        p.error("Check split size, rounds, parallelism and limits")
    policy=vote.policy_from(args,'integer')
    cases=read_cases(args.file,args.count,args.max_tokens,train=args.train)
    jobs=[{k:r[k] for k in ('id','prompt','max_tokens')} for r,_ in cases]
    args.output.mkdir(parents=True)
    with runtime.tokenizer(args.output/'prepare.log') as (base,_):
        tokens=inputs(base,'',cases,effort=args.effort)
    required=max(len(ids)+job['max_tokens'] for ids,job in zip(tokens,jobs,strict=True))
    if args.ctx<required:
        p.error(f'--ctx must cover both prompt and generation. These jobs need at least {required} tokens.')
    meta=dict(**vars(args),fixture=digest(args.file),instruction=INSTRUCTION,date=DATE,
              hashes={'perigee':digest(args.exe),'vote':digest(ENGINE/'vote.py'),
                      'tokenizer':digest(runtime.RUNTIME/'rocm-10.0'/'llama-server.exe')},
              split_seed=SEED,policy=asdict(policy))
    (args.output/'settings.json').write_text(json.dumps(meta,default=str,indent=2),encoding='utf-8')
    for rep in range(1,args.rounds+1):
        observed=[]
        times=[]
        def observe(index,attempt,row,group):
            # This callback runs before grading and stores no labels.
            observed.append((index,attempt,row,group))

        def request(order):
            start=time.perf_counter_ns()
            rows=send(order)
            ms=elapsed_ms(start)
            times.append(dict(round=rep,group=order['id'],requests=len(rows),
                         queue_ms=ms,temperature=order['temperature'],
                         output=sum(r['output_tokens'] for r in rows)))
            print(rep,'group',order['id'],'requests',len(rows),'seconds',round(ms/1000,2),flush=True)
            return rows

        start=time.perf_counter_ns()
        with (args.output/f'{rep}.log').open('wb') as log, vote.worker(
            args.exe,parallel=args.parallel,context=args.ctx,effort=args.effort,pool=args.batch_pool,
            model=fetch.ROOT/fetch.MODEL,date=DATE,env=runtime.environment('rocm-10.0'),log=log
        ) as (send,ready):
            begin=time.perf_counter_ns()
            rows=vote.vote(jobs,policy,request,observe)
            queue=elapsed_ms(begin)
        wall=elapsed_ms(start)
        # Grade only after the final answers have been fixed.
        for r in times:
            append(args.output/'vote_queues.csv',r)
        first={}
        for index,attempt,r,group in observed:
            job,truth=cases[index]
            ids=tokens[index]
            g,prediction=grade(r,truth)
            require(prediction==r['key'] and len(ids)==r['input_tokens'],'changed vote input or grade')
            if attempt==0:
                first[index]=(g,prediction)
            scores={k:r[k] for k in ('mean_nll','max_nll','mean_entropy','max_entropy','below_half')}
            append(args.output/'attempts.csv',dict(round=rep,index=index,id=job['id'],attempt=attempt,
                group=group,seed=r['seed'],expected=truth,predicted=prediction,grade=g,
                why=r['finish_reason'],prompt=len(ids),input_sha256=prompts.fingerprint(ids),
                output=r['output_tokens'],finish_ms=r['elapsed_ms'],**scores,
                visible_sha256=hashlib.sha256(r['answer'].encode()).hexdigest()))
        ok=initial=gains=losses=abstain=0
        for i,(row,(job,truth)) in enumerate(zip(rows,cases,strict=True)):
            g,prediction=grade(row,truth)
            old=first[i][0]=='exact'
            correct=g=='exact'
            initial+=old
            ok+=correct
            gains+=correct and not old
            losses+=old and not correct
            abstain+=row['finish_reason']=='abstain'
            need=('index','id','samples','matching','valid','selected','output_tokens')
            append(args.output/'choices.csv',dict(round=rep,expected=truth,first=first[i][1],
                predicted=prediction,grade=g,**{k:row[k] for k in need}))
        summary=dict(round=rep,count=len(jobs),initial=initial,correct=ok,gained=gains,lost=losses,
                     abstained=abstain,retried=sum(r['samples']>1 for r in rows),attempts=len(observed),
                     output=sum(r['output_tokens'] for r in rows),vram_mib=ready['vram_mib'],
                     queue_ms=queue,wall_ms=wall,correct_per_minute=ok*60000/queue)
        append(args.output/'votes.csv',summary)
        print(summary,flush=True)


if __name__=='__main__':
    main()
