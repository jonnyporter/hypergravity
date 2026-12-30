"""Measure document reuse across fresh CLI processes, including weight load.

Read two questions against a synthetic dispatch log. Change the stored
fact between calls. Check the content and file lifetime of every hit.
Explicit snapshots live only inside a temporary directory.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from perigee_duel import ENGINE, DATE, append, digest
from perigee_native import command, require
from perigee_switch import questions
import runtime


def tasks(count):
    pairs=questions('north',count)
    (first,a),(second,b)=pairs
    doc,qa=first.rsplit('\n\n',1)
    other,qb=second.rsplit('\n\n',1)
    if doc!=other or doc.count(b)!=1 or qa==qb or not qa.startswith('Which release'):
        raise ValueError('Unexpected document layout')
    replacement='orange-6238-fern'
    edited=doc.replace(b,replacement)
    return dict(cold=(doc,qa,a,None),build=(doc,qa,a,'built'),retry=(doc,qa,a,'hit'),
                ask=(doc,qb,b,'hit'),edit=(edited,qb,replacement,'built'),
                recheck=(edited,qb,replacement,'hit'),cold_edit=(edited,qb,replacement,None))


def sample(exe, env, root, name, doc, question, expected, cache):
    path=root/'ledger.txt'
    slot=root/'doc-log.pkv'
    data=doc.encode('utf-8')
    if not path.exists() or path.read_bytes()!=data:
        path.write_bytes(data)
    args=command(exe,'--document',path,'--prompt',question,'--date',DATE,'--max-tokens',768,
                 '--answer-only','--effort','low')
    prev=slot.stat().st_mtime_ns if slot.exists() else None
    if cache:
        args+=['--cache-dir',str(root),'--document-cache','log']
    plan=json.loads(subprocess.check_output(args+['--plan'],env=env,timeout=30))
    require(plan['fits_requested_output'],'insufficient context')
    start=time.perf_counter_ns()
    result=subprocess.run(args,env=env,capture_output=True,timeout=300)
    wall=(time.perf_counter_ns()-start)/1e6
    log=result.stderr.decode('utf-8',errors='replace')
    require(result.returncode==0, f'{name} exited with {result.returncode}. {log[-400:]}')
    match=re.search(r'\[Perigee document\] (\w+) kept=(\d+) read=(\d+) '
                    r'load_ms=([\d.]+) read_ms=([\d.]+) save_ms=([\d.]+)',log)
    stats=re.search(r'\[Perigee-HIP\] prompt=(\d+) \([^)]*\) \| gen=(\d+)',log)
    require(stats and int(stats[1])==plan['input_tokens'] and bool(match)==bool(cache), 'invalid counts')
    kept=load_ms=read_ms=save_ms=size=0
    if cache:
        kept,read=int(match[2]),int(match[3])
        load_ms,read_ms,save_ms=map(float,match.groups()[3:])
        size=slot.stat().st_size
        require(match[1]==cache and kept+read==plan['document_cache_tokens'] and
                size==plan['document_cache_bytes'], 'document mismatch')
        if cache=='hit':
            require(read==0 and kept>0 and slot.stat().st_mtime_ns==prev and save_ms==0,'rewrote cached document')
        else:
            require(read>0 and save_ms>0,'missing snapshot')
    answer=result.stdout.decode('utf-8').strip()
    return dict(operation=name,prompt=plan['input_tokens'],output=int(stats[2]),kept=kept,
                read=plan['input_tokens']-kept,bytes=size,wall_ms=round(wall,3),load_ms=load_ms,
                document_ms=read_ms,save_ms=save_ms,expected=expected,answer=answer[:80],
                grade='exact' if answer==expected else 'wrong')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exe',type=Path,default=ENGINE/'bin/perigee.exe')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--sizes',type=int,nargs='+',default=(320,1050))
    p.add_argument('--rounds',type=int,default=2)
    args=p.parse_args()
    if args.rounds<1 or not 16<=min(args.sizes)<=max(args.sizes)<=1100:
        p.error('need positive rounds and 16 to 1100 records')
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'settings.json').write_text(json.dumps(dict(**vars(args),date=DATE,temperature=0,
        effort='low',sha256=digest(args.exe)),indent=2,default=str),encoding='utf-8')
    env=runtime.environment('rocm-10.0')
    for rep in range(args.rounds):
        for count in args.sizes:
            items=tasks(count)
            order=list(items)
            if rep%2:
                order=order[1:]+order[:1]
            with tempfile.TemporaryDirectory() as root:
                for key in order:
                    row=sample(args.exe,env,Path(root),key,*items[key])
                    append(args.output/'documents.csv',dict(round=rep+1,records=count,**row))
                    print(rep+1,count,key,row['prompt'],row['grade'],row['wall_ms'],flush=True)


if __name__=='__main__':
    main()
