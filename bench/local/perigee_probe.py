"""Probe one Glimmer checkpoint in isolation. No assistant, training or cached answers.

Run from the repository root with PYTHONPATH=server. See README.md for what
these microbenchmarks include. These numbers are not serving latencies.
"""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time


def traffic(folder):
    """Byte counts for this model's dense text path from the actual shard headers."""
    sizes = defaultdict(int)
    for shard in sorted(folder.glob('*.safetensors')):
        with shard.open('rb') as f:
            length = int.from_bytes(f.read(8), 'little')
            if not 0 < length < 100_000_000:
                raise ValueError('Invalid checkpoint header size')
            meta = json.loads(f.read(length))
        for key, tensor in meta.items():
            if key == '__metadata__':
                continue
            begin, end = tensor['data_offsets']
            if key.startswith('language_model.model.embed_tokens.'):
                group = 'input_table'
            elif key.startswith('language_model.'):
                group = 'active_text'
            else:
                group = 'other'
            sizes[group] += end - begin
    if not all(sizes[k] for k in ('active_text', 'input_table', 'other')):
        raise ValueError('Expected separate Glimmer text, embedding and vision tensors')
    return dict(sizes)


def projections(machine, mx):
    """Replay the real matrices on dummy activations. Deliberately skip dependencies."""
    layers = machine.words.layers
    if len(layers) != 52 or not machine._quick:
        raise ValueError('Use Glimmer 1.5 30B with QuickMuse on Metal')
    groups = []
    for layer in layers:
        a, f = layer.self_attn, layer.mlp
        groups.extend([(a.q_proj, a.k_proj, a.v_proj, a.gate_proj), (a.o_proj,),
                       (f.gate_proj, f.up_proj), (f.down_proj,)])
    groups.append((machine.words.lm_head,))
    mx.random.seed(42)
    inputs = {p.weight.shape[1]: mx.random.normal((1, 1, p.weight.shape[1] * 8)).astype(p.scales.dtype)
              for group in groups for p in group}
    mx.eval(*inputs.values())

    def run(parts):
        work = [p(inputs[p.weight.shape[1]]) for p in parts]
        mx.synchronize()
        start = time.perf_counter()
        mx.eval(work)
        mx.synchronize()
        return (time.perf_counter() - start) * 1000, work

    full = [p for group in groups for p in group]
    run(full)
    print('all_projection_ms', statistics.median(run(full)[0] for _ in range(11)), flush=True)

    # Limit temporary copies to eight layers. Use the same bits, scales and biases.
    from copy import copy
    selected = [g for g in groups[:32] if len(g) > 1]
    plain = [p for group in selected for p in group]
    packed = []
    for group in selected:
        if not all(p.bits == 4 and p.group_size == 64 and p.mode == 'affine' and 'bias' not in p for p in group):
            raise ValueError('Incompatible projections')
        combined = copy(group[0])
        for key in ('weight', 'scales', 'biases'):
            combined[key] = mx.concatenate([p[key] for p in group], axis=0)
            mx.eval(combined[key])
        packed.append(combined)
    _, reference = run(plain)
    _, candidate = run(packed)
    split = [x for y, group in zip(candidate, selected, strict=True)
             for x in mx.split(y, [sum(p.weight.shape[0] for p in group[:j]) for j in range(1, len(group))], axis=-1)]
    same = all(mx.array_equal(x, y).item() for x, y in zip(reference, split, strict=True))
    times = [[], []]
    for rep in range(20):
        for i in (rep % 2, 1 - rep % 2):
            times[i].append(run(packed if i else plain)[0])
    print('eight_layers_separate_packed_ms', *(statistics.median(t) for t in times), 'equal', same, flush=True)


