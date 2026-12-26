"""The experts of the mixture family while a long text is read.

Each of 2048 tokens asks 8 of 256 experts, so about 64 tokens ask the same one. The library sorts
copies of the tokens by expert, lets each 16 of them share the unpacking of a matrix, and brings the
answers back into the old order. Here the tokens stay where they are. A list says who asks whom, and
each SIMD group computes a block of 32 tokens and 32 outputs straight from the packed weights:

    chosen     whom each token asks, and how much that counts
    listed     for each expert the tokens that ask it, cut into blocks
    asked      the first half of the experts, two matrices at once
    said       the second half
    gathered   what the eight and the one that everybody asks have said to a token

How a token is computed does not depend on the others in its block.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from typing import Any

import mlx.core as mx
from mlx.utils import tree_flatten

from .mixture import CHOICE, kernel

# So many tokens at most share a block, and from so many on it pays.
BLOCK, LEAST = 32, 64

_CHOSEN = r"""
    const int lane = int(thread_index_in_simdgroup), n = int(thread_position_in_grid.y), words = int(threads_per_grid.y + 31) / 32;
    const float by = 1.0f;
"""
_WRITTEN = r"""
    if (lane >= SLOTS - 1) return;
    UNROLL for (int k = 0; k < SLOTS - 1; ++k) if (k == lane) {
        int slot = 0;
        UNROLL for (int j = 0; j < SLOTS - 1; ++j) slot += asked[j] < asked[k];
        atomic_store_explicit(&whom[n * (SLOTS - 1) + slot], asked[k], memory_order_relaxed);
        atomic_store_explicit(&shares[n * (SLOTS - 1) + slot], as_type<int>(worth[k] / all), memory_order_relaxed);
        atomic_fetch_or_explicit(&bits[asked[k] * words + n / 32], int(1u << (n % 32)), memory_order_relaxed);
    }
"""

# A single group, with one thread for each expert.
_LISTED = r"""
    threadgroup int many[EXPERTS];
    const int expert = int(thread_position_in_grid.x), words = int(bits_shape[1]);
    int mine = 0;
    for (int i = 0; i < words; ++i) mine += popcount(uint(bits[expert * words + i]));
    many[expert] = mine;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    int at = 0, block = 0;
    for (int e = 0; e < expert; ++e) { at += many[e]; block += (many[e] + BLOCK - 1) / BLOCK; }
    for (int done = 0; done < mine; done += BLOCK, ++block) {
        blocks[block * 3] = expert;
        blocks[block * 3 + 1] = at + done;
        blocks[block * 3 + 2] = min(BLOCK, mine - done);
    }
    for (int i = 0; i < words; ++i)
        for (uint left = uint(bits[expert * words + i]); left; left &= left - 1) {
            const int n = i * 32 + int(ctz(left));
            int slot = 0;
            UNROLL for (int k = 0; k < SLOTS - 1; ++k) slot += whom[n * (SLOTS - 1) + k] < expert;
            tokens[at] = n;
            places[n * (SLOTS - 1) + slot] = at++;
        }
