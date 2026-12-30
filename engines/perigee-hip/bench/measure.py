"""Collect a single, serial, time-bounded Muse comparison. No app dependencies."""
import argparse
from datetime import datetime, timezone
import json
import re
import time

from compare_perigee import verify_session_list_edit
from fetch import FILES, ROOT
from gpu import Monitor, compositor_3d
from prompts import EXPECTED, fingerprint, make_prompts
from runtime import BUILDS, LOGS, preflight, request, server, verify

SEED = 19770423
COUNTS = (0, 5, 10, 15)
ACCEPT = re.compile(r'draft acceptance = ([\d.]+) \(\s*(\d+) accepted /\s*(\d+) generated\)')
MIB = 1024 ** 2


def check_load(text, device, n, *, host_embeddings=False, slot_context=32768,
               kv_type='f16',draft_type='f16'):
    # Ignore the command line at the start of the log. Flags alone are not evidence.
    text = '\n'.join(line for line in text.splitlines() if not line.startswith('['))
    layers = [(int(a), int(b)) for a, b in re.findall(r'offloaded (\d+)/(\d+) layers to GPU', text)]
    if not layers or layers[0] != (53, 53) or any(a != b or b == 0 for a, b in layers):
        raise ValueError(f'Missing full Muse placement: {layers}')
    if len(layers) != (2 if n else 1):
        raise ValueError(f'Unexpected number of loaded models: {layers}')
    if f'using device {device} (AMD Radeon RX 7900 XTX)' not in text:
        raise ValueError('Missing RX 7900 XTX in server log')
    if not re.search(rf'\bn_ctx_slot\s*=\s*{slot_context}\b', text):
        raise ValueError('Unverified or reduced context')
    gpu_mib = [float(x) for x in re.findall(device + r' model buffer size =\s*([\d.]+) MiB', text)]
    # Without mmap, llama.cpp can use a pinned host buffer for the same
    # explicitly requested input table. Count those bytes as host data too.
    host = r'(?:CPU\S*|[A-Za-z0-9_]+_Host)'
    cpu_mib = [float(x) for x in re.findall(host + r' model buffer size =\s*([\d.]+) MiB', text)]
    # A separate, explicitly labeled placement experiment permits exactly
    # the target's random-access input table on the host. Keep every layer
    # and the KV cache on the GPU. Reject any other placement change.
    host_mib = (202048 * 26 * 144 / 1024**2) if host_embeddings else 0
    if (len(gpu_mib) < len(layers) or abs(sum(cpu_mib)-host_mib)>1
            or sum(gpu_mib) < (16000 if n else 14500)-host_mib):
        raise ValueError(f'Unexpected model placement: GPU={gpu_mib}, CPU={cpu_mib} MiB')
    kv = re.findall(r'K \(([^)]+)\):[^\n]*?V \(([^)]+)\):', text)
    if n and kv_type!=draft_type:
        signature=[(kv_type,kv_type)]*2+[(draft_type,draft_type)]*2
    else:
        signature=[(kv_type,kv_type)]*len(kv)
    if not kv or kv!=signature:
        raise ValueError(f'Unexpected KV cache precision: {kv}')
    if f'{device} KV buffer size' not in text or re.search(host + r' KV buffer size', text):
        raise ValueError('KV cache is not entirely on the selected device')
    if re.search(r'out of (device )?memory|failed to allocate|falling back to CPU', text, re.I):
        raise ValueError('Server reported allocation failure or CPU fallback')
    return dict(layers=layers, gpu_mib=gpu_mib, cpu_mib=cpu_mib, kv=kv)


def check_acceptance(text, timings, n):
    hits = ACCEPT.findall(text)
    drafted = int(timings.get('draft_n', 0))
    accepted = int(timings.get('draft_n_accepted', 0))
    if not n and (hits or drafted or accepted):
        raise ValueError('Unexpected speculation in the baseline')
    if n and timings['predicted_n'] >= 20 and not drafted:
        raise ValueError('DFlash-2 did not generate any candidates')
    if drafted or hits:
        if len(hits) != 1:
            raise ValueError('Missing or ambiguous draft acceptance log')
        ratio, a, d = hits[0]
        if (int(a), int(d)) != (accepted, drafted) or not 0 <= accepted <= drafted or not drafted:
            raise ValueError('Log and API draft counts disagree')
        if abs(float(ratio) - accepted / drafted) > 0.00001:
            raise ValueError('Logged acceptance rate does not match counts')
    return accepted, drafted


