"""Show only paired results. Aggregate draft counts before dividing."""
import argparse
import json
from pathlib import Path
from statistics import mean

from measure import COUNTS, SEED
from runtime import BUILDS

TASKS = ('code', 'prose', 'edit', 'follow')


def read(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()
            if line.strip()] if path.exists() else []


def table(folder):
    samples = read(folder / 'samples.jsonl')
    excluded = {(x['backend'], x['n']) for x in read(folder / 'excluded.jsonl')}
    return format_table(samples, excluded)


def format_table(samples, excluded=()):
    lines = [
        '| Backend | Draft | 8K pp | 30K pp | Code | Prose | Edit | Exact edits | Follow-up ms | Peak GiB | Accepted |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|'
    ]
    fingerprints = {}
    for sample in samples:
        task = sample['task']
        if fingerprints.setdefault(task, sample['input_sha256']) != sample['input_sha256']:
            raise ValueError('Inconsistent prompt IDs')
        if sample['seed'] != SEED or sample['temp'] != float(task == 'prose'):
            raise ValueError('Inconsistent sampling settings')
        if task in ('code', 'prose'):
            if sample['cached'] or sample['prompt_tokens'] != {'code': 8192, 'prose': 30720}[task]:
                raise ValueError('Cold prompt count is incorrect')
    for backend in BUILDS:
        for n in COUNTS:
            rows = [x for x in samples if x['backend'] == backend and x['n'] == n]
            keys = sorted((x['task'], x['repeat']) for x in rows)
            expected = sorted((task, repeat) for task in TASKS for repeat in (1, 2))
            if keys != expected or (backend, n) in excluded:
                status = 'Excluded' if (backend, n) in excluded else f'{len(rows)} of 8 runs'
                lines.append(f'| {backend} | {n} | {status} |' + ' — |' * 8)
                continue
            def average(task, name):
                return mean(row[name] for row in rows if row['task'] == task)
            pp = [average(task, 'pp') for task in TASKS[:2]]
            tg = [average(task, 'tg') for task in TASKS[:3]]
            exact = sum(row['exact_edit'] for row in rows if row['task'] == 'edit')
            peak = max(row['peak_with_load'] for row in rows) / 1024**3
            a, d = (sum(row[k] for row in rows) for k in ('accepted', 'drafted'))
            if bool(n) != bool(d) or not 0 <= a <= d:
                raise ValueError('Invalid draft counts')
            rate = f'{a / d:.1%} ({a} of {d})' if d else 'Off'
            values = ' | '.join(f'{v:.1f}' for v in pp + tg)
            lines.append(f'| {backend} | {n} | {values} | {exact} of 2 | '
                         f'{average("follow", "ttft_ms"):.1f} | {peak:.2f} | {rate} |')
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    if not args.folder.is_dir():
        parser.error('Supply the run folder printed by measure.py')
    print(table(args.folder))
