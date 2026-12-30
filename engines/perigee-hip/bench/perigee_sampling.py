"""Compare the default CDF sampler with independent and coupled Gumbel proposals.

The target samples by ID in both Gumbel modes. Only the drafting policy
changes between them. Generated token IDs are hashed and discarded.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import time

import fetch
import gpu
import perigee_duel as duel
from perigee_native import require
from prompts import fingerprint


PROMPTS = [
    [
        "code",
        "Create a Python script to stream a TSV file of (id,longitude,latitude) and output the 15 nearest cities to a fixed point using the haversine formula."
    ],
    [
        "write",
        "Write a short first-person narrative about the afternoon a professional clockmaker found an anonymous thank-you note. Include dialogue."
    ],
    [
        "data",
        "Refactor this class to rename the field height to depth. Output just the source file without any fences.\nclass Box:\n    def __init__(self, height):\n        self.height = height\n\n    def scaled_1(self, ratio):\n        return self.height * ratio * 1\n\n    def scaled_2(self, ratio):\n        return self.height * ratio * 2\n\n    def scaled_3(self, ratio):\n        return self.height * ratio * 3\n\n    def scaled_4(self, ratio):\n        return self.height * ratio * 4\n\n    def scaled_5(self, ratio):\n        return self.height * ratio * 5\n\n    def scaled_6(self, ratio):\n        return self.height * ratio * 6\n\n    def scaled_7(self, ratio):\n        return self.height * ratio * 7\n\n    def scaled_8(self, ratio):\n        return self.height * ratio * 8\n\n    def scaled_9(self, ratio):\n        return self.height * ratio * 9\n\n    def scaled_10(self, ratio):\n        return self.height * ratio * 10\n\n    def scaled_11(self, ratio):\n        return self.height * ratio * 11\n\n    def scaled_12(self, ratio):\n        return self.height * ratio * 12\n\n    def scaled_13(self, ratio):\n        return self.height * ratio * 13\n\n    def scaled_14(self, ratio):\n        return self.height * ratio * 14\n\n    def scaled_15(self, ratio):\n        return self.height * ratio * 15\n\n    def scaled_16(self, ratio):\n        return self.height * ratio * 16\n\n    def scaled_17(self, ratio):\n        return self.height * ratio * 17\n\n    def scaled_18(self, ratio):\n        return self.height * ratio * 18\n"
    ],
    [
        "math",
        "There are 56 animals and 144 legs in a barn containing chickens and cows. How many animals of each kind are present? Explain it two ways."
    ],
    [
        "code",
        "Generate a functional HTML page with a live Celsius to Fahrenheit converter, no external dependencies."
    ],
    [
        "write",
        "Explain what a compiler does and why most people use one indirectly. Keep it accessible for readers who have never written code."
    ],
    [
        "data",
        "In JSON Lines provide these data in descending order of price with keys aisle,sku,price. No other text.\naisle 3 sku XG-1219 price 10\naisle 4 sku XG-1296 price 13.14\naisle 5 sku XG-1373 price 11.18\naisle 6 sku XG-1450 price 14.22\naisle 7 sku XG-1527 price 12.26\naisle 8 sku XG-1604 price 10.30\naisle 9 sku XG-1681 price 14.34\naisle 3 sku XG-1758 price 12.38\naisle 4 sku XG-1835 price 10.42\naisle 5 sku XG-1912 price 13.46\naisle 6 sku XG-1989 price 11.50\naisle 7 sku XG-2066 price 10.54\naisle 8 sku XG-2143 price 13.58\naisle 9 sku XG-2220 price 11.62\naisle 3 sku XG-2297 price 14.66"
    ],
    [
        "math",
        "If the sum of the roots of a quadratic equals 12 and their product equals 27, what are the roots and an example of such a polynomial? Show the steps."
    ],
    [
        "write",
        "Explain three ways to organize a busy print shop and what you would measure to know whether each improvement worked."
    ],
    [
        "code",
        "Provide C++20 code to represent floor numbers and elevator states using strong typing with tests for invalid transitions."
    ],
    [
        "data",
        "Format the following pairs as indented YAML with a list of records containing name and age. Show nothing else.\nJill 24\nAmara 31\nJames 38\nRobert 45\nWill 52\nEmi 59\nRichard 25\nJean 32\nJuan 39\nYi 46\nWalter 53\nXavier 60\nKim 26"
    ],
    [
        "write",
        "Draft an explanatory essay on why early mapmakers struggled to determine longitude and how better clocks helped. Around 220 words."
    ],
    [
        "math",
        "How many numbers from 1 through 200 inclusive are divisible by 4 or 7 but not both? Include the reasoning."
    ],
    [
        "code",
        "Create a compact Kotlin data class representing a recipe and implement a method to rescale it to a different number of servings. Include an example."
    ],
    [
        "write",
        "Escribe una guía breve en español para explicar cómo empezar a llevar un diario de lectura. Incluye cuatro ideas prácticas."
    ],
    [
        "data",
        "Return a Markdown table of 12 months, the number of days in a common year and in a leap year, plus a final totals row."
    ]
]
TEMPERATURES = (.6, .8, 1., .8, 1., .6, .8, 1.)
OPTIONS = {'independent': dict(gumbel=True, noise=0), 'coupled': dict(gumbel=True), 'cdf': {}}
BASE_SEED = 523824
LIMIT = 320


def schedule(rounds):
    # Reverse each triplet in the next round, including which kind runs first.
    for rep in range(rounds):
        rng = random.Random(574231 + rep//2)
        for idx, (kind, _) in enumerate(PROMPTS):
            order = list(OPTIONS)
            rng.shuffle(order)
            if rep % 2:
                order.reverse()
            seed = BASE_SEED + idx + rep * len(PROMPTS)
            for mode in order:
                yield rep+1, idx, kind, seed, TEMPERATURES[idx % len(TEMPERATURES)], mode


def run(trial, ids, seed, temp, mode):
    start = time.perf_counter()
    r = trial.exchange(dict(ids=ids, limit=LIMIT, draft=15, top_k=20, top_p=.95, seed=seed,
                            tree=True, tree_temp=1.5, cutoff=.25, temperature=temp, reuse=False,
                            hybrid=True, checkpoint=False, **OPTIONS[mode]))
    elapsed = (time.perf_counter()-start)*1000
    tokens = r['tokens']
    require(1 < len(tokens) <= LIMIT and r['eog'] == (tokens[-1] in duel.EOG)
            and (r['eog'] or len(tokens) == LIMIT) and not set(tokens[:-1]) & duel.EOG
            and not r['kept'] and not r['stopped'] and r['read'] == len(ids)
            and 0 < r['steps'] < len(tokens) and r['decode_ms'] > 0, 'invalid sampled reply')
    return dict(prompt=len(ids), input_sha256=fingerprint(ids), output=len(tokens),
                output_sha256=fingerprint(tokens), steps=r['steps'], accepted=r['accepted'],
                proposed=r['drafted'], eog=int(r['eog']), decode_ms=round(r['decode_ms'], 3),
                wall_ms=round(elapsed, 3), decode_tps=round(1000*(len(tokens)-1)/r['decode_ms'], 3))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--current', type=Path, default=duel.ENGINE/'bin/perigee_trial.exe')
    p.add_argument('--rounds', type=int, default=2)
    p.add_argument('--context', type=int, choices=(4096,8192,32768), default=32768)
    p.add_argument('--prefill-chunk',type=int,choices=(512,1024,2048))
    p.add_argument('--host-embeddings',action='store_true')
    gpu.queue_flags(p)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    gpu.queue_options(p,args)
    if args.rounds < 1:
        p.error('Require positive rounds')
    root = args.output
    root.mkdir(parents=True)
    meta = dict(rounds=args.rounds, seed=BASE_SEED, binary=duel.digest(args.current), models=fetch.FILES,
                context=args.context, prefill_chunk=args.prefill_chunk, host_embeddings=args.host_embeddings,
                telemetry=args.telemetry, idle_mib=args.idle_mib, idle_wait=args.idle_wait,
                yield_mib=args.yield_mib, reserve_mib=args.reserve_mib, stop_busy_pct=args.stop_busy_pct,
                top_k=20, top_p=.95, limit=LIMIT, options=OPTIONS, prompt_sha256=fingerprint(PROMPTS))
    (root/'settings.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
    with gpu.measurement(telemetry=args.telemetry, idle_mib=args.idle_mib, idle_wait=args.idle_wait,
                         yield_mib=args.yield_mib) as (monitor, before), \
            duel.launch('after', args, root/'study.log', trial_context=args.context,
                        monitor=monitor) as (trial, pid, _, sha):
        require(sha==meta['binary'], 'adapter changed')
        prompts = [trial.exchange(dict(cmd='encode', chat=True, text=text))['ids'] for _, text in PROMPTS]
        require(all(ids and len(ids)+LIMIT<=args.context for ids in prompts), 'prompt exceeds context')
        for mode in OPTIONS:
            trial.exchange(dict(ids=prompts[0], limit=20, draft=15, seed=233, temperature=.8,
                                tree=True, hybrid=True, checkpoint=False, reuse=False, **OPTIONS[mode]))
        for rep, idx, kind, seed, temp, mode in schedule(args.rounds):
            t0 = time.perf_counter()
            row = run(trial, prompts[idx], seed, temp, mode)
            row.update(gpu.interval(monitor,pid,t0,before))
            duel.append(root/'sampling.csv', dict(rep=rep, idx=idx, kind=kind, seed=seed,
                                                   temperature=temp, mode=mode, **row))
            print(rep, idx, mode, row['output'], row['steps'], row['decode_tps'], flush=True)


if __name__ == '__main__':
    main()