"""

# Four blocks of 8 outputs, of one matrix or of two, for up to four times 8 tokens. The tokens stand in columns.
_BLOCK = r"""
template <typename T, int BITS, int SIZE, int MANY> inline void multiplied(
    const device uchar* thread (&weights)[4], const device T* thread (&scales)[4], const device T* thread (&biases)[4],
    const device T* thread (&from)[4][2], thread simdgroup_float8x8 (&sum)[4][4], int row) {
    for (int group = 0; group < SIZE / 64; ++group) {
        float scale[4], bias[4];
        UNROLL for (int w = 0; w < 4; ++w) { scale[w] = float(scales[w][group]); bias[w] = float(biases[w][group]); }
        for (int at = group * 64; at < group * 64 + 64; at += 8) {
            simdgroup_float8x8 packed[4], numbers[MANY];
            UNROLL for (int w = 0; w < 4; ++w) {
                const device uchar* two = weights[w] + at * BITS / 8;
                const float2 whole = BITS == 4 ? float2(two[0] & 15, two[0] >> 4) : float2(two[0], two[1]);
                const float2 now = fma(whole, scale[w], bias[w]);
                packed[w].thread_elements()[0] = now.x;
                packed[w].thread_elements()[1] = now.y;
            }
            UNROLL for (int i = 0; i < MANY; ++i) {
                numbers[i].thread_elements()[0] = float(from[i][0][at + row]);
                numbers[i].thread_elements()[1] = float(from[i][1][at + row]);
            }
            UNROLL for (int w = 0; w < 4; ++w) UNROLL for (int i = 0; i < MANY; ++i)
                simdgroup_multiply_accumulate(sum[w][i], packed[w], numbers[i], sum[w][i]);
        }
    }
}
"""
_BEGIN = r"""
    const int lane = int(thread_index_in_simdgroup), first = int(thread_position_in_grid.y) * OUTPUTS, block = int(thread_position_in_grid.z);
    const int expert = blocks[block * 3], start = blocks[block * 3 + 1], many = blocks[block * 3 + 2];
    if (!many) return;
    // A lane holds two numbers of 8 by 8 that stand beside each other: these are their row and the first one's column.
    const int row = (lane / 4 & 4) + lane / 2 % 4, column = (lane / 4 & 2) * 2 + lane % 2 * 2;
    const device uchar* weights[4];
    const device T* scales[4];
    const device T* biases[4];
    const device T* from[4][2];
    simdgroup_float8x8 sum[4][4];
"""
_MULTIPLY = r"""
    UNROLL for (int w = 0; w < 4; ++w) UNROLL for (int i = 0; i < 4; ++i) sum[w][i] = simdgroup_float8x8(0.0f);
    switch ((many + 7) / 8) {
        case 1: multiplied<T, BITS, SIZE, 1>(weights, scales, biases, from, sum, row); break;
        case 2: multiplied<T, BITS, SIZE, 2>(weights, scales, biases, from, sum, row); break;
        case 3: multiplied<T, BITS, SIZE, 3>(weights, scales, biases, from, sum, row); break;
        default: multiplied<T, BITS, SIZE, 4>(weights, scales, biases, from, sum, row);
    }
"""
_ASKED = r"""
    UNROLL for (int w = 0; w < 4; ++w) {
        const size_t line = size_t(expert) * WIDE + first + w % 2 * 8 + row;
        weights[w] = (const device uchar*)(w < 2 ? gate_w : up_w) + (line * SIZE + column) * BITS / 8;
        scales[w] = (w < 2 ? gate_scales : up_scales) + line * (SIZE / 64);
        biases[w] = (w < 2 ? gate_biases : up_biases) + line * (SIZE / 64);
    }
    UNROLL for (int i = 0; i < 4; ++i) UNROLL for (int e = 0; e < 2; ++e)
        from[i][e] = x + size_t(tokens[start + min(i * 8 + column + e, many - 1)]) * SIZE;
"""
_OPENED = r"""
    UNROLL for (int w = 0; w < 2; ++w) UNROLL for (int i = 0; i < 4; ++i) UNROLL for (int e = 0; e < 2; ++e) {
        const int n = i * 8 + column + e;
        if (n < many) out[size_t(start + n) * WIDE + first + w * 8 + row] = T(opened(sum[w][i].thread_elements()[e]) * sum[2 + w][i].thread_elements()[e]);
    }
"""
_SAID = r"""
    UNROLL for (int w = 0; w < 4; ++w) {
        const size_t line = size_t(expert) * WIDE + first + w * 8 + row;
        weights[w] = (const device uchar*)down_w + (line * SIZE + column) * BITS / 8;
        scales[w] = down_scales + line * (SIZE / 64);
        biases[w] = down_biases + line * (SIZE / 64);
    }
    UNROLL for (int i = 0; i < 4; ++i) UNROLL for (int e = 0; e < 2; ++e)
        from[i][e] = x + size_t(start + min(i * 8 + column + e, many - 1)) * SIZE;
