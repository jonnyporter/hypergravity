"""Attention for a few tokens at once, for the graphics chip.

MLX is quick for one token. For several it lets each row read all keys again, unless 16 heads share
their keys and nothing is masked but the future. Here all rows of all heads that share their keys
go through them together, in tiles of 8 x 8.

The way of computing it comes from mlx-dspark (`multirow_attn.py`, MIT, see mac/licenses). New are
the window, and that a row comes out the same whether it is computed alone or with others.
"""

from __future__ import annotations

from typing import Any

import mlx.core as mx

# More rows than this at once are quicker with MLX's own kernels.
MOST_ROWS = 8
# Shorter texts are quick anyway.
_LEAST_KEYS = 256

# Each group of threads takes one block of keys and all rows. Each of its SIMD groups takes eight
# rows, and keeps the largest score, the sum, and the weighted values of its block.
#
# How many tokens and keys there are changes all the time, so none of it stands in the template: each
# new combination would have to be compiled first, and that takes 50 to 200 ms.
_BLOCKS = r"""
    constexpr int TILES = HD / 8 / PARTS;
    const int length = k_shape[2], shared = k_shape[1], rows = q_shape[2];
    const int head = int(threadgroup_position_in_grid.x);
    const int batch = int(threadgroup_position_in_grid.y);
    const int block = int(threadgroup_position_in_grid.z);
    const uint group = thread_position_in_threadgroup.x >> 5, lane = thread_position_in_threadgroup.x & 31;
    // With large heads two SIMD groups share the rows, each with one half of the head.
    const int tile = int(group) / PARTS, part = int(group) % PARTS, from = part * (HD / PARTS);

    const int64_t kb = k_strides[0], kh = k_strides[1], ks = k_strides[2];
    const int64_t vb = v_strides[0], vh = v_strides[1], vs = v_strides[2];
    const device T* keys = k + batch * kb + head * kh + from;
    const device T* values = v + batch * vb + head * vh + from;
    const device T* queries = q + (int64_t(batch * shared + head) * rows + tile * 8) * HD + from;

    simdgroup_matrix<T, 8, 8> Q[TILES];
    simdgroup_matrix<float, 8, 8> O[TILES];
    for (int t = 0; t < TILES; ++t) {
        simdgroup_load(Q[t], queries + t * 8, HD);
        O[t] = simdgroup_matrix<float, 8, 8>(0);
    }
    threadgroup float scores[PARTS > 1 ? 2 * GROUPS * 128 : 1];

    // Each lane of a SIMD group holds two neighbours of an 8 x 8 matrix: this row, these columns.
    const short quarter = lane / 4;
    const short row = (quarter & 4) + ((lane / 2) % 4), column = (quarter & 2) * 2 + (lane % 2) * 2;
    const int token = (tile * 8 + row) % tokens;
    const int last = causal ? length - tokens + token : length - 1;
    const int first = window ? last - window + 1 : 0;
    const float by = scale * 1.4426950408889634f;

    float most = -1e30f, sum = 0.0f;
    const int begin = block * block_size, end = min(length, begin + block_size);
    int step = 0;
    for (int at = begin; at < end; at += 16, ++step) {
        // The last tile begins earlier, so that it ends with the keys. What it sees twice is left out.
        const int here = at + 16 <= length ? at : max(0, length - 16);
        simdgroup_matrix<float, 8, 8> S0 = simdgroup_matrix<float, 8, 8>(0), S1 = S0;
        const device T* k0 = keys + int64_t(here) * ks;
        for (int t = 0; t < TILES; ++t) {
            simdgroup_matrix<T, 8, 8> A, B;
            simdgroup_load(A, k0 + t * 8, ks, ulong2(0, 0), true);
            simdgroup_load(B, k0 + 8 * ks + t * 8, ks, ulong2(0, 0), true);
            simdgroup_multiply_accumulate(S0, Q[t], A, S0);
            simdgroup_multiply_accumulate(S1, Q[t], B, S1);
        }
        float s[4] = {S0.thread_elements()[0], S0.thread_elements()[1], S1.thread_elements()[0], S1.thread_elements()[1]};
        if (PARTS > 1) {
            threadgroup float* mine = scores + ((step & 1) * GROUPS + group) * 128;
            simdgroup_store(S0, mine, 8);
            simdgroup_store(S1, mine + 64, 8);
            threadgroup_barrier(mem_flags::mem_threadgroup);
            for (int o = 1; o < PARTS; ++o) {
                const threadgroup float* other = scores + ((step & 1) * GROUPS + tile * PARTS + (part + o) % PARTS) * 128;
                for (int j = 0; j < 4; ++j) s[j] += other[(j >> 1) * 64 + row * 8 + column + (j & 1)];
            }
        }
        float high = -INFINITY;
        for (int j = 0; j < 4; ++j) {
            const int key = here + (j >> 1) * 8 + column + (j & 1);
            s[j] = key < at || key < first || key > last || key >= end ? -INFINITY : s[j] * by;
            high = max(high, s[j]);
        }
        high = max(high, simd_shuffle_xor(high, 1));
        high = max(high, simd_shuffle_xor(high, 8));
        const float now = max(most, high), less = fast::exp2(most - now);
        float more = 0.0f;
        for (int j = 0; j < 4; ++j) { s[j] = fast::exp2(s[j] - now); more += s[j]; }
        more += simd_shuffle_xor(more, 1);
        more += simd_shuffle_xor(more, 8);
        sum = sum * less + more;
        most = now;
        simdgroup_matrix<T, 8, 8> P0, P1;
        P0.thread_elements()[0] = T(s[0]);
        P0.thread_elements()[1] = T(s[1]);
        P1.thread_elements()[0] = T(s[2]);
        P1.thread_elements()[1] = T(s[3]);
        const device T* v0 = values + int64_t(here) * vs;
        for (int t = 0; t < TILES; ++t) {
            O[t].thread_elements()[0] *= less;
            O[t].thread_elements()[1] *= less;
            simdgroup_matrix<T, 8, 8> A, B;
            simdgroup_load(A, v0 + t * 8, vs);
            simdgroup_load(B, v0 + 8 * vs + t * 8, vs);
            simdgroup_multiply_accumulate(O[t], P0, A, O[t]);
            simdgroup_multiply_accumulate(O[t], P1, B, O[t]);
        }
    }
    const int64_t place = (int64_t(batch * shared + head) * int(threadgroups_per_grid.z) + block) * rows + tile * 8;
    for (int t = 0; t < TILES; ++t) simdgroup_store(O[t], found + place * HD + from + t * 8, HD);
    if (column == 0 && part == 0) { highest[place + row] = most; sums[place + row] = sum; }
"""

