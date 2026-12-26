"""Captures rotated queries, keys, values, and attention outputs of full layers, and measures how
the attention weight is spread.

    python bench/rows.py <model folder> --out <folder> [--tokens 65536] [--layers 4] [--ask 2048] [--seed 1]

Loads the model and builds a text of whole Python standard library modules as `bench/right.py` does.
During the reading of the last `--ask` tokens, wraps `--layers` evenly spaced full-attention layers
to catch rotated queries, all kept keys and values, and the attention output before the last
projection, then writes `layer-NN.safetensors` and `facts.json` and prints a spread table.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import mlx.core as mx
import numpy as np

HERE = Path(__file__).resolve().parent
for _folder in (str(HERE.parent / "server"), str(HERE)):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import right  # noqa: E402
import texts  # noqa: E402

PROGRESS_SECONDS = 10.0
TILE_SIZES = (64, 256, 1024)
THRESHOLDS = (0.99, 0.999, 0.9999)
THRESHOLD_LABELS = {0.99: "99", 0.999: "99.9", 0.9999: "99.99"}
BOUND_TILE_SIZE = 256
ROTATED_DIMS = (16, 32, 64)
SAFE_EPS = 0.001
SAMPLE_ROWS = 256
FIRST_TOKENS = 64
LAST_TOKENS = 4096
DIFF_WARN_LIMIT = 0.02
# Cap on one 32-bit score tensor so softmax and analysis stay well below 3 GB on the GPU.
_SCORE_BUDGET_BYTES = 128 * 1024 * 1024


# --- Layer inspection and selection ------------------------------------------------------------


def model_layers(machine: Any) -> list[Any]:
    """The decoder layer list of `machine`, whether `QuickMuse` is active or not."""
    quick = getattr(machine, "_quick", None)
    if quick is not None:
        return list(quick.layers)
    words = machine.words
    for part in (words, getattr(words, "model", None), getattr(words, "backbone", None)):
        if part is not None and hasattr(part, "layers"):
            return list(part.layers)
    raise RuntimeError("could not find layers on model")


def _raw_layer(layer: Any) -> Any:
    """Unwraps `watch._Layer` so attribute replacement reaches the actual module."""
    return getattr(layer, "layer", layer)


def is_full_layer(layer: Any) -> bool:
    """True for layers that attend over all kept tokens rather than a sliding window or state."""
    raw = _raw_layer(layer)
    if getattr(raw, "is_sliding", False) or getattr(raw, "is_linear", False):
        return False
    return hasattr(raw, "self_attn")


def select_full_layers(layers: Sequence[Any], count: int) -> list[int]:
    """Picks `count` full-attention layer indices spread evenly from the first to the last."""
    if count <= 0:
        raise ValueError("layer count must be positive")
    full = [idx for idx, layer in enumerate(layers) if is_full_layer(layer)]
    if not full:
        raise ValueError("model has no full-attention layers")
    if count >= len(full):
        return full
    if count == 1:
        return [full[0]]
    span = len(full) - 1
    denom = count - 1
    return [full[(2 * i * span + denom) // (2 * denom)] for i in range(count)]


def layer_name(index: int) -> str:
    return f"layer-{index:02d}"


def _read_config(model_dir: Path | None) -> dict[str, Any]:
    if model_dir is None:
        return {}
    try:
        data = json.loads((model_dir / "config.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def detect_family(machine: Any, model_dir: Path | None = None) -> str:
    config = _read_config(model_dir)
    inner = config.get("text_config") if isinstance(config.get("text_config"), dict) else {}
    if found := str(config.get("model_type") or inner.get("model_type") or ""):
        return found
    for obj in (
        getattr(machine.network, "config", None),
        getattr(machine.words, "args", None),
        getattr(machine.words, "config", None),
    ):
        if obj is not None and (found := getattr(obj, "model_type", "")):
            return str(found)
    return type(machine.words).__module__


def detect_rope_base(layer: Any, model_dir: Path | None = None) -> float | None:
    """Base of the rotary embedding for `layer`, or `None` when the layer does not rotate."""
    attn = _raw_layer(layer).self_attn
    if hasattr(attn, "use_rope") and not attn.use_rope:
        return None
    rope = getattr(attn, "rope", None)
    if rope is None:
        rope = getattr(attn, "rotary_emb", None)
    if rope is None:
        return None
    for attr in ("base", "theta"):
        val = getattr(rope, attr, None)
        if isinstance(val, int | float) and val > 0:
            return float(val)
    for attr in ("_frequencies", "inv_freq"):
        freqs = getattr(rope, attr, None)
        if freqs is not None:
            arr = np.asarray(freqs.astype(mx.float32), dtype=np.float64).ravel()
            if arr.size >= 2 and arr[0] > 0 and arr[-1] > 0 and arr[0] != arr[-1]:
                ratio = arr[0] / arr[-1] if arr[0] > arr[-1] else arr[-1] / arr[0]
                return float(ratio ** (arr.size / (arr.size - 1)))
    config = _read_config(model_dir)
    inner = config.get("text_config") if isinstance(config.get("text_config"), dict) else {}
    for part in (inner, config):
        if isinstance(val := part.get("rope_theta"), int | float) and val > 0:
            return float(val)
        params = part.get("rope_parameters")
        if isinstance(params, dict):
            for branch in (params.get("full_attention"), params):
                if isinstance(branch, dict) and isinstance(val := branch.get("rope_theta"), int | float) and val > 0:
                    return float(val)
    return None


def _dtype_name(dtype: Any) -> str:
    return str(dtype).removeprefix("mlx.core.")


# --- Attention wrapper and capture -------------------------------------------------------------


class CatchAttention:
    """Wraps one layer's attention to catch rotated queries and pre-projection attention output."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._chunks: list[tuple[int, mx.array, mx.array]] = []
        self.scale: float | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def record(self, position: int, queries: mx.array, found: mx.array, scale: float) -> None:
        # Discard anything at or past `position` so a Neural Engine fallback retry never duplicates rows.
        self._chunks = [chunk for chunk in self._chunks if chunk[0] < position]
        q_saved = queries[0] + 0
        out_saved = found[0] + 0
        mx.async_eval(q_saved, out_saved)
        self._chunks.append((position, q_saved, out_saved))
        self.scale = float(scale)

    def attend_quick(self, x: mx.array, kept: Any, last: bool, window: int) -> mx.array:
        """Runs the same steps as `QuickMuse._attend`, capturing all rows even when `last` is set."""
        from hypergravity_server.localmodels.mlx_worker import muse
        from hypergravity_server.localmodels.mlx_worker.long import Long
        from hypergravity_server.localmodels.mlx_worker.window import causal

        how, tokens = self._inner, x.shape[1]
        turns = how.rope._frequencies if how.use_rope else None
        eps, position = how.qk_norm.eps, kept.offset
        keys = muse.heads(how.k_proj(x), how.n_kv_heads, eps=eps, turns=turns, position=position)
        values = how.v_proj(x).reshape(1, tokens, how.n_kv_heads, -1).transpose(0, 2, 1, 3)
        if isinstance(kept, Long):
            kept.add(keys, values)
            queries = muse.heads(how.q_proj(x), how.n_heads, eps=eps, turns=turns, position=position, scale=how.qk_scale_factor)
            found = kept.find(queries, how.scale, last=False)
        else:
            keys, values = kept.update_and_fetch(keys, values)
            queries = muse.heads(how.q_proj(x), how.n_heads, eps=eps, turns=turns, position=position, scale=how.qk_scale_factor)
            found = causal(queries, keys, values, scale=how.scale, window=window)
        self.record(position, queries, found, how.scale)
        if last:
            x, found, tokens = x[:, -1:], found[:, :, -1:], 1
        gate = how.gate_proj(x).reshape(1, tokens, how.n_heads, -1)
        return how.o_proj(muse._gated(found.transpose(0, 2, 1, 3), gate).reshape(1, tokens, -1))

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        cache = kwargs.get("cache")
        if cache is None:
            cache = next((arg for arg in args[1:] if hasattr(arg, "offset")), None)
        position = int(cache.offset) if cache is not None else 0
        prev = mx.fast.scaled_dot_product_attention

        def intercept(q: mx.array, k: Any, v: Any, *a: Any, **kw: Any) -> mx.array:
            out = prev(q, k, v, *a, **kw)
            scale = kw["scale"] if "scale" in kw else a[0]
            self.record(position, q, out, float(scale))
            return out

        mx.fast.scaled_dot_product_attention = intercept
        try:
            return self._inner(*args, **kwargs)
        finally:
            mx.fast.scaled_dot_product_attention = prev

    def taken(self) -> tuple[mx.array, mx.array, float]:
        if not self._chunks or self.scale is None:
            raise RuntimeError("attention wrapper captured no rows")
        self._chunks.sort(key=lambda item: item[0])
        if len(self._chunks) == 1:
            q, out = self._chunks[0][1], self._chunks[0][2]
        else:
            q = mx.concatenate([item[1] for item in self._chunks], axis=1)
            out = mx.concatenate([item[2] for item in self._chunks], axis=1)
        mx.eval(q, out)
        return q, out, self.scale


