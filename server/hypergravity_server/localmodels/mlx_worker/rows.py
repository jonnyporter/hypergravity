"""Products of 1 to 16 tokens with packed weights, always computed in the same order.

A step with guesses has up to 16 rows. The library computes a row in another order when it is alone
than among others, so its last digits differ, and now and then another word wins. Here every row goes
through one fixed chain: 64 numbers at a time, in eight passes, then the parts in a fixed tree. So a
token gets the same numbers whether it was guessed or not.

It is quicker too. A weight is masked where it stands in its word, which makes it too large by a power
of two, and the input is made smaller by the same one beforehand. Both fit into 16 bits without loss.

This way of computing comes from TensorFold and mlx-serve (MIT, see mac/licenses). New are the
16 bits, and that products with the same input share what is prepared.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Any

import mlx.core as mx
import mlx.nn as nn

MOST = 16
# Up to so many rows it takes longest to bring the weights, and number by number is the quicker way.
FEW = 3

# Two numbers of 16 bits stand in each word of the input, and 32 / BITS weights in one of theirs.
_COMMON = r"""
#define UNROLL _Pragma("clang loop unroll(full)")
inline float number(uint4 v, int n) {
    const uint word = v[n / 2];
    return as_type<float>((n % 2) ? (word & 0xFFFF0000u) : (word << 16));
}
inline float sum_of(uint4 v, float one) {
    float sum = number(v, 0);
    for (int n = 1; n < 8; ++n) sum = fma(number(v, n), one, sum);
    return sum;
}
inline float2 all_eight(float2 v, float one) {
    v = fma(float2(simd_shuffle_xor(v.x, ushort(2)), simd_shuffle_xor(v.y, ushort(2))), one, v);
    v = fma(float2(simd_shuffle_xor(v.x, ushort(4)), simd_shuffle_xor(v.y, ushort(4))), one, v);
    return fma(float2(simd_shuffle_xor(v.x, ushort(16)), simd_shuffle_xor(v.y, ushort(16))), one, v);
}
// Weight number `pass` of eight, as it stands in its word, and what makes up for that.
template <int BITS> inline float weight(uint word, int pass) { return float(word & (((1u << BITS) - 1u) << (BITS * pass % 32))); }
template <int BITS> inline float smaller(int pass) { return as_type<float>(uint(127 - BITS * pass % 32) << 23); }
"""

# Each thread of a SIMD group holds two neighbours of an 8 x 8 matrix: this row, and these columns.
_PLACE = r"""
    const int lane = int(thread_index_in_simdgroup), quarter = lane / 4;
    const int row = (quarter & 4) + (lane / 2) % 4, column = (quarter & 2) * 2 + (lane % 2) * 2;
    const float one = ONE[0];
    constexpr int GROUPS = SIZE / 64;
"""

# The tokens, eight at a time: 8 x 8 numbers for each of the eight passes, and the sum of each group.
_PREPARE = _PLACE + r"""
    const int unit = int(threadgroup_position_in_grid.x) * 4 + int(simdgroup_index_in_threadgroup);
    const int tokens = x_shape[0], tile = unit / GROUPS, group = unit % GROUPS;
    if (tile >= (tokens + 7) / 8) return;
    const int first = 8 * tile + column, second = first + 1;
    const device uint4* from = (const device uint4*)x + 8 * group + row;
    const uint4 a = from[size_t(min(first, tokens - 1)) * (SIZE / 8)], b = from[size_t(min(second, tokens - 1)) * (SIZE / 8)];
    device vec<S, 2>* to = (device vec<S, 2>*)pieces + size_t(unit) * 256 + lane;
    UNROLL for (int pass = 0; pass < 8; ++pass) to[32 * pass] = vec<S, 2>(float2(number(a, pass), number(b, pass)) * smaller<BITS>(pass));
    const float2 both = all_eight(float2(sum_of(a, one), sum_of(b, one)), one);
    if (row == 0) {
        if (first < tokens) sums[size_t(first) * GROUPS + group] = both.x;
        if (second < tokens) sums[size_t(second) * GROUPS + group] = both.y;
    }
