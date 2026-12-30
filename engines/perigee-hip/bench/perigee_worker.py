"""Compare small incoming groups on a resident worker and fresh CLI processes."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
import time

import perigee_batch as batch
from perigee_duel import DATE, ENGINE, SEED, append, digest
from perigee_labels import FIXTURE, direct_answer, tickets
from perigee_native import require, serve, worker_result
import runtime


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--exe', type=Path, default=ENGINE/'bin/perigee.exe')
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--rounds', type=int, default=2)
    ap.add_argument('--width', type=int, choices=(4,8,12,16,24,32,48), default=8)
    args = ap.parse_args()
    if args.rounds < 1:
        ap.error("need at least one round")
    env = runtime.environment("rocm-10.0")
    out = args.output
    out.mkdir(parents=True)
    labels,entries = tickets()
    (out/'settings.json').write_text(json.dumps(dict(**vars(args), count=len(entries),
        executable=digest(args.exe), fixture=digest(FIXTURE), date=DATE, seed=SEED,
        effort='low', temperature=0, context=1024, labels=labels), indent=2, default=str),encoding='utf-8')
    w = args.width
    for rep in range(1,args.rounds+1):
        order = labels if rep%2 else labels[::-1]
        groups = [list(enumerate(entries))[i:i+w] for i in range(0,len(entries),w)]
        with tempfile.TemporaryDirectory() as td:
            folder=Path(td)
            names=folder/'labels.json'
            names.write_text(json.dumps(order),encoding='utf-8')
            flags=['--classify',names,'--ctx',1024]
            for mode in (('fresh','worker') if rep%2 else ('worker','fresh')):
                # Exclude scoring, data preparation, and report I/O from both timers.
                jobs=[[(dict(id=i,prompt=text),truth) for i,(text,truth,_) in g] for g in groups]
                rows=[]
                timings=[]
                start=time.perf_counter_ns()
                ready=0.
                if mode=='worker':
                    with (out/f'{rep}-worker.log').open('wb') as log, serve(
                        args.exe,env,None,*flags,'--parallel',w,'--effort','low',
                        batch=True,log=log,timeout=300
                    ) as (server,info):
                        ready=batch.elapsed_ms(start)
                        require(info['batch'] and info['context']==1024 and info['parallel']==w
                                and info['labels']==len(labels),'wrong worker')
                        for j,job in enumerate(jobs):
                            begin=time.perf_counter_ns()
                            server.send(dict(cmd='batch',id=j,jobs=[q for q,_ in job]))
                            answers,end=worker_result(server,j,w)
                            delay=batch.elapsed_ms(begin)
                            require(not end['incomplete'] and end['output_tokens']==0,'worker generation')
                            rows.append(answers)
                            timings.append((delay,end['elapsed_ms'],end['shared_tokens'],end['reused_tokens']))
                else:
                    for j,job in enumerate(jobs):
                        begin=time.perf_counter_ns()
                        answers,_,engine,shared,_=batch.process(
                            args.exe,env,flags,job,'',w,folder,out/f'{rep}-{j}-fresh.log',complete='choice')
                        delay=batch.elapsed_ms(begin)
                        rows.append(answers)
                        timings.append((delay,engine,shared,0))
                total=batch.elapsed_ms(start)
                key=dict(round=rep,mode=mode)
                correct=0
                for j,(results,(wall,engine,shared,reused)) in enumerate(zip(rows,timings,strict=True)):
                    require(0<=reused<=shared and 0<engine<=wall+1,'timing or prefix mismatch')
                    require(len(results)==w,'missing request')
                    for k,row in enumerate(sorted(results,key=lambda r:r['index'])):
                        i,(text,expected,group)=groups[j][k]
                        require(row['index']==k and row['id']==i and row['input_tokens']>shared,
                                'wrong result routing')
                        direct_answer(row,order)
                        ok=row['answer']==expected
                        correct+=ok
                        append(out/'choices.csv',dict(**key,group=j,index=i,expected=expected,
                            predicted=row['answer'],correct=int(ok),input_tokens=row['input_tokens']))
                    append(out/'groups.csv',dict(**key,group=j,shared=shared,reused=reused,
                        wall_ms=round(wall,4),engine_ms=round(engine,4)))
                append(out/'workers.csv',dict(**key,correct=correct,ready_ms=round(ready,4),
                    total_ms=round(total,4),groups=len(groups),count=len(entries)))
                print(rep,mode,f'{correct}/{len(entries)}, {len(groups)} groups, '
                      f'{total/1000:.3f}s including startup and shutdown',flush=True)


if __name__=='__main__':
    main()