def check_reuse(cached, previous):
    # Muse restores a checkpoint before the end of the prompt. In b13741 it
    # replays the last four tokens and the final token of the saved prefix.
    if cached < previous - 5 or cached <= 0:
        raise ValueError(f'Unverified follow-up reuse: {cached} cached after {previous} inputs')


def sample_body(task, ids):
    return {'prompt': ids, 'n_predict': 512, 'temperature': 1.0 if task == 'prose' else 0.0,
            'seed': SEED, 'top_k': 64, 'top_p': 0.95, 'min_p': 0.0, 'stream': True,
            'id_slot': 0, 'cache_prompt': task == 'follow', 'return_tokens': True,
            'reasoning_effort': 'medium'}


def read_stream(response, start):
    answer = []
    timings = first = None
    for line in response:
        if not line.startswith(b'data:'):
            continue
        data = line[5:].strip()
        if not data or data == b'[DONE]':
            continue
        chunk = json.loads(data)
        if 'error' in chunk:
            raise ValueError(str(chunk['error']))
        if first is None and (chunk.get('tokens') or chunk.get('content')):
            first = (time.perf_counter() - start) * 1000
        answer.append(chunk.get('content', ''))
        if chunk.get('stop'):
            if chunk.get('truncated'):
                raise ValueError('Server truncated the request')
            timings = {**chunk['timings'], 'stop_type': chunk.get('stop_type')}
            break
    if first is None or not timings or not (0 < timings['predicted_n'] <= 512):
        raise ValueError('Incomplete stream or invalid generation count')
    return first, timings, ''.join(answer)


def measure(base, task, ids, log, n, until, *, reuse=None, lookup=False):
    body = sample_body(task, ids)
    if reuse is not None:
        body['cache_prompt'] = reuse
    with log.open('rb') as reader:
        reader.seek(0, 2)
        start = time.perf_counter()
        with request(base, '/completion', body, max(1, until - time.monotonic())) as stream:
            first, t, answer = read_stream(stream, start)
        elapsed = time.perf_counter() - start
        trace = reader.read().decode(errors='replace')
        for _ in range(25):
            if 'prompt eval time =' in trace and (not t.get('draft_n') or ACCEPT.search(trace)):
                break
            time.sleep(0.02)
            trace += reader.read().decode(errors='replace')
    if 'prompt eval time =' not in trace:
        raise ValueError('No server-side timing evidence')
    if t['prompt_n'] + t['cache_n'] != len(ids):
        raise ValueError(f'Unexpected token count for {task}: {t}')
    if not body['cache_prompt'] and t['cache_n'] != 0:
        raise ValueError('Unexpected prefix reuse on a cold prompt')
    accepted, drafted = check_acceptance(trace, t, n or lookup)
    result = dict(task=task, input_sha256=fingerprint(ids), prompt_tokens=t['prompt_n'],
                  cached=t['cache_n'], output_tokens=t['predicted_n'], ttft_ms=round(first, 2),
                  wall_s=round(elapsed, 3), pp=t['prompt_per_second'], tg=t['predicted_per_second'],
                  accepted=accepted, drafted=drafted, temp=body['temperature'], seed=SEED)
    if task == 'edit':
        marker = ' to=user<|message|>'
        result['exact_edit'] = (t['stop_type'] == 'eos' and answer.count(marker) == 1
                                and verify_session_list_edit(answer.split(marker)[1].removesuffix('<|eot|>'), EXPECTED))
    return result, answer


