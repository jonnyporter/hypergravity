"""Combine the ordered HTTP trials in README.md without prompts, replies or paths."""
import argparse
import csv
import math
from pathlib import Path
import re
import statistics
import sys

ORDERS = {
    'a': ('assist', 'lms', 'direct'),
    'b': ('direct', 'lms', 'assist'),
    'c': ('lookup', 'lms'),
    'd': ('lms', 'lookup'),
}
SERVICES = {'direct': 'Perigee', 'lookup': 'Perigee lookup', 'assist': 'Perigee DFlash2', 'lms': 'LM Studio'}
INPUTS = {'code': 49, 'tools': 76, 'math': 30, 'long': 897}
DATA = ['app', 'task', 'rep', 'reported_prompt_tokens', 'reported_output_tokens', 'wall_ms',
        'reported_tokens_per_second', 'finish', 'response_text_sha256']
PROOF = ['metal_steps', 'tree_steps', 'output_ids_sha256']
DIGEST = re.compile(r'[0-9a-f]{64}')


def read_trials(path, mode):
    with path.with_suffix('.csv').open(newline='') as f:
        table = csv.DictReader(f)
        rows = list(table)
        if table.fieldnames != DATA or len(rows) != 12:
            raise ValueError(f'Unexpected columns or row count in {path.name}')
    proof = []
    if mode != 'lms':
        lines = path.with_suffix('.log').read_text().splitlines()
        proof = [line.split()[1:] for line in lines if line.startswith('verified ')]
        if len(proof) != 16:
            raise ValueError(f'Missing verification records in {path.name}')
        proof = proof[len(INPUTS):]  # Console includes the four warmups. CSV does not.
    times = {task: [] for task in INPUTS}
    for i, row in enumerate(rows):
        rep, pos = divmod(i, len(INPUTS))
        task = list(INPUTS)[pos]
        seconds = float(row['wall_ms']) / 1000
        if (row['app'] != SERVICES[mode] or row['task'] != task or int(row['rep']) != rep + 1
                or int(row['reported_prompt_tokens']) != INPUTS[task] or row['reported_output_tokens'] != '128'
                or not math.isfinite(seconds) or seconds <= 0 or not DIGEST.fullmatch(row['response_text_sha256'])):
            raise ValueError(f'Invalid measurement in {path.name} sample {i + 1}')
        if proof:
            metal, tree, digest = proof[i]
            if (not DIGEST.fullmatch(digest) or not 0 <= int(tree) <= int(metal) < 128
                    or (mode == 'direct' and int(metal)) or (mode == 'assist' and not int(tree))
                    or (mode == 'lookup' and int(tree))):
                raise ValueError(f'Wrong decoding path in {path.name} sample {i + 1}')
            row.update(zip(PROOF, proof[i], strict=True))
        times[task].append(seconds)
    medians = [statistics.median(t) for t in times.values()]
    print(path.name, *(f'{t:.3f}' for t in [*medians, sum(medians)]), file=sys.stderr)
    return rows


def collect(folder):
    return [dict(order=order, **row)
            for order, runs in ORDERS.items() for mode in runs
            for row in read_trials(folder / (order + mode), mode)]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    rows = collect(parser.parse_args().folder)
    out = csv.DictWriter(sys.stdout, ['order', *DATA, *PROOF], lineterminator='\n')
    out.writeheader()
    out.writerows(rows)