def capture_layers(
    machine: Any,
    token_ids: Sequence[int],
    layer_indices: Sequence[int],
    ask: int,
    *,
    say: Callable[[str], None] = lambda line: print(line, flush=True),
) -> tuple[dict[int, dict[str, Any]], int]:
    """Reads `token_ids` and catches queries, keys, values, and attention outputs on `layer_indices`
    during the last `ask` tokens."""
    total = len(token_ids)
    if total == 0:
        raise ValueError("token sequence must not be empty")
    if ask <= 0:
        raise ValueError("ask must be positive")
    unique_indices = list(dict.fromkeys(layer_indices))
    if not unique_indices:
        raise ValueError("layer_indices must not be empty")
    ask = min(ask, total)
    first_pos = total - ask

    layers = model_layers(machine)
    state = machine.fresh()
    began = time.monotonic()
    last_said = began

    def on_read(done: int) -> None:
        nonlocal last_said
        now = time.monotonic()
        if now - last_said >= PROGRESS_SECONDS:
            last_said = now
            pct = 100.0 * done / max(1, total)
            say(f"reading {done}/{total} tokens ({pct:.0f}%, {now - began:.0f}s)")

    if first_pos > 0:
        machine.read(state, token_ids[:first_pos], on_read)

    # Wrap only the chosen layers for the last `ask` tokens and restore everything in `finally`.
    originals: dict[int, tuple[Any, Any]] = {}
    wrappers: dict[int, CatchAttention] = {}
    quick = getattr(machine, "_quick", None)
    had_attend = quick is not None and "_attend" in quick.__dict__
    saved_attend = quick.__dict__.get("_attend") if quick is not None else None
    saved_few = getattr(machine, "_few", None)

    try:
        for idx in unique_indices:
            raw = _raw_layer(layers[idx])
            orig = raw.self_attn
            wrapper = CatchAttention(orig)
            originals[idx] = (raw, orig)
            wrappers[idx] = wrapper
            raw.self_attn = wrapper

        if quick is not None:
            orig_attend = quick._attend

            def wrapped_attend(layer: Any, x: mx.array, kept: Any, last: bool) -> mx.array:
                attn = layer.self_attn
                if isinstance(attn, CatchAttention):
                    window = quick._model.sliding_window if layer.is_sliding else 0
                    return attn.attend_quick(x, kept, last, window)
                return orig_attend(layer, x, kept, last)

            quick._attend = wrapped_attend

        if saved_few is not None:
            # Ensure short tails still pass through `layer.self_attn` rather than compiled decode kernels.
            machine._few = None

        machine.read(state, token_ids[first_pos:], lambda done: on_read(first_pos + done))
    finally:
        for raw, orig in originals.values():
            raw.self_attn = orig
        if quick is not None:
            if had_attend:
                quick._attend = saved_attend
            elif "_attend" in quick.__dict__:
                del quick._attend
        if saved_few is not None:
            machine._few = saved_few

    say(f"read {total} tokens in {time.monotonic() - began:.1f}s")

    captured: dict[int, dict[str, Any]] = {}
    for idx in unique_indices:
        q, engine_out, scale = wrappers[idx].taken()
        kept = state.caches[idx]
        k_all, v_all = kept.state
        if k_all is None or v_all is None:
            raise RuntimeError(f"layer {idx} cache is empty after reading")
        k = k_all[0, :, :total, :] + 0
        v = v_all[0, :, :total, :] + 0
        mx.eval(k, v)
        captured[idx] = {
            "queries": q,
            "keys": k,
            "values": v,
            "engine_out": engine_out,
            "scale": scale,
        }

    del state
    mx.clear_cache()
    return captured, first_pos


