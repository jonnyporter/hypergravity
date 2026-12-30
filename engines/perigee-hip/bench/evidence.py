"""Combine complete pairs from serial runs and export only measurement data."""
import argparse
import csv
from pathlib import Path
from statistics import mean

from gpu import compositor_3d
from measure import check_reuse, guard_gpu
from report import SEED, TASKS, read, format_table
from runtime import BUILDS

def paired(folders, *, short=False):
    """Select the first whole configuration, never splice or rank individual samples."""
    tasks = ('code', 'prose') if short else TASKS
    expected = sorted((task, repeat) for task in tasks for repeat in (1, 2))
    result = []
    used = set()
    for folder in sorted(folders, key=lambda f: f.name):
        if folder.name.startswith('replies-') != short or folder.name.startswith('tune-'):
            raise ValueError('Supply only folders for the requested trial')
        samples = read(folder / 'samples.jsonl')
        excluded = {(x['backend'], x['n']) for x in read(folder / 'excluded.jsonl')}
        for key in sorted({(x['backend'], x['n']) for x in samples} - excluded - used):
            rows = [x for x in samples if (x['backend'], x['n']) == key]
            if sorted((x['task'], x['repeat']) for x in rows) != expected:
                continue
            used.add(key)
            result.extend((folder, row) for row in rows)
    return result


def final_channel(text):
    _, marker, visible = text.rpartition('to=user<|message|>')
    return bool(marker and visible.strip())


def public_sample(folder, row):
    backend, n = row['backend'], row['n']
    gpu = row['gpu']
    placement = row['placement']
    guard_gpu(row['idle'])
    guard_gpu(gpu, placement)
    target = [[53, 53]] + ([[6, 6]] if n else [])
    if placement['layers'] != target or not placement['kv'] or any(
            x != ['f16', 'f16'] for x in placement['kv']):
        raise ValueError('Unexpected placement or cache precision')
    if row['task'] == 'follow':
        check_reuse(row['cached'], 308)
    elif row['cached']:
        raise ValueError('Only the follow-up can be warm')
    if not 0 < row['output_tokens'] <= 512:
        raise ValueError('Unexpected output length')
    path = folder / f"{backend}-{n}-{row['repeat']}-{row['task']}.txt"
    # Only expose whether generated text entered Muse's final channel.
    addressed = final_channel(path.read_text(encoding='utf-8'))
    other = max((pct for k, pct in gpu['other_avg_pct'].items()
                 if not compositor_3d(k, gpu['compositor_pids'])), default=0)
    fields = ('backend', 'n', 'repeat', 'task', 'prompt_tokens', 'cached', 'output_tokens',
              'temp', 'seed', 'wall_s', 'ttft_ms', 'accepted', 'drafted')
    return dict(run=folder.name, **{k: row[k] for k in fields}, pp=round(row['pp'], 3),
                tg=round(row['tg'], 3), at_cap=int(row['output_tokens'] == 512),
                final_channel=int(addressed), exact_edit=row.get('exact_edit', ''),
                device=BUILDS[backend][0], layers='+'.join(f'{a}/{b}' for a, b in target),
                model_mib=round(sum(placement['gpu_mib']), 2),
                cpu_model_mib=sum(placement['cpu_mib']), kv='f16/f16', context=32768,
                vram_bytes=gpu['peak_bytes'], run_peak_bytes=row['peak_with_load'],
                server_dedicated_bytes=gpu['process_bytes'], server_shared_bytes=gpu['shared_bytes'],
                desktop_3d_pct=gpu['compositor_avg_pct'], max_other_engine_avg_pct=other,
                gpu_samples=gpu['samples'], input_sha256=row['input_sha256'])


def reply_table(samples):
    prompts = {}
    groups = {}
    for sample in samples:
        task = sample['task']
        if prompts.setdefault(task, sample['input_sha256']) != sample['input_sha256']:
            raise ValueError('Inconsistent short prompt IDs')
        if sample['seed'] != SEED or sample['temp'] != float(task == 'prose'):
            raise ValueError('Inconsistent short sampling settings')
        groups.setdefault((sample['backend'], sample['n']), []).append(sample)
    lines = ['| Backend | Draft | Code t/s | Prose t/s | Completed | Accepted |',
             '|---|---:|---:|---:|---:|---:|']
    for (backend, n), rows in sorted(groups.items()):
        speeds = []
        complete = [r for r in rows if r['final_channel'] and not r['at_cap']]
        for task in ('code', 'prose'):
            group = [r['tg'] for r in complete if r['task'] == task]
            speeds.append(f'{mean(group):.1f}' if len(group) == 2 else 'Incomplete')
        a, d = (sum(r[k] for r in rows) for k in ('accepted', 'drafted'))
        rate = f'{a / d:.1%}' if d else 'Off'
        lines.append(f'| {backend} | {n} | {speeds[0]} | {speeds[1]} | {len(complete)}/4 | {rate} |')
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folders', type=Path, nargs='+')
    parser.add_argument('--csv', type=Path)
    parser.add_argument('--short', action='store_true')
    args = parser.parse_args()
    matches = paired(args.folders, short=args.short)
    export = [public_sample(folder, row) for folder, row in matches]
    table = reply_table(export) if args.short else format_table([row for _, row in matches])
    if args.csv:
        if not matches:
            parser.error('No complete pairs')
        with args.csv.open('w', newline='', encoding='utf-8') as file:
            writer = csv.DictWriter(file, fieldnames=list(export[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(export)
    print(table)
