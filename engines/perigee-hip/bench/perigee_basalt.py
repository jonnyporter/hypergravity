"""Run Basalt's published Muse community workload locally on Perigee.

Input token IDs are read from a separate checkout. No engine binaries are
downloaded and nothing is submitted. Same workload does not imply the same
hardware, quantization, random number generator, prefix handling or timing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from pathlib import Path

import carnelian
import fetch
import gpu
import runtime
import perigee_duel as duel
import prompts


SOURCE = 'd9dec2364a243bd201a44deaf15a6493f5c48374'
HASHES = {
    'conv': '3e3b8854c4a8f42b214ab4b79d6b16519020fd049e473f3a6d7b8eb6e3ed3a95',
    'prefill': 'a5c17bbcf22b014b31a783b7003e749209de82a965fc6a613d0a3d32ea94327b',
    'prose': 'a28dd7164070e49690ddc3633bf49a1a63517e4b4d93bceefad53823bce810aa',
    'struct': '8454b0675c25d505e2a2dca2dde8b01f7e671808d7b7d6e5a9075bdbc984f421',
}
CONTEXT = 65742
SPECS = {'conv': (1200, .6), 'struct': (8192, 0.), 'prose': (1200, .6),
         'pp16': (32, 0.), 'pp64': (1, 0.)}


def read_data(root):
    files={}
    for name, expected in HASHES.items():
        raw=(root/(name+'.ids')).read_bytes().replace(b'\r\n',b'\n')
        if hashlib.sha256(raw).hexdigest()!=expected:
            raise ValueError(f'Unexpected {name}.ids. Use data/bench/museglimmer at {SOURCE}.')
        files[name]=[list(map(int,line.split(b','))) for line in raw.splitlines()]
    return files


def setup(files,seed):
    start,body,end=files['prefill']
    rng=random.Random(seed)
    out={name:files[name][0] for name in ('conv','struct','prose')}
    for name,multiple in [('pp16',1),('pp64',4)]:
        out[name]=start+[rng.randint(1000,150000) for _ in range(4)]+body*multiple+end
    if any(len(ids)+SPECS[name][0]>CONTEXT for name,ids in out.items()):
        raise ValueError('Input too long')
    return out


def correct_rows(text):
    """Check ordered key names, value types, contents and the closing bracket."""
    def unique(items):
        if len(dict(items))!=len(items):
            raise ValueError('duplicate JSON key')
        return dict(items)
    dec=json.JSONDecoder(object_pairs_hook=unique)
    rest=text.lstrip()
    if not rest.startswith('['):
        return 0, False
    rest=rest[1:].lstrip()
    n=0
    while n<200:
        if n:
            if not rest.startswith(','):
                break
            rest=rest[1:].lstrip()
        try:
            item,last=dec.raw_decode(rest)
        except (ValueError,RecursionError):
            break
        i=n+1
        expected=dict(id=i,name='item_'+str(i),category=('alpha','beta','gamma','delta')[n%4],
                      value=7*i,active=i%2==0,tags=['t1','t2'])
        if (not isinstance(item,dict) or list(item)!=list(expected)
                or any(type(item[k]) is not type(v) or item[k]!=v for k,v in expected.items())):
            break
        n=i
        rest=rest[last:].lstrip()
    return n, n==200 and rest.strip()==']'


def exchange(trial,args,q):
    if isinstance(trial,duel.Carnelian):
        with carnelian.timeout(trial.proc,duel.TIMEOUT):
            raw=trial.exchange(dict(ids=q['ids'],max_tokens=q['limit'],reuse=False,
                                    temperature=q['temperature'],seed=q['seed'],top_k=20,top_p=.95,min_p=0))
        data=carnelian.decode(raw,len(q['ids']),q['limit'],False,duel.EOG)
        tokens=data['tokens']
        pre,dec=data['prompt_ms'],data['decode_ms']
        read,kept=data['read'],data['cached']
        accepted=drafted=0
        steps=data['steps']
        elapsed=raw['wall_s']*1000
    elif isinstance(trial,duel.Llama):
        start=time.perf_counter_ns()
        body=dict(prompt=q['ids'],n_predict=q['limit'],seed=q['seed'],temperature=q['temperature'],
                  top_k=20,top_p=.95,min_p=0.,stream=False,id_slot=0,cache_prompt=False,return_tokens=True)
        with runtime.request(trial.base,'/completion',body,timeout=duel.TIMEOUT) as response:
            raw=json.load(response)
        elapsed=(time.perf_counter_ns()-start)/1e6
        t=raw['timings']
        tokens=raw['tokens']
        if raw.get('truncated') or t['predicted_n']!=len(tokens) or (
                (raw['stop_type']=='eos')!=(tokens[-1] in duel.EOG)):
            raise ValueError('Truncated or inconsistent control output')
        pre,dec=t['prompt_ms'],t['predicted_ms']
        read,kept=t['prompt_n'],t['cache_n']
        accepted,drafted=t.get('draft_n_accepted',0),t.get('draft_n',0)
        steps=0
    else:
        if args.series_rows is not None:
            q['series_rows']=args.series_rows
        return trial.exchange(q)
    return dict(tokens=tokens,eog=tokens[-1] in duel.EOG,read=read,kept=kept,wall_ms=elapsed,
                prefill_ms=pre,ttft_ms=pre,decode_ms=dec if len(tokens)>1 else 0,stopped=False,
                accepted=accepted,drafted=drafted,steps=steps,lookup=0,copies=0)


def measure(trial,args,inputs,case,decoder,rep):
    ids=inputs[case]
    limit,temp=SPECS[case]
    if case=='struct' and args.full_json:
        limit=16384
    if args.greedy:
        temp=0.
    q=dict(ids=ids,limit=limit,temperature=temp,seed=args.seed+rep,top_k=20,top_p=.95,
           draft=15,tree=True,hybrid=True,reuse=False,checkpoint=False,cutoff=args.cutoff)
    if getattr(args,'gumbel',False):
        q['gumbel']=True
    start=time.perf_counter_ns()
    r=exchange(trial,args,q)
    elapsed=(time.perf_counter_ns()-start)/1e6
    tokens=r.pop('tokens')
    n=len(tokens)
    if not (0<n<=limit and r['kept']==0 and r['read']==len(ids) and r['prefill_ms']>0
            and r['eog']==(tokens[-1] in duel.EOG) and (r['eog'] or n==limit)
            and not set(tokens[:-1])&duel.EOG and not r['stopped'] and (n==1 or r['decode_ms']>0)):
        raise ValueError(f'Invalid {case} reply')
    answer=decoder.answer(tokens)
    rows=''
    grade='rate' if case.startswith('pp') else 'review' if answer is not None else 'capped' if n==limit else 'malformed'
    if case=='struct':
        visible=answer if answer is not None else decoder.answer(tokens+[200008]) if not r['eog'] else None
        rows,ok=correct_rows(visible or '')
        if answer is not None:
            grade='exact' if ok else 'wrong'
    speed=1000*(n-1)/r['decode_ms'] if n>1 else 0.
    pp=1000*len(ids)/r['prefill_ms']
    return dict(rep=rep+1,case=case,seed=q['seed'],temperature=temp,limit=limit,
                prompt=len(ids),output=n,grade=grade,correct_rows=rows,
                input_sha256=prompts.fingerprint(ids),output_sha256=prompts.fingerprint(tokens),
                answer_sha256=hashlib.sha256(answer.encode()).hexdigest() if answer is not None else '',
                elapsed_ms=elapsed,decode_tps=speed,prefill_tps=pp,**r)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fixtures',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--current',type=Path,default=duel.ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--backend',choices=('after',*duel.CONTROLS,*carnelian.CONFIGS),default='after')
    p.add_argument('--carnelian',type=Path)
    p.add_argument('--car-chunk',type=int,choices=(128,256,512,1024,2048))
    p.add_argument('--llama-ubatch',type=int,choices=(256,512,1024,2048))
    p.add_argument('--llama-load-mode',choices=('none','mmap'))
    p.add_argument('--llama-draft-ubatch',type=int,choices=(64,128,256,512,1024))
    p.add_argument('--llama-draft-kv',choices=('f16','q8_0'),default='f16')
    p.add_argument('--llama-host-embeddings',action='store_true')
    p.add_argument('--series-rows',type=int,choices=(0,32,64,128,256,512))
    p.add_argument('--host-embeddings',action='store_true',
                   help='Keep the Perigee embedding tables in pinned host memory')
    p.add_argument('--align-context',action='store_true',help='Reserve 66048 instead of 65742 for llama.cpp compatibility')
    p.add_argument('--rounds',type=int,default=1)
    p.add_argument('--idle-mib',type=int,default=0,
                   help='Minimum spare GPU memory before each process starts, with a quiet card')
    p.add_argument('--idle-wait',type=int,default=0,
                   help='Wait up to this many seconds for a quiet GPU with --idle-mib')
    gpu.pressure_flags(p)
    p.add_argument('--stop-shared-mib',type=int,default=0,
                   help='Stop this worker after two seconds at or above this much shared GPU memory')
    p.add_argument('--yield-mib',type=int,default=0,
                   help='End this benchmark if another GPU client holds this many MiB for two seconds')
    p.add_argument('--telemetry',action='store_true',help='Collect GPU memory and other GPU activity for each case')
    p.add_argument('--seed',type=int,default=duel.SEED)
    p.add_argument('--cases',choices=tuple(SPECS),nargs='+',default=list(SPECS))
    p.add_argument('--prefill-chunk',type=int,choices=(512,1024,2048))
    p.add_argument('--cache',choices=('q8','fp16'),default='q8')
    p.add_argument('--cutoff',type=float,default=.25)
    p.add_argument('--full-json',action='store_true',help='Separate correctness run with a longer limit')
    p.add_argument('--greedy',action='store_true',help='Separate greedy control')
    p.add_argument('--gumbel',action='store_true',help='Use the optional Perigee token-ID sampler')
    args=p.parse_args()
    if args.host_embeddings and args.backend!='after':
        p.error('--host-embeddings applies to Perigee only')
    if args.gumbel and (args.greedy or args.backend!='after'):
        p.error('--gumbel requires Perigee and sampling')
    if args.idle_wait<0 or (args.idle_wait and not args.idle_mib):
        p.error('Use nonnegative --idle-wait together with --idle-mib')
    gpu.pressure_options(p,args)
    if min(args.idle_mib,args.yield_mib,args.stop_shared_mib)<0:
        p.error('GPU memory limits must be nonnegative')
    if args.yield_mib or args.idle_mib or args.stop_shared_mib:
        args.telemetry=True
    if (args.rounds<1 or len(set(args.cases))!=len(args.cases) or not 0<=args.cutoff<=1 or
            not 0<=args.seed<=2**63-args.rounds or (args.full_json and args.cases!=['struct'])):
        p.error('Use distinct cases, positive rounds and valid sampling settings. Use --full-json only for struct alone.')
    control=args.backend in duel.CONTROLS
    car=args.backend in carnelian.CONFIGS
    if (control or car) and (args.prefill_chunk is not None or args.series_rows is not None):
        p.error('prefill chunk and series rows apply only to Perigee')
    if car and (args.cache!='fp16' or not args.carnelian):
        p.error('select --cache fp16 and --carnelian EXE for the Carnelian control')
    if not control and (args.llama_load_mode or args.llama_draft_ubatch):
        p.error('llama load mode and draft microbatch require a llama.cpp backend')
    if control:
        backend,build,n,mode=duel.CONTROLS[args.backend]
        if args.llama_draft_ubatch and not n:
            p.error('llama draft microbatch requires an active draft model')
        runtime.preflight(backend,build)
        exe=runtime.server_exe(backend,build)
        args.llama_kv='q8_0' if args.cache=='q8' else 'f16'
        args.llama_cutoff=args.cutoff
    else:
        exe=args.carnelian if car else args.current
    context=66048 if control or args.align_context else CONTEXT
    inputs=read_data(args.fixtures)
    root=args.output
    root.mkdir(parents=True)
    decoder=duel.MuseDecoder(fetch.ROOT/fetch.MODEL)
    meta=dict(**vars(args),source=SOURCE,sha256=HASHES,binary=duel.digest(exe),context=context,
              car_source=carnelian.VERSION if car else None,
              models=fetch.FILES,top_p=.95,top_k=20)
    (root/'settings.json').write_text(json.dumps(meta,default=str,indent=2),encoding='utf-8')
    flags=['q8'] if args.cache=='q8' else []
    for rep in range(args.rounds):
        cases=setup(inputs,args.seed+rep)
        for group in [('conv','struct','prose'),('pp16',),('pp64',)]:
            selected=[case for case in group if case in args.cases]
            if not selected:
                continue
            log=root/f'{rep+1}-{group[0]}.log'
            counters=gpu.measurement(telemetry=args.telemetry,idle_mib=args.idle_mib,
                                     idle_wait=args.idle_wait,yield_mib=args.yield_mib)
            with counters as (mon,preflight), duel.launch(args.backend,args,log,trial_options=flags,trial_context=context,monitor=mon) as (trial,pid,load,sha):
                if sha!=meta['binary']:
                    raise RuntimeError('Executable changed')
                for case in selected:
                    start=time.perf_counter()
                    row=measure(trial,args,cases,case,decoder,rep)
                    if mon:
                        stats=mon.summary(pid,start)
                        row.update(dedicated_mib=round(stats['process_bytes']/2**20,1),
                                   shared_mib=round(stats['shared_bytes']/2**20,1),
                                   capacity_mib=round(stats['capacity_bytes']/2**20,1),
                                   gpu_samples=stats['samples'],other_engine_pct=gpu.contention(stats)['busy_pct'])
                    duel.append(root/'basalt.csv',dict(**row,load_ms=load,**preflight))
                    print(f"{rep+1} {case} {row['prompt']} in {row['prefill_tps']:.1f} t/s, "
                          f"{row['output']} out {row['decode_tps']:.1f} t/s, {row['grade']} {row['correct_rows']}",flush=True)


if __name__=='__main__':
    main()
