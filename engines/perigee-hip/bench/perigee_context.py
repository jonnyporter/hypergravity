"""Perigee prediction quality, retrieval and exact-retry benchmarks.

Uses an offline trial build. The inventory is synthetic, including the keys.
Optional --persist stores the synthetic question's cache under --output.
Use --resume with that directory to time loading it in a fresh process.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import csv
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import time

import fetch
import gpu
import prompts
import runtime
from perigee_duel import ENGINE, MIB, MuseDecoder, SEED, Trial, append, digest

KEYS = {'A': 'copper-4267-birch', 'B': 'indigo-8159-pine', 'C': 'silver-3724-elm'}
UPDATED = 'indigo-6248-pine'
RESERVE = 1024


def records(start, stop):
    """Distinct ASCII rows, deterministic across Python installations."""
    goods = ('washers', 'paper', 'screws', 'markers', 'gloves', 'labels', 'tape', 'pencils')
    states = ('arrived', 'sorted', 'pending', 'released', 'in transit')
    return ''.join(f'Dispatch {i:06d} | depot {i*47%283:03d} | {1+i*103%761} '
                   f'{goods[i%8]} | {states[i%5]} | bay {i*311%71:02d}\n'
                   for i in range(start, stop))


def inventory(encode, decoder, size):
    """Three single-key questions that share a long prefix but require different answers."""
    def raw(text):
        return encode(text, False, False)

    tails = {}
    for zone in KEYS:
        text = ('Read this dispatch log. There are three inventory notes in the log.\n'
                '{ledger}\n'
                f'Which release code does the inventory note for zone {zone} specify? '
                'Return only the release code for that zone, without extra text.')
        encoded = encode(text, True, True)
        header, question = b''.join(decoder.pieces[i] for i in encoded).decode().split('{ledger}')
        head = prompts.start_tokens(encode(header, False, True))
        tails[zone] = encode(question, False, True)
    if len(set(map(len, tails.values()))) != 1:
        raise ValueError('Inventory questions must occupy the same number of tokens')
    notes = [raw(f'\n\nInventory note for zone {zone}. The release code is {code}.\n\n')
             for zone, code in KEYS.items()]
    remaining = size-len(head)-sum(map(len, notes))-len(tails['A'])
    if remaining < 500:
        raise ValueError('Inventory needs at least 500 filler tokens')
    filler, start = [], 0
    while len(filler) < remaining:
        end = start + min(4096, max(64,(remaining-len(filler))//22))
        filler.extend(raw(records(start,end)))
        start = end
    prefix, last = head.copy(), 0
    positions = []
    for k, note in zip((1,5,9), notes, strict=True):
        at = k*remaining//10
        prefix.extend(filler[last:at])
        positions.append(len(prefix))
        prefix.extend(note)
        last = at
    prefix.extend(filler[last:remaining])
    cases = {key: prefix+tail for key, tail in tails.items()}
    for ids in cases.values():
        if len(ids) != size or ids[0] != 200000 or ids.count(200000) != 1:
            raise ValueError('Invalid inventory shape')
    return cases, positions


def edit_examples(encode, decoder, cases, positions):
    """Change a depot record near the end and the answer in the middle.

    Preserve the exact input length and check that each change is unique.
    """
    size = len(cases['B'])
    changed = cases['B'].copy()
    for i in range(size-990,size-855):
        old = decoder.pieces[changed[i]]
        if len(old)==3 and old.isdigit():
            new = f"{(int(old)+1) % 1000:03d}"
            replacement = encode(new,False,False)
            if len(replacement)==1 and replacement[0]!=changed[i]:
                changed[i] = replacement[0]
                break
    else:
        raise ValueError('No fixed-width number in tail test region')

    def note(code):
        return encode(f'\n\nInventory note for zone B. The release code is {code}.\n\n',False,False)

    at = positions[1]
    before = note(KEYS['B'])
    after = note(UPDATED)
    if len(before)!=len(after) or before==after or cases['B'][at:at+len(before)]!=before:
        raise ValueError('Updated note must keep its token count')
    modified = cases['B'].copy()
    modified[at:at+len(before)] = after
    first = at + next(j for j,(x,y) in enumerate(zip(before,after,strict=True)) if x!=y)
    return [('tail_edit','B',changed,KEYS['B'],i), ('change_key','B',modified,UPDATED,first)]


def snapshot(engine, output, cmd, size, rep):
    start = time.perf_counter()
    info = engine.exchange(dict(cmd=cmd, length=size))
    elapsed = 1e3*(time.perf_counter()-start)
    if info['kept'] < size or info['bytes'] <= 0 or info['ms'] < 0:
        raise ValueError('Invalid snapshot state')
    append(output/'snapshots.csv',dict(prompt=size,repeat=rep+1,operation=cmd,
           tokens=info['kept'],bytes=info['bytes'],engine_ms=info['ms'],client_ms=elapsed))
    print(f"{cmd} {info['bytes']/MIB:,.1f} MiB in {info['ms']:.1f} ms",flush=True)
    return info


class StreamTrial(Trial):
    def encode(self, text, chat, special):
        r = self.exchange(dict(cmd='encode', text=text, chat=chat, special=special))
        if not r['roundtrip']:
            raise RuntimeError('Tokenizer roundtrip failed')
        return r['ids']

    def reply(self, ids, reuse):
        self.read_end = None
        q = dict(ids=ids, limit=RESERVE, temperature=0, seed=SEED, reuse=reuse,
                 checkpoint=True, progress=True, draft=15, tree=True, hybrid=True)
        self.proc.stdin.write(json.dumps(q,separators=(',',':'))+'\n')
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(f'Trial ended with status {self.proc.poll()}')
            r = json.loads(line)
            if r.get('event') != 'reading':
                return r
            if r['done']==len(ids):
                self.read_end=time.perf_counter()
            if r['done'] % 32768 == 0 or r['done'] == len(ids):
                print(f"  Prefill {r['done']:,} / {len(ids):,}, {r['seconds']:.2f}s",flush=True)


@contextmanager
def trial(args, mode, context, draft, *, extra=(), monitor=None):
    weights = fetch.ROOT/('dflash-'+fetch.MODEL) if draft else 'none'
    command = [args.current, fetch.ROOT/fetch.MODEL, weights, str(context)]
    if mode != 'fp16':
        command.append(mode)
    command.extend(extra)
    chunk=getattr(args,'prefill_chunk',None)
    if chunk:
        command.append(f'chunk={chunk}')
    if args.host_embeddings:
        command.append('host-embeddings')
    if getattr(args,'persist',False) or getattr(args,'resume',None):
        command.append(f'checkpoint-dir={(args.resume or args.output).resolve()}')
    guard=gpu.yield_when_busy(monitor,getattr(args,"yield_mib",0),**gpu.pressure_limits(args))
    with (args.output/f'{mode}.log').open('ab') as log, guard as attach:
        p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=log, text=True, encoding='utf-8', env=runtime.environment('rocm-10.0'),
                             creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            if attach:
                attach(p)
            ready = json.loads(p.stdout.readline())
            print(mode,ready,flush=True)
            if '7900 XTX' not in ready['gpu']:
                raise ValueError('Unexpected GPU')
            engine=StreamTrial(p,mode)
            engine.ready=ready
            yield engine
        finally:
            p.stdin.close()
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            p.stdout.close()
            if p.returncode and sys.exc_info()[0] is None:
                raise RuntimeError(f'Trial failed. See {args.output}/{mode}.log')


def compare_predictions(labels, result, baseline, *, ignore=255):
    top, nll = result['top1'], result['nll']
    ref_top, ref_nll = baseline['top1'], baseline['nll']
    if {len(x) for x in (top,nll,ref_top,ref_nll)} != {len(labels)}:
        raise ValueError('Incomplete next-token scores')
    if any(not math.isfinite(v) or v<0 for v in nll+ref_nll):
        raise ValueError('Invalid next-token loss')
    if any(not 0 <= i < 202048 for i in top+ref_top):
        raise ValueError('Invalid highest-probability token')
    # Condition on a 256-token prefix. Entry 255 scores the 257th token.
    if not 0 <= ignore < len(labels):
        raise ValueError('No scored labels beyond the prefix')
    mean = statistics.fmean
    loss = mean(nll[ignore:])
    agreement = mean(a==b for a,b in zip(top[ignore:],ref_top[ignore:],strict=True))
    accuracy = mean(a==b for a,b in zip(top[ignore:],labels[ignore:],strict=True))
    difference = [a-b for a,b in zip(nll[ignore:],ref_nll[ignore:],strict=True)]
    return dict(scored=len(labels)-ignore, mean_nll=loss, perplexity=math.exp(loss),
                mean_abs_nll_error=mean(map(abs,difference)),
                rms_nll_error=math.sqrt(mean(d*d for d in difference)),
                relative_ppl=math.exp(loss-mean(ref_nll[ignore:])),
                top1_agreement=agreement, next_token_accuracy=accuracy)


def validation_texts():
    """Separate material from the two 8k excerpts used for kernel tuning."""
    import html.entities
    import sysconfig
    lib = Path(sysconfig.get_path('stdlib'))
    http = (lib/'http'/'server.py').read_text(encoding='utf-8')
    docs = prompts.corpus()[1]
    entities = ''.join(f'{key}\t{value}\n' for key,value in sorted(html.entities.html5.items()))
    return {'http':http, 'more_docs':docs[len(docs)//2:], 'entities':entities, 'dispatch':records(8000,8600)}


def unseen_source():
    """Fixed standard-library files outside the shorter quality streams."""
    import sysconfig
    lib = Path(sysconfig.get_path('stdlib'))
    modules = ('argparse', 'ast', 'calendar', 'configparser', 'csv', 'dataclasses',
               'decimal', 'enum', 'fractions', 'functools', 'inspect', 'ipaddress',
               'logging/__init__', 'pickle', 'shutil', 'statistics', 'tarfile',
               'typing', 'unittest/case', 'urllib/parse', 'zipfile')
    return '\n\n'.join((lib / (module+'.py')).read_text(encoding='utf-8') for module in modules)


def depth_scores(ids, result, reference):
    # A loss at index j predicts token j+2, counting the BOS as token 1.
    for start,end in [(256,len(ids)),(256,32768),(32768,65536),(65536,98304),(98304,len(ids))]:
        def segment(scores):
            return {k: scores[k][start-1:end-1] for k in ('top1','nll')}
        row = compare_predictions(ids[start:end],segment(result),segment(reference),ignore=0)
        yield dict(first=start+1,last=end,**row)


def long_quality(args):
    size = 130048
    for mode in ('fp16','q8','q6','q4'):
        with trial(args,mode,131072,False) as engine:
            if mode=='fp16':
                ids = prompts.start_tokens(engine.encode(unseen_source(),False,False))[:size]
                if len(ids)!=size:
                    raise ValueError('Not enough standard-library source')
                fingerprint = prompts.fingerprint(ids)
            result = engine.exchange(dict(cmd='score',ids=ids))
            if any(len(result[k])!=size-1 for k in ('top1','nll')):
                raise ValueError('Incomplete long-context scores')
            if mode=='fp16':
                reference = result
            for row in depth_scores(ids,result,reference):
                append(args.output/'depth.csv',dict(cache=mode,input_sha256=fingerprint,**row))
                print(mode,row,flush=True)


def quality(args):
    # These are *inputs* from the head-to-head benchmark. Score the stored
    # continuation under the full vocabulary, without free generation.
    data = json.loads(args.inputs.read_text(encoding='utf-8'))
    cases = ['code8k','prose30k']
    ref = {}
    for mode in ('fp16','q8','q6','q4'):
        with trial(args,mode,32768,False) as engine:
            if mode=='fp16' and args.extended:
                for name, text in validation_texts().items():
                    data[name] = prompts.start_tokens(engine.encode(text,False,False))
                    cases.append(name)
            for case in cases:
                ids = data[case][:8192]
                if len(ids)!=8192 or ids[0]!=200000:
                    raise ValueError('Need 8,192 tokens including BOS')
                result = engine.exchange(dict(cmd='score',ids=ids))
                ref.setdefault(case,result)
                row = compare_predictions(ids[1:],result,ref[case])
                append(args.output/'quality.csv',dict(cache=mode,source=case,
                       input_sha256=prompts.fingerprint(ids),**row))
                print(case,row,flush=True)


def memory_changes(samples,pid,start,read_end,finish):
    """Retain adapter peaks and large residency shifts without recording PIDs."""
    last=None
    peak=None
    for at,row in samples:
        if not start<=at<=finish:
            continue
        phase='reading' if read_end and at<=read_end else 'generation'
        def mib(field):
            return sum(v for k,v in row[field].items() if gpu.process_id(k)==pid)/MIB
        point=dict(elapsed_ms=round((at-start)*1000,3),phase=phase,
                   dedicated_mib=mib('local'),shared_mib=mib('shared'),
                   adapter_mib=sum(row['adapter'].values())/MIB)
        if last is None or last['phase']!=phase or at-since>=60 or any(
                abs(point[k]-last[k])>=64 for k in ('dedicated_mib','shared_mib')):
            if last and peak!=last and peak!=prev:
                yield peak
            if last and prev!=last:
                yield prev
            yield point
            since=at
            last=peak=point
        if point['adapter_mib']>peak['adapter_mib']:
            peak=point
        prev=point
    if last:
        if peak!=last and peak!=prev:
            yield peak
        if prev!=last:
            yield prev


def validate_checkpoint(folder, size, cache, ids):
    """Require a completed first read and the exact same synthetic question."""
    if not (folder/'trial.pkv').is_file():
        raise ValueError('No trial.pkv in resume directory')
    with (folder/'retrieval.csv').open(encoding='utf-8',newline='') as f:
        rows = [r for r in csv.DictReader(f) if r['question']=='end']
    if len(rows)!=1 or int(rows[0]['prompt'])!=size or rows[0]['cache']!=cache or (
            rows[0]['input_sha256']!=prompts.fingerprint(ids)):
        raise ValueError('The saved input or KV format changed')


def retrieval(args, monitor):
    decoder = MuseDecoder(fetch.ROOT/fetch.MODEL)
    good = True
    with trial(args,args.cache,args.context,True,monitor=monitor) as engine:
        for size in args.lengths:
            print(f'Constructing {size:,} input tokens',flush=True)
            cases,positions = inventory(engine.encode,decoder,size)
            print('Release key positions',positions,flush=True)
            if args.resume:
                validate_checkpoint(args.resume,size,args.cache,cases['C'])
            for rep in range(args.repeat):
                engine.exchange(dict(cmd='reset'))
                first_hash = None
                questions = [(tag,z,cases[z],KEYS[z],None)
                             for tag,z in (('cold','B'),('retry','B'),('begin','A'),('end','C'))]
                if args.resume:
                    info = snapshot(engine,args.output,'restore',size,rep)
                    if info['kept']!=size:
                        raise ValueError('Saved prompt length changed')
                    questions[0] = ('resumed',*questions[0][1:])
                if args.branches:
                    questions.extend(edit_examples(engine.encode,decoder,cases,positions))
                    questions.append(('restored','B',cases['B'],KEYS['B'],None))
                saved = None
                for tag,zone,ids,expected,edit_position in questions:
                    if tag=='tail_edit' and not saved:
                        saved = snapshot(engine,args.output,'save',size,rep)
                    elif tag=='restored':
                        loaded = snapshot(engine,args.output,'restore',size,rep)
                        if saved['kept']!=loaded['kept'] or saved['bytes']!=loaded['bytes']:
                            raise ValueError('Snapshot identity changed')
                    start = time.perf_counter()
                    result = engine.reply(ids,tag!='cold')
                    elapsed = 1000*(time.perf_counter()-start)
                    tokens = result['tokens']
                    read,kept = result['read'],result['kept']
                    if (kept+read != size or (tag=='cold' and kept) or (tag=='retry' and read)
                            or (tag in ('begin','end','restored','resumed') and not 0<read<100)
                            or (edit_position is not None and not 0<kept<=edit_position)):
                        raise ValueError(f'Unexpected prefix reuse for {tag}: {kept=} {read=}')
                    checksum = prompts.fingerprint(tokens)
                    if tag in ('cold','resumed'):
                        first_hash = checksum
                    visible = decoder.answer(tokens)
                    exact = bool(result['eog'] and visible is not None and
                                 visible.removesuffix('\n')==expected)
                    good &= exact and (tag!='retry' or first_hash==checksum)
                    row = dict(cache=args.cache,context=args.context,prompt=size,repeat=rep+1,
                        question=tag,zone=zone,key_position=positions['ABC'.index(zone)],
                        edit_position=edit_position,expected=expected,
                        input_sha256=prompts.fingerprint(ids),read=read,kept=kept,
                        ttft_ms=result['ttft_ms'],restore_ms=result['restore_ms'],
                        rewind_bytes=result.get('rewind_bytes',0),
                        output=len(tokens),eos=int(result['eog']),exact=int(exact),
                        same_tokens=int(first_hash==checksum) if tag=='retry' else '',
                        tokens_sha256=checksum,decode_ms=result['decode_ms'],
                        decode_tps=1000*(len(tokens)-1)/result['decode_ms'] if len(tokens)>1 else 0,
                        engine_wall_ms=result['wall_ms'],client_wall_ms=elapsed)
                    if monitor:
                        finish=start+elapsed/1000
                        m = monitor.summary(engine.proc.pid,since=start)
                        for point in memory_changes(monitor.rows,engine.proc.pid,start,engine.read_end,finish):
                            append(args.output/'residency.csv',dict(prompt=size,repeat=rep+1,
                                                                  question=tag,**point))
                        row.update(dedicated_mib=m['process_bytes']/MIB,shared_mib=m['shared_bytes']/MIB,
                                   adapter_mib=m['peak_bytes']/MIB,gpu_samples=m['samples'],
                                   other_engine_pct=gpu.contention(m)['busy_pct'])
                    append(args.output/'retrieval.csv',row)
                    print(f"{tag:6s} zone {zone} exact={exact} read={read:,} "
                          f"TTFT {row['ttft_ms']:.3f} ms, {row['decode_tps']:.2f} tokens/s, "
                          f"output {len(tokens)}, repeat match {row['same_tokens']}",flush=True)
                    if tag=='end' and args.persist:
                        saved = snapshot(engine,args.output,'persist',size,rep)
                        if saved['kept']!=size or not (args.output/'trial.pkv').is_file():
                            raise ValueError('No saved question snapshot')
    if not good:
        raise SystemExit('One or more answers did not match the expected release code')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('retrieval','quality','depth'))
    p.add_argument('--current',type=Path,default=ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--inputs',type=Path,help='perigee_duel.py inputs.json for quality mode')
    p.add_argument('--context',type=int,default=32768)
    p.add_argument('--prefill-chunk',type=int,choices=(512,1024,2048))
    p.add_argument('--cache',choices=('fp16','q8','q6','q4'),default='fp16')
    p.add_argument('--lengths',type=int,nargs='+',default=[8192,30720])
    p.add_argument('--host-embeddings',action='store_true')
    p.add_argument('--extended',action='store_true',help='Score four additional held-out streams')
    p.add_argument('--branches',action='store_true',help='Edit the body, change an answer, then restore RAM state')
    checkpoints = p.add_mutually_exclusive_group()
    checkpoints.add_argument('--persist',action='store_true',
                             help='Keep a local trial.pkv for this synthetic ledger')
    checkpoints.add_argument('--resume',type=Path,help='Load a --persist run from this directory')
    p.add_argument('--repeat',type=int,default=1)
    gpu.queue_flags(p)
    args = p.parse_args()
    gpu.queue_options(p,args)
    if (args.yield_mib or args.idle_mib or args.reserve_mib or args.stop_busy_pct) and args.mode!='retrieval':
        p.error('GPU preflights and stop thresholds are available with retrieval')
    if args.mode=='retrieval' and not (1024<=min(args.lengths) and
            max(args.lengths)+RESERVE<=args.context<=1048576 and args.repeat>0):
        p.error('Reserve 1,024 places for each answer within the context')
    if args.branches and (args.mode!='retrieval' or min(args.lengths)<8192):
        p.error('Use --branches for retrieval at 8192 tokens or more')
    if (args.persist or args.resume) and (args.mode!='retrieval' or len(args.lengths)!=1
            or (args.persist and args.repeat!=1)):
        p.error('Use one retrieval length per checkpoint and one repetition for --persist')
    if args.mode=='quality' and not args.inputs:
        p.error('Supply --inputs from the paired benchmark')
    if args.mode!='retrieval':
        args.context = 131072 if args.mode=='depth' else 32768
        args.lengths = [130048] if args.mode=='depth' else [8192]
        args.cache = ['fp16','q8','q6','q4']
    args.current = args.current.resolve(strict=True)
    args.output.mkdir(parents=True,exist_ok=False)
    settings = dict(args=vars(args),engine_sha256=digest(args.current),python=sys.version,
                    pinned_models=fetch.FILES,seed=SEED,temperature=0)
    (args.output/'settings.json').write_text(json.dumps(settings,default=str,indent=2),encoding='utf-8')
    if args.mode in ('quality','depth'):
        if args.mode=='depth':
            long_quality(args)
        else:
            quality(args)
        return
    with gpu.measurement(telemetry=args.telemetry,idle_mib=args.idle_mib,
                         idle_wait=args.idle_wait,yield_mib=args.yield_mib) as (monitor,_):
        retrieval(args,monitor)


if __name__=='__main__':
    main()