"""
_KEPT = r"""
    UNROLL for (int w = 0; w < 4; ++w) UNROLL for (int i = 0; i < 4; ++i) UNROLL for (int e = 0; e < 2; ++e) {
        const int n = i * 8 + column + e;
        if (n < many) out[size_t(start + n) * WIDE + first + w * 8 + row] = T(sum[w][i].thread_elements()[e]);
    }
"""

_GATHERED = r"""
    const int at = int(thread_position_in_grid.x) * 4, n = int(thread_position_in_grid.y);
    float4 sum = float4(((const device vec<T, 4>*)(shared + size_t(n) * WIDE + at))[0]) * door(float(shared_door[n]));
    UNROLL for (int k = 0; k < SLOTS - 1; ++k) {
        const int place = n * (SLOTS - 1) + k;
        sum += float4(((const device vec<T, 4>*)(said + size_t(places[place]) * WIDE + at))[0]) * as_type<float>(shares[place]);
    }
    ((device vec<T, 4>*)(out + size_t(n) * WIDE + at))[0] = vec<T, 4>(sum);
"""


def answers(mlp: Any, x: mx.array) -> mx.array:
    """What the experts of a layer say to many tokens."""
    given, many = x.reshape(-1, x.shape[-1]), mlp.switch_mlp
    count, size = given.shape
    slots, experts, wide, kind = mlp.top_k + 1, many.num_experts, many.gate_proj.weight.shape[1], x.dtype
    asks = count * (slots - 1)
    whom, shares, bits = kernel("chosen", "wishes", "whom shares bits", _CHOSEN, CHOICE, _WRITTEN, atomic=True)(
        inputs=[mlp.gate(given)], template=[("SLOTS", slots), ("EXPERTS", experts)],
        grid=(32, count, 1), threadgroup=(32, 8, 1), init_value=0,
        output_shapes=[(asks,), (asks,), (experts, -(-count // 32))], output_dtypes=[mx.int32] * 3,
    )
    blocks = asks // BLOCK + experts
    tokens, places, cut = kernel("listed", "whom bits", "tokens places blocks", _LISTED)(
        inputs=[whom, bits], template=[("SLOTS", slots), ("EXPERTS", experts), ("BLOCK", BLOCK)],
        grid=(experts, 1, 1), threadgroup=(experts, 1, 1), init_value=0,
        output_shapes=[(asks,), (asks,), (blocks, 3)], output_dtypes=[mx.int32] * 3,
    )
    how = [("T", kind), ("BITS", many.gate_proj.bits)]
    first = [a for layer in (many.gate_proj, many.up_proj) for a in (layer.weight, layer.scales, layer.biases)]
    half = kernel(
        "many_asked", "x tokens blocks gate_w gate_scales gate_biases up_w up_scales up_biases", "out",
        _BEGIN, _ASKED, _MULTIPLY, _OPENED, head=_BLOCK,
    )(
        inputs=[given, tokens, cut, *first], template=[*how, ("SIZE", size), ("WIDE", wide), ("OUTPUTS", 16)],
        grid=(32, wide // 16, blocks), threadgroup=(32, 8, 1), output_shapes=[(asks, wide)], output_dtypes=[kind],
    )[0]
    down = many.down_proj
    said = kernel("many_said", "x blocks down_w down_scales down_biases", "out", _BEGIN, _SAID, _MULTIPLY, _KEPT, head=_BLOCK)(
        inputs=[half, cut, down.weight, down.scales, down.biases], template=[*how, ("SIZE", wide), ("WIDE", size), ("OUTPUTS", 32)],
        grid=(32, size // 32, blocks), threadgroup=(32, 8, 1), output_shapes=[(asks, size)], output_dtypes=[kind],
    )[0]
    return kernel("many_gathered", "said places shares shared shared_door", "out", _GATHERED)(
        inputs=[said, places, shares, mlp.shared_expert(given), mlp.shared_expert_gate(given)],
        template=[("T", kind), ("WIDE", size), ("SLOTS", slots)],
        grid=(size // 4, count, 1), threadgroup=(min(256, size // 4), 1, 1), output_shapes=[given.shape], output_dtypes=[kind],
    )[0].reshape(x.shape)


def _base(mlp: Any) -> type:
    cls = type(mlp)
    return getattr(cls, "_taught_base", cls)


def _packed(layer: Any) -> bool:
    return (
        isinstance(layer, dict) and getattr(layer, "bits", 0) in (4, 8) and getattr(layer, "group_size", 0) == 64
        and getattr(layer, "mode", "affine") == "affine" and layer.get("biases") is not None and "bias" not in layer
    )


def _fits(mlp: Any) -> bool:
    if mlp is None or _base(mlp).__module__ != "mlx_vlm.models.qwen3_5_moe.language":
        return False
    many = getattr(mlp, "switch_mlp", None)
    gate, shared, shared_gate = (getattr(mlp, name, None) for name in ("gate", "shared_expert", "shared_expert_gate"))
    if many is None or gate is None or shared is None or shared_gate is None or not getattr(mlp, "norm_topk_prob", False):
        return False
    top_k, count = getattr(mlp, "top_k", 0), getattr(many, "num_experts", 0)
    if not (isinstance(top_k, int) and isinstance(count, int) and 1 <= top_k <= min(32, count) and count <= 1024):
        return False
    projs = tuple(getattr(many, name, None) for name in ("gate_proj", "up_proj", "down_proj"))
    if not all(_packed(one) for one in projs):
        return False
    bits = projs[0].bits
    if any(one.bits != bits or one.weight.ndim != 3 or one.weight.shape[0] != count for one in projs):
        return False
    wide, size = projs[0].weight.shape[1], projs[2].weight.shape[1]
    if not (
        wide > 0 and wide % 64 == 0 and size > 0 and size % 64 == 0
        and projs[1].weight.shape == projs[0].weight.shape
        and projs[0].weight.shape[2] == size * bits // 32 and projs[2].weight.shape[2] == wide * bits // 32
        and projs[0].scales.shape == projs[1].scales.shape == (count, wide, size // 64)
        and projs[2].scales.shape == (count, size, wide // 64)
        and all(one.biases.shape == one.scales.shape for one in projs)
    ):
        return False
    shared_down = getattr(shared, "down_proj", None)
    if (
        getattr(gate, "weight", None) is None or gate.weight.shape[0] != count
        or getattr(shared_gate, "weight", None) is None or shared_gate.weight.shape[0] != 1
        or getattr(shared_down, "weight", None) is None or shared_down.weight.shape[0] != size
    ):
        return False
    kinds = {a.dtype for _, a in tree_flatten(mlp.parameters()) if mx.issubdtype(a.dtype, mx.floating)}
    return len(kinds) == 1 and next(iter(kinds)) in (mx.bfloat16, mx.float16, mx.float32)


@lru_cache
def _subclass(base: type) -> type:
    class _Experts(base):  # type: ignore[valid-type, misc]
        __slots__ = ()
        _taught_base = base

        def __call__(self, x: mx.array, *given: Any, **named: Any) -> mx.array:
            if (
                not self.training and not given and not named and x.ndim == 3 and x.shape[0] == 1
                and x.shape[1] >= LEAST and x.shape[-1] == self.switch_mlp.down_proj.weight.shape[1]
                and x.dtype == self.switch_mlp.gate_proj.scales.dtype and mx.default_device() == mx.gpu
            ):
                return answers(self, x)
            return super().__call__(x, *given, **named)

    _Experts.__name__ = base.__name__
    _Experts.__qualname__ = base.__qualname__
    return _Experts


def teach(layers: Sequence[Any]) -> bool:
    """Gives each layer's experts a subclass that uses these kernels for long texts."""
    if not layers or mx.default_device() != mx.gpu:
        return False
    mlps = [getattr(layer, "mlp", None) for layer in layers]
    if not all(_fits(mlp) for mlp in mlps):
        return False
    for mlp in mlps:
        mlp.__class__ = _subclass(_base(mlp))
    return True
