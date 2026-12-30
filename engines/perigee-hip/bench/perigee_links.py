"""Trace linked records through an interleaved shipping log.

This is a synthetic stress test, not an official RULER score. The query
never contains the intermediate identifiers or the answer. Check both
retrieval of every required record and the resulting exact answer.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import subprocess
import tempfile
import time

from perigee_batch import process
from perigee_duel import ENGINE, DATE, SEED, append, digest
from perigee_native import command, require, serve
from perigee_search import evidence, request
import runtime


def chains(count,seed):
    """A random bijection for each link prevents arithmetic shortcuts."""
    r=random.Random(seed)
    codes=r.sample(range(100000,999999),5*count)
    out=[]
    for k in range(count):
        a,b,c,d,e=codes[k*5:k*5+5]
        keys=(f'SH-{a}',f'CR-{b}',f'TR-{c}',f'DK-{d}')
        lines=(f'Shipment {keys[0]} is packed in crate {keys[1]}.',
               f'Crate {keys[1]} rides on trailer {keys[2]}.',
               f'Trailer {keys[2]} unloads at dock {keys[3]}.',
               f'Dock {keys[3]} has release code {e}.')
        out.append((keys,lines,str(e)))
    rows=[s for _,lines,_ in out for s in lines]
    r.shuffle(rows)
    return '\n'.join(rows)+'\n',out


def questions(records,count,seed):
    names=('shipment','crate','trailer','dock')
    r=random.Random(seed)
    picked=r.sample(records,6*count)
    for i in range(count):
        for level in range(4):
            keys,lines,code=picked[6*i+level]
            start=3-level
            msg=(f'What is the release code of the dock for {names[start]} {keys[start]}? '
                 'Follow the shipping records. Return only the six digits.')
            yield f'links{level}',msg,code,lines[start:]
        (a,la,x),(b,lb,y)=picked[6*i+4:6*i+6]
        msg=(f'Find the dock release codes for shipments {a[0]} and {b[0]} in that order. '
             'Follow the shipping records. Return only the two six-digit numbers separated by a comma, no spaces.')
        yield 'pair',msg,x+','+y,la+lb


def record(folder,key,index,job,expected,lines,ranges,answer,finish,**metrics):
    result=bool(finish=='stop' and answer.strip()==expected)
    append(folder/'chains.csv',dict(**key,index=index,case=job,expected=expected,
           answer=answer.strip()[:48],finish=finish,exact=int(result),
           required='/'.join(map(str,lines)),ranges=ranges,**metrics))
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exe',type=Path,default=ENGINE/'bin/perigee.exe')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--configs',nargs='+',choices=['literal','linked','full','sections'],
                   default=['literal','linked'])
    p.add_argument('--records',type=int,default=384,help='Independent chains, four rows per chain')
    p.add_argument('--count',type=int,default=4,help='Questions per task')
    p.add_argument('--budget',type=int,default=256)
    p.add_argument('--section',type=int,default=8192)
    p.add_argument('--context',type=int,default=32768)
    p.add_argument('--width',type=int,default=16)
    p.add_argument('--rounds',type=int,default=2)
    p.add_argument('--seed',type=int,default=20261229)
    p.add_argument('--plan-only',action='store_true',help='CPU search and evidence check only')
    args=p.parse_args()
    if not (1<=args.count<=256 and args.count*6<=args.records<=50000 and
            len(set(args.configs))==len(args.configs) and args.rounds>0 and 1<=args.width<=64 and
            64<=args.budget<=16384 and 4096<=args.section<=65536 and not args.section%512 and
            1024<=args.context<=1048576 and
            (not args.plan_only or set(args.configs)<=set(('literal','linked')))):
        p.error('invalid chain test parameters')
    env=runtime.environment('rocm-10.0')
    args.output.mkdir(parents=True,exist_ok=False)
    content,records=chains(args.records,args.seed)
    data=content.encode()
    numbers={text:i for i,text in enumerate(content.splitlines(),1)}
    jobs=list(questions(records,args.count,args.seed+21))
    meta=dict(**vars(args),log_bytes=len(data),log_sha256=hashlib.sha256(data).hexdigest(),
              date=DATE,temperature=0,hops=3,exe_sha256=digest(args.exe))
    (args.output/'settings.json').write_text(json.dumps(meta,default=str,indent=2),encoding='utf-8')
    for rep in range(1,args.rounds+1):
        for config in (args.configs if rep%2 else reversed(args.configs)):
            key=dict(round=rep,config=config)
            exact=covered=0
            log=args.output/f'{rep}-{config}.log'
            start=time.perf_counter_ns()
            with tempfile.TemporaryDirectory() as td:
                folder=Path(td)
                if config in ('full','sections'):
                    q=[(dict(id=i,prompt=msg,max_tokens=768,seed=SEED),target)
                       for i,(_,msg,target,_) in enumerate(jobs)]
                    flags=['--ctx',args.context]
                    if config=='sections':
                        flags.extend(['--section-tokens',args.section])
                    result=process(args.exe,env,flags,q,content,args.width,folder,log,timeout=7200)
                    rows,wall,queue,shared,_=result
                    for i,(row,(job,_,expected,needed)) in enumerate(zip(sorted(rows,key=lambda x:x['index']),jobs,strict=True)):
                        require(row['id']==row['index']==i and row['input_tokens']>shared>0,'invalid batch job')
                        exact+=record(args.output,key,i,job,expected,[numbers[s] for s in needed],
                             f'1-{4*args.records}',row['answer'],row['finish_reason'],coverage=1,depth='',
                             read=row['input_tokens'],written=row['output_tokens'],search_ms='',source_tokens='',
                             ms=row['elapsed_ms'])
                    covered=len(rows)
                else:
                    path=folder/'log.txt'
                    path.write_bytes(data)
                    flags=['--document',path,'--search-tokens',args.budget,'--search-hops',meta['hops'] if config=='linked' else 0]
                    if args.plan_only:
                        def lookup(i,msg):
                            start=time.perf_counter_ns()
                            cmd=command(args.exe,*flags,'--plan','--prompt',msg,'--effort','low','--date',DATE)
                            reply=json.loads(subprocess.check_output(cmd,env=env,timeout=45))
                            ms=(time.perf_counter_ns()-start)/1e6
                            return reply,dict(read=reply['input_tokens'],written=0,why='plan'),'',ms
                    def run(fetch):
                        exact=covered=0
                        for i,(job,msg,expected,needed) in enumerate(jobs):
                            info,done,text,ms=fetch(i,msg)
                            present=evidence(info,data,needed,args.budget)
                            require(0<=info['linked_depth']<=info['search_hops']==flags[-1],'incorrect hop limit')
                            ranges='|'.join(f"{s['first_line']}-{s['last_line']}" for s in info['sources'])
                            exact+=record(args.output,key,i,job,expected,[numbers[s] for s in needed],ranges,
                                 text,done['why'],coverage=present,depth=info['linked_depth'],read=done['read'],
                                 written=done['written'],search_ms=info['search_ms'],source_tokens=info['source_tokens'],ms=ms)
                            covered+=present
                        return exact,covered
                    if args.plan_only:
                        exact,covered=run(lookup)
                        wall=queue=(time.perf_counter_ns()-start)/1e6
                    else:
                        with log.open('wb') as stream,serve(args.exe,env,folder,*flags,log=stream) as (protocol,ready):
                            require(ready['document_bytes']==len(data),'document length changed')
                            begin=time.perf_counter_ns()
                            exact,covered=run(lambda i,msg:request(protocol,i,msg,'','low',True))
                            queue=(time.perf_counter_ns()-begin)/1e6
                        wall=(time.perf_counter_ns()-start)/1e6
                    shared=0
            append(args.output/'links.csv',dict(**key,count=len(jobs),coverage=covered,
                   exact='' if args.plan_only else exact,shared=shared,queue_ms=queue,wall_ms=wall))
            status='' if args.plan_only else f'grade {exact}/{len(jobs)} '
            print(f'{rep} {config} evidence {covered}/{len(jobs)} {status}queue {queue/1e3:.2f} s',flush=True)


if __name__=='__main__':
    main()
