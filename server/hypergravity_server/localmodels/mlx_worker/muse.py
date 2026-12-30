"""The layers of Muse Glimmer, with the many small steps between its matrices put together.

The library needs about 35 steps for the norms, positions and gates of one layer. Each is tiny, but
starting one costs the graphics chip some microseconds, and there are 52 layers for every token.
Here they are five. The numbers are rounded where the library rounds them, so the answers stay the same.
"""

from __future__ import annotations

from typing import Any

import mlx.core as mx
import mlx.nn as nn

from . import pair
from .long import Long
from .verification import Tree
from .window import Window, causal

# Threads that share one token.
_THREADS = 512

# Takes what a layer has computed, brings it to its size, adds it to the token, and prepares the
# token for the next layer.
_ADD_AND_NORM = r"""
    const int row = int(threadgroup_position_in_grid.x);
    const uint me = thread_position_in_threadgroup.x;
    const device T* given = found + int64_t(row) * SIZE;
    const device T* old = before + int64_t(row) * SIZE;
    threadgroup float parts[THREADS / 32];
    float mine[(SIZE + THREADS - 1) / THREADS];

    float sum = 0.0f;
    for (uint i = me, n = 0; i < SIZE; i += THREADS, ++n) { mine[n] = float(given[i]); sum += mine[n] * mine[n]; }
    sum = simd_sum(sum);
    if (simd_is_first()) parts[simdgroup_index_in_threadgroup] = sum;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    float all = 0.0f;
    for (int n = 0; n < THREADS / 32; ++n) all += parts[n];
    const float by = rsqrt(all / SIZE + eps[0]);
    threadgroup_barrier(mem_flags::mem_threadgroup);

    sum = 0.0f;
    for (uint i = me, n = 0; i < SIZE; i += THREADS, ++n) {
        const T now = T(float(old[i]) + float(T(mine[n] * by * (1.0f + float(size_found[i])))));
        hidden[int64_t(row) * SIZE + i] = now;
        mine[n] = float(now);
        sum += mine[n] * mine[n];
    }
    sum = simd_sum(sum);
    if (simd_is_first()) parts[simdgroup_index_in_threadgroup] = sum;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    all = 0.0f;
    for (int n = 0; n < THREADS / 32; ++n) all += parts[n];
    const float then = rsqrt(all / SIZE + eps[1]);
    for (uint i = me, n = 0; i < SIZE; i += THREADS, ++n)
        next[int64_t(row) * SIZE + i] = T(mine[n] * then * (1.0f + float(size_next[i])));
"""

# Cuts a token into heads, brings each to its size, and turns it by its position.
_HEADS = r"""
    const int head = int(threadgroup_position_in_grid.x), row = int(threadgroup_position_in_grid.y);
    const int lane = int(thread_position_in_threadgroup.x);
    const device T* from = x + (int64_t(row) * HEADS + head) * SIZE;
    device T* to = out + (int64_t(head) * int(threadgroups_per_grid.y) + row) * SIZE;
    constexpr int HALF = SIZE / 2;
    float a[(HALF + 31) / 32], b[(HALF + 31) / 32], sum = 0.0f;
    for (int i = lane, n = 0; i < HALF; i += 32, ++n) {
        a[n] = float(from[i]);
        b[n] = float(from[i + HALF]);
        sum += a[n] * a[n] + b[n] * b[n];
    }
    const float by = rsqrt(simd_sum(sum) / SIZE + eps);
    for (int i = lane, n = 0; i < HALF; i += 32, ++n) {
        T one = T(a[n] * by), other = T(b[n] * by);
        if (SCALED) { one = T(float(one) * scale); other = T(float(other) * scale); }
        if (TURNED) {
            const float angle = TOKEN_POSITION * turns[i];
            const T c = T(precise::cos(angle)), s = T(precise::sin(angle));
            // Each product is rounded by itself, as the library does it.
            const float ac = float(T(float(one) * float(c))), bs = float(T(float(other) * float(s)));
            const float bc = float(T(float(other) * float(c))), as = float(T(float(one) * float(s)));
            one = T(ac - bs);
            other = T(bc + as);
        }
        to[i] = one;
        to[i + HALF] = other;
    }
"""

