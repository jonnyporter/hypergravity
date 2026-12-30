"""Test-only raw HTTP adapter for a resident Perigee model and bundled llama-server.

Keep this outside production. Perigee has no native raw HTTP route. Use the
same client, tasks, text prompts and output cap as the app server tests.
"""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

import httpx

from services import TASKS


@contextmanager
def perigee(helper, folder, secret, assistant=None, *, lookup_text=False):
    sys.path.insert(0, str(helper / 'engines/mlx'))
    import mlx.core as mx
    from hypergravity_server.localmodels.mlx_worker.networks import open_networks

    open_networks()
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup
    from hypergravity_server.localmodels.mlx_worker.machine import Machine
    from hypergravity_server.localmodels.mlx_worker.work import How
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(folder / 'tokenizer.json'))
    model = Machine(folder, lambda _: None, 2048)
    if assistant:
        model.add_helper(assistant)
    eos = json.loads((folder / 'generation_config.json').read_text())['eos_token_id']
    stop = frozenset(eos if isinstance(eos, list) else [eos])

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_POST(self):
            n = int(self.headers.get('Content-Length', '0'))
            if (not 0 < n < 32768 or self.path != '/api/v0/completions'
                    or self.headers.get('Authorization') != 'Bearer ' + secret):
                return self.send_error(403)
            request = json.loads(self.rfile.read(n))
            prompt = request['prompt']
            if prompt not in TASKS.values() or request['max_tokens'] != 128 or request['temperature'] != 0:
                return self.send_error(400)
            ids = tokenizer.encode(prompt, add_special_tokens=False).ids
            state = model.fresh()
            lookup = Lookup()
            if lookup_text or assistant:
                lookup.add(ids)
                lookup.begin(ids[-32:])
            guesser = Guesser(lookup, Costs(mixture=model.mixture), model.helper_most, on=lookup_text or bool(assistant))
            how = How(guesser, stop, 128, lambda: False, temperature=0)
            logits = model.read(state, ids, lambda _: None)
            writer = model.write(state, logits, how)
            stream = writer.run()
            tokens = list(next(stream))
            mx.synchronize()
            start = time.perf_counter()
            for block in stream:
                tokens.extend(block)
            mx.synchronize()
            elapsed = time.perf_counter() - start
            result = dict(usage=dict(prompt_tokens=len(ids), completion_tokens=len(tokens)),
                          stats=dict(tokens_per_second=(len(tokens)-1)/elapsed,
                                     stop_reason='length' if len(tokens) == 128 else 'stop'),
                          choices=[dict(text=tokenizer.decode(tokens))])
            digest = hashlib.sha256(json.dumps(tokens, separators=(',', ':')).encode()).hexdigest()
            print('verified', writer.metal_steps, writer.tree_steps, digest, file=sys.stderr, flush=True)
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def bundled(helper, file, secret):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory() as temp:
        key = Path(temp) / 'key'
        key.write_text(secret + '\n')
        command = [helper / 'engines/llama-server', '--model', file, '--host', '127.0.0.1', '--port', str(port),
                   '--api-key-file', key, '--ctx-size', '2048', '--parallel', '1', '--n-gpu-layers', '999',
                   '--batch-size', '512', '--ubatch-size', '512', '--cache-ram', '0', '--offline']
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=sys.stderr)
        try:
            with httpx.Client(trust_env=False, headers={'Authorization':'Bearer '+secret}) as client:
                for _ in range(300):
                    if proc.poll() is not None:
                        raise RuntimeError('Server exited')
                    try:
                        if client.get(f'http://127.0.0.1:{port}/health').is_success:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(.15)
                else:
                    raise TimeoutError('Waiting for local llama-server')
            yield port
        finally:
            proc.terminate()
            proc.wait(timeout=20)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('service', choices=['Perigee', 'Bundled'])
    parser.add_argument('helper', type=Path)
    parser.add_argument('model', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--assistant', type=Path, help='Perigee only. Load DFlash2 and enable text lookup.')
    mode.add_argument('--lookup', action='store_true', help='Perigee only. Look up repeated text with no assistant.')
    parser.add_argument('--pause', type=int, default=0, help='Untimed seconds between requests for cooling')
    args = parser.parse_args()
    if args.pause < 0:
        parser.error('Pause must be nonnegative')
    if (args.assistant or args.lookup) and args.service != 'Perigee':
        parser.error('These decoding modes require Perigee')
    token = secrets.token_hex(24)
    service = (perigee(args.helper, args.model, token, args.assistant, lookup_text=args.lookup) if args.service == 'Perigee'
               else bundled(args.helper, args.model, token))
    with service as port:
        label = 'Perigee DFlash2' if args.assistant else 'Perigee lookup' if args.lookup else args.service
        subprocess.run([sys.executable, Path(__file__).with_name('services.py'), label, 'raw', str(port),
                        '--pause', str(args.pause)],
                       env=dict(os.environ, BENCHMARK_KEY=token), check=True)
