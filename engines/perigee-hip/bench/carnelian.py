"""Drive an unmodified Carnelian v2026.12.15 strata-glimmer on shared IDs.

Use --serve-stdio for single-stream measurements. Read the actual HIP
configuration from stderr after the handshake. The upstream protocol
does not report accepted draft counts, so leave those cells empty.
"""
import contextlib
import json
import math
from collections import deque
import re
import subprocess
import threading
import time

import fetch
import runtime


VERSION='efc077c9c56449efb5ed4a1ab2e0df322d9572dc'
CONFIGS={'car-base':(0,False)}
CONFIGS.update({f'car{n}'+('' if suffix else '-pure'):(n,suffix)
                for n in (4,7,8,15) for suffix in (True,False)})


def command(exe,config,context,chunk=None):
    n,suffix=CONFIGS[config]
    args=[exe,'--model',fetch.ROOT/fetch.MODEL,'--ctx',str(context),'--kv','fp16',
          '--kv-swa','fp16','--gpus','1','--cpu-ffn','0','--host-selector','0',
          '--suffix',str(int(suffix)),'--temp','0','--prefill-fp8','0','--serve-stdio']
    if n:
        args.extend(['--draft',fetch.ROOT/('dflash-'+fetch.MODEL),'--draft-k',str(n)])
    if chunk is not None:
        args.extend(['--prefill-chunk',str(chunk)])
    return list(map(str,args))


def check_log(text,config,context,chunk=None,width=1):
    n,suffix=CONFIGS[config]
    ready=[s for s in text.splitlines() if '[glimmer] ready:' in s]
    if len(ready)!=1:
        raise ValueError('No unique Glimmer model report')
    keys=dict(re.findall(r'(\w+)=([\w/]+)',ready[0]))
    expected=dict(arch='rdna3',kv_global='fp16',kv_swa='fp16',ctx=str(context),parallel=str(width),
                  draft=str(int(bool(n))),host_sel='0',suffix=str(int(suffix)),cpu_ffn='0/0',fp8_pf='0')
    if chunk:
        expected['chunk']=str(chunk)
    for key,value in expected.items():
        if keys.get(key)!=value:
            raise ValueError(f'Unexpected Carnelian placement for {key} in {ready[0]}')
    memory=re.findall(r'rank (\d+) device bytes (\d+)',text)
    if len(memory)!=1 or memory[0][0]!='0' or int(memory[0][1])<(16300 if n else 14200)*2**20:
        raise ValueError(f'Unexpected device memory {memory}')
    return keys


def decode(reply,count,cap,reuse,eog):
    tokens=reply.get('ids')
    if (not isinstance(tokens,list) or not 1<=len(tokens)<=cap or
            not all(type(t) is int and 0<=t<202048 for t in tokens) or
            any(t in eog for t in tokens[:-1]) or (len(tokens)<cap and tokens[-1] not in eog)):
        raise ValueError('Invalid or incomplete Carnelian response')
    kept=reply['cached_tokens']
    if (reply['n']!=count or not 0<=kept<=count or (not reuse and kept) or
            not 1<=reply['rounds']<=len(tokens)):
        raise ValueError('Unexpected Carnelian prefix or step count')
    setup,pp,dt,total=(float(reply[k]) for k in ('setup_s','pp_s','seconds','wall_s'))
    if (not 0<=setup<=total or not 0<pp<=total or not 0<=dt<=total or
            not math.isfinite(total) or dt+pp+setup>total*1.00005+.00001 or
            (len(tokens)>1 and (dt<=0 or not math.isclose(float(reply['tok_s'])*dt,len(tokens)-1,rel_tol=.0001)))):
        raise ValueError('Unexpected Carnelian timings')
    return dict(tokens=tokens,eos=tokens[-1] in eog,read=count-kept,cached=kept,
                prompt_ms=1000*(setup+pp),decode_ms=1000*dt,steps=reply['rounds'])


@contextlib.contextmanager
def timeout(proc,seconds):
    timer=threading.Timer(seconds,lambda: proc.kill() if proc.poll() is None else None)
    timer.daemon=True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@contextlib.contextmanager
def serve(exe,log,config,context,seconds,chunk=None,*,on_start=None):
    args=command(exe,config,context,chunk)
    with log.open('wb') as stderr:
        stderr.write((json.dumps(args)+'\n').encode())
        stderr.flush()
        start=time.perf_counter()
        proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,
                              text=True,encoding='utf-8',env=runtime.environment('rocm-10.0'),
                              creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            if on_start:
                on_start(proc)
            with timeout(proc,seconds):
                hello=json.loads(proc.stdout.readline() or '{}')
                elapsed=(time.perf_counter()-start)*1000
            if hello.get('ready') is not True or hello.get('capacity')!=context:
                raise RuntimeError(f'Carnelian startup failed, see {log}')
            check_log(log.read_text(errors='replace'),config,context,chunk)
            yield proc,elapsed
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()
        if proc.returncode:
            raise RuntimeError(f'Carnelian failed with status {proc.returncode}')


# The public batch endpoint accepts one BGEN per free slot, interleaves
# generation while admitting new prompts and reuses idle slots. Completion
# events, rather than the server's aggregate token counter, determine score.
BATCH={kind+str(n):n for kind in ('carbatch','carbulk') for n in (4,8,16,32,64)}


def batch_environment(config):
    if config not in BATCH:
        raise ValueError('Unknown Carnelian batch configuration')
    env=runtime.environment('rocm-10.0')
    # Zero admits the queue before decoding. One is the upstream default
    # and advances active sequences once per prefill chunk.
    env['GLIMMER_PREFILL_YIELD_STEPS']='0' if config.startswith('carbulk') else '1'
    return env