# Puts the blocks of keys together, each with its share.
_TOGETHER = r"""
    const int at = int(thread_position_in_grid.x), row = int(thread_position_in_grid.y);
    const int blocks = found_shape[2], rows = found_shape[3];
    const int64_t place = int64_t(thread_position_in_grid.z) * blocks * rows + row;
    float most = -1e30f;
    for (int b = 0; b < blocks; ++b) most = max(most, highest[place + b * rows]);
    float all = 0.0f, value = 0.0f;
    for (int b = 0; b < blocks; ++b) {
        const float share = fast::exp2(highest[place + b * rows] - most);
        all += share * sums[place + b * rows];
        value += share * found[(place + b * rows) * HD + at];
    }
    out[(int64_t(thread_position_in_grid.z) * int(threads_per_grid.y) + row) * HD + at] = T(value / all);
"""

_blocks = mx.fast.metal_kernel(
    name="hypergravity_attention_blocks", input_names=["q", "k", "v", "scale", "tokens", "block_size", "causal", "window"],
    # Keys and values are parts of a longer buffer and are read where they are.
    output_names=["found", "highest", "sums"], source=_BLOCKS, ensure_row_contiguous=False,
)
_together = mx.fast.metal_kernel(
    name="hypergravity_attention_together", input_names=["found", "highest", "sums"], output_names=["out"], source=_TOGETHER,
)


def blocks_for(length: int, shared: int) -> tuple[int, int]:
    """How many blocks the keys are cut into, and how long one is.

    It must not depend on the number of rows, or a row would come out a little different.
    """
    count = max(1, min(length // 128, 256 // shared))
    size = -(-(-(-length // count)) // 16) * 16
    return -(-length // size), size


def few_rows(q: mx.array, k: mx.array, v: mx.array, scale: float, *, causal: bool, window: int = 0) -> mx.array:
    """Attention for up to 8 tokens. If `causal`, the last keys belong to these tokens, and none sees
    those of the tokens after it. With `window` each sees only so many keys, its own included."""
    batch, heads, tokens, size = q.shape
    shared, length = k.shape[1], k.shape[2]
    wanted = heads // shared * tokens
    rows = -(-wanted // 8) * 8
    asked = q.reshape(batch, shared, wanted, size)
    if rows != wanted:
        asked = mx.pad(asked, [(0, 0), (0, 0), (0, rows - wanted), (0, 0)])
    # More than 128 numbers of eight rows do not fit into the registers of one SIMD group.
    parts = 2 if size > 128 else 1
    groups = rows // 8 * parts
    count, keys = blocks_for(length, shared * batch)
    found = _blocks(
        inputs=[mx.contiguous(asked), k, v, scale, tokens, keys, int(causal), window],
        # The number of groups only matters where two of them share the rows.
        template=[("T", q.dtype), ("HD", size), ("PARTS", parts), ("GROUPS", groups if parts > 1 else 1)],
        grid=(shared * 32 * groups, batch, count), threadgroup=(32 * groups, 1, 1),
        output_shapes=[(batch, shared, count, rows, size), (batch, shared, count, rows), (batch, shared, count, rows)],
        output_dtypes=[mx.float32] * 3,
    )
    return _together(
        inputs=list(found), template=[("T", q.dtype), ("HD", size)],
        grid=(size, wanted, batch * shared), threadgroup=(size, 1, 1),
        output_shapes=[q.shape], output_dtypes=[q.dtype],
    )[0]


def fits(q: mx.array, k: Any, v: Any, *, window: bool) -> bool:
    """Whether this is a case where MLX is slower."""
    if not isinstance(k, mx.array) or not isinstance(v, mx.array) or q.ndim != 4 or q.dtype not in (mx.bfloat16, mx.float16):
        return False
    heads, tokens, size = q.shape[1:]
    shared, length = k.shape[1], k.shape[2]
    parts = 2 if size > 128 else 1
    return (
        3 <= tokens <= MOST_ROWS and length >= _LEAST_KEYS and (window or heads // shared < 16)
        and k.dtype == v.dtype == q.dtype and k.shape == v.shape and k.shape[-1] == size
        and size % 8 == 0 and size <= 256 and heads % shared == 0
        # A group of threads may have 1024 of them.
        and -(-(heads // shared * tokens) // 8) * parts <= 32
    )
