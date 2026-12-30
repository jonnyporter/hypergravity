"""Counterbalanced verifier and queue tests on one already-loaded Perigee engine.

Only aggregate measurements, grades and hashes are written. Request order
alternates between neighboring rounds to reduce drift from clock changes.
"""
from __future__ import annotations

import argparse
import json
import random
import time

import gpu
from pathlib import Path

import fetch
import perigee_basalt as basalt
import perigee_batch as batch
import perigee_duel as duel
import perigee_math as math
import prompts
from perigee_native import require


REVISIONS=duel.REVISIONS
rewrite=duel.rewrite
QUEUE=('sample','math','private','shared-private')
CASES=('struct','edit','client','patch',*QUEUE,*REVISIONS)
WIDTHS=(32,64,128,256,512)


def settings_for(case,windows):
    if case in QUEUE or case in REVISIONS:
        return [0,1]
    return [x for x in windows if case=='struct' or 0<x<=256]


def schedule(names,rounds):
    order=list(names)
    for rep in range(rounds):
        if rep%2==0:
            random.Random(duel.SEED+rep).shuffle(order)
        else:
            order.reverse()
        yield rep+1,order[:]


def single(call,request,case,width,decoder):
    if case=='struct':
        options=dict(top_k=20,top_p=.95,series_rows=width,copy_rows=32,rewrite=False)
    elif case in REVISIONS:
        options=dict(top_k=64,top_p=.95,rewrite=bool(width))
    else:
        options=dict(top_k=64,top_p=.95,series_rows=0,copy_rows=width,rewrite=False)
    q=dict(**request,**options,seed=duel.SEED,temperature=0,draft=15,cutoff=.25,tree=True,hybrid=True,
           checkpoint=False,reuse=False)
    r=call.exchange(q)
    ids=r['tokens']
    require(1<=len(ids)<=q['limit'] and not r['stopped'] and not r['kept'] and r['read']==len(q['ids'])
            and r['eog']==(ids[-1] in duel.EOG) and (r['eog'] or len(ids)==q['limit']),'invalid generation')
    visible=decoder.answer(ids)
    if case=='struct':
        ok=basalt.correct_rows(visible or '')[1]
    elif case in REVISIONS:
        ok=(visible or '').replace('\r\n','\n').removesuffix('\n')==rewrite(case)[1].removesuffix('\n')
        r['lookup'],r['copies']=r['rewrite_proposed'],r['rewrite_accepted']
    else:
        ok=duel.grade(case,visible)=='exact'
    return dict(grade='exact' if ok else 'wrong',proposed=r['lookup'],accepted=r['copies'],
                peak_pages='',paused_rows='',
                steps=r['steps'],ms=r['wall_ms'],decode_ms=r['decode_ms'],output=len(ids)),[ids]


def queue(call,tasks,case,flag):
    r=call.exchange(dict(cmd='queue',jobs=tasks,temperature=0 if case=='math' else .8,lookahead=bool(flag)))
    outputs=r['tokens']
    require(0<len(outputs)==len(tasks) and sum(map(len,outputs))==r['output'],'wrong token count')
    for job,ids in zip(tasks,outputs,strict=True):
        require(0<len(ids)<=job['limit'] and (len(ids)==job['limit'] or ids[-1] in duel.EOG)
                and not set(ids[:-1])&duel.EOG,'truncated scheduler response')
    return dict(grade='tokens',proposed=r['proposed'],accepted=r['accepted'],
                peak_pages=r['peak_pages'],paused_rows=r['paused_rows'],steps=r['steps'],
                ms=r['ms'],decode_ms='',output=r['output']),outputs


