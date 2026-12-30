"""Measure throughput for a fixed queue of independent requests.

Each configuration starts one fresh process per case and exits after the
last response. Measure both wall time including launch and shutdown, and
time spent processing the queue after startup. All items must return once.
Output counts include reasoning and terminators. Per-item grades distinguish
exact, wrong and truncated answers. Store no model reasoning.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import random
import re
import statistics
import struct
import subprocess
import tempfile
import time

import carnelian
import fetch
import gpu
import llama_native
import measure
from perigee_context import records
from perigee_duel import ENGINE, DATE, EOG, SEED, MuseDecoder, append, digest
from perigee_native import command, require, serve
import prompts
import runtime


CASES = ('tags', 'fields', 'shared', 'fixed', 'mixed', 'folders')
WIDTHS = (1, 2, 4, 8, 16, 24, 32, 48, 64)
DRAFTS = tuple(f'draft{n}' for n in range(1,9))
WIDE = (96,128,192,256)
CONFIGS = ('serial', 'hybrid', *DRAFTS) + tuple(f'batch{n}' for n in WIDE) + tuple(f'{engine}{n}' for engine in ('batch','group','rocm','vk') for n in WIDTHS)+llama_native.CONFIGS+tuple(carnelian.BATCH)


def cases(kind, count, seed, *, reverse=False):
    rng = random.Random(seed)
    codes = [f"TK-{n:06d}" for n in rng.sample(range(100000,1000000), count)]
    header = ''
    if kind == 'shared':
        lines = []
        for j in range(count):
            lines.append(records(8*j,8*j+8))
            lines.append(f"\nInventory note. The release code for zone {j+101} is {codes[j]}.\n\n")
        header = "Read the following warehouse log and its inventory notes.\n" + ''.join(lines)
    if kind=='folders':
        # Four repeated documents with interleaved questions. Equal zone
        # numbers refer to different answers in the different buildings.
        files=[]
        for folder in range(4):
            parts=[f'Building {folder+1}. Record of incoming shipments.\n']
            offset=50000+folder*400
            parts.append(records(offset,offset+48))
            for index in range(folder,count,4):
                parts.append(f'\nZone {101+index//4} has release ticket {codes[index]}.\n')
            parts.append(records(offset+48,offset+96))
            files.append(''.join(parts))
    jobs = []
    for j,code in enumerate(codes):
        if kind == 'tags':
            prompt = (f"Shipment {j+101} has a voided ticket TK-000000 and an active ticket {code}. "
                      "Return the active ticket number only, including its prefix. No other text.")
            expected = code
        elif kind == 'fields':
            qty = rng.randrange(20,98)
            aisle = rng.choice(('west','lobby','garden','northeast'))
            prompt = (f"A previous shipment was canceled. Process only this dispatch.\n"
                      f"Order {j+101}\nTicket {code}\nQuantity {qty}\nDestination {aisle}\n"
                      "Reply with a JSON object with just three keys. Use ticket for the ticket string, "
                      "units for the integer quantity, and route for the destination string. No Markdown.")
            expected = dict(ticket=code,units=qty,route=aisle)
        elif kind == 'shared':
            prompt = (f"Which release code does the inventory note for zone {j+101} specify? "
                      "Return only the release code, with the prefix and no other text.")
            expected = code
        elif kind == 'folders':
            prompt=(files[j%4]+f"\n\nWhich release ticket is assigned to zone {101+j//4}? "
                    "Reply with only its ticket number including the prefix.")
            expected=code
        elif kind == 'mixed':
            # Long private outliers used to leave most of the GPU waiting
            # for one lane. All jobs have distinct records and answers.
            start=1000+j*200
            n=112 if j%16==0 else rng.randint(1,17)
            prompt=(f"Warehouse {j+101} shift log.\n"+records(start,start+n)+
                    f"Inventory note. The release code for this shipment is {code}.\n\n"
                    "Return only the release code from the inventory note, including its prefix.")
            expected=code
        elif kind == 'fixed':
            prompt = (f"Create a 2,000-word training manual for a warehouse using ticket {code} as "
                      "a running example. Explain how to inspect packages, track orders and correct errors.")
            expected = None
        else:
            raise ValueError(kind)
        jobs.append((dict(id=f"q{j}",prompt=prompt,max_tokens=128 if kind=='fixed' else 512,
                          seed=seed+j),expected))
    if reverse:
        jobs.reverse()
    return header,jobs


def strict_fields(text):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj)!=len(pairs):
            raise ValueError('duplicate key')
        return obj
    try:
        obj = json.loads(text,object_pairs_hook=unique)
        if isinstance(obj,dict) and type(obj.get('units')) is int:
            return obj
    except ValueError:
        pass
    return None


def grade(row, expected):
    if expected is None:
        return 'fixed' if row['finish_reason']=='length' and row['output_tokens']==128 else 'short'
    if row['finish_reason']!='stop':
        return 'incomplete'
    text = row['answer'].strip()
    actual = strict_fields(text) if isinstance(expected,dict) else text
    return 'exact' if actual==expected else 'wrong'


def queue_results(jobs, rows, elapsed):
    require(len(rows)==len(jobs) and sorted(row['index'] for row in rows)==list(range(len(jobs))),
            'omitted or repeated result')
    answers = []
    codes = {x if isinstance(x,str) else x['ticket'] for _,x in jobs if x}
    for r in sorted(rows,key=lambda row: row['index']):
        j = r['index']
        job, expected = jobs[j]
        m = r['output_tokens']
        require(r['id']==job['id'] and r['input_tokens']>0 and 0<m<=job['max_tokens']
                and 0<r['elapsed_ms']<=elapsed+1 and r['finish_reason'] in ('stop','length','empty')
                and (r['finish_reason']!='length' or m==job['max_tokens']), 'bad counts or identity')
        wanted = expected['ticket'] if isinstance(expected,dict) else expected
        other = bool(set(re.findall(r'TK-[0-9]{6}',r['answer'])) & (codes-{wanted}))
        answers.append(dict(index=j,prompt=r['input_tokens'],output=m,finish=r['finish_reason'],cached=r.get('cached'),
                            grade=grade(r,expected),other_ticket=int(other),
                            answer_sha256=hashlib.sha256(r['answer'].strip().encode()).hexdigest(),
                            elapsed_ms=round(r['elapsed_ms'],3)))
    return answers


def elapsed_ms(start):
    return (time.perf_counter_ns()-start)/1e6


def _entry(crc):
    for _ in range(8):
        crc=(crc>>1)^(0x82f63b78 if crc&1 else 0)
    return crc


_CRC=tuple(map(_entry, range(256)))


def token_crc(ids):
    """Per-request checksum of little-endian int32 token IDs."""
    value=0xffffffff
    for b in struct.pack(f'<{len(ids)}i',*ids):
        value=_CRC[(b^value)&255]^(value>>8)
    return value^0xffffffff


def verify_plan(args,env,tokens):
    plan=json.loads(subprocess.run([*args,'--plan'],env=env,capture_output=True,
                                    timeout=180,check=True).stdout)
    require('input_crc32c' in plan,'This executable does not report token checksums. Rebuild the engine before --verify-inputs.')
    expected=[token_crc(ids) for ids in tokens]
    require(len(tokens)==plan.get('requests') and expected==plan['input_crc32c'],
            'native input token checksums differ from the reference tokenizer')


def process(exe, env, flags, jobs, header, width, folder, log, *, complete='stop', timeout=900,
            effort='low', check_ids=None, on_start=None):
    path = folder/'queue.jsonl'
    path.write_text(''.join(json.dumps(job)+'\n' for job,_ in jobs),encoding='utf-8')
    if header:
        doc = folder/'records.txt'
        doc.write_text(header,encoding='utf-8',newline='')
        flags += ['--document',doc]
    args = command(exe,'--batch',path,'--parallel',width,'--date',DATE,'--effort',effort,*flags)
    with log.open('wb') as out:
        start = time.perf_counter_ns()
        p = gpu.run_child(args,on_start=on_start,env=env,stdout=subprocess.PIPE,stderr=out,timeout=timeout)
        wall = elapsed_ms(start)
    require(p.returncode in (0,3),f'batch exited {p.returncode}. See {log}')
    rows = [json.loads(line) for line in p.stdout.splitlines()]
    line = next(line for line in log.read_text(errors='replace').splitlines() if '[Perigee batch]' in line)
    stats = dict(re.findall(r'(\w+)=([0-9.]+)',line))
    active=int(stats['parallel'])
    require(int(stats['requests'])==len(jobs) and 1<=active<=min(len(jobs),width)
            and ('--group-prefixes' in flags or active==min(len(jobs),width))
            and int(stats['input'])==sum(row['input_tokens'] for row in rows)
            and int(stats['output'])==sum(row['output_tokens'] for row in rows)
            and (p.returncode==0)==all(r['finish_reason']==complete for r in rows), 'invalid summary')
    if check_ids is not None:
        verify_plan(args,env,check_ids)
    return rows,wall,float(stats['total_ms']),int(stats['shared']),int(stats['steps'])


def whole(header,job):
    return header+'\n\n'+job['prompt'] if header else job['prompt']


def sequential(exe, env, flags, jobs, header, folder, *, on_start=None):
    rows = []
    start = time.perf_counter_ns()
    with serve(exe,env,folder,*flags,on_start=on_start) as (p,_):
        began = time.perf_counter_ns()
        for i,(job,_) in enumerate(jobs):
            p.send(dict(cmd='answer',id=i,prompt=whole(header,job),max_tokens=job['max_tokens'],
                        temperature=0,seed=job['seed'],effort='low'))
            stop,answer,_ = p.result(i,'done')
            rows.append(dict(id=job['id'],index=i,elapsed_ms=elapsed_ms(began),answer=answer,
                             finish_reason=stop['why'],input_tokens=stop['read']+stop['kept'],cached=stop['kept'],
                             output_tokens=stop['written']))
        queue = elapsed_ms(began)
    return rows,elapsed_ms(start),queue,None,None


def inputs(base, header, jobs, *, effort='low', direct_answer=False):
    output = []
    for job,_ in jobs:
        s = runtime.post(base, '/apply-template',dict(messages=[prompts.user(whole(header,job))],
                add_generation_prompt=True,reasoning_effort=effort,
                chat_template_kwargs=dict(current_date=DATE,reasoning_effort=effort)))['prompt']
        require(s.endswith('<|start|>assistant'), 'wrong chat template')
        if direct_answer:
            s+=' to=user<|message|>'
        ids = runtime.post(base,'/tokenize',dict(content=s,add_special=False,parse_special=True))['tokens']
        output.append(prompts.start_tokens(ids))
    return output


def external(backend, jobs, ids, width, log, decoder, cache_prompt=False,swa_full=False,*,on_start=None):
    # Allocate room for all active contexts, including the output limit
    # of the longest job. The final prompt budget is checked on each call.
    required = max(len(x)+job['max_tokens'] for x,(job,_) in zip(ids,jobs,strict=True))
    slot = max(1024, ((required+255)//256)*256)
    start = time.perf_counter_ns()
    with runtime.server(backend,0,log,parallel=width,context=slot*width,host_embeddings=True,swa_full=swa_full,on_start=on_start) as (base,_):
        measure.check_load(log.read_text(errors='replace'),runtime.BUILDS[backend][0],0,
                           host_embeddings=True,slot_context=slot)

        def send(i):
            job = jobs[i][0]
            body = dict(prompt=ids[i],n_predict=job['max_tokens'],temperature=0,seed=job['seed'],
                        top_k=64,top_p=.95,min_p=0.,stream=False,cache_prompt=cache_prompt,
                        return_tokens=True,reasoning_effort='low')
            with runtime.request(base,'/completion',body,timeout=600) as r:
                reply = json.load(r)
            t = reply['timings']
            tokens = reply['tokens']
            eos = reply['stop_type']=='eos'
            require(not reply.get('truncated') and eos==(tokens[-1] in EOG) and
                    (cache_prompt or not t['cache_n']) and t['cache_n']>=0 and t['prompt_n']>0 and
                    t['prompt_n']+t['cache_n']==len(ids[i]) and t['predicted_n']==len(tokens),
                    'server truncation, unexpected reuse or inconsistent counts')
            return dict(index=i,id=job['id'],elapsed_ms=elapsed_ms(began),input_tokens=len(ids[i]),
                        output_tokens=len(tokens),cached=t['cache_n'],finish_reason='stop' if eos else 'length',
                        answer=(decoder.answer(tokens) or '') if eos else '')

        began = time.perf_counter_ns()
        with concurrent.futures.ThreadPoolExecutor(width) as pool:
            rows = list(pool.map(send,range(len(jobs))))
        queue = elapsed_ms(began)
    return rows,elapsed_ms(start),queue,None,None


def pool_counters(text=''):
    """Record effective pool use, keeping legacy workers' missing widths blank."""
    line=next((s for s in text.splitlines() if '[Perigee pool]' in s),None)
    if line is None:
        return dict(pool_rows=None,peak_pages=None,paused_rows=None,scheduled_width=None)
    stats=dict(re.findall(r'(\w+)=(\d+)',line))
    return dict(pool_rows=int(stats['budget']),peak_pages=int(stats['peak_pages']),
                paused_rows=int(stats['paused_rows']),
                scheduled_width=int(stats['scheduled_width']) if 'scheduled_width' in stats else None)


