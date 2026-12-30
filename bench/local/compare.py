"""Extra resident-model trials. See bench/local/README.md."""
import argparse
import csv
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import statistics
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path('bench').resolve()))
sys.path.extend(str(p.resolve()) for p in Path('server/.venv/lib').glob('python*/site-packages'))
import nanoattention as harness

TASKS = ['code', 'tools', 'math', 'long']


def digest(values):
    return hashlib.sha256(json.dumps(values, separators=(',', ':')).encode()).hexdigest()


def report(engine, task, tokens, rows, outputs):
    assert len(rows) == len(outputs) == 3
    assert all(len(stream) == 128 for stream in outputs)
    for i, (elapsed, output) in enumerate(zip(rows, outputs)):
        csv.writer(sys.stdout).writerow([engine, task, i+1, len(tokens), 128, round(elapsed, 3), digest(tokens), digest(output)])
    print(engine, task, len(tokens), round(statistics.median(rows), 1), 'ms', len({digest(x) for x in outputs}), 'unique', file=sys.stderr, flush=True)
    sys.stdout.flush()


def mlx(args):
    if args.engine == 'mlx-lm':
        import mlx.core as mx
        from mlx_lm.utils import load_model
        from mlx_lm.generate import generate_step
        model, _ = load_model(args.model)
    else:
        sys.path.insert(0, str(args.helper/'engines/mlx'))
    for task in TASKS:
        tokens = harness.prompt(args.tokenizer, task)
        if args.engine == 'perigee':
            settings = SimpleNamespace(model=args.model, worker_load=False, draft=None, repeats=3, length=128)
            runs, output = harness.perigee(settings, tokens)
            rows = [r['prefill_ms'] + r['decode_ms'] for r in runs]
            report(args.engine, task, tokens, rows, [output]*3)
            continue
        prompt = mx.array(tokens)
        mx.eval(prompt)
        rows, outputs = [], []
        for _ in range(4):
            mx.synchronize()
            start = time.perf_counter()
            result = [int(t) for t, _ in generate_step(prompt=prompt, model=model, max_tokens=128)]
            mx.synchronize()
            rows.append(1000*(time.perf_counter()-start))
            outputs.append(result)
        report(args.engine, task, tokens, rows[1:], outputs[1:])


def llama(args):
    import socket
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    with tempfile.TemporaryDirectory() as folder:
        secret = secrets.token_hex(24)
        key = Path(folder)/'key'
        key.write_text(secret+'\n')
        command = [args.server, '--model', str(args.model), '--host', '127.0.0.1', '--port', str(port),
                   '--api-key-file', str(key), '--ctx-size', '2048', '--parallel', '1', '--n-gpu-layers', '999',
                   '--batch-size', '512', '--ubatch-size', '512', '--cache-ram', '0', '--offline']
        if args.engine == 'bundled':
            command += ['--spec-type','ngram-mod','--spec-ngram-mod-n-match','24','--spec-ngram-mod-n-min','48','--spec-ngram-mod-n-max','64']
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=sys.stderr)
        def call(endpoint, obj):
            conn = http.client.HTTPConnection('127.0.0.1',port,timeout=60)
            try:
                conn.request('POST','/'+endpoint,json.dumps(obj),{'Authorization':'Bearer '+secret,'Content-Type':'application/json'})
                response = conn.getresponse()
                payload = json.loads(response.read())
                if response.status != 200:
                    raise RuntimeError(response.status, payload.get('error'))
                return payload
            finally:
                conn.close()
        try:
            for _ in range(500):
                if proc.poll() is not None:
                    raise RuntimeError('Server stopped before loading')
                try:
                    call('tokenize',{'content':'Ready'})
                    break
                except (OSError,RuntimeError):
                    time.sleep(.1)
            else:
                raise RuntimeError('Server failed to load')
            for task in TASKS:
                ids = call('tokenize', {'content':harness.TASKS[task], 'add_special':True})['tokens']
                rows,outputs = [], []
                for _ in range(4):
                    result = call('completion', {'prompt':ids,'temperature':0,'n_predict':128,'ignore_eos':True,
                                                 'cache_prompt':False,'stream':False,'return_tokens':True,'seed':42})
                    times = result['timings']
                    assert times['prompt_n']==len(ids) and times['predicted_n']==128, times
                    rows.append(times['prompt_ms']+times['predicted_ms'])
                    outputs.append(result['tokens'])
                report(args.engine,task,ids,rows[1:],outputs[1:])
        finally:
            proc.terminate()
            proc.wait(timeout=20)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('engine', choices=['mlx-lm','perigee','bundled','bundled-direct','llama.cpp'])
    p.add_argument('model', type=Path)
    p.add_argument('--tokenizer', type=Path)
    p.add_argument('--helper', type=Path)
    p.add_argument('--server')
    a = p.parse_args()
    if a.engine in ('mlx-lm','perigee'):
        mlx(a)
    else:
        llama(a)
