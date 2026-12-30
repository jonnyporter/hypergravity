"""Score stopped integer answers on the official GSM8K test split.

Use --count for a deterministic subset. The full queue and subset use
the same seed, so the initial questions and order match. Inputs and full
completions stay local. Store only answer integers, counts and digests.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
import re
from statistics import median
import tempfile
import time

import fetch
import gpu
import carnelian
import llama_native
from perigee_duel import CONTEXT, CONTROLS
import perigee_batch as batch
from perigee_duel import DATE, EOG, SEED, ENGINE, append, digest, launch, MuseDecoder
from perigee_native import require
import prompts
import runtime

SHA='3730d312f6e3440559ace48831e51066acaca737f6eabec99bccb9e4b3c39d14'
TRAIN_SHA='17f347dc51477c50d4efb83959dbb7c56297aba886e5544ee2aaed3024813465'
CONFIGS=('before','after',*batch.DRAFTS,*(f'batch{n}' for n in (1,2,4,8,16,32,64)),*(f'batch{n}' for n in batch.WIDE),*CONTROLS,*carnelian.CONFIGS,*carnelian.BATCH,*llama_native.CONFIGS)
INSTRUCTION=('Solve this math problem. End your answer with a line in the format #### N, '
             'where N is the final integer. Do not add any units or punctuation after the integer.\n\n')
ANSWER=re.compile(r'####[ \t]+(-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+))')


def read_cases(path,count,limit,*,train=False):
    require(digest(path)==(TRAIN_SHA if train else SHA),"expected the original GSM8K split")
    data=[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    require(len(data)==len(set(r["question"] for r in data))==(7473 if train else 1319),"wrong GSM8K split")
    order=list(range(len(data)))
    random.Random(SEED).shuffle(order)
    jobs=[]
    for i in order[:count]:
        item=data[i]
        truth=ANSWER.fullmatch(item['answer'].splitlines()[-1].strip())
        require(truth is not None,"bad reference")
        q=dict(id=i,prompt=INSTRUCTION+item['question'],seed=SEED,max_tokens=limit)
        jobs.append((q,truth[1].replace(',','')))
    return jobs


def grade(row,truth):
    # Count truncations even when the partial output looks correct.
    if row['finish_reason']!='stop':
        return row['finish_reason'],''
    line=row['answer'].strip().splitlines()
    m=ANSWER.fullmatch(line[-1].strip()) if line else None
    if not m:
        return 'format',''
    predicted=m[1].replace(',','')
    return ('exact' if predicted==truth else 'wrong'),predicted


def sequential(cfg,args,jobs,tokens,decoder,log,*,on_start=None):
    rows=[]
    start=time.perf_counter_ns()
    context=(args.perigee_context or CONTEXT) if cfg=='after' else CONTEXT
    with launch(cfg,args,log,trial_context=context,on_start=on_start) as (call,_,_,_):
        begin=time.perf_counter_ns()
        for i,((job,_),x) in enumerate(zip(jobs,tokens,strict=True)):
            out=call(x,job['max_tokens'])
            completed=batch.elapsed_ms(begin)
            require(out.read==len(x) and out.cached==0 and out.tokens and out.eos==(out.tokens[-1] in EOG),
                    "unexpected input reuse, truncation or completion status")
            text=decoder.answer(out.tokens) if out.eos else ''
            rows.append(dict(id=job['id'],index=i,input_tokens=out.read,output_tokens=len(out.tokens),
                        finish_reason='stop' if out.eos else 'length',answer=text or '',
                        elapsed_ms=completed,ttft=out.prompt_ms,decode_ms=out.decode_ms))
            if (i+1)%16==0:
                print(cfg,'completed',i+1,'of',len(jobs),flush=True)
        queue=batch.elapsed_ms(begin)
    return rows,batch.elapsed_ms(start),queue,0,None


def account(rows,jobs,tokens,queue):
    require(len(rows)==len(jobs),"missing results")
    for i,(row,(job,truth),ids) in enumerate(zip(sorted(rows,key=lambda r:r["index"]),jobs,tokens,strict=True)):
        require(i==row['index'] and row['id']==job['id'] and row['input_tokens']==len(ids)
                and row['finish_reason'] in ('stop','length','empty')
                and 0<row['output_tokens']<=job['max_tokens']
                and (row['finish_reason']!='length' or row['output_tokens']==job['max_tokens'])
                and 0<row['elapsed_ms']<=queue+1,'changed input or missing output')
        g,prediction=grade(row,truth)
        yield dict(index=i,id=job['id'],expected=truth,predicted=prediction,grade=g,why=row['finish_reason'],
                   prompt=len(ids),input_sha256=prompts.fingerprint(ids),output=row['output_tokens'],
                   finish_ms=round(row['elapsed_ms'],4),ttft_ms=row.get('ttft'),decode_ms=row.get('decode_ms'),
                   visible_sha256=hashlib.sha256(row['answer'].encode()).hexdigest())


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--file',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--before',type=Path)
    p.add_argument('--carnelian',type=Path)
    p.add_argument('--car-chunk',type=int,choices=(128,256,512,1024,2048))
    p.add_argument('--llama-cutoff',type=float,default=.25)
    p.add_argument('--llama-kv',choices=('f16','q8_0'),default='f16')
    p.add_argument('--llama-draft-kv',choices=('f16','q8_0'),default='f16')
    p.add_argument('--effort',choices=['low','medium','high'],default='low')
    p.add_argument('--control',type=Path,default=ENGINE/'bin/llama_queue.exe')
    p.add_argument('--current',type=Path,default=ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--exe',type=Path,default=ENGINE/'bin/perigee.exe')
    p.add_argument('--rounds',type=int,default=1)
    p.add_argument('--count',type=int,default=1319)
    p.add_argument('--limit',type=int,default=1024)
    p.add_argument('--train',action='store_true',help='Use the train split for development')
    p.add_argument('--verify-inputs',action='store_true',
                   help='Compare native per-request CRC32C against the control tokenizer, outside the timer')
    p.add_argument('--batch-pool',type=int,default=0,help='Private KV row budget for Perigee batch queues')
    p.add_argument('--token-stats',action='store_true',help='Request model scores in batch mode')
    p.add_argument('--configs',choices=CONFIGS,nargs='+',default=['batch64'])
    batch.placement_flags(p)
    gpu.queue_flags(p)
    args=p.parse_args()
    gpu.queue_options(p,args)
    placement=batch.placement_args(p,args)
    if (not 1<=args.count<=(7473 if args.train else 1319) or not 1<=args.limit<=8192 or args.rounds<1
            or len(set(args.configs))!=len(args.configs) or ('before' in args.configs and not args.before)):
        p.error('check count, rounds, limit, configuration list and reference executable')
    if any(cfg in carnelian.CONFIGS or cfg in carnelian.BATCH for cfg in args.configs) and not args.carnelian:
        p.error('provide a path to strata-glimmer via --carnelian')
    if not 0<=args.llama_cutoff<=1:
        p.error('invalid llama.cpp draft cutoff')
    if args.batch_pool and (not 4352<=args.batch_pool<=524288 or
                            not any(c.startswith(('batch','draft')) for c in args.configs)):
        p.error('select a Perigee batch queue and 4352 to 524288 private rows')
    if args.verify_inputs and not any(c.startswith(('batch','draft')) for c in args.configs):
        p.error('--verify-inputs requires a file batch configuration')
    if args.token_stats and not all(c.startswith(('batch','draft')) for c in args.configs):
        p.error('token statistics require Perigee batch configurations')
    jobs=read_cases(args.file,args.count,args.limit,train=args.train)
    args.llama_host_embeddings=True
    if args.limit>4096 and any(c.startswith("lib") for c in args.configs):
        p.error("native control requires an output limit of at most 4,096")
    args.output.mkdir(parents=True)
    env=runtime.environment('rocm-10.0')
    decoder=MuseDecoder(fetch.ROOT/fetch.MODEL)
    paths={'before':args.before,'after':args.current}
    paths.update({cfg:runtime.server_exe(*opts[:2]) for cfg,opts in CONTROLS.items()})
    paths.update({cfg:args.carnelian for cfg in (*carnelian.CONFIGS,*carnelian.BATCH)})
    hashes={cfg:digest(paths.get(cfg,args.exe)) for cfg in args.configs if not cfg.startswith('lib')}
    hashes.update(llama_native.verify(args.control,args.configs))
    with runtime.tokenizer(args.output/'prepare.log') as (base,_):
        tokens=batch.inputs(base,'',jobs,effort=args.effort)
    if args.perigee_context and max(map(len,tokens))+args.limit>args.perigee_context:
        p.error('The longest prompt and its output limit exceed --perigee-context')
    (args.output/'settings.json').write_text(json.dumps(dict(**vars(args),hashes=hashes,
        fixture=TRAIN_SHA if args.train else SHA,seed=SEED,date=DATE,temperature=0,
        instruction=INSTRUCTION,tokenizer_sha256=digest(paths['rocm15'])),default=str,indent=2),encoding='utf-8')
    for rep in range(1,args.rounds+1):
        for cfg in (args.configs if rep%2 else reversed(args.configs)):
            log=args.output/f'{rep}-{cfg}.log'
            pool=batch.pool_counters()
            with gpu.queue_measurement(args) as (attach,peaks):
                if cfg.startswith(('batch','draft')):
                    with tempfile.TemporaryDirectory() as td:
                        flags=['--token-stats'] if args.token_stats else []
                        if cfg in batch.DRAFTS:
                            flags+=['--batch-draft']
                        if args.batch_pool:
                            flags+=['--batch-pool',args.batch_pool]
                        result=batch.process(args.exe,env,flags+placement,jobs,'',int(cfg[5:]),Path(td),log,on_start=attach,
                                             timeout=max(900,10*len(jobs)),effort=args.effort,
                                             check_ids=tokens if args.verify_inputs and rep==1 else None)
                    if args.batch_pool:
                        pool=batch.pool_counters(log.read_text(errors='replace'))
                        require(pool['pool_rows'] is not None,'missing pool counters')
                elif cfg in carnelian.BATCH:
                    result=carnelian.run_batch(args.carnelian,cfg,log,tokens,jobs,decoder,EOG,args.car_chunk,on_start=attach)
                elif cfg.startswith('lib'):
                    result=llama_native.run(args.control,cfg,log,tokens,jobs,decoder=decoder,on_start=attach)
                else:
                    result=sequential(cfg,args,jobs,tokens,decoder,log,on_start=attach)
            rows,wall,queue,shared,steps=result
            data=list(account(rows,jobs,tokens,queue))
            if args.token_stats:
                for row in rows:
                    values={k:row[k] for k in ('mean_nll','mean_entropy','max_nll','max_entropy','below_half')}
                    data[row["index"]].update(values)
            key=dict(round=rep,config=cfg)
            for r in data:
                append(args.output/'problems.csv',dict(**key,**r))
            n=len(data)
            def total(name):
                return sum(r['grade']==name for r in data)
            ok=total('exact')
            summary=dict(**key,**peaks,**pool,count=n,correct=ok,wrong=total('wrong'),invalid=total('format')+total('empty'),
                truncated=total('length'),shared=shared,steps=steps,output=sum(r['output'] for r in data),
                queue_ms=round(queue,4),wall_ms=round(wall,4),accuracy=ok/n,
                first_ms=min(r['finish_ms'] for r in data),median_ms=median(r['finish_ms'] for r in data),
                correct_per_minute=ok*60000/queue)
            append(args.output/'math.csv',summary)
            print(rep,cfg,ok,'/',n,'cap',total('length'),'invalid',summary['invalid'],
                  'queue seconds',round(queue/1000,2),'correct/min',round(ok*60000/queue,2),flush=True)


if __name__=='__main__':
    main()