"""

# Each SIMD group takes every PARTS-th group of numbers, for TILES times 8 outputs of HIGH times 8 tokens.
_MATRICES = _PLACE + r"""
    const int tokens = sums_shape[0], me = int(simdgroup_index_in_threadgroup);
    const int begin = int(threadgroup_position_in_grid.x) * 8 * TILES, first = int(threadgroup_position_in_grid.y) * 8 * HIGH;
    threadgroup float parts[PARTS * HIGH * TILES * 64];
    const device vec<S, 2>* input[HIGH];
    float2 all[HIGH][TILES];
    UNROLL for (int h = 0; h < HIGH; ++h) {
        input[h] = (const device vec<S, 2>*)pieces + size_t(min(first / 8 + h, (tokens + 7) / 8 - 1)) * GROUPS * 256 + lane;
        UNROLL for (int t = 0; t < TILES; ++t) all[h][t] = 0.0f;
    }
    for (int group = me; group < GROUPS; group += PARTS) {
        uint words[TILES][BITS / 2];
        UNROLL for (int t = 0; t < TILES; ++t) {
            const device uint* from = (const device uint*)w + size_t(begin + 8 * t + row) * (SIZE / 32 * BITS) + 2 * BITS * group + BITS / 4 * column;
            if (BITS == 4) {
                const uint2 two = *(const device uint2*)from;
                words[t][0] = two.x; words[t][1] = two.y;
            } else {
                const uint4 four = *(const device uint4*)from;
                words[t][0] = four.x; words[t][1] = four.y; words[t][2] = four.z; words[t][3] = four.w;
            }
        }
        simdgroup_float8x8 found[HIGH][TILES];
        UNROLL for (int h = 0; h < HIGH; ++h) UNROLL for (int t = 0; t < TILES; ++t) found[h][t] = simdgroup_float8x8(0.0f);
        UNROLL for (int pass = 0; pass < 8; ++pass) {
            simdgroup_matrix<S, 8, 8> given[HIGH];
            UNROLL for (int h = 0; h < HIGH; ++h) {
                const vec<S, 2> v = input[h][size_t(group) * 256 + 32 * pass];
                given[h].thread_elements()[0] = v.x;
                given[h].thread_elements()[1] = v.y;
            }
            UNROLL for (int t = 0; t < TILES; ++t) {
                simdgroup_matrix<S, 8, 8> weights;
                weights.thread_elements()[0] = S(weight<BITS>(words[t][BITS * pass / 32], pass));
                weights.thread_elements()[1] = S(weight<BITS>(words[t][BITS / 4 + BITS * pass / 32], pass));
                UNROLL for (int h = 0; h < HIGH; ++h) simdgroup_multiply_accumulate(found[h][t], weights, given[h], found[h][t]);
            }
        }
        float2 sum[HIGH];
        UNROLL for (int h = 0; h < HIGH; ++h) {
            const int one_row = min(first + 8 * h + column, tokens - 1), other = min(first + 8 * h + column + 1, tokens - 1);
            sum[h] = float2(sums[size_t(one_row) * GROUPS + group], sums[size_t(other) * GROUPS + group]);
        }
        UNROLL for (int t = 0; t < TILES; ++t) {
            const size_t place = size_t(begin + 8 * t + row) * GROUPS + group;
            const float scale = float(scales[place]), bias = float(biases[place]);
            UNROLL for (int h = 0; h < HIGH; ++h) {
                const float2 v = float2(found[h][t].thread_elements()[0], found[h][t].thread_elements()[1]);
                all[h][t] = fma(bias, sum[h], fma(scale, v, all[h][t]));
            }
        }
    }
    constexpr int COUNT = HIGH * TILES * 64;
    UNROLL for (int h = 0; h < HIGH; ++h) UNROLL for (int t = 0; t < TILES; ++t)
        *(threadgroup float2*)(parts + me * COUNT + (h * TILES + t) * 64 + 2 * lane) = all[h][t];
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (int i = me * 32 + lane; i < COUNT; i += PARTS * 32) {
        float v[PARTS];
        UNROLL for (int n = 0; n < PARTS; ++n) v[n] = parts[n * COUNT + i];
        for (int step = 1; step < PARTS; step *= 2) for (int n = 0; n + step < PARTS; n += 2 * step) v[n] = fma(v[n + step], one, v[n]);
        // Where the thread that wrote this one stood.
        const int there = (i % 64) / 2, part = there / 4;
        const int token = first + 8 * (i / (TILES * 64)) + (part & 2) * 2 + (there % 2) * 2 + i % 2;
        if (token < tokens) out[size_t(token) * WIDE + begin + 8 * (i / 64 % TILES) + (part & 4) + (there / 2) % 4] = T(v[0]);
    }
