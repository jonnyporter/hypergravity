"""Run the optional local llama.cpp b13741 native control for queued requests."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
import zipfile

import fetch
import gpu
from perigee_duel import EOG, digest
from perigee_native import require
import runtime


BACKENDS={'rocm':'rocm-10.0','vk':'vulkan'}
LABEL_CONFIGS=tuple(f'lib{b}{w}b{n}' for b in BACKENDS for w in (8,16,32,64) for n in (128,256,512,1024))
SMALL=tuple(f'lib{b}{w}b{n}' for b in BACKENDS for w in (2,4) for n in (128,256,512,1024))
CONFIGS=LABEL_CONFIGS+SMALL+tuple(c+'s' for c in LABEL_CONFIGS+SMALL)


def config(cfg):
    m=re.fullmatch(r'lib(rocm|vk)(\d+)b(\d+)(s?)',cfg)
    require(m and cfg in CONFIGS,'invalid control name')
    return BACKENDS[m[1]],int(m[2]),int(m[3]),bool(m[4])


def verify(control,configs):
    backends={config(c)[0] for c in configs if c.startswith('lib')}
    if not backends:
        return {}
    hashes={'control':digest(control)}
    for backend in sorted(backends):
        folder=runtime.RUNTIME/backend
        archive=runtime.RUNTIME/f'llama-b13741-bin-win-{backend}-x64.zip'
        runtime.verify(archive,runtime.BUILDS[backend][1])
        gpu='ggml-hip.dll' if backend=='rocm-10.0' else 'ggml-vulkan.dll'
        with zipfile.ZipFile(archive) as z:
            for name in ('llama.dll','ggml.dll','ggml-base.dll',gpu):
                sha=digest(folder/name)
                with z.open(name) as f:
                    require(sha==hashlib.file_digest(f,'sha256').hexdigest(),f'{backend} {name} differs')
                hashes[backend+'/'+name]=sha
        subprocess.run([control,folder,'--symbols'],env=runtime.environment(backend),timeout=30,check=True)
    return hashes


def payload(ids,limits,choices):
    fields=[len(ids),len(choices),*choices]
    for seq,cap in zip(ids,limits,strict=True):
        fields.extend([cap,len(seq),*seq])
    return (' '.join(map(str,fields))+'\n').encode()


def check_log(text,device,width,block,capacity):
    require(f'using device {device} (AMD Radeon RX 7900 XTX)' in text and
            'offloaded 53/53 layers to GPU' in text and
            re.search(rf'{device} model buffer size\s*=\s*14\d{{3}}\.',text) and
            re.findall(r'(\S+) KV buffer size\s*=',text)==[device,device] and
            text.count('K (f16):')==text.count('V (f16):')==2,
            'native control target or KV placement differs')
    for key,value in dict(n_ctx=capacity,n_seq_max=width,n_batch=block,n_ubatch=block,
                          flash_attn='enabled',kv_unified='true').items():
        require(re.search(rf'llama_context:\s+{key}\s*=\s*{value}\s*$',text,re.M),
                'wrong llama.cpp context setting '+key)


def rows(result,ids,jobs,width,wall,*,choices,decoder):
    queue=result['queue_ms']
    shared=result['shared']
    require(0<result['ready_ms'] and 0<queue and result['ready_ms']+queue<=wall+1 and
            0<result['steps'] and result['width']==min(width,len(ids)) and
            0<=shared<min(map(len,ids)) and len({tuple(seq[:shared]) for seq in ids})==1 and
            (any(len(seq)==shared+1 for seq in ids) or len({seq[shared] for seq in ids})>1),
            'control queue metadata or prefix mismatch')
    output=[]
    for i,((job,_),seq,tokens,t) in enumerate(zip(jobs,ids,result['tokens'],result['finished'],strict=True)):
        require(0<t<=queue+1 and tokens and all(type(x) is int and 0<=x<202048 for x in tokens),
                'invalid token or timing')
        if choices:
            require(len(tokens)==1 and tokens[0] in choices,'label restriction violated')
            stop=True
            answer=choices[tokens[0]]
        else:
            stop=tokens[-1] in EOG
            require(not any(x in EOG for x in tokens[:-1]) and len(tokens)<=job['max_tokens']
                    and (stop or len(tokens)==job['max_tokens']),'invalid greedy stop')
            answer=(decoder.answer(tokens) or '') if stop else ''
        output.append(dict(index=i,id=job['id'],input_tokens=len(seq),output_tokens=len(tokens),
                           finish_reason='stop' if stop else 'length',answer=answer,elapsed_ms=t))
    return output,wall,queue,shared,result['steps']


def run(control,cfg,log,ids,jobs,*,choices=None,decoder=None,on_start=None):
    backend,width,block,sampler=config(cfg)
    device=runtime.BUILDS[backend][0]
    cmd=[control,runtime.RUNTIME/backend,fetch.ROOT/fetch.MODEL,device,
         str(width),str(block),'1',str(int(sampler))]
    limits=[1 if choices else j['max_tokens'] for j,_ in jobs]
    data=payload(ids,limits,choices or ())
    env=runtime.environment(backend)
    with log.open('wb') as f:
        t=time.perf_counter_ns()
        p=gpu.run_child(cmd,on_start=on_start,input=data,env=env,stderr=f,stdout=subprocess.PIPE,timeout=1800)
        wall=(time.perf_counter_ns()-t)/1e6
    require(p.returncode==0,f'native control returned {p.returncode}, check {log}')
    info=json.loads(p.stdout)
    check_log(log.read_text(errors='replace'),device,min(len(jobs),width),block,info['capacity'])
    return rows(info,ids,jobs,width,wall,choices=choices,decoder=decoder)