def placement_flags(p):
    p.add_argument('--host-embeddings',action='store_true',
                   help='Keep Perigee input tables in pinned host memory')
    p.add_argument('--perigee-context',type=int,choices=(1024,2048,4096,8192,16384,32768),
                   help='Per-request context for Perigee workers, without truncation')


def placement_args(p,args):
    placement=['--host-embeddings'] if args.host_embeddings else []
    if args.perigee_context:
        placement+=['--ctx',args.perigee_context]
    if placement and not any(c in ('serial','hybrid','after') or c.startswith(('batch','group','draft')) for c in args.configs):
        p.error('Perigee allocation options require at least one Perigee configuration')
    return placement


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exe',type=Path,default=ENGINE/'bin/perigee.exe')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--car-chunk',type=int,choices=(128,256,512,1024,2048))
    p.add_argument('--car-context',type=int,choices=(1024,2048,4096,8192,16384,32768),
                   help='Per-slot context for Carnelian, default fits the longest case with at least 1024 tokens')
    p.add_argument('--carnelian',type=Path,help='Path to Carnelian v2026.12.15 strata-glimmer')
    p.add_argument('--control',type=Path,default=ENGINE/'bin/llama_queue.exe')
    p.add_argument('--cases',nargs='+',choices=CASES,default=list(CASES))
    p.add_argument('--configs',nargs='+',choices=CONFIGS,
                   default=['hybrid','batch16','batch32','rocm16','rocm32','vk32'])
    p.add_argument('--count',type=int,default=32)
    p.add_argument('--rounds',type=int,default=2)
    p.add_argument('--reverse-jobs',action='store_true',
                   help='Reverse the same jobs, including seeds, to diagnose position effects')
    p.add_argument('--group-cost',type=int,default=1024)
    p.add_argument('--direct-answer',action='store_true',
                   help='Include the final answer header in every input, including controls')
    p.add_argument('--verify-inputs',action='store_true',
                   help='Compare native per-request CRC32C against the control tokenizer, outside the timer')
    p.add_argument('--batch-pool',type=int,default=0,help='Private KV row budget for Perigee batch queues')
    placement_flags(p)
    p.add_argument('--swa-full',action='store_true', help='Use full-size sliding-window KV on llama.cpp')
    p.add_argument('--cache-prompt',action='store_true',
                   help='Allow llama.cpp to reuse prefixes in its worker slots')
    gpu.queue_flags(p)
    args=p.parse_args()
    gpu.queue_options(p,args)
    if (args.rounds<1 or not 1<=args.group_cost<=1048576 or not 1<=args.count<=512 or len(set(args.configs))!=len(args.configs)
            or len(set(args.cases))!=len(args.cases)):
        p.error('use distinct configurations and cases, 1 to 512 requests, positive rounds')
    if args.verify_inputs and not any(c.startswith(('batch','group','draft')) for c in args.configs):
        p.error('--verify-inputs requires a file batch or group configuration')
    if args.direct_answer and any(c in ('hybrid','serial') for c in args.configs):
        p.error('direct answers require batch or raw-token controls')
    if args.batch_pool and (not 4352<=args.batch_pool<=524288 or
                            not any(c.startswith(('batch','draft')) for c in args.configs)):
        p.error('select a Perigee batch queue and 4352 to 524288 private rows')
    placement=placement_args(p,args)
    car_configs=set(args.configs)&set(carnelian.BATCH)
    if args.car_context and not car_configs:
        p.error('--car-context requires a Carnelian queue')
    if car_configs and not args.carnelian:
        p.error('supply --carnelian for carbatch modes')
    env=runtime.environment('rocm-10.0')
    args.output.mkdir(parents=True,exist_ok=False)
    setups={kind:cases(kind,args.count,SEED,reverse=args.reverse_jobs) for kind in args.cases}
    input_ids={}
    counts={}
    digest_map={'perigee':digest(args.exe)}
    for backend,flag in [('rocm-10.0','rocm'),('vulkan','vk')]:
        if any(c.startswith(flag) for c in args.configs):
            digest_map[backend]=digest(runtime.RUNTIME/backend/'llama-server.exe')
    if car_configs:
        digest_map['carnelian']=digest(args.carnelian)
    digest_map.update(llama_native.verify(args.control,args.configs))
    if len(digest_map)>1 or args.verify_inputs:
        decoder=MuseDecoder(fetch.ROOT/fetch.MODEL,direct_answer=args.direct_answer)
        with runtime.tokenizer(args.output/'prepare.log') as (base,_):
            for kind,(header,jobs) in setups.items():
                input_ids[kind]=inputs(base,header,jobs,direct_answer=args.direct_answer)
                counts[kind]=[len(x) for x in input_ids[kind]]
    (args.output/'settings.json').write_text(json.dumps(dict(**vars(args),hashes=digest_map,seed=SEED,
        temperature=0,effort='low',date=DATE,kv='FP16',inputs={
            k:[prompts.fingerprint(x) for x in xs] for k,xs in input_ids.items()}),
        indent=2,default=str),encoding='utf-8')

    for rep in range(args.rounds):
        for kind,(header,jobs) in setups.items():
            for cfg in (args.configs if rep%2==0 else reversed(args.configs)):
                tag=f'{rep+1}-{kind}-{cfg}'
                log=args.output/(tag+'.log')
                groups=saved=actual_width=None
                pool=pool_counters()
                with gpu.queue_measurement(args) as (attach,peaks), tempfile.TemporaryDirectory() as tmp:
                    if cfg in ('hybrid','serial'):
                        flags=[] if cfg=='hybrid' else ['--no-draft']
                        result=sequential(args.exe,env,flags+placement,jobs,header,Path(tmp),on_start=attach)
                    elif cfg.startswith(('batch','group','draft')):
                        split=cfg.startswith('group')
                        flags=['--group-prefixes',args.group_cost] if split else []
                        if cfg in DRAFTS:
                            flags+=['--batch-draft']
                        if args.direct_answer:
                            flags+=['--direct-answer']
                        if not split and args.batch_pool:
                            flags+=['--batch-pool',args.batch_pool]
                        result=process(args.exe,env,flags+placement,jobs,header,int(cfg[5:]),Path(tmp),log,on_start=attach,
                                       check_ids=input_ids[kind] if args.verify_inputs and not rep else None)
                        lines=log.read_text(errors='replace')
                        if args.batch_pool and not split:
                            pool=pool_counters(lines)
                            require(pool['pool_rows'] is not None,'missing pool counters')
                        actual_width=int(re.search(r'\[Perigee batch\] requests=\d+ parallel=(\d+)',lines)[1])
                        if split:
                            m=re.search(r'\[Perigee groups\] prefix_groups=(\d+) group_saved_tokens=(\d+)',lines)
                            require(m is not None,'no prefix statistics')
                            groups,saved=map(int,m.groups())
                            require(1<=groups<=len(jobs) and (saved>0)==(groups>1),'invalid group savings')
                    elif cfg in carnelian.BATCH:
                        result=carnelian.run_batch(args.carnelian,cfg,log,input_ids[kind],jobs,decoder,EOG,args.car_chunk,on_start=attach,
                                                   context=args.car_context)
                    elif cfg.startswith('lib'):
                        result=llama_native.run(args.control,cfg,log,input_ids[kind],jobs,decoder=decoder,on_start=attach)
                    else:
                        backend='rocm-10.0' if cfg.startswith('rocm') else 'vulkan'
                        width=int(re.search(r'\d+',cfg)[0])
                        result=external(backend,jobs,input_ids[kind],width,log,decoder,args.cache_prompt,args.swa_full,on_start=attach)
                rows,wall,queue,shared,steps=result
                data=queue_results(jobs,rows,queue)
                budget=[r['prompt'] for r in data]
                require(counts.setdefault(kind,budget)==budget,'different prompt token counts')
                total=sum(r['output'] for r in data)
                ok=sum(r['grade'] in ('exact','fixed') for r in data)
                other=sum(r['other_ticket'] for r in data)
                key=dict(round=rep+1,case=kind,config=cfg)
                for item in data:
                    append(args.output/'items.csv',dict(**key,**item))
                summary=dict(**key,**peaks,jobs=len(jobs),passed=ok,other_ticket=other,shared=shared,steps=steps,
                    groups=groups,saved=saved,active_width=actual_width,**pool,
                    total_input=sum(budget),output=total,wall_ms=round(wall,3),queue_ms=round(queue,3),
                    first_ms=min(r['elapsed_ms'] for r in data),
                    median_ms=round(statistics.median(r['elapsed_ms'] for r in data),3),
                    output_per_s=round(total*1000/queue,3),passed_per_minute=round(ok*60000/queue,3))
                append(args.output/'batches.csv',summary)
                print(f'{tag} {ok}/{len(jobs)} crossed={other} wall={wall/1000:.3f}s queue={queue/1000:.3f}s '
                      f'output={total} {total*1000/queue:.2f} t/s',flush=True)


if __name__=='__main__':
    main()