def guard_gpu(stats, placement=None):
    # Allow incidental desktop scanout and UI work only. Preserve all measured activity.
    if stats.get('compositor_avg_pct', 0) > 10:
        raise RuntimeError(f"Desktop 3D activity above idle range: {stats['compositor_avg_pct']}%")
    busy = {k: v for k, v in stats['other_avg_pct'].items()
            if not compositor_3d(k, stats.get('compositor_pids', ())) and
            (('engtype_compute' in k.lower() and v > 0.05) or v >= 2.0)}
    if busy:
        raise RuntimeError(f'Competing GPU activity: {busy}')
    if placement:
        if stats['process_bytes'] < sum(placement['gpu_mib']) * MIB * 0.98:
            raise RuntimeError('Dedicated GPU allocation does not cover the model buffers')
        if stats['shared_bytes'] > 512 * MIB:
            raise RuntimeError('Possible driver spill into shared memory')
        if stats['max_engine_pct'] == 0:
            raise RuntimeError('No GPU activity for server process')


def verify_models():
    for name, (size, sha) in FILES.items():
        path = ROOT / name
        if not path.is_file() or path.stat().st_size != size:
            raise FileNotFoundError(f'{name} is incomplete. Finish bench/fetch.py first.')
        verify(path, sha)


def run(out, until, only=(), *, short=False):
    verify_models()
    for backend in BUILDS:
        if only and not any(f'{backend}-{n}' in only for n in COUNTS):
            continue
        if time.monotonic() >= until:
            raise TimeoutError('Round finished')
        print(preflight(backend), flush=True)
    out.mkdir(parents=True, exist_ok=False)
    inputs = None
    for n in COUNTS:
        for backend, (device, _) in BUILDS.items():
            if time.monotonic() >= until - 5:
                raise TimeoutError('Round finished')
            label = f'{backend}-{n}'
            if only and label not in only:
                continue
            print('Starting', label, flush=True)
            log = out / (label + '.log')
            monitor = Monitor()
            try:
                time.sleep(2)
                idle = monitor.summary(-2)
                guard_gpu(idle)
                with server(backend, n, log, until=until) as (base, pid):
                    placement = check_load(log.read_text(errors='replace'), device, n)
                    prompts = make_prompts(base, short=short)
                    current = {task: fingerprint(ids) for task, ids in prompts.items()}
                    if inputs is not None and current != inputs:
                        raise RuntimeError('Prompt IDs differ between backends')
                    inputs = current
                    for repeat in (1, 2):
                        for task in (('code', 'prose') if short else ('edit', 'follow', 'code', 'prose')):
                            if time.monotonic() >= until - 2:
                                raise TimeoutError('Round finished')
                            since = time.perf_counter()
                            row, answer = measure(base, task, prompts[task], log, n, until)
                            if task == 'follow':
                                check_reuse(row['cached'], len(prompts['edit']))
                            (out / f'{label}-{repeat}-{task}.txt').write_text(answer, encoding='utf-8')
                            if time.perf_counter() - since < 0.5:
                                time.sleep(0.5)
                            stats = monitor.summary(pid, since)
                            guard_gpu(stats, placement)
                            row.update(backend=backend, n=n, repeat=repeat, gpu=stats,
                                       peak_with_load=monitor.summary(pid)['peak_bytes'],
                                       placement=placement, idle=idle)
                            with (out / 'samples.jsonl').open('a', encoding='utf-8') as f:
                                print(json.dumps(row), file=f)
                            print(label, repeat, task, row['prompt_tokens'], 'input,',
                                  round(row['tg'], 2), 't/s,', row['accepted'], '/', row['drafted'], flush=True)
            except (OSError, ValueError, RuntimeError, KeyError) as error:
                if time.monotonic() >= until:
                    raise TimeoutError('Round finished') from error
                print(label, 'excluded:', str(error), flush=True)
                with (out / 'excluded.jsonl').open('a', encoding='utf-8') as f:
                    print(json.dumps(dict(backend=backend, n=n, error=str(error))), file=f)
            finally:
                monitor.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=int, choices=range(1, 1500), metavar='1..1499', default=1480)
    parser.add_argument('--only', nargs='+', choices=[f'{b}-{n}' for b in BUILDS for n in COUNTS])
    parser.add_argument('--short', action='store_true', help='Run the separate short code and prose checks')
    args = parser.parse_args()
    prefix = 'replies-' if args.short else ''
    output = LOGS / datetime.now(timezone.utc).strftime(prefix + '%Y%m%dT%H%M%SZ')
    print(output, flush=True)
    run(output, time.monotonic() + args.seconds, args.only, short=args.short)
