"""Measure greedy choices with one shared, full-vocabulary FP16-cache scorer.

For every emitted token, including the first, replay the same preceding
token IDs with the target model. Report how often the decoded ID won,
and how far it trailed the best logit when it lost. This detects errors
that answer-only grading misses, including after a speculative branch.
A different matrix shape can change a nearly tied argmax. The scorer
itself is an implementation of the target, not a correctness oracle.
Only counts, grades and fingerprints leave this process.
"""
import argparse
import json
import math
from pathlib import Path
import statistics

import perigee_duel as duel


def compare(prompt, tokens, scores):
    n = len(prompt)+len(tokens)-1
    if not prompt or not tokens or any(len(scores[k])!=n for k in ('nll','gap','top1')):
        raise ValueError('Incomplete token scores')
    # Prediction 0 concerns token 1. The final input row predicts the
    # first completion token. Never include losses for the prompt itself.
    start = len(prompt)-1
    gap = scores['gap'][start:]
    loss = scores['nll'][start:]
    best = scores['top1'][start:]
    if any(not (0 <= x < math.inf) for x in (*gap,*loss)):
        raise ValueError('Invalid gap or loss')
    if any(not 0 <= i < 202048 for i in (*best,*tokens)):
        raise ValueError('Invalid output ID')
    if any(g > l+1e-6 or (t==b and g!=0) for t,b,g,l in zip(tokens,best,gap,loss,strict=True)):
        raise ValueError('Inconsistent argmax or loss')
    hits = sum(t==b for t,b in zip(tokens,best,strict=True))
    return dict(output=len(tokens),same_top1=hits,top1_agreement=hits/len(tokens),
                tied_other=sum(g==0 for g in gap)-hits,above_0_1=sum(g>.1 for g in gap),
                above_1=sum(g>1. for g in gap),mean_gap=statistics.fmean(gap),
                max_gap=max(gap),mean_nll=statistics.fmean(loss))


def positions(length, limit):
    """Evenly spaced indices, including both ends. Zero means all."""
    if length < 1 or limit < 0:
        raise ValueError('Invalid sample size')
    if not limit or length <= limit:
        return range(length)
    if limit == 1:
        return (0,)
    return tuple(round(j*(length-1)/(limit-1)) for j in range(limit))


def probability_row(response, length):
    t = response['timings']
    rows = response['completion_probabilities']
    if (response.get('truncated') or t['cache_n'] + t['prompt_n'] != length
            or t['predicted_n'] != 1 or len(rows) != 1
            or response['tokens'] != [rows[0]['id']]):
        raise ValueError('Invalid single-token verification response')
    top = rows[0]['top_logprobs']
    probs = {v['id']:v['logprob'] for v in top}
    if (len(probs) != len(top) or not 1 <= len(top) <= 16
            or any(not 0 <= i < 202048 or not -math.inf < l <= 1e-5 for i,l in probs.items())
            or probs.get(rows[0]['id']) != max(probs.values())):
        raise ValueError('Invalid probability table or non-greedy verifier')
    return rows[0]['id'], probs


def external_summary(rows):
    # A candidate outside the top 16 has an unknown gap. Count it as
    # a miss and always publish coverage alongside gap statistics.
    hits = missing = 0
    gap = []
    for chosen, best, probs in rows:
        hits += chosen == best
        if chosen in probs:
            gap.append(probs[best]-probs[chosen])
        else:
            missing += 1
    n = len(gap)+missing
    return dict(checked=n, same_top1=hits, top1_agreement=hits/n, outside_top16=missing,
                tied_other=sum(g==0 for g in gap)-hits, above_0_1=sum(g>.1 for g in gap),
                above_1=sum(g>1 for g in gap), mean_known_gap=statistics.fmean(gap) if gap else None,
                max_known_gap=max(gap,default=None))


