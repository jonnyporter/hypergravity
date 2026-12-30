"""Measure raw completion requests to local apps, independently of kernel time."""
import argparse
import csv
import hashlib
import os
import statistics
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path('bench').resolve()))
from nanoattention import TASKS

PERIGEE = ('Perigee', 'Perigee lookup', 'Perigee DFlash2')


def sample(client, service, model, prompt):
    if service in ('LM Studio', *PERIGEE):
        endpoint = '/api/v0/completions'
        params = dict(temperature=0, max_tokens=128, seed=42)
    elif service == 'Bundled':
        endpoint = '/completion'
        params = dict(n_predict=128, temperature=0, seed=42, cache_prompt=False)
    else:
        endpoint = '/api/generate'
        params = dict(raw=True, keep_alive='5m', options=dict(num_predict=128, temperature=0, num_ctx=2048, seed=42))
    payload = dict(model=model, prompt=prompt, stream=False, **params)
    start = time.perf_counter()
    response = client.post(endpoint, json=payload)
    data = response.raise_for_status().json()
    elapsed = (time.perf_counter() - start) * 1000
    if service in ('LM Studio', *PERIGEE):
        if service == 'LM Studio':
            assert not data['stats'].get('total_draft_tokens_count')
        usage, stats = data['usage'], data['stats']
        count, generated = usage['prompt_tokens'], usage['completion_tokens']
        rate, reason, text = stats['tokens_per_second'], stats['stop_reason'], data['choices'][0]['text']
    elif service == 'Bundled':
        stats = data["timings"]
        count, generated = stats['prompt_n'], stats['predicted_n']
        rate, reason, text = stats['predicted_per_second'], data['stop_type'], data['content']
    else:
        assert data['done']
        count, generated = data['prompt_eval_count'], data['eval_count']
        rate, reason, text = generated * 1e9 / data['eval_duration'], data['done_reason'], data['response']
    assert text and 0 < generated <= 128
    return count, generated, round(elapsed, 3), round(rate, 3), reason, hashlib.sha256(text.encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('service', choices=['LM Studio', 'Ollama', *PERIGEE, 'Bundled'])
    parser.add_argument('model')
    parser.add_argument('port', type=int)
    parser.add_argument('--pause', type=int, default=0, help='Untimed seconds between requests for cooling')
    args = parser.parse_args()
    if args.pause < 0:
        parser.error('Pause must be nonnegative')
    runs = {key: [] for key in ('code', 'tools', 'math', 'long')}
    writer = csv.writer(sys.stdout, lineterminator='\n')
    writer.writerow(['app', 'task', 'rep', 'reported_prompt_tokens', 'reported_output_tokens', 'wall_ms',
                     'reported_tokens_per_second', 'finish', 'response_text_sha256'])
    with httpx.Client(base_url=f'http://127.0.0.1:{args.port}', timeout=120, trust_env=False) as client:
        if args.service in (*PERIGEE, 'Bundled'):
            client.headers['Authorization'] = 'Bearer ' + os.environ['BENCHMARK_KEY']
        for rep in range(4):
            for key, times in runs.items():
                if args.pause and (rep or key != 'code'):
                    time.sleep(args.pause)
                row = sample(client, args.service, args.model, TASKS[key])
                print(args.service, key, rep, row[:5], file=sys.stderr, flush=True)
                if rep:
                    writer.writerow([args.service, key, rep, *row])
                    sys.stdout.flush()
                    times.append(row[2])
    print('Sum of median milliseconds', sum(statistics.median(t) for t in runs.values()), file=sys.stderr)


if __name__ == '__main__':
    main()