"""

# The same sums for one to three tokens. Each thread takes one PARTS-th of the groups, for EACH outputs.
_NUMBERS = r"""
    constexpr int GROUPS = SIZE / 64, SLOTS = 32 / PARTS;
    const int lane = int(thread_index_in_simdgroup), part = lane % PARTS, me = int(simdgroup_index_in_threadgroup);
    const int begin = (int(threadgroup_position_in_grid.x) * TEAM + me) * SLOTS * EACH + lane / PARTS;
    const float one = ONE[0];
    threadgroup float input[TOKENS][AT_ONCE * 72];
    const device uint4* words[EACH];
    size_t place[EACH];
    float all[EACH][TOKENS];
    UNROLL for (int e = 0; e < EACH; ++e) {
        const size_t output = size_t(min(begin + SLOTS * e, WIDE - 1));
        place[e] = output * GROUPS;
        words[e] = (const device uint4*)(w + output * (SIZE / 32 * BITS));
        UNROLL for (int r = 0; r < TOKENS; ++r) all[e][r] = 0.0f;
    }
    for (int from = 0; from < GROUPS; from += AT_ONCE) {
        const int many = min(AT_ONCE, GROUPS - from);
        threadgroup_barrier(mem_flags::mem_threadgroup);
        for (int i = me * 32 + lane; i < TOKENS * many * 8; i += TEAM * 32) {
            const int r = i / (many * 8), group = i / 8 % many, n = i % 8;
            const uint4 v = ((const device uint4*)x)[size_t(r) * (SIZE / 8) + 8 * (from + group) + n];
            UNROLL for (int pass = 0; pass < 8; ++pass) input[r][group * 72 + 8 * pass + n] = number(v, pass) * smaller<BITS>(pass);
            input[r][group * 72 + 64 + n] = sum_of(v, one);
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
        for (int group = from + part; group < from + many; group += PARTS) {
            uint word[EACH][2 * BITS];
            UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int q = 0; q < BITS / 2; ++q) {
                const uint4 four = words[e][BITS / 2 * group + q];
                UNROLL for (int n = 0; n < 4; ++n) word[e][4 * q + n] = four[n];
            }
            const int at = (group - from) * 72;
            float found[EACH][TOKENS];
            UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int r = 0; r < TOKENS; ++r) found[e][r] = 0.0f;
            UNROLL for (int pass = 0; pass < 8; ++pass) {
                float weights[EACH][8];
                UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int n = 0; n < 8; ++n)
                    weights[e][n] = weight<BITS>(word[e][(8 * n + pass) * BITS / 32], pass);
                UNROLL for (int r = 0; r < TOKENS; ++r) {
                    const threadgroup float4* given = (const threadgroup float4*)(input[r] + at + 8 * pass);
                    const float4 low = given[0], high = given[1];
                    UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int n = 0; n < 8; ++n)
                        found[e][r] = fma(n < 4 ? low[n % 4] : high[n % 4], weights[e][n], found[e][r]);
                }
            }
            UNROLL for (int r = 0; r < TOKENS; ++r) {
                const threadgroup float4* given = (const threadgroup float4*)(input[r] + at + 64);
                const float4 low = given[0], high = given[1];
                const float sum = fma(fma(fma(high.w, one, high.z), one, fma(high.y, one, high.x)), one,
                                      fma(fma(low.w, one, low.z), one, fma(low.y, one, low.x)));
                UNROLL for (int e = 0; e < EACH; ++e)
                    all[e][r] = fma(float(biases[place[e] + group]), sum, fma(float(scales[place[e] + group]), found[e][r], all[e][r]));
            }
        }
    }
    UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int r = 0; r < TOKENS; ++r) {
        float v = all[e][r];
        UNROLL for (int step = 1; step < PARTS; step <<= 1) v = fma(simd_shuffle_xor(v, ushort(step)), one, v);
        const int output = begin + SLOTS * e;
        if (part == 0 && output < WIDE) out[size_t(r) * WIDE + output] = T(v);
    }