def workloads(args):
    data={}
    if 'struct' in args.cases:
        data['struct']=dict(ids=basalt.read_data(args.fixtures)['struct'][0],limit=8192)
    edits=[x for x in args.cases if x not in (*QUEUE,*REVISIONS,'struct')]
    if edits:
        corpus=json.loads(args.inputs.read_text(encoding='utf-8'))
        duel.validate_cases(corpus,edits)
        for case in edits:
            data[case]=dict(ids=corpus[case],limit=duel.BUDGET[case])
    jobs={}
    if 'math' in args.cases:
        jobs['math']=math.read_cases(args.file,args.width,1024)
    if 'sample' in args.cases:
        jobs['sample']=batch.cases('tags',args.width,7771)[1]
        for i,(job,_) in enumerate(jobs['sample']):
            if i==0:
                job['prompt']='Repeat this sequence 60 times, with spaces and no other text. 487 139 619'
            job['max_tokens']=12+i%27 if i else 280
            job['seed']=917+i
    for case in ('private','shared-private'):
        if case in args.cases:
            shared=batch.records(0,48) if case=='shared-private' else ''
            jobs[case]=batch.cases('fixed',args.width,14701)[1]
            for i,(job,_) in enumerate(jobs[case]):
                # Different long suffixes fill several pages per request. The
                # fixed token budget tests scheduling, not response quality.
                start=3000+max(30,args.private_records)*i
                private=batch.records(start,start+args.private_records)
                job['prompt']=shared+f'Building {i+10}.\n'+private+'\n'+job['prompt']
                job['max_tokens']=48
    for case in args.cases:
        if case in REVISIONS:
            msg,truth=rewrite(case)
            jobs[case]=[({'prompt':msg},truth)]
    if jobs:
        with duel.runtime.tokenizer(args.output/'prepare.log') as (base,_):
            for case,group in jobs.items():
                tokens=batch.inputs(base,'',group,effort='low')
                if case in REVISIONS:
                    data[case]=dict(ids=tokens[0],limit=4096)
                    continue
                data[case]=[dict(ids=ids,limit=j['max_tokens'],seed=j['seed'])
                            for ids,(j,_) in zip(tokens,group,strict=True)]
    return data


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--current',type=Path,default=duel.ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--fixtures',type=Path)
    p.add_argument('--inputs',type=Path)
    p.add_argument('--file',type=Path)
    p.add_argument('--cases',nargs='+',choices=CASES,required=True)
    p.add_argument('--windows',type=int,nargs='+',choices=(0,*WIDTHS),default=list(WIDTHS[:-1]),
                   help='Verifier rows. 0 disables the series predictor. 512 is available for struct only.')
    p.add_argument('--width',type=int,choices=(2,4,8,12,16,32,64),default=64)
    p.add_argument('--batch-draft',action='store_true',
                   help='Keep DFlash resident in both queue arms and toggle speculative decoding')
    p.add_argument('--rounds',type=int,default=2)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--context',type=int,help='Use the same context for all settings and cases')
    p.add_argument('--prefill-chunk',type=int,choices=(512,1024,2048))
    p.add_argument('--host-embeddings',action='store_true')
    p.add_argument('--batch-pool',type=int,default=0)
    p.add_argument('--private-records',type=int,default=23,
                   help='Rows of distinct input per job in private and shared-private queues')
    gpu.queue_flags(p)
    args=p.parse_args()
    gpu.queue_options(p,args)
    if any(not settings_for(case,args.windows) for case in args.cases):
        p.error('choose a supported verifier window for each selected case')
    if not 1<=args.private_records<=72:
        p.error('--private-records expects 1 through 72 records')
    if args.batch_pool and (not 4352<=args.batch_pool<=524288 or not set(args.cases)<=set(QUEUE)):
        p.error('--batch-pool requires a queue and 4352 to 524288 private rows')
    if ('struct' in args.cases and not args.fixtures or 'math' in args.cases and not args.file or
            set(args.cases)-set((*QUEUE,*REVISIONS,'struct')) and not args.inputs or args.rounds<1
            or len(set(args.cases))!=len(args.cases) or len(set(args.windows))!=len(args.windows)):
        p.error('provide matching fixtures, positive rounds, distinct workloads and distinct window sizes')
    if args.batch_draft and (args.width>8 or not set(args.cases)<=set(QUEUE)):
        p.error('use --batch-draft with a queue and a width of 2, 4 or 8')
    root=args.output
    root.mkdir(parents=True)
    data=workloads(args)
    if args.context is not None:
        required=max(len(job["ids"])+job["limit"] for case,value in data.items()
                     for job in (value if case in QUEUE else [value]))
        if not max(1024,required,args.prefill_chunk or 0)<=args.context<=131072:
            p.error('the context must fit every prompt and output budget and be in 1024 to 131072')
    meta=dict(**vars(args),binary=duel.digest(args.current),seed=duel.SEED,
              input_sha256={k:prompts.fingerprint(r) for k,r in data.items()})
    (root/'settings.json').write_text(json.dumps(meta,default=str,indent=2),encoding='utf-8')
    decoder=duel.MuseDecoder(fetch.ROOT/fetch.MODEL)
    for batched in (False,True):
        cases=[x for x in args.cases if (x in QUEUE)==batched]
        if not cases:
            continue
        if batched:
            required=max(len(job['ids'])+job['limit'] for c in cases for job in data[c])
            ctx=max(1024,args.prefill_chunk or 0,(required+255)//256*256)
            flags=(f'batch={args.width}',)
        else:
            flags=()
            ctx=32768
        cfg='after-base' if batched and not args.batch_draft else 'after'
        if args.context is not None:
            ctx=args.context
        if args.batch_pool:
            flags+= (f'pool={args.batch_pool}',)
        with (
            gpu.measurement(telemetry=args.telemetry,idle_mib=args.idle_mib,idle_wait=args.idle_wait,
                            yield_mib=args.yield_mib) as (monitor,before),
            duel.launch(cfg,args,root/f'{cfg}.log',trial_options=flags,trial_context=ctx,
                        monitor=monitor) as (trial,pid,_,sha),
        ):
            require(sha==meta['binary'],'binary changed')
            if batched:
                trial.exchange(dict(cmd='queue',jobs=[dict(j,limit=4) for j in data[cases[0]]]))
            else:
                trial(data[cases[0]]['ids'],64)
            for case in cases:
                baseline=None
                settings=settings_for(case,args.windows)
                require(settings,'no suitable verifier windows')
                for rep,order in schedule(settings,args.rounds):
                    for slot,width in enumerate(order):
                        mark=time.perf_counter()
                        if batched:
                            result,tokens=queue(trial,data[case],case,width)
                        else:
                            result,tokens=single(trial,data[case],case,width,decoder)
                        result.update(gpu.interval(monitor,pid,mark,before))
                        if baseline is None:
                            baseline=tokens
                        diff=sum(x!=y for x,y in zip(baseline,tokens,strict=True))
                        if batched and diff:
                            raise RuntimeError(f'Scheduler changed {diff} sampled sequences')
                        row=dict(case=case,rep=rep,slot=slot,setting=width,different=diff,
                                 output_sha256=prompts.fingerprint(tokens),**result)
                        duel.append(root/'variants.csv',row)
                        print(rep,case,width,row['grade'],round(row['ms'],2),'ms',row['steps'],'steps,',
                              diff,'different',flush=True)


if __name__=='__main__':
    main()
