"""Grade page-local ingestion, global answers and incremental cache rebuilds.

Use the same token streams as perigee_context.py, including a changed
release code. Only the document is segmented. Re-read the last 64 prompt
tokens and decode with normal global attention. Inputs are synthetic.
"""
import argparse
import json
from pathlib import Path
import time

import fetch
from perigee_context import KEYS, RESERVE, edit_examples, inventory, trial
from perigee_duel import ENGINE, MuseDecoder, SEED, append, digest
from perigee_native import require
import prompts


TAIL=64


def ingest(engine,prefix,section,fresh):
    q=dict(cmd='sections',ids=prefix,section_tokens=section,fresh=fresh,progress=True)
    t=time.perf_counter_ns()
    engine.proc.stdin.write(json.dumps(q,separators=(',',':'))+'\n')
    engine.proc.stdin.flush()
    mark=0
    while True:
        line=engine.proc.stdout.readline()
        if not line:
            raise RuntimeError('native section benchmark ended unexpectedly')
        row=json.loads(line)
        if row.get('event')!='reading':
            break
        n=row['done']-row['kept']
        if n>=mark+32768 or row['done']==row['total']:
            print(f"processed {n:,} of {len(prefix)-row['kept']:,} new tokens, "
                  f"{row['seconds']:.2f} s",flush=True)
            mark=n
    wall=(time.perf_counter_ns()-t)/1e6
    require(row['read']+row['kept']==len(prefix) and 0<=row['moved']<=row['kept']
            and 0<=row['replay']<row['count']*512 and row['bytes']>0 and
            row['ms']>0 and row['save_ms']>0 and row['ms']+row['save_ms']<=wall+1
            and (not fresh or not row['kept']),'invalid section result')
    return dict(**row,client_ms=wall)


def series(encode,decoder,cases,positions,full,check):
    yield 'cold','B',cases['B'],KEYS['B'],True
    yield 'unchanged','B',cases['B'],KEYS['B'],False
    yield 'begin','A',cases['A'],KEYS['A'],None
    yield 'end','C',cases['C'],KEYS['C'],None
    tail,key=edit_examples(encode,decoder,cases,positions)
    if full:
        yield tail[0],tail[1],tail[2],tail[3],False
        yield 'undo_tail','B',cases['B'],KEYS['B'],False
    yield key[0],key[1],key[2],key[3],False
    if check:
        yield 'rebuilt_key',key[1],key[2],key[3],True
    if full:
        # A real length change shifts all following positions.
        offset=positions[0]+183
        extra=encode('\nDispatch 800017 | depot 597 | 87 markers | sorted | bay 54\n',False,False)
        inserted=key[2][:offset]+extra+key[2][offset:]
        yield 'insert','B',inserted,key[3],False
        if check:
            yield 'rebuilt_insert','B',inserted,key[3],True
        yield 'delete','B',key[2],key[3],False
    yield 'undo_key','B',cases['B'],KEYS['B'],False


def measure(args,engine,decoder,size,index):
    cases,positions=inventory(engine.encode,decoder,size)
    hashes={}
    passed=True
    for name,zone,ids,expected,fresh in series(engine.encode,decoder,cases,positions,args.insert,args.rebuild):
        key=dict(length=size,round=index,event=name)
        require(len(ids)+RESERVE<=args.context,'insufficient output space')
        stable=ids[:-TAIL]
        prefix=prompts.fingerprint(stable)
        wall=time.perf_counter_ns()
        build=save=0
        if fresh is not None:
            info=ingest(engine,stable,args.section,fresh)
            build=info['ms']
            save=info['save_ms']
            if name=='unchanged':
                require(info['read']==0,'unchanged prefix was rebuilt')
            if name not in ('cold','unchanged'):
                require(info['read']>0,'document change was ignored')
            if prefix in hashes:
                require(hashes[prefix]==info['checksum'],f'{name} section cache differs from fresh build')
            hashes[prefix]=info['checksum']
            append(args.output/'sections.csv',dict(**key,fresh=int(fresh),prefix_sha256=prefix,**info))
            print(f"{name} {info['count']} sections, {info['kept']:,} reused ({info['moved']:,} moved), "
                  f"{info['read']:,} new, {info['replay']:,} overlap, "
                  f"{build/1000:.3f} s + {save/1000:.3f} s to capture",flush=True)
        else:
            require(prefix in hashes,'question prefix changed')
        r=engine.reply(ids,True)
        client_ms=(time.perf_counter_ns()-wall)/1e6
        tokens=r['tokens']
        require(r['read']+r['kept']==len(ids) and
                ((fresh is None and 0<r['read']<=TAIL) or r['read']==TAIL),'question reuse mismatch')
        visible=decoder.answer(tokens)
        exact=bool(r['eog'] and visible is not None and visible.removesuffix('\n')==expected)
        passed&=exact
        latency=build+r['ttft_ms']
        append(args.output/'section_answers.csv',dict(**key,zone=zone,expected=expected,prompt=len(ids),
            input_sha256=prompts.fingerprint(ids),prefix_sha256=prefix,output=len(tokens),
            tokens_sha256=prompts.fingerprint(tokens),read=r['read'],kept=r['kept'],
            eos=int(r['eog']),exact=int(exact),ttft_ms=latency,question_ms=r['ttft_ms'],
            answer_ms=r['wall_ms'],save_ms=save,client_ms=client_ms))
        print(f"{name} {zone} exact={exact} TTFT {latency/1000:.3f} s "
              f"client including capture {client_ms/1000:.3f} s",flush=True)
    return passed


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--current',type=Path,default=ENGINE/'bin/perigee_trial.exe')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--section',type=int,default=8192)
    parser.add_argument('--lengths',type=int,nargs='+',default=[30720])
    parser.add_argument('--cache',choices=['fp16','q4','q6','q8'],default='fp16')
    parser.add_argument('--host-embeddings',action='store_true')
    parser.add_argument('--context',type=int,default=32768)
    parser.add_argument('--rounds',type=int,default=1)
    parser.add_argument('--rebuild',action='store_true',help='Compare modified caches with cold rebuilds')
    parser.add_argument('--insert',action='store_true',help='Also edit the tail and insert and delete a row')
    args=parser.parse_args()
    if not (8192<=min(args.lengths) and max(args.lengths)+RESERVE+64*args.insert<=args.context and
            len(set(args.lengths))==len(args.lengths) and args.rounds>=1 and
            4096<=args.section<=65536 and not args.section%512):
        parser.error('check document length, available context, rounds and section size')
    args.output.mkdir(parents=True)
    meta=dict(**vars(args),sha256=digest(args.current),seed=SEED,tail=TAIL)
    (args.output/'settings.json').write_text(json.dumps(meta,default=str,indent=2),encoding='utf-8')
    decoder=MuseDecoder(fetch.ROOT/fetch.MODEL)
    passed=True
    with trial(args,args.cache,args.context,True) as engine:
        for i in range(1,args.rounds+1):
            for size in args.lengths:
                passed&=measure(args,engine,decoder,size,i)
    if not passed:
        raise SystemExit('One or more answers failed the exact match test')


if __name__=='__main__':
    main()