_add_and_norm = mx.fast.metal_kernel(
    name="hypergravity_muse_norms", input_names=["before", "found", "size_found", "size_next", "eps"],
    output_names=["hidden", "next"], source=_ADD_AND_NORM,
)
_heads = mx.fast.metal_kernel(
    name="hypergravity_muse_heads", input_names=["x", "turns", "position", "scale", "eps"],
    output_names=["out"], source=_HEADS.replace("TOKEN_POSITION", "(float(row) + position)"),
)
_tree_heads = mx.fast.metal_kernel(
    name="perigee_tree_heads", input_names=["x", "turns", "positions", "scale", "eps"],
    output_names=["out"], source=_HEADS.replace("TOKEN_POSITION", "positions[row]"),
)


def add_and_norm(before: mx.array, found: mx.array, norm: Any, then: Any) -> tuple[mx.array, mx.array]:
    """`before + norm(found)`, and `then` of that."""
    size = before.shape[-1]
    threads = min(_THREADS, size // 32 * 32)
    hidden, following = _add_and_norm(
        inputs=[before, found, norm.weight, then.weight, mx.array([norm.eps, then.eps], mx.float32)],
        template=[("T", before.dtype), ("SIZE", size), ("THREADS", threads)],
        grid=(threads * before.shape[-2], 1, 1), threadgroup=(threads, 1, 1),
        output_shapes=[before.shape] * 2, output_dtypes=[before.dtype] * 2,
    )
    return hidden, following


def heads(
    x: mx.array, count: int, *, eps: float, turns: mx.array | None, position: int | mx.array, scale: float = 1.0,
) -> mx.array:
    """From (1, tokens, all heads) to (1, heads, tokens, size)."""
    tokens, size = x.shape[1], x.shape[2] // count
    kernel = _tree_heads if isinstance(position, mx.array) else _heads
    pos = position if isinstance(position, mx.array) else float(position)
    return kernel(
        inputs=[x, mx.zeros((1,)) if turns is None else turns, pos, scale, eps],
        template=[("T", x.dtype), ("HEADS", count), ("SIZE", size), ("TURNED", turns is not None), ("SCALED", scale != 1)],
        grid=(32 * count, tokens, 1), threadgroup=(32, 1, 1),
        output_shapes=[(1, count, tokens, size)], output_dtypes=[x.dtype],
    )[0]


@mx.compile
def _gated(found: mx.array, gate: mx.array) -> mx.array:
    return found * mx.sigmoid(gate)


class QuickMuse:
    """Stands in for the library's text model, with its weights."""

    def __init__(self, model: Any) -> None:
        self._model = model
        self.layers = model.layers
        # While it reads, only what comes after the last token is wanted.
        self.last_only = False
        self.tree: Tree | None = None
        # Reads long texts with the Neural Engine beside the graphics chip.
        self.pair = pair.Pair(self.layers) if pair.fits(self.layers) else None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)

    def __call__(self, inputs: mx.array | None, cache: list[Any], inputs_embeds: mx.array | None = None, **_: Any) -> mx.array:
        model, watch, end = self._model, self.layers[0].watch, len(self.layers) - 1
        hidden = inputs_embeds if inputs_embeds is not None else model.embed_norm(model.embed_tokens(inputs))
        only = self.last_only and end not in watch.wanted
        if only and self.pair and self.pair.takes(hidden.shape[1]):
            return model.norm(self._read_with_both(hidden, cache, watch))
        x = self.layers[0].input_layernorm(hidden)
        for number, (layer, kept) in enumerate(zip(self.layers, cache, strict=True)):
            hidden, x = self._layer(number, hidden, x, kept, only and number == end)
            watch.passed(number, hidden)
        return model.norm(hidden)

    def _layer(self, number: int, hidden: mx.array, x: mx.array, kept: Any, last: bool) -> tuple[mx.array, mx.array]:
        """`x` is what was added up before, brought to its size. Gives back both for the next layer."""
        layer = self.layers[number]
        found = self._attend(layer, x, kept, last)
        if last:
            hidden = hidden[:, -1:]
        hidden, x = add_and_norm(hidden, found, layer.post_attention_layernorm, layer.pre_feedforward_layernorm)
        following = self.layers[min(number + 1, len(self.layers) - 1)].input_layernorm
        return add_and_norm(hidden, layer.mlp(x), layer.post_feedforward_layernorm, following)

    def _read_with_both(self, hidden: mx.array, cache: list[Any], watch: Any) -> mx.array:
        for kept in cache:
            if isinstance(kept, Window):
                kept.make_room(hidden.shape[1])
        pieces = self.pair.read(hidden, cache, lambda *given: self._attend(*given, last=False), add_and_norm, watch)
        # Of the first piece the last layer only keeps what others may look for.
        self._attend(self.layers[-1], pieces[0][1], cache[-1], last=True)
        return self._layer(len(self.layers) - 1, *pieces[1], cache[-1], last=True)[0]

    def _attend(self, layer: Any, x: mx.array, kept: Any, last: bool) -> mx.array:
        """What each token finds in those before it. With `last` only the last one looks, and the
        others are there to be found."""
        how, tokens = layer.self_attn, x.shape[1]
        turns = how.rope._frequencies if how.use_rope else None
        eps, position = how.qk_norm.eps, kept.offset
        window = self._model.sliding_window if layer.is_sliding else 0
        tree = self.tree
        if tree is not None:
            position = tree.positions(position)
        keys = heads(how.k_proj(x), how.n_kv_heads, eps=eps, turns=turns, position=position)
        values = how.v_proj(x).reshape(1, tokens, how.n_kv_heads, -1).transpose(0, 2, 1, 3)
        if isinstance(kept, Long):
            kept.add(keys, values)
            if last:
                x, position, tokens = x[:, -1:], position + tokens - 1, 1
            queries = heads(how.q_proj(x), how.n_heads, eps=eps, turns=turns, position=position, scale=how.qk_scale_factor)
            found = kept.find(queries, how.scale, last)
        else:
            keys, values = kept.update_and_fetch(keys, values)
            if last:
                x, position, tokens = x[:, -1:], position + tokens - 1, 1
                keys, values = (a[..., -window:, :] for a in (keys, values))
            queries = heads(how.q_proj(x), how.n_heads, eps=eps, turns=turns, position=position, scale=how.qk_scale_factor)
            if tree is not None:
                found = mx.fast.scaled_dot_product_attention(
                    queries, keys, values, scale=how.scale, mask=tree.mask(keys.shape[2], window),
                )
            else:
                found = causal(queries, keys, values, scale=how.scale, window=window)
        gate = how.gate_proj(x).reshape(1, tokens, how.n_heads, -1)
        return how.o_proj(_gated(found.transpose(0, 2, 1, 3), gate).reshape(1, tokens, -1))


def fits(model: Any) -> bool:
    """Whether this is the family, in the form these kernels were written for."""
    from mlx_vlm.models.rope_utils import EagerRoPE

    if type(model).__module__ != "mlx_vlm.models.muse_glimmer.language" or mx.default_device() != mx.gpu:
        return False
    # All products have to give numbers of one kind. Where a file mixes them, the library goes on in 32 bits.
    products = [part for layer in model.layers for part in layer.modules() if isinstance(part, nn.Linear | nn.QuantizedLinear)]
    if len({getattr(part, "scales", part.weight).dtype for part in (model.embed_tokens, *products)}) != 1:
        return False
    return model.sliding_attention_idx is not None and all(
        not layer.self_attn.use_rope or isinstance(layer.self_attn.rope, EagerRoPE) and layer.self_attn.rope.scale == 1
        and not layer.self_attn.rope.traditional
        for layer in model.layers
    )