def checked(ok):
    if not ok:
        raise ValueError('Invalid Carnelian batch event')


def collect(proc,ids,jobs,width,eog,clock):
    checked(len(ids)==len(jobs) and 1<=width<=len(jobs))
    buffers=[[] for _ in jobs]
    done=[None]*len(jobs)
    cached=[0]*len(jobs)
    active={}
    pending=deque()
    sent=finished=0
    reason=''
    first=resume=None
    def start(slot):
        nonlocal sent
        if sent==len(jobs):
            return
        checked(slot not in active and slot not in pending)
        request,_=jobs[sent]
        prompt=','.join(map(str,ids[sent]))
        seed=request['seed']
        count=request['max_tokens']
        proc.stdin.write(f'BGEN {slot} {count} temperature=0 top_p=0.95 top_k=64 '
                         f'min_p=0 seed={seed} cache_prompt=1 {prompt}\n')
        proc.stdin.flush()
        active[slot]=sent
        pending.append(slot)
        sent+=1
    def finish(slot,status,n):
        nonlocal finished
        i=active.pop(slot)
        tokens=buffers[i]
        cap=jobs[i][0]['max_tokens']
        checked(done[i] is None and n==len(tokens) and 0<n<=cap and status in ('stop','length')
                and (tokens[-1] in eog)==(status=='stop') and (status!='length' or n==cap))
        done[i]=(status,clock())
        finished+=1
        start(slot)
    def token(slot,value):
        i=active[slot]
        tokens=buffers[i]
        checked(0<=value<202048 and (not tokens or tokens[-1] not in eog)
                and len(tokens)<jobs[i][0]['max_tokens'])
        tokens.append(value)

    for slot in range(width):
        start(slot)
    while finished<len(jobs):
        line=proc.stdout.readline()
        words=line.split()
        if not words or words[0]=='ERR':
            raise RuntimeError(f'Carnelian BGEN error {line[:160]}')
        event=words[0]
        if event=='BT':
            slot=int(words[1])
            checked(slot in active and slot not in pending)
            token(slot,int(words[2]))
        elif event=='BDONE':
            slot=int(words[1])
            checked(slot in active and slot not in pending)
            finish(slot,words[3],int(words[2]))
        else:
            checked(bool(pending))
            slot=pending[0]
            i=active[slot]
            if event=='PP':
                checked(0<int(words[1])<=int(words[2])==len(ids[i]))
            elif event=='RESUME':
                checked(resume is None)
                resume=int(words[1])
            elif event=='T':
                checked(not reason and first is None)
                first=int(words[1])
            elif event=='DONE':
                checked(not reason and first is not None and int(words[1])==1 and int(words[2])==len(ids[i]))
                reason=words[5]
                cached[i]=int(words[8])
                checked(0<=cached[i]<=len(ids[i]) and cached[i]==(resume or 0))
            elif event=='BADM':
                checked(slot==int(words[1]) and reason in ('stop','continue','length')
                        and int(words[2])==int(reason=='continue'))
                pending.popleft()
                token(slot,first)
                if reason!='continue':
                    finish(slot,reason,1)
                first=resume=None
                reason=''
            else:
                raise ValueError(f'Unexpected Carnelian batch event {event}')
    checked(not pending and not active and sent==len(jobs))
    return buffers,done,cached


def run_batch(exe,config,log,ids,jobs,decoder,eog,chunk=None,*,on_start=None,context=None):
    width=min(len(jobs),BATCH[config])
    maximum=max(len(x)+job['max_tokens'] for x,(job,_) in zip(ids,jobs,strict=True))
    if context is None:
        context=max(1024,(maximum+255)//256*256)
    if context<maximum or context<1024 or context%256:
        raise ValueError("Carnelian batch context must cover each prompt and completion")
    args=command(exe,'car-base',context,chunk)
    args[args.index('--serve-stdio')]='--serve'
    args.extend(['--parallel',str(width)])
    with log.open('wb') as stderr:
        stderr.write((json.dumps(args)+'\n').encode())
        stderr.flush()
        start=time.perf_counter()
        def wall():
            return (time.perf_counter()-start)*1000
        with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,
                              text=True,encoding='utf-8',env=batch_environment(config),
                              creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                if on_start:
                    on_start(proc)
                with timeout(proc,max(900,10*len(jobs))):
                    info=proc.stdout.readline()
                    ready=proc.stdout.readline()
                    if not (info.startswith('INFO ') and f' batch_slots={width} ' in info and
                            ' arch=muse-glimmer ' in info and ' vocab=202048 ' in info and
                            ready.strip()==f'READY {context} stop'):
                        raise RuntimeError(f'Carnelian batch startup failed, see {log}')
                    check_log(log.read_text(errors='replace'),'car-base',context,chunk,width=width)
                    begin=wall()
                    buffers,done,cached=collect(proc,ids,jobs,width,eog,lambda:wall()-begin)
                    elapsed=wall()-begin
                    proc.stdin.write('QUIT\n')
                    proc.stdin.flush()
                    proc.stdin.close()
                    tail=proc.stdout.read()
                    checked(proc.wait(timeout=20)==0 and not tail.strip())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        total=wall()
    rows=[]
    for i,((job,_),tokens,(status,ms)) in enumerate(zip(jobs,buffers,done,strict=True)):
        text=decoder.answer(tokens) if status=='stop' else ''
        rows.append(dict(id=job['id'],index=i,input_tokens=len(ids[i]),output_tokens=len(tokens),
                         cached=cached[i],answer=text or '',finish_reason=status,elapsed_ms=ms))
    return rows,total,elapsed,None,None
