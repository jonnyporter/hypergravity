"""Compare all output IDs with and without a private KV row budget.

32 jobs exhaust the small pool before the last page. Use a fixed-width
verifier for this test so changing the completion order cannot change the
matrix reduction shape. Different cache precisions are checked separately.
"""
import argparse
import json
from pathlib import Path

import prompts
from perigee_batch import cases
from perigee_context import trial
from perigee_duel import ENGINE, SEED, append, digest
from perigee_native import require


WIDTH=32
BUDGET=4352
CONTEXT=1024


def workload(engine):
    jobs=cases('fixed',WIDTH,SEED)[1]
    return [dict(ids=prompts.start_tokens(engine.encode(job['prompt'],True,True)),
                 seed=SEED+i,limit=168+i%5)
            for i,(job,_) in enumerate(jobs)]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--current',type=Path,default=ENGINE/'bin/perigee_trial.exe')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--modes',nargs='+',choices=('fp16','q8','q6','q4'),default=['fp16','q4'])
    args=parser.parse_args()
    require(len(set(args.modes))==len(args.modes),'duplicate cache mode')
    args.host_embeddings=False
    args.output.mkdir(parents=True)
    cases_by_temp=(0.,.7)
    settings=dict(**vars(args),hashes={'current':digest(args.current)},width=WIDTH,
                  budget=BUDGET,context=CONTEXT,temperatures=cases_by_temp,seed=SEED)
    (args.output/'settings.json').write_text(json.dumps(settings,default=str,indent=2),encoding='utf-8')
    for mode in args.modes:
        reference={}
        for budget in (0,BUDGET):
            flags=[f'batch={WIDTH}']
            if budget:
                flags.append(f'pool={budget}')
            with trial(args,mode,CONTEXT,False,extra=flags) as engine:
                jobs=workload(engine)
                for temp in cases_by_temp:
                    result=engine.exchange(dict(cmd='queue',temperature=temp,lookahead=False,jobs=jobs))
                    rows=result['tokens']
                    require(len(rows)==WIDTH and result['output']==sum(map(len,rows))
                            and result['proposed']==result['accepted']==0,'invalid queue accounting')
                    require((result['paused_rows']>0)==bool(budget)
                            and (result['peak_pages']>0)==bool(budget)
                            and (not budget or result['peak_pages']*64+WIDTH<=budget),
                            'expected a constrained run with no allocation overflow')
                    key=dict(mode=mode,budget=budget,temperature=temp)
                    for i,(job,ids) in enumerate(zip(jobs,rows,strict=True)):
                        require(0<len(ids)<=job['limit'] and all(0<=k<202048 for k in ids),
                                'invalid output tokens')
                        check=(job,ids)
                        same=reference.setdefault((temp,i),check)==check
                        append(args.output/'pool_tokens.csv',dict(**key,index=i,limit=job['limit'],
                               input_hash=prompts.fingerprint(job['ids']),output_hash=prompts.fingerprint(ids),
                               count=len(ids),equal=int(same)))
                    changes=sum(reference[temp,i]!=(job,ids) for i,(job,ids) in enumerate(zip(jobs,rows)))
                    append(args.output/'pool.csv',dict(**key,vram_mib=engine.ready['vram_mib'],changes=changes,
                           **{k:result[k] for k in ('output','steps','peak_pages','paused_rows','ms')}))
                    print(mode,budget,temp,result['output'],'tokens,',changes,'changed jobs,',
                          result['paused_rows'],'paused rows',flush=True)
                    require(changes==0,'pooled output changed')

if __name__=='__main__':
    main()
