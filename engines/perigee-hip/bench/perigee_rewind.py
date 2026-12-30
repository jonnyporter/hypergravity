"""Exercise cancellation and deep edits in one local session.

Recycle saved input IDs from perigee_duel.py. The first differing token
is forced to a different valid, non-special ID. Model output is assessed
only for consistency with a fresh run, never for task quality here.
"""

import argparse
import json
from pathlib import Path
import time

import perigee_duel as duel


def edit(ids, where):
    if not 0 < where < len(ids):
        raise ValueError('Edit outside the prompt')
    result = ids.copy()
    result[where] = 621 if ids[where] == 629 else 629
    return result


def exercise(run, config, ids):
    size = len(ids)
    cutoff = size // 2 // 512 * 512
    # Cancel halfway through a chunk-aligned request and ask again.
    # We then edit twice on the same branch followed by a longer rollback.
    variants = {'resume': ids}
    for name, pos in [('middle', cutoff+173), ('late', size-897), ('earlier', size//3)]:
        variants[name] = edit(list(variants.values())[-1], pos)

    def request(label, prompt, *, reuse, cancel=0, ref=None):
        q = dict(ids=prompt, limit=96, reuse=reuse, checkpoint=True,
                 seed=duel.SEED, temperature=.8, draft=10 if config=='before' else 15,
                 cutoff=.25, hybrid=True, tree=True, cancel_after=cancel)
        start = time.perf_counter_ns()
        r = run.exchange(q)
        elapsed = (time.perf_counter_ns() - start)/1e6
        tokens, kept = r['tokens'], r['kept']
        if cancel:
            # The old engine reported the requested length on interruption.
            # Use the actual committed position for this operation.
            if not r['stopped'] or tokens or r['live'] != cancel or kept:
                raise ValueError('Expected a clean interruption at the chunk boundary')
            read = r['live']
        else:
            read = r['read']
            if (r['stopped'] or (not reuse and kept) or kept+read != size or min(kept,read)<0
                    or not 0 < len(tokens) <= q['limit'] or r['eog'] != (tokens[-1] in duel.EOG)
                    or not r['eog'] and len(tokens) != q['limit']):
                raise ValueError(f'Malformed completion in {label}')
        if not (0 < r['ttft_ms'] <= r['wall_ms'] and elapsed > 0):
            raise ValueError('Invalid time measurement')
        return tokens, dict(config=config, input=size, operation=label,
            input_sha256=duel.prompts.fingerprint(prompt), kept=kept, read=read,
            output=len(tokens), tokens_sha256=duel.prompts.fingerprint(tokens),
            same_as_reuse=int(ref==tokens) if ref is not None else '',
            ttft_ms=r['ttft_ms'], engine_ms=r['wall_ms'], client_ms=round(elapsed,3),
            restore_ms=r['restore_ms'], rewind_bytes=r.get('rewind_bytes',0))

    run.exchange(dict(cmd='reset'))
    yield request('cancel', ids, reuse=False, cancel=cutoff)[1]
    seen = {}
    for name, prompt in variants.items():
        seen[name], row = request(name, prompt, reuse=True)
        yield row
    for name, prompt in variants.items():
        run.exchange(dict(cmd='reset'))
        yield request('cold_'+name, prompt, reuse=False, ref=seen[name])[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inputs',type=Path,required=True)
    p.add_argument('--current',type=Path,default=duel.ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--before',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--cases',nargs='+',choices=('code8k','prose30k'),default=['code8k'])
    p.add_argument('--configs',nargs='+',choices=('before','after','disabled'),
                   default=['before','after','disabled'])
    p.add_argument('--rounds',type=int,default=2)
    args = p.parse_args()
    if args.rounds < 1 or len(set(args.configs))!=len(args.configs):
        p.error('Use positive counts and distinct configs')
    inputs = json.loads(args.inputs.read_text(encoding='utf-8'))
    duel.validate_cases(inputs,args.cases)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'settings.json').write_text(json.dumps(vars(args),default=str,indent=2),encoding='utf-8')
    problems = 0
    for r in range(1,args.rounds+1):
        for name in (args.configs if r%2 else list(reversed(args.configs))):
            options = ('rewind=0',) if name=='disabled' else ()
            with duel.launch(name,args,args.output/f'{r:02}-{name}.log',trial_options=options) as (run,_,_,sha):
                run(inputs['code'],128)
                for case in args.cases:
                    for row in exercise(run,name,inputs[case]):
                        row.update(round=r,case=case,exe_sha256=sha)
                        duel.append(args.output/'samples.csv',row)
                        print(f"{r} {name:8} {case:9} {row['operation']:15} "
                              f"{row['ttft_ms']:9.2f} ms  kept={row['kept']:6}  "
                              f"same={row['same_as_reuse']}",flush=True)
                        if name=='after' and row['same_as_reuse']==0:
                            problems += 1
    if problems:
        raise SystemExit(f'{problems} cached completions diverged from cold baseline')


if __name__ == '__main__':
    main()