"""

_ONE = mx.array([1.0])


@lru_cache
def _kernel(name: str, inputs: str, outputs: str, source: str) -> Any:
    return mx.fast.metal_kernel(
        name=f"hypergravity_{name}", input_names=inputs.split(), output_names=outputs.split(), header=_COMMON, source=source
    )


def _parts(wide: int) -> int:
    """Into how many parts the numbers of a row are cut. Never by the number of rows, or the sums would differ."""
    return 16 if wide <= 2048 else 8


def _few(x: mx.array, layer: Any) -> mx.array:
    tokens, size = x.shape
    wide = layer["weight"].shape[0]
    parts, each, team = _parts(wide), 2 if wide > 2048 else 1, 2 if wide > 2048 else 8
    done = team * (32 // parts) * each
    return _kernel("rows_numbers", "x w scales biases ONE", "out", _NUMBERS)(
        inputs=[x, layer["weight"], layer["scales"], layer["biases"], _ONE],
        template=[
            ("T", x.dtype), ("BITS", layer.bits), ("SIZE", size), ("WIDE", wide), ("PARTS", parts), ("TOKENS", tokens),
            ("EACH", each), ("TEAM", team), ("AT_ONCE", max(parts, 32 // tokens // parts * parts)),
        ],
        grid=(-(-wide // done) * team * 32, 1, 1), threadgroup=(team * 32, 1, 1),
        output_shapes=[(tokens, wide)], output_dtypes=[x.dtype],
    )[0]


def _prepared(x: mx.array, bits: int) -> tuple[mx.array, mx.array]:
    tokens, size = x.shape
    units = -(-tokens // 8) * (size // 64)
    pieces, sums = _kernel("rows_prepare", "x ONE", "pieces sums", _PREPARE)(
        inputs=[x, _ONE], template=[("S", x.dtype), ("BITS", bits), ("SIZE", size)],
        grid=(-(-units // 4) * 128, 1, 1), threadgroup=(128, 1, 1),
        output_shapes=[(units * 512,), (tokens, size // 64)], output_dtypes=[x.dtype, mx.float32],
    )
    return pieces, sums


def _more(ready: tuple[mx.array, mx.array], layer: Any) -> mx.array:
    pieces, sums = ready
    tokens, size, wide = sums.shape[0], sums.shape[1] * 64, layer["weight"].shape[0]
    high, parts, tiles = 1 if tokens <= 8 else 2, _parts(wide), 4 if wide % 32 == 0 else 1
    while parts * high * tiles * 256 > 16384:
        tiles //= 2
    return _kernel("rows_matrices", "pieces sums w scales biases ONE", "out", _MATRICES)(
        inputs=[pieces, sums, layer["weight"], layer["scales"], layer["biases"], _ONE],
        template=[
            ("T", pieces.dtype), ("S", pieces.dtype), ("BITS", layer.bits), ("SIZE", size), ("WIDE", wide), ("PARTS", parts),
            ("TILES", tiles), ("HIGH", high),
        ],
        grid=(wide // (8 * tiles) * parts * 32, -(-tokens // (8 * high)), 1), threadgroup=(parts * 32, 1, 1),
        output_shapes=[(tokens, wide)], output_dtypes=[pieces.dtype],
    )[0]


def fits(layer: Any, x: mx.array) -> bool:
    """Few tokens, and weights packed the usual way."""
    size = x.shape[-1]
    return (
        x.size <= MOST * size and x.dtype == mx.bfloat16 and size % 64 == 0 and mx.default_device() == mx.gpu
        and layer.group_size == 64 and layer.bits in (4, 8) and getattr(layer, "mode", "affine") == "affine"
        and layer.get("biases") is not None and layer["scales"].dtype == mx.bfloat16
        and layer["weight"].ndim == 2 and layer["weight"].shape[0] % 8 == 0
    )


def several(layers: Sequence[Any], x: mx.array) -> list[mx.array]:
    """What each of these makes of the same tokens."""
    if not _taught or not all(fits(layer, x) and "bias" not in layer for layer in layers):
        return [layer(x) for layer in layers]
    rows = x.reshape(-1, x.shape[-1])
    if rows.shape[0] <= FEW:
        found = [_few(rows, layer) for layer in layers]
    else:
        ready = {bits: _prepared(rows, bits) for bits in {layer.bits for layer in layers}}
        found = [_more(ready[layer.bits], layer) for layer in layers]
    return [one.reshape(*x.shape[:-1], -1) for one in found]


def product(layer: Any, x: mx.array) -> mx.array:
    rows = x.reshape(-1, x.shape[-1])
    out = _few(rows, layer) if rows.shape[0] <= FEW else _more(_prepared(rows, layer.bits), layer)
    return out.reshape(*x.shape[:-1], -1)


_taught: list[Callable[..., mx.array]] = []


def _call(layer: Any, x: mx.array) -> mx.array:
    if fits(layer, x):
        return product(layer, x) + layer["bias"] if "bias" in layer else product(layer, x)
    return _taught[0](layer, x)


def _as_linear(layer: Any, x: mx.array) -> mx.array:
    return product(layer, x) if fits(layer, x) else _taught[1](layer, x)


def teach_rows() -> None:
    """From now on all packed layers do it this way when they get few tokens."""
    if not _taught:
        _taught.extend((nn.QuantizedLinear.__call__, nn.QuantizedEmbedding.as_linear))
        nn.QuantizedLinear.__call__ = _call  # type: ignore[method-assign]
        nn.QuantizedEmbedding.as_linear = _as_linear  # type: ignore[method-assign]
