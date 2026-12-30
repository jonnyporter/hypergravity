"""Use spare compute to cross-check a batch of short answers.

The first pass is greedy. The selected fraction of requests gets two
independently seeded retries. Optional further retries run only where
the first three votes disagreed. The same model stays loaded throughout.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time


MODES=('exact','integer','json')
RANKS=('length','surprisal','entropy','below-half','mean-entropy','mean-nll','peak-entropy')
NUMBER=re.compile(r'####[ \t]+(-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+))')
MAX_WIRE=8*1024*1024
MAX_JOBS=4096


def unique(fields):
    data=dict(fields)
    if len(fields)!=len(data):
        raise ValueError("Duplicate JSON key")
    return data


def strict_json(text):
    def bad(_):
        raise ValueError("Non-finite JSON number")
    def number(s):
        x=float(s)
        return x if math.isfinite(x) else bad(s)
    return json.loads(text,object_pairs_hook=unique,parse_constant=bad,parse_float=number)


def json_key(text):
    # Sort object fields while retaining exact number spellings. Converting
    # arbitrary decimals through binary64 can merge distinct votes.
    class Number(str):
        pass

    def bad(_):
        raise ValueError("Non-finite JSON number")

    def encode(x):
        if isinstance(x,Number):
            return str(x)
        if isinstance(x,dict):
            return '{'+','.join(encode(k)+':'+encode(x[k]) for k in sorted(x))+'}'
        if isinstance(x,list):
            return '['+','.join(map(encode,x))+']'
        if isinstance(x,str):
            x.encode('utf-8')  # Reject unpaired surrogate escapes.
        return json.dumps(x)

    item=json.loads(text,object_pairs_hook=unique,parse_constant=bad,
                    parse_int=Number,parse_float=Number)
    return encode(item) if isinstance(item,(dict,list)) else ''


def normalize(row,mode):
    """Return a canonical key only for a stopped, well-formed response."""
    if row['finish_reason']!='stop':
        return ''
    text=row['answer'].strip()
    if not text:
        return ''
    if mode=='integer':
        m=NUMBER.fullmatch(text.splitlines()[-1].strip())
        return m[1].replace(',','') if m else ''
    if mode=='exact':
        return text
    if mode=='json':
        try:
            return json_key(text)
        except (ValueError,RecursionError):
            return ''
    raise ValueError("Unknown vote type")


@dataclass(frozen=True)
class Policy:
    mode: str='exact'
    fraction: float=1.0
    rank: str='surprisal'
    samples: int=3
    temperature: float=.6
    top_k: int=32
    top_p: float=.95
    seed: int=19770423
    majority: bool=False

    def __post_init__(self):
        if (self.mode not in MODES or self.rank not in RANKS or self.samples not in (1,3,5,7,9)
                or not 0<=self.fraction<=1 or not 0<self.temperature<=4 or not 0<self.top_p<=1
                or not 1<=self.top_k<=64 or not 0<=self.seed<2**63):
            raise ValueError("Invalid vote policy")


def risk(record,rank):
    # Rank only within this batch. None of these scores are calibrated
    # probabilities that an answer is correct.
    n=record['output_tokens']
    return {'length':n,'surprisal':n*record['mean_nll'],'entropy':n*record['mean_entropy'],
            'below-half':record['below_half'],'mean-entropy':record['mean_entropy'],
            'mean-nll':record['mean_nll'],'peak-entropy':record['max_entropy']}[rank]


def select(rows,policy):
    if policy.samples==1:
        return []
    budget=math.ceil(len(rows)*policy.fraction)
    ranked=sorted(range(len(rows)),key=lambda i:(not rows[i]['key'],risk(rows[i],policy.rank)),reverse=True)
    return sorted(ranked[:budget])


def choose(history,majority=False):
    """Highest count. Prefer earlier attempts including greedy to break ties."""
    counts=Counter(r['key'] for r in history if r['key'])
    if not counts:
        return None,0
    winner,n=counts.most_common(1)[0]
    if majority and 2*n<=len(history):
        return None,n
    return next(i for i,row in enumerate(history) if row['key']==winner),n


def followup(history,max_samples):
    # Two retries first. Only revisit disagreements. Stop as soon as
    # the winner has a majority of all possible votes.
    n=len(history)
    if n>=max_samples:
        return False
    counts=Counter(row['key'] for row in history if row['key'])
    best=max(counts.values(),default=0)
    return best!=n and best*2<=max_samples


def job_seed(seed,index,attempt):
    # Distinct for every sampled row. Greedy requests have no random draw.
    if not attempt:
        return seed
    return (seed+(index*16+attempt)*0x1f123bb5872846e7)&((1<<63)-1)


def wire(item):
    return (json.dumps(item,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n').encode()


def groups(jobs):
    bucket=[]
    size=256
    for job in jobs:
        length=len(wire(job))
        if length+256>MAX_WIRE:
            raise ValueError("Job exceeds the protocol limit")
        if len(bucket)>=MAX_JOBS or size+length>MAX_WIRE:
            yield bucket
            bucket=[]
            size=256
        bucket.append(job)
        size+=length
    if bucket:
        yield bucket


def vote(jobs,policy,request,observe=None):
    """Run callable request(order). No expected answers or labels enter the policy."""
    if not 1<=len(jobs)<=32768:
        raise ValueError("Expected 1 to 32,768 requests")
    for q in jobs:
        if (not isinstance(q,dict) or set(q)-{'id','prompt','max_tokens'}
                or type(q.get('id',0)) not in (str,int)
                or not isinstance(q.get('prompt'),str) or not q['prompt'] or '\0' in q['prompt']
                or type(q.get('max_tokens'))!=int or not 1<=q['max_tokens']<=1048575):
            raise ValueError("Expected prompt, max_tokens and optional id")
    histories=[[] for _ in jobs]
    order_id=0

    def run(indices,count):
        nonlocal order_id
        def expand():
            for i in indices:
                q=jobs[i]
                start=len(histories[i])
                for a in range(start,start+count):
                    yield dict(id=16*i+a,prompt=q['prompt'],max_tokens=q['max_tokens'],
                               seed=job_seed(policy.seed,i,a))
        for group in groups(expand()):
            order_id+=1
            temp=policy.temperature if group[0]['id']%16 else 0
            order=dict(cmd='batch',id=order_id,jobs=group,
                       temperature=temp,top_k=policy.top_k,top_p=policy.top_p)
            rows=request(order)
            for local,(item,r) in enumerate(zip(group,rows,strict=True)):
                index,seq=divmod(item['id'],16)
                history=histories[index]
                if (r['id']!=item['id'] or r['index']!=local or seq!=len(history)
                        or r['finish_reason'] not in ('stop','empty','length')
                        or (history and history[0]['input_tokens']!=r['input_tokens'])
                        or not 0<r['output_tokens']<=item['max_tokens']
                        or r['finish_reason']=='length' and r['output_tokens']!=item['max_tokens']):
                    raise RuntimeError("Mismatched vote response")
                history.append(dict(r,key=normalize(r,policy.mode),seed=item['seed']))
                if observe:
                    observe(index,seq,history[-1],order_id)

    run(range(len(jobs)),1)
    chosen=select([h[0] for h in histories],policy)
    if chosen:
        run(chosen,2)
    while pending := [i for i in chosen if followup(histories[i],policy.samples)]:
        run(pending,2)
    results=[]
    for i,history in enumerate(histories):
        selected,count=choose(history,policy.majority)
        winner=history[selected] if selected is not None else None
        results.append(dict(index=i,id=jobs[i].get('id',i),samples=len(history),matching=count,
                    valid=sum(bool(r['key']) for r in history),selected=selected,
                    finish_reason='stop' if winner else 'abstain',
                    answer=winner['answer'] if winner else '',key=winner['key'] if winner else '',
                    input_tokens=sum(r['input_tokens'] for r in history),
                    output_tokens=sum(r['output_tokens'] for r in history)))
    return results


@contextmanager
def worker(exe,*,parallel=32,context=2048,effort='low',pool=0,model=None,date=None,env=None,log=None):
    args=[exe,'--batch-stdio','--parallel',str(parallel),'--ctx',str(context),'--effort',effort,
          '--token-stats','--kv-fp16']
    if pool:
        args+=['--batch-pool',str(pool)]
    if model: args.extend(['--model',model])
    if date: args.extend(['--date',date])
    child=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,env=env)
    def receive():
        line=child.stdout.readline(MAX_WIRE+1)
        if not line or not line.endswith(b'\n') or len(line)>MAX_WIRE:
            raise RuntimeError("Incomplete Perigee response")
        record=strict_json(line)
        if record.get('event')=='error':
            raise RuntimeError(record.get('message','Perigee rejected the request'))
        return record

    def request(order):
        data=wire(order)
        if len(data)>MAX_WIRE:
            raise ValueError("Order exceeds 8 MiB")
        child.stdin.write(data)
        child.stdin.flush()
        out=[]
        while (event:=receive())['event']=='result':
            if event['request']!=order['id']:
                raise RuntimeError("Stale result")
            out.append(event)
        if (event['event']!='done' or event['id']!=order['id']
                or len(order['jobs'])!=len(out) or event['requests']!=len(out)
                or event['output_tokens']!=sum(r['output_tokens'] for r in out)):
            raise RuntimeError("Worker returned an incomplete batch")
        out.sort(key=lambda r:r['index'])
        return out
    try:
        while (ready:=receive()).get('event')=='loading':
            pass
        if (ready.get('event')!='ready' or not ready.get('batch') or not ready.get('token_stats')
                or ready['labels'] or ready['context']!=context or ready['parallel']!=parallel):
            raise RuntimeError("Expected a compatible Perigee worker with token statistics")
        yield request,ready
    except BaseException:
        if child.poll() is None:
            child.kill()
        raise
    finally:
        if child.poll() is None:
            try:
                child.stdin.write(b'{"cmd":"quit"}\n')
                child.stdin.flush()
                child.wait(timeout=30)
            except (subprocess.TimeoutExpired,BrokenPipeError):
                child.kill()
        child.wait()
        child.stdout.close()
        try:
            child.stdin.close()
        except BrokenPipeError:
            pass
    if child.returncode:
        raise RuntimeError(f'Perigee exited with {child.returncode}')


def options(p):
    p.add_argument('--parallel',type=int,default=32)
    p.add_argument('--batch-pool',type=int,default=0,help='Private KV row budget for batch generation')
    p.add_argument('--ctx',type=int,default=2048)
    p.add_argument('--effort',choices=('low','medium','high','xhigh'),default='low')
    p.add_argument('--max-tokens',type=int,default=1024)
    p.add_argument('--samples',type=int,choices=(1,3,5,7,9),default=3)
    p.add_argument('--fraction',type=float,default=1.0,help='Fraction to retry after the first pass')
    p.add_argument('--rank',choices=RANKS,default='surprisal')
    p.add_argument('--temperature',type=float,default=.6)
    p.add_argument('--top-k',type=int,default=32)
    p.add_argument('--top-p',type=float,default=.95)
    p.add_argument('--seed',type=int,default=19770423)
    p.add_argument('--majority',action='store_true',help='Require more than half of all attempts to agree')


def policy_from(args,mode):
    return Policy(mode=mode,**{k:getattr(args,k) for k in Policy.__dataclass_fields__ if k!='mode'})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('jobs',type=Path,help='UTF-8 JSON Lines with prompt and optional id and max_tokens')
    p.add_argument('--exe',type=Path,default=Path(__file__).resolve().parent/'bin/perigee.exe')
    p.add_argument('--mode',choices=MODES,default='exact')
    p.add_argument('--model',type=Path)
    p.add_argument('--date')
    options(p)
    args=p.parse_args()
    try:
        policy=policy_from(args,args.mode)
        jobs=[]
        with args.jobs.open(encoding='utf-8-sig') as f:
            for line in f:
                if not line.strip(): continue
                if len(line)>MAX_WIRE or len(jobs)>=32768:
                    raise ValueError("File exceeds vote limits")
                item=strict_json(line)
                if not isinstance(item,dict):
                    raise ValueError("Expected one JSON object per line")
                item.setdefault("max_tokens",args.max_tokens)
                jobs.append(item)
        started=time.perf_counter()
        with worker(args.exe,parallel=args.parallel,context=args.ctx,effort=args.effort,pool=args.batch_pool,
                    model=args.model,date=args.date) as (request,_):
            ready=time.perf_counter()
            rows=vote(jobs,policy,request)
            done=time.perf_counter()
        for row in rows:
            sys.stdout.buffer.write(wire(row))
        sys.stdout.buffer.flush()
        abstained=sum(r['finish_reason']=='abstain' for r in rows)
        print(f'{len(rows)} jobs, {sum(r["samples"] for r in rows)} attempts, {abstained} abstentions, '
              f'{ready-started:.3f} s to load, {done-ready:.3f} s to vote',file=sys.stderr)
        return 3 if abstained else 0
    except (OSError,ValueError,RuntimeError) as e:
        p.error(str(e))


if __name__=='__main__':
    raise SystemExit(main())
