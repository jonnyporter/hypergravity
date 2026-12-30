"""Test only built-in llama-server knobs after the first comparison."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from gpu import Monitor
from measure import guard_gpu, measure, check_load, check_reuse, verify_models
from prompts import make_prompts
from runtime import BUILDS, LOGS, server, preflight, post


def slot_action(base, action, name):
    if action not in ('save', 'erase', 'restore') or Path(name).name != name:
        raise ValueError('Invalid slot operation')
    start = time.perf_counter()
    response = post(base, '/slots/0?action=' + action, {} if action == 'erase' else {'filename': name})
    if response['id_slot'] != 0 or (action != 'erase' and response['filename'] != name):
        raise ValueError('Unexpected saved slot identity')
    return {**response, 'elapsed_ms': round((time.perf_counter() - start) * 1000, 2)}


def verify_restore(saved, erased, restored, size):
    if saved['n_saved'] < 8191 or saved['n_saved'] != restored['n_restored']:
        raise ValueError('Slot read back a different prefix')
    if erased['n_erased'] != saved['n_saved']:
        raise ValueError('Slot did not clear before restoration')
    if not (size > 0 and size == saved['n_written'] == restored['n_read']):
        raise ValueError('State file length disagrees with save or restore')


def trials(modes, n, cuts):
    if 'slots' in modes:
        yield 'slots', n, {}
    if 'lookup' in modes:
        yield 'plain', 0, {}
        yield 'lookup', 0, {'lookup': True}
    if 'cutoff' in modes:
        if not n:
            raise ValueError('Provide a tested DFlash-2 draft length for cutoff runs')
        for p in cuts:
            yield f'p-{p:g}', n, {'p_min': p}


def run(folder, backend, length, modes, cuts, until):
    verify_models()
    print(preflight(backend), flush=True)
    folder.mkdir(parents=True, exist_ok=False)
    hashes = {}

    def write(name, data):
        with (folder / (name + '.jsonl')).open('a', encoding='utf-8') as f:
            print(json.dumps(data), file=f)

    for label, n, options in trials(modes, length, cuts):
        log = folder / (label + '.log')
        print('Starting', label, backend, n, flush=True)
        monitor = Monitor()
        try:
            time.sleep(2)
            guard_gpu(monitor.summary(-2))
            with TemporaryDirectory(dir=folder, prefix='cache-') as cache:
                if label == 'slots':
                    options['slot_path'] = Path(cache)
                with server(backend, n, log, until=until, **options) as (base, pid):
                    placement = check_load(log.read_text(errors='replace'), BUILDS[backend][0], n)
                    prompts = make_prompts(base, slot=label == 'slots')

                    def sample(task, case, *, reuse=None):
                        before = time.perf_counter()
                        row, text = measure(base, task, prompts[task], log, n, until, reuse=reuse,
                                            lookup=options.get('lookup', False))
                        key = (label == 'slots', task)
                        if hashes.setdefault(key, row['input_sha256']) != row['input_sha256']:
                            raise ValueError('Optimization changed the input IDs')
                        if reuse:
                            check_reuse(row['cached'], len(prompts['edit']))
                        elapsed = time.perf_counter() - before
                        if elapsed < 0.6:
                            time.sleep(0.6 - elapsed)
                        stats = monitor.summary(pid, before)
                        guard_gpu(stats, placement)
                        row.update(label=label, backend=backend, n=n, repeat=repeat, case=case,
                                   placement=placement, gpu=stats,
                                   output_sha256=hashlib.sha256(text.encode()).hexdigest())
                        (folder / f'{label}-{repeat}-{case}.txt').write_text(text, encoding='utf-8')
                        write('samples', row)
                        print(label, repeat, case, 'TTFT', row['ttft_ms'], 'ms,', row['cached'],
                              'cached,', round(row['tg'], 2), 't/s,', row['accepted'], '/',
                              row['drafted'], 'exact', row.get('exact_edit', '-'), flush=True)
                        return row

                    for repeat in (1, 2):
                        if label == 'slots':
                            sample('edit', 'fill', reuse=False)
                            name = f'session-{repeat}.bin'
                            saved = slot_action(base, 'save', name)
                            size = (Path(cache) / name).stat().st_size
                            erased = slot_action(base, 'erase', name)
                            restored = slot_action(base, 'restore', name)
                            write('slots', dict(repeat=repeat, saved=saved, size=size,
                                                erased=erased, restored=restored))
                            verify_restore(saved, erased, restored, size)
                            sample('follow', 'restored', reuse=True)
                            sample('follow', 'cold', reuse=False)
                            sample('edit', 'refill', reuse=False)
                            sample('follow', 'warm', reuse=True)
                        else:
                            sample('edit', 'edit')
                            if label.startswith('p-'):
                                sample('code', 'code')
        except (OSError, RuntimeError, KeyError, ValueError) as exc:
            print(label, 'excluded', str(exc), flush=True)
            write('excluded', dict(label=label, error=str(exc)))
            if time.monotonic() >= until:
                raise TimeoutError('Tuning budget expired') from exc
        finally:
            monitor.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('backend', choices=BUILDS)
    parser.add_argument('draft', type=int, choices=[0, 5, 10, 15])
    parser.add_argument('--tests', nargs='+', choices=['slots', 'lookup', 'cutoff'],
                        default=['slots', 'lookup', 'cutoff'])
    parser.add_argument('--cutoffs', type=float, nargs='+', default=[0.0, 0.25, 0.5, 0.75])
    parser.add_argument('--seconds', type=int, default=1400)
    args = parser.parse_args()
    output = LOGS / datetime.now(timezone.utc).strftime('tune-%Y%m%dT%H%M%SZ')
    print(output, flush=True)
    run(output, args.backend, args.draft, args.tests, args.cutoffs, time.monotonic() + args.seconds)