# --- 32-bit plain softmax and verification -----------------------------------------------------


def plain_softmax_answers(
    queries: mx.array,
    keys: mx.array,
    values: mx.array,
    scale: float,
    first_pos: int,
    *,
    tick: Callable[[str], None] | None = None,
) -> mx.array:
    """Computes causal attention answers in float32 in pieces so peak GPU memory stays small."""
    heads, ask, size = queries.shape
    key_heads, tokens, _ = keys.shape
    per_kv = heads // key_heads
    max_elems = max(1, _SCORE_BUDGET_BYTES // 4)
    row_chunk = min(ask, 256)
    if row_chunk * tokens > max_elems:
        row_chunk = max(1, max_elems // max(1, tokens))
    head_chunk = max(1, min(per_kv, max_elems // max(1, row_chunk * tokens)))

    k_pos = mx.arange(tokens, dtype=mx.int32)[None, :]
    out_heads: list[mx.array] = []
    done_heads = 0

    for kv_h in range(key_heads):
        k32 = keys[kv_h].astype(mx.float32)
        v32 = values[kv_h].astype(mx.float32)
        h_base = kv_h * per_kv
        for h_off in range(0, per_kv, head_chunk):
            h0 = h_base + h_off
            h1 = min(h_base + per_kv, h0 + head_chunk)
            hc = h1 - h0
            row_parts: list[mx.array] = []
            for r0 in range(0, ask, row_chunk):
                r1 = min(ask, r0 + row_chunk)
                rc = r1 - r0
                q32 = queries[h0:h1, r0:r1, :].astype(mx.float32)
                scores = (q32.reshape(hc * rc, size) @ k32.T).reshape(hc, rc, tokens) * scale
                q_pos = (first_pos + mx.arange(r0, r1, dtype=mx.int32))[:, None]
                scores = mx.where(k_pos <= q_pos, scores, mx.array(-float("inf"), mx.float32))
                weights = mx.softmax(scores, axis=-1)
                part = (weights.reshape(hc * rc, tokens) @ v32).reshape(hc, rc, size)
                mx.eval(part)
                row_parts.append(part)
                del scores, weights
            group_out = row_parts[0] if len(row_parts) == 1 else mx.concatenate(row_parts, axis=1)
            mx.eval(group_out)
            out_heads.append(group_out)
            done_heads += hc
            if tick is not None:
                tick(f"32-bit softmax {done_heads}/{heads} heads")
        del k32, v32
        mx.clear_cache()

    answers = out_heads[0] if len(out_heads) == 1 else mx.concatenate(out_heads, axis=0)
    mx.eval(answers)
    return answers


def max_row_relative_diff(engine_out: mx.array, answers: mx.array) -> float:
    """Largest L2 relative difference between `engine_out` and `answers` across all (head, row) pairs."""
    ref = answers.astype(mx.float32)
    diff = engine_out.astype(mx.float32) - ref
    num = mx.sqrt(mx.sum(diff * diff, axis=-1))
    den = mx.sqrt(mx.sum(ref * ref, axis=-1))
    bad = (~mx.isfinite(num)) | (~mx.isfinite(den))
    finite_rel = mx.where(
        den > 0,
        num / den,
        mx.where(num > 0, mx.array(float("inf"), mx.float32), mx.array(0.0, mx.float32)),
    )
    rel = mx.where(bad, mx.array(float("inf"), mx.float32), finite_rel)
    return float(mx.max(rel).item())


def format_diff_line(name: str, rel_diff: float) -> str:
    if not math.isfinite(rel_diff):
        return f"{name}: MAX ROW RELATIVE DIFF IS NOT FINITE ({rel_diff}): SOMETHING WAS CAUGHT AT THE WRONG PLACE"
    pct = 100.0 * rel_diff
    if rel_diff > DIFF_WARN_LIMIT:
        return f"{name}: MAX ROW RELATIVE DIFF {pct:.2f}% IS ABOVE 2%: SOMETHING WAS CAUGHT AT THE WRONG PLACE"
    return f"{name}: max row relative diff {pct:.3f}%"


# --- Attention spread and safe pruning bounds --------------------------------------------------


def key_eigenvectors(keys_one_head: mx.array) -> mx.array:
    """Orthogonal columns ordered by descending second moment of `keys_one_head` (tokens, size)."""
    k32 = keys_one_head.astype(mx.float32)
    second = (k32.T @ k32) / float(max(1, k32.shape[0]))
    mx.eval(second)
    mat = np.asarray(second, dtype=np.float64)
    mat = 0.5 * (mat + mat.T)
    _, evecs = np.linalg.eigh(mat)
    # Reverse to descending eigenvalue order.
    ordered = np.ascontiguousarray(evecs[:, ::-1], dtype=np.float32)
    return mx.array(ordered)


def tile_ball_stats(k32: mx.array, tile_size: int = BOUND_TILE_SIZE) -> tuple[mx.array, mx.array, mx.array]:
    """For each tile of `tile_size` keys: mean vector, Euclidean radius, and max key norm."""
    tokens, size = k32.shape
    num_tiles = (tokens + tile_size - 1) // tile_size
    pad = num_tiles * tile_size - tokens
    k_pad = k32 if pad == 0 else mx.pad(k32, [(0, pad), (0, 0)])
    k_tiles = k_pad.reshape(num_tiles, tile_size, size)
    valid = (mx.arange(num_tiles * tile_size, dtype=mx.int32) < tokens).reshape(num_tiles, tile_size)
    counts = mx.sum(valid.astype(mx.float32), axis=1, keepdims=True)
    means = mx.sum(k_tiles, axis=1) / mx.maximum(counts, mx.array(1.0, mx.float32))
    diff = k_tiles - means[:, None, :]
    dist = mx.sqrt(mx.sum(diff * diff, axis=-1))
    radius = mx.max(mx.where(valid, dist, mx.array(0.0, mx.float32)), axis=-1)
    norms = mx.sqrt(mx.sum(k_tiles * k_tiles, axis=-1))
    max_norm = mx.max(mx.where(valid, norms, mx.array(0.0, mx.float32)), axis=-1)
    mx.eval(means, radius, max_norm)
    return means, radius, max_norm


def rotated_tile_rest_max(k_rot: mx.array, dims: Sequence[int], tile_size: int = BOUND_TILE_SIZE) -> dict[int, mx.array]:
    """Longest trailing rest norm in each tile for every leading dimension count in `dims`."""
    tokens, size = k_rot.shape
    num_tiles = (tokens + tile_size - 1) // tile_size
    pad = num_tiles * tile_size - tokens
    k_pad = k_rot if pad == 0 else mx.pad(k_rot, [(0, pad), (0, 0)])
    k_tiles = k_pad.reshape(num_tiles, tile_size, size)
    valid = (mx.arange(num_tiles * tile_size, dtype=mx.int32) < tokens).reshape(num_tiles, tile_size)
    out: dict[int, mx.array] = {}
    for d in dims:
        d_eff = min(d, size)
        if d_eff < size:
            rest = k_tiles[:, :, d_eff:]
            rest_len = mx.sqrt(mx.sum(rest * rest, axis=-1))
            out[d] = mx.max(mx.where(valid, rest_len, mx.array(0.0, mx.float32)), axis=-1)
        else:
            out[d] = mx.zeros((num_tiles,), mx.float32)
    mx.eval(*out.values())
    return out


def safe_drop_mask(
    bound_scores: mx.array,
    tile_weights: mx.array,
    lse: mx.array,
    n_valid: mx.array,
    eps: float = SAFE_EPS,
) -> mx.array:
    """Boolean mask `(hc, R, M)` of tiles that can be left out while keeping the sum of their
    greatest possible weights strictly below `eps` times the known weight of the kept tiles."""
    valid = n_valid > 0
    log_n = mx.log(mx.maximum(n_valid, 1).astype(mx.float32))
    log_b = bound_scores + log_n[None, :, :] - lse[..., None]
    sort_key = mx.where(valid[None, :, :], log_b, mx.array(float("inf"), mx.float32))
    order = mx.argsort(sort_key, axis=-1)
    log_b_sorted = mx.take_along_axis(log_b, order, axis=-1)
    w_sorted = mx.take_along_axis(tile_weights, order, axis=-1)
    valid_sorted = mx.take_along_axis(mx.broadcast_to(valid[None, :, :], bound_scores.shape), order, axis=-1)
    # Clamp log_b before exp so huge bounds never overflow to inf; exp(40) is far above any eps.
    b_sorted = mx.where(
        valid_sorted,
        mx.exp(mx.minimum(log_b_sorted, mx.array(40.0, mx.float32))),
        mx.array(0.0, mx.float32),
    )
    w_sorted = mx.where(valid_sorted, w_sorted, mx.array(0.0, mx.float32))
    drop_bound = mx.cumsum(b_sorted, axis=-1)
    rev_cum = mx.cumsum(w_sorted[..., ::-1], axis=-1)[..., ::-1]
    kept_weight = mx.concatenate([rev_cum[..., 1:], mx.zeros((*w_sorted.shape[:-1], 1), mx.float32)], axis=-1)
    can_drop_sorted = valid_sorted & (drop_bound < eps * kept_weight)
    inv_order = mx.argsort(order, axis=-1)
    return mx.take_along_axis(can_drop_sorted, inv_order, axis=-1)


def ball_drop_mask(
    q32: mx.array,
    means: mx.array,
    radius: mx.array,
    tile_k_norm: mx.array,
    tile_weights: mx.array,
    lse: mx.array,
    n_valid: mx.array,
    scale: float,
    eps: float = SAFE_EPS,
) -> mx.array:
    """Boolean mask `(hc, R, M)` of tiles left out safely using each tile's mean and radius."""
    hc, n_rows, size = q32.shape
    num_tiles = means.shape[0]
    q_norm = mx.sqrt(mx.sum(q32 * q32, axis=-1))
    margin = 2e-6 * scale * q_norm[..., None] * tile_k_norm[None, None, :]
    center = (q32.reshape(hc * n_rows, size) @ means.T).reshape(hc, n_rows, num_tiles)
    u_ball = scale * (center + q_norm[..., None] * radius[None, None, :]) + margin
    return safe_drop_mask(u_ball, tile_weights, lse, n_valid, eps)


def rotated_drop_mask(
    q_rot: mx.array,
    k_rot: mx.array,
    rest_max: mx.array,
    tile_k_norm: mx.array,
    causal_mask: mx.array,
    tile_weights: mx.array,
    lse: mx.array,
    n_valid: mx.array,
    dims: int,
    scale: float,
    tile_size: int = BOUND_TILE_SIZE,
    eps: float = SAFE_EPS,
) -> mx.array:
    """Boolean mask `(hc, R, M)` of tiles left out safely using the leading `dims` rotated directions."""
    hc, n_rows, size = q_rot.shape
    tokens = k_rot.shape[0]
    num_tiles = rest_max.shape[0]
    pad = num_tiles * tile_size - tokens
    d_eff = min(dims, size)
    # Orthogonal rotation preserves query length, so ||q_rot|| equals ||q||.
    q_norm = mx.sqrt(mx.sum(q_rot * q_rot, axis=-1))
    margin = 2e-6 * scale * q_norm[..., None] * tile_k_norm[None, None, :]
    lead = (q_rot[..., :d_eff].reshape(hc * n_rows, d_eff) @ k_rot[:, :d_eff].T).reshape(hc, n_rows, tokens)
    lead_masked = mx.where(causal_mask[None, :, :], lead, mx.array(-float("inf"), mx.float32))
    if pad > 0:
        lead_masked = mx.pad(lead_masked, [(0, 0), (0, 0), (0, pad)], constant_values=-float("inf"))
    lead_max = mx.max(lead_masked.reshape(hc, n_rows, num_tiles, tile_size), axis=-1)
    lead_max = mx.where((n_valid > 0)[None, :, :], lead_max, mx.array(0.0, mx.float32))
    if d_eff < size:
        q_rest = q_rot[..., d_eff:]
        q_rest_norm = mx.sqrt(mx.sum(q_rest * q_rest, axis=-1))
    else:
        q_rest_norm = mx.zeros((hc, n_rows), mx.float32)
    u_rot = scale * (lead_max + q_rest_norm[..., None] * rest_max[None, None, :]) + margin
    return safe_drop_mask(u_rot, tile_weights, lse, n_valid, eps)


def sample_row_indices(ask: int, seed: int, count: int = SAMPLE_ROWS) -> list[int]:
    """Deterministic sample of up to `count` distinct asked-row indices."""
    take = min(count, ask)
    if take == ask:
        return list(range(ask))
    return sorted(random.Random(seed).sample(range(ask), take))


def _summary(values: np.ndarray, *, lower_is_worse: bool) -> dict[str, float]:
    percentile = 10.0 if lower_is_worse else 90.0
    return {
        "mean": float(np.mean(values)),
        "worst_tenth": float(np.percentile(values, percentile)),
    }


def analyze_layer(
    queries: mx.array,
    keys: mx.array,
    scale: float,
    first_pos: int,
    seed: int = 1,
    *,
    sample_count: int = SAMPLE_ROWS,
    tick: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Computes tile coverage, position weights, and safe pruning bounds over sampled asked rows."""
    heads, ask, size = queries.shape
    key_heads, tokens, _ = keys.shape
    per_kv = heads // key_heads
    rows = sample_row_indices(ask, seed, sample_count)
    n_rows = len(rows)

    row_idx = mx.array(rows, dtype=mx.int32)
    row_pos = mx.array([first_pos + r for r in rows], dtype=mx.int32)
    k_pos = mx.arange(tokens, dtype=mx.int32)
    causal_mask = k_pos[None, :] <= row_pos[:, None]
    last_start = mx.maximum(mx.array(FIRST_TOKENS, mx.int32), row_pos - (LAST_TOKENS - 1))[:, None]
    is_last = (k_pos[None, :] >= last_start) & causal_mask
    is_first = (k_pos[None, :] < FIRST_TOKENS) & causal_mask
    is_rest = causal_mask & (~is_first) & (~is_last)

    num_tiles_by_size = {t: (tokens + t - 1) // t for t in TILE_SIZES}
    valid_tiles_by_size = {t: row_pos // t + 1 for t in TILE_SIZES}
    tile_valid_by_size = {
        t: mx.arange(num_tiles_by_size[t], dtype=mx.int32)[None, :] < valid_tiles_by_size[t][:, None]
        for t in TILE_SIZES
    }
    m_bound = num_tiles_by_size[BOUND_TILE_SIZE]
    tile_starts_bound = mx.arange(m_bound, dtype=mx.int32) * BOUND_TILE_SIZE
    n_valid_bound = mx.clip((row_pos[:, None] + 1) - tile_starts_bound[None, :], 0, BOUND_TILE_SIZE)
    valid_tiles_bound_f = valid_tiles_by_size[BOUND_TILE_SIZE].astype(mx.float32)

    max_elems = max(1, _SCORE_BUDGET_BYTES // 4)
    head_chunk = max(1, min(per_kv, max_elems // max(1, n_rows * tokens)))

    tile_shares: dict[int, dict[float, list[np.ndarray]]] = {
        t: {p: [] for p in THRESHOLDS} for t in TILE_SIZES
    }
    group_shares: dict[int, list[np.ndarray]] = {t: [] for t in TILE_SIZES}
    first_weights: list[np.ndarray] = []
    last_weights: list[np.ndarray] = []
    rest_weights: list[np.ndarray] = []
    safe_rot: dict[int, list[np.ndarray]] = {d: [] for d in ROTATED_DIMS}
    safe_ball: list[np.ndarray] = []

    done_heads = 0
    for kv_h in range(key_heads):
        k32 = keys[kv_h].astype(mx.float32)
        means, radius, tile_k_norm = tile_ball_stats(k32, BOUND_TILE_SIZE)
        basis = key_eigenvectors(k32)
        k_rot = k32 @ basis
        mx.eval(k_rot)
        rest_max = rotated_tile_rest_max(k_rot, ROTATED_DIMS, BOUND_TILE_SIZE)

        group_needs = {
            t: mx.zeros((n_rows, num_tiles_by_size[t]), dtype=mx.bool_) for t in TILE_SIZES
        }

        h_base = kv_h * per_kv
        for h_off in range(0, per_kv, head_chunk):
            h0 = h_base + h_off
            h1 = min(h_base + per_kv, h0 + head_chunk)
            hc = h1 - h0
            q_sub = queries[h0:h1][:, row_idx, :].astype(mx.float32)

            scores = (q_sub.reshape(hc * n_rows, size) @ k32.T).reshape(hc, n_rows, tokens) * scale
            masked = mx.where(causal_mask[None, :, :], scores, mx.array(-float("inf"), mx.float32))
            lse = mx.logsumexp(masked, axis=-1)
            weights = mx.exp(masked - lse[..., None])
            del scores, masked

            w_first = mx.sum(weights[..., : min(FIRST_TOKENS, tokens)], axis=-1)
            w_last = mx.sum(mx.where(is_last[None, :, :], weights, mx.array(0.0, mx.float32)), axis=-1)
            w_rest = mx.sum(mx.where(is_rest[None, :, :], weights, mx.array(0.0, mx.float32)), axis=-1)
            mx.eval(w_first, w_last, w_rest, lse)
            first_weights.append(np.asarray(w_first, dtype=np.float64).ravel())
            last_weights.append(np.asarray(w_last, dtype=np.float64).ravel())
            rest_weights.append(np.asarray(w_rest, dtype=np.float64).ravel())

            tile_w_bound: mx.array | None = None
            for t in TILE_SIZES:
                nt = num_tiles_by_size[t]
                pad = nt * t - tokens
                w_pad = weights if pad == 0 else mx.pad(weights, [(0, 0), (0, 0), (0, pad)])
                tile_w = w_pad.reshape(hc, n_rows, nt, t).sum(axis=-1)
                if t == BOUND_TILE_SIZE:
                    tile_w_bound = tile_w
                t_valid = tile_valid_by_size[t]
                v_tiles = valid_tiles_by_size[t]
                sort_key = mx.where(t_valid[None, :, :], -tile_w, mx.array(1.0, mx.float32))
                order = mx.argsort(sort_key, axis=-1)
                sorted_w = mx.take_along_axis(tile_w, order, axis=-1)
                cum = mx.cumsum(sorted_w, axis=-1)
                total_w = mx.sum(tile_w, axis=-1, keepdims=True)
                v_tiles_f = v_tiles[None, :].astype(mx.float32)
                for p in THRESHOLDS:
                    # Relative tolerance absorbs float32 cumsum rounding at exact uniform ties.
                    tol = (1.0 - p) * 1e-3
                    needed = mx.sum(cum < (p * total_w - tol), axis=-1) + 1
                    needed = mx.minimum(needed, v_tiles[None, :])
                    share = needed.astype(mx.float32) / v_tiles_f
                    mx.eval(share)
                    tile_shares[t][p].append(np.asarray(share, dtype=np.float64).ravel())
                    if p == 0.999:
                        inv_order = mx.argsort(order, axis=-1)
                        head_needs = inv_order < needed[..., None]
                        group_needs[t] = group_needs[t] | mx.any(head_needs, axis=0)
                        mx.eval(group_needs[t])

            assert tile_w_bound is not None
            mx.eval(tile_w_bound)
            del weights

            # Center + radius bound without rotation (256-key tiles).
            ball_drop = ball_drop_mask(
                q_sub, means, radius, tile_k_norm, tile_w_bound, lse, n_valid_bound, scale, SAFE_EPS
            )
            ball_share = mx.sum(ball_drop, axis=-1).astype(mx.float32) / valid_tiles_bound_f[None, :]
            mx.eval(ball_share)
            safe_ball.append(np.asarray(ball_share, dtype=np.float64).ravel())

            # Rotated leading-direction bounds (16, 32, 64 directions, 256-key tiles).
            q_rot = (q_sub.reshape(hc * n_rows, size) @ basis).reshape(hc, n_rows, size)
            for d in ROTATED_DIMS:
                rot_drop = rotated_drop_mask(
                    q_rot,
                    k_rot,
                    rest_max[d],
                    tile_k_norm,
                    causal_mask,
                    tile_w_bound,
                    lse,
                    n_valid_bound,
                    d,
                    scale,
                    BOUND_TILE_SIZE,
                    SAFE_EPS,
                )
                rot_share = mx.sum(rot_drop, axis=-1).astype(mx.float32) / valid_tiles_bound_f[None, :]
                mx.eval(rot_share)
                safe_rot[d].append(np.asarray(rot_share, dtype=np.float64).ravel())
                del rot_drop

            done_heads += hc
            if tick is not None:
                tick(f"analyzing {done_heads}/{heads} heads")

        for t in TILE_SIZES:
            g_share = mx.sum(group_needs[t], axis=-1).astype(mx.float32) / valid_tiles_by_size[t].astype(mx.float32)
            mx.eval(g_share)
            group_shares[t].append(np.asarray(g_share, dtype=np.float64).ravel())

        del k32, k_rot, means, radius, tile_k_norm, rest_max
        mx.clear_cache()

    tiles_report: dict[str, Any] = {}
    for t in TILE_SIZES:
        entry: dict[str, Any] = {}
        for p in THRESHOLDS:
            entry[THRESHOLD_LABELS[p]] = _summary(np.concatenate(tile_shares[t][p]), lower_is_worse=False)
        entry["group_99.9"] = _summary(np.concatenate(group_shares[t]), lower_is_worse=False)
        tiles_report[str(t)] = entry

    safe_report: dict[str, Any] = {
        "tile_size": BOUND_TILE_SIZE,
        "weight_bound": SAFE_EPS,
    }
    for d in ROTATED_DIMS:
        safe_report[f"rotated_{d}"] = _summary(np.concatenate(safe_rot[d]), lower_is_worse=True)
    safe_report["ball"] = _summary(np.concatenate(safe_ball), lower_is_worse=True)

    return {
        "sampled_rows": n_rows,
        "tiles": tiles_report,
        "where": {
            "first_64": float(np.mean(np.concatenate(first_weights))),
            "last_4096": float(np.mean(np.concatenate(last_weights))),
            "rest": float(np.mean(np.concatenate(rest_weights))),
        },
        "safe_left_out": safe_report,
    }


# --- Table formatting --------------------------------------------------------------------------


def _pct(value: float) -> str:
    return f"{100.0 * value:5.1f}%"


def format_table(facts: dict[str, Any]) -> str:
    """One line per layer and kind so a reader sees at once which way leaves out the most."""
    lines = [
        f"{'layer':<10} {'kind':<10} {'left out':>8} {'worst10':>8}  details",
    ]
    spread = facts["spread"]
    for name in facts["layers"]:
        info = spread[name]
        for t in TILE_SIZES:
            td = info["tiles"][str(t)]
            # Oracle upper bound on tiles left out at 99.9% weight for this tile size.
            left_mean = 1.0 - td["99.9"]["mean"]
            left_worst = 1.0 - td["99.9"]["worst_tenth"]
            details = (
                f"need: 99%={_pct(td['99']['mean']).strip()}({_pct(td['99']['worst_tenth']).strip()})"
                f"  99.9%={_pct(td['99.9']['mean']).strip()}({_pct(td['99.9']['worst_tenth']).strip()})"
                f"  99.99%={_pct(td['99.99']['mean']).strip()}({_pct(td['99.99']['worst_tenth']).strip()})"
                f"  grp99.9%={_pct(td['group_99.9']['mean']).strip()}({_pct(td['group_99.9']['worst_tenth']).strip()})"
            )
            lines.append(f"{name:<10} {f'tile {t}':<10} {_pct(left_mean):>8} {_pct(left_worst):>8}  {details}")
        safe = info["safe_left_out"]
        for d in ROTATED_DIMS:
            sd = safe[f"rotated_{d}"]
            lines.append(
                f"{name:<10} {f'rot {d}':<10} {_pct(sd['mean']):>8} {_pct(sd['worst_tenth']):>8}  "
                f"safe 256-key tiles (<{SAFE_EPS:g} weight)"
            )
        bd = safe["ball"]
        lines.append(
            f"{name:<10} {'ball':<10} {_pct(bd['mean']):>8} {_pct(bd['worst_tenth']):>8}  "
            f"safe 256-key tiles (<{SAFE_EPS:g} weight)"
        )
        where = info["where"]
        lines.append(
            f"{name:<10} {'weight':<10} {'-':>8} {'-':>8}  "
            f"first 64={_pct(where['first_64']).strip()}  "
            f"rest={_pct(where['rest']).strip()}  "
            f"last 4096={_pct(where['last_4096']).strip()}"
        )
    return "\n".join(lines)


# --- Orchestration and CLI ---------------------------------------------------------------------


def run(
    machine: Any,
    token_ids: Sequence[int],
    out_dir: Path,
    *,
    num_layers: int = 4,
    ask: int = 2048,
    seed: int = 1,
    model_dir: Path | None = None,
    modules: Sequence[tuple[str, str]] | None = None,
    say: Callable[[str], None] = lambda line: print(line, flush=True),
) -> dict[str, Any]:
    """Captures selected full layers, verifies 32-bit softmax, saves safetensors and `facts.json`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    layers = model_layers(machine)
    chosen = select_full_layers(layers, num_layers)
    captured, first_pos = capture_layers(machine, token_ids, chosen, ask, say=say)

    family = detect_family(machine, model_dir)
    mlx_version = str(getattr(mx, "__version__", ""))
    names = [layer_name(idx) for idx in chosen]
    first_idx = chosen[0]
    first_item = captured[first_idx]
    heads, ask_actual, head_size = (int(v) for v in first_item["queries"].shape)
    key_heads, total_tokens, _ = (int(v) for v in first_item["keys"].shape)
    top_scale = float(first_item["scale"])
    top_rope_base = detect_rope_base(layers[first_idx], model_dir)

    began = time.monotonic()
    last_said = began

    def tick(label: str) -> None:
        nonlocal last_said
        now = time.monotonic()
        if now - last_said >= PROGRESS_SECONDS:
            last_said = now
            say(f"{label} ({now - began:.0f}s)")

    spread: dict[str, Any] = {}
    for idx, name in zip(chosen, names, strict=True):
        item = captured.pop(idx)
        q, k, v, engine_out = item["queries"], item["keys"], item["values"], item["engine_out"]
        scale = float(item["scale"])
        rope_base = detect_rope_base(layers[idx], model_dir)

        answers = plain_softmax_answers(q, k, v, scale, first_pos, tick=lambda msg, n=name: tick(f"{n}: {msg}"))
        rel_diff = max_row_relative_diff(engine_out, answers)
        say(format_diff_line(name, rel_diff))

        file_name = f"{name}.safetensors"
        mx.save_safetensors(
            str(out_dir / file_name),
            {"queries": q, "keys": k, "values": v, "answers": answers},
        )
        del answers, engine_out, v
        mx.clear_cache()

        layer_stats = analyze_layer(
            q,
            k,
            scale,
            first_pos,
            seed=seed,
            tick=lambda msg, n=name: tick(f"{n}: {msg}"),
        )
        spread[name] = {
            "file": file_name,
            "layer_index": idx,
            "dtype": _dtype_name(q.dtype),
            "scale": scale,
            "rope_base": rope_base,
            "max_row_rel_diff": rel_diff if math.isfinite(rel_diff) else None,
            **layer_stats,
        }
        del q, k
        mx.clear_cache()

    facts: dict[str, Any] = {
        "family": family,
        "layers": names,
        "heads": heads,
        "key_heads": key_heads,
        "head_size": head_size,
        "scale": top_scale,
        "rope_base": top_rope_base,
        "first_position": first_pos,
        "tokens": total_tokens,
        "ask": ask_actual,
        "sampled_rows": min(SAMPLE_ROWS, ask_actual),
        "seed": seed,
        "mlx_version": mlx_version,
        "spread": spread,
    }
    if modules is not None:
        facts["text"] = texts.identity() | {"modules": [mod_name for mod_name, _ in modules]}

    (out_dir / "facts.json").write_text(json.dumps(facts, indent=2, allow_nan=False), "utf-8")
    say("")
    say(format_table(facts))
    return facts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Captures full-layer queries, keys, values, and attention spread statistics."
    )
    parser.add_argument("model", type=Path, help="folder of the MLX model")
    parser.add_argument("--out", type=Path, required=True, help="folder to write safetensors and facts.json")
    parser.add_argument("--tokens", type=int, default=65536, help="approximate token count of the code text")
    parser.add_argument("--layers", type=int, default=4, help="number of full-attention layers to capture")
    parser.add_argument("--ask", type=int, default=2048, help="number of trailing tokens to capture queries for")
    parser.add_argument("--seed", type=int, default=1, help="random seed for sampling 256 asked rows")
    args = parser.parse_args(argv)
    if args.tokens <= 0:
        parser.error("--tokens must be positive")
    if args.layers <= 0:
        parser.error("--layers must be positive")
    if args.ask <= 0:
        parser.error("--ask must be positive")

    say = lambda line: print(line, flush=True)  # noqa: E731
    machine, tokens, _ = right.load_model(args.model, None, say)
    quick = getattr(machine, "_quick", None)
    initial_pair = quick.pair if quick is not None else None
    try:
        code_text, modules = right.build_text(args.tokens, tokens.encode)
        token_ids = tokens.encode(code_text)
        run(
            machine,
            token_ids,
            args.out,
            num_layers=args.layers,
            ask=args.ask,
            seed=args.seed,
            model_dir=args.model,
            modules=modules,
            say=say,
        )
    finally:
        current_pair = quick.pair if quick is not None else None
        right._close_pair(initial_pair)
        if current_pair is not None and current_pair is not initial_pair:
            right._close_pair(current_pair)
        if quick is not None:
            quick.pair = None
        machine.rest()
    return 0


if __name__ == "__main__":
    sys.exit(main())