def independent_replay(args, inputs, runs):
    import hashlib
    import struct

    with duel.launch('rocm-base', args, args.output/'external.log') as (server,_,_,ref_sha):
        cache = {}
        for config,case,tokens,grade,sha in runs:
            ids = inputs[case]
            rows = []
            prefix = hashlib.sha256()
            prev = 0
            fresh = True
            for j in positions(len(tokens), args.external):
                for token in tokens[prev:j]:
                    prefix.update(struct.pack('<I',token))
                prev = j
                key = case,prefix.digest()
                if key not in cache:
                    body = dict(prompt=ids+tokens[:j], n_predict=1, return_tokens=True,
                                cache_prompt=not fresh, id_slot=0, temperature=0, seed=duel.SEED,
                                top_k=64, top_p=.95, min_p=0, stream=False, reasoning_effort='medium',
                                n_probs=16, post_sampling_probs=False)
                    with duel.runtime.request(server.base,'/completion',body,timeout=duel.TIMEOUT) as r:
                        cache[key] = probability_row(json.load(r),len(ids)+j)
                    fresh = False
                rows.append((tokens[j], *cache[key]))
            result = external_summary(rows)
            duel.append(args.output/'external.csv',dict(config=config,case=case,grade=grade,
                input_sha256=duel.prompts.fingerprint(ids),tokens_sha256=duel.prompts.fingerprint(tokens),
                output=len(tokens),**result,exe_sha256=sha,scorer_sha256=ref_sha))
            print(f"ROCm check {config:11} {case:10} {result['same_top1']}/{len(rows)} "
                  f"outside top 16 {result['outside_top16']}",flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inputs',type=Path,required=True)
    p.add_argument('--current',type=Path,default=duel.ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--before',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--configs',nargs='+',choices=duel.CONFIGS,
                   default=['before','after-base','pure','linear','after','rocm15'])
    p.add_argument('--cases',nargs='+',choices=tuple(duel.BUDGET),
                   default=['code','prose','edit','client'])
    p.add_argument('--external', type=int, nargs='?', const=0, metavar='LIMIT',
                   help='Also evaluate each token with llama.cpp ROCm, optionally cap samples per answer')
    args = p.parse_args()
    if args.external is not None and args.external < 0:
        p.error('Expected a nonnegative sample count')
    if len(set(args.configs)) != len(args.configs) or len(set(args.cases)) != len(args.cases):
        p.error('Expected distinct engines and tasks')
    inputs = json.loads(args.inputs.read_text(encoding='utf-8'))
    inputs=duel.include_rates(inputs,args.cases)
    duel.validate_cases(inputs,args.cases)
    args.output.mkdir(parents=True,exist_ok=False)
    decoder = duel.MuseDecoder(duel.fetch.ROOT/duel.fetch.MODEL)
    (args.output/'settings.json').write_text(json.dumps(dict(**vars(args),context=duel.CONTEXT,
        seed=duel.SEED,temperature=0,cache='FP16',cutoff=.25),default=str,indent=2),encoding='utf-8')

    runs = []
    for config in args.configs:
        with duel.launch(config,args,args.output/(config+'.log')) as (run,_,_,sha):
            run(inputs['code'],128)
            for case in args.cases:
                ids = inputs[case]
                out = run(ids,duel.BUDGET[case])
                if (out.cached or out.read!=len(ids) or not 1<len(out.tokens)<=duel.BUDGET[case]
                        or out.eos!=(out.tokens[-1] in duel.EOG)
                        or not out.eos and len(out.tokens)!=duel.BUDGET[case]):
                    raise ValueError('Unexpected prompt count, limit or end marker')
                grade = duel.grade(case,decoder.answer(out.tokens) if out.eos else None)
                runs.append((config,case,out.tokens,grade,sha))
                print(f'generated {config} {case} {len(out.tokens)} {grade}',flush=True)

    with duel.launch('after-base',args,args.output/'score.log') as (trial,_,_,scorer_sha):
        cache = {}
        for config,case,tokens,grade,sha in runs:
            ids = inputs[case]
            key = duel.prompts.fingerprint(ids),duel.prompts.fingerprint(tokens)
            if key not in cache:
                scores = trial.exchange(dict(cmd='score',ids=ids+tokens,gap=True))
                cache[key] = compare(ids,tokens,scores)
            result = cache[key]
            duel.append(args.output/'fidelity.csv',dict(config=config,case=case,grade=grade,
                input_sha256=key[0],tokens_sha256=key[1],**result,exe_sha256=sha,scorer_sha256=scorer_sha))
            print(f"{config:11} {case:10} {result['same_top1']}/{len(tokens)} "
                  f"max gap {result['max_gap']:.4f}",flush=True)

    if args.external is not None:
        independent_replay(args,inputs,runs)


if __name__ == '__main__':
    main()