def row_cost(machine, mx, tokens):
    from hypergravity_server.localmodels.mlx_worker.verification import Tree

    state = machine.fresh()
    machine.read(state, tokens, lambda _: None)
    before = state.place()
    candidates = {n: mx.array(tokens[-n:]) for n in [1, 2, 4, 6, 8]}
    # Anchor with two branches. Each row sees only its own ancestors and itself.
    parents = [-1, 0, 0, 1, 2, 3, 4, 5]
    depths = [0, 1, 1, 2, 2, 3, 3, 4]
    bits = [1, 3, 5, 11, 21, 43, 85, 171]
    tree = Tree(candidates[8], mx.array(parents), mx.array(depths), mx.array(bits))
    costs = {key: [] for key in [*candidates, 'tree8']}
    for rep in range(13):
        for key in (reversed(costs) if rep % 2 else costs):
            logits = machine.step_tree(state, tree) if key == 'tree8' else machine.step(state, candidates[key])
            chosen = mx.argmax(logits, axis=-1)
            mx.synchronize()
            start = time.perf_counter()
            mx.eval(chosen)
            mx.synchronize()
            elapsed = (time.perf_counter() - start) * 1000
            machine.watch.taken()
            state.return_to(before)
            if rep:
                costs[key].append(elapsed)
    print('step_ms', {str(k): round(statistics.median(t), 3) for k, t in costs.items()}, flush=True)


def check_lookup(machine, mx, tokenizer, tasks):
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup
    from hypergravity_server.localmodels.mlx_worker.work import How

    out = csv.writer(sys.stdout, lineterminator='\n')
    out.writerow(['task','mode','prefill_ms','decode_ms','steps','accepted','output_ids_sha256','matching_prefix'])
    for i, (task, prompt) in enumerate(tasks.items()):
        ids = tokenizer.encode(prompt, add_special_tokens=False).ids
        results = {}
        order = ['direct','lookup','pairs']
        for mode in (order if i % 2 == 0 else order[::-1]):
            state = machine.fresh()
            lookup = Lookup(pairs=mode == 'pairs')
            lookup.add(ids)
            lookup.begin(ids[-32:])
            guesser = Guesser(lookup, Costs(), 0, on=mode != 'direct')
            how = How(guesser, frozenset(), 128, lambda: False, temperature=0)
            mx.synchronize()
            start = time.perf_counter()
            logits = machine.read(state, ids, lambda _: None)
            writer = machine.write(state, logits, how)
            stream = writer.run()
            answer = list(next(stream))
            mx.synchronize()
            first = time.perf_counter()
            for block in stream:
                answer.extend(block)
            mx.synchronize()
            elapsed = time.perf_counter() - first
            assert len(answer) == 128
            results[mode] = (answer, round((first-start)*1000, 3), round(elapsed*1000, 3), writer.steps, writer.guessed)
        for mode, (ids, *stats) in results.items():
            digest = hashlib.sha256(json.dumps(ids, separators=(',', ':')).encode()).hexdigest()
            prefix = next((i for i, (a,b) in enumerate(zip(ids, results['direct'][0], strict=True)) if a != b), len(ids))
            out.writerow([task, mode, *stats, digest, prefix])
        sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('helper', type=Path)
    parser.add_argument('model', type=Path)
    parser.add_argument('--lookup', action='store_true')
    args = parser.parse_args()
    sys.path[:0] = [str(args.helper / 'engines/mlx'), str(Path('bench').resolve())]
    import mlx.core as mx
    from tokenizers import Tokenizer
    from nanoattention import TASKS
    from hypergravity_server.localmodels.mlx_worker.networks import open_networks

    open_networks()
    from hypergravity_server.localmodels.mlx_worker.machine import Machine

    model = Machine(args.model, lambda _: None, 2048)
    assert model.helper is None and not model.mixture
    tokenizer = Tokenizer.from_file(str(args.model/'tokenizer.json'))
    if args.lookup:
        check_lookup(model, mx, tokenizer, TASKS)
    else:
        print('bytes', traffic(args.model), flush=True)
        row_cost(model, mx, tokenizer.encode(TASKS['code'], add_special_tokens=False).ids)
        projections(model, mx)


if __name__ == '__main__':
    main()
