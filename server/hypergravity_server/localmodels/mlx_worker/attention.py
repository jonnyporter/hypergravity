"""Attention for a few tokens at once, for the graphics chip.

MLX is quick for one token. For several it lets each row read all keys again, unless 16 heads share
their keys and nothing is masked but the future. Here all rows of all heads that share their keys
go through them together, in tiles of 8 x 8.

The way of computing it comes from mlx-dspark (`multirow_attn.py`, MIT, see mac/licenses). New are
the window, and that a row comes out the same whether it is computed alone or with others.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import mlx.core as mx

# More rows than this at once are quicker with MLX's own kernels.
MOST_ROWS = 8
# Shorter texts are quick anyway.
_LEAST_KEYS = 256
# Fixed keys per block for long caches, so a row comes out the same alone and with others.
_LONG_BLOCK = 512
# Cap on partial block results held at once, keeping 2,048 tokens under 300 MB.
_STEP_BYTES = 115 * 1024 * 1024

# Each group of threads takes one block of keys and all rows. Each of its SIMD groups takes eight
# rows, and keeps the largest score, the sum, and the weighted values of its block.
#
# How many tokens and keys there are changes all the time, so none of it stands in the template: each
# new combination would have to be compiled first, and that takes 50 to 200 ms.
_BLOCKS = r"""
    constexpr int TILES = HD / 8 / PARTS;
    const int length = valid, shared = k_shape[1], rows = q_shape[2], k_len = k_shape[2];
    const int head = int(threadgroup_position_in_grid.x);
    const int batch = int(threadgroup_position_in_grid.y);
    const int block = int(threadgroup_position_in_grid.z);
    const uint group = thread_position_in_threadgroup.x >> 5, lane = thread_position_in_threadgroup.x & 31;
    // With large heads two SIMD groups share the rows, each with one half of the head.
    const int tile = int(group) / PARTS, part = int(group) % PARTS, from = part * (HD / PARTS);

    const int64_t kb = k_strides[0], kh = k_strides[1], ks = k_strides[2];
    const int64_t vb = v_strides[0], vh = v_strides[1], vs = v_strides[2];
    const device T* keys = reinterpret_cast<const device T*>(k) + batch * kb + head * kh + from;
    const device T* values = reinterpret_cast<const device T*>(v) + batch * vb + head * vh + from;
    const device int8_t* k_codes = reinterpret_cast<const device int8_t*>(k) + batch * kb + head * kh + from;
    const device int8_t* v_codes = reinterpret_cast<const device int8_t*>(v) + batch * vb + head * vh + from;
    const int64_t ksc = PACKED ? batch * k_scales_strides[0] + head * k_scales_strides[1] : 0;
    const int64_t vsc = PACKED ? batch * v_scales_strides[0] + head * v_scales_strides[1] : 0;
    const int64_t kss = PACKED ? k_scales_strides[2] : 0, vss = PACKED ? v_scales_strides[2] : 0;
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
    const int last = causal ? base + batch * shift + token : length - 1;
    const int first = window ? last - window + 1 : 0;
    const float by = scale * 1.4426950408889634f;

    float most = -1e30f, sum = 0.0f;
    const int begin = (first_block + block) * block_size, end = min(length, begin + block_size);
    const int stop = causal ? min(end, base + batch * shift + tokens) : end;
    int step = 0;
    for (int at = begin; at < stop; at += 16, ++step) {
        // The last tile begins earlier, so that it ends with the keys. What it sees twice is left out.
        const int here = at + 16 <= k_len ? at : max(0, k_len - 16);
        simdgroup_matrix<float, 8, 8> S0 = simdgroup_matrix<float, 8, 8>(0), S1 = S0;
        const float kf0 = PACKED ? float(k_scales[ksc + int64_t(here + column) * kss]) : 0.0f;
        const float kf1 = PACKED ? float(k_scales[ksc + int64_t(here + column + 1) * kss]) : 0.0f;
        const float kf2 = PACKED ? float(k_scales[ksc + int64_t(here + 8 + column) * kss]) : 0.0f;
        const float kf3 = PACKED ? float(k_scales[ksc + int64_t(here + 8 + column + 1) * kss]) : 0.0f;
        const device T* k0 = keys + int64_t(here) * ks;
        const device int8_t* ck0 = k_codes + int64_t(here) * ks;
        for (int t = 0; t < TILES; ++t) {
            simdgroup_matrix<T, 8, 8> A, B;
            if (PACKED) {
                const int d = t * 8 + row;
                A.thread_elements()[0] = T(float(ck0[int64_t(column) * ks + d]) * kf0);
                A.thread_elements()[1] = T(float(ck0[int64_t(column + 1) * ks + d]) * kf1);
                B.thread_elements()[0] = T(float(ck0[int64_t(8 + column) * ks + d]) * kf2);
                B.thread_elements()[1] = T(float(ck0[int64_t(8 + column + 1) * ks + d]) * kf3);
            } else {
                simdgroup_load(A, k0 + t * 8, ks, ulong2(0, 0), true);
                simdgroup_load(B, k0 + 8 * ks + t * 8, ks, ulong2(0, 0), true);
            }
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
        const float vf0 = PACKED ? float(v_scales[vsc + int64_t(here + row) * vss]) : 0.0f;
        const float vf1 = PACKED ? float(v_scales[vsc + int64_t(here + 8 + row) * vss]) : 0.0f;
        const device T* v0 = values + int64_t(here) * vs;
        const device int8_t* cv0 = v_codes + int64_t(here) * vs;
        for (int t = 0; t < TILES; ++t) {
            O[t].thread_elements()[0] *= less;
            O[t].thread_elements()[1] *= less;
            simdgroup_matrix<T, 8, 8> A, B;
            if (PACKED) {
                const int d = t * 8 + column;
                const device int8_t* r0 = cv0 + int64_t(row) * vs + d;
                const device int8_t* r1 = cv0 + int64_t(8 + row) * vs + d;
                A.thread_elements()[0] = T(float(r0[0]) * vf0);
                A.thread_elements()[1] = T(float(r0[1]) * vf0);
                B.thread_elements()[0] = T(float(r1[0]) * vf1);
                B.thread_elements()[1] = T(float(r1[1]) * vf1);
            } else {
                simdgroup_load(A, v0 + t * 8, vs);
                simdgroup_load(B, v0 + 8 * vs + t * 8, vs);
                if (here + 16 > end) {
                    // Stale NaN or inf past `valid` in a reused open buffer must not poison `0 * V`.
                    if (here + row >= end) { A.thread_elements()[0] = T(0); A.thread_elements()[1] = T(0); }
                    if (here + 8 + row >= end) { B.thread_elements()[0] = T(0); B.thread_elements()[1] = T(0); }
                }
            }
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

# Folds new blocks into a running 32-bit softmax state, one block after another in order.
_JOIN = r"""
    const int at = int(thread_position_in_grid.x), row = int(thread_position_in_grid.y);
    const int blocks = found_shape[2], rows = found_shape[3];
    const int64_t z = int64_t(thread_position_in_grid.z);
    const int64_t dst = z * int(threads_per_grid.y) + row;
    const int64_t src = z * blocks * rows + row;
    float most = FIRST ? -1e30f : acc_most[dst];
    float all = FIRST ? 0.0f : acc_sum[dst];
    float value = FIRST ? 0.0f : acc_val[dst * HD + at];
    for (int b = 0; b < blocks; ++b) {
        const float bm = highest[src + b * rows];
        const float now = max(most, bm);
        const float keep = fast::exp2(most - now), take = fast::exp2(bm - now);
        all = all * keep + sums[src + b * rows] * take;
        value = value * keep + found[(src + b * rows) * HD + at] * take;
        most = now;
    }
    out_val[dst * HD + at] = value;
    if (at == 0) { out_most[dst] = most; out_sum[dst] = all; }
"""

_blocks = mx.fast.metal_kernel(
    name="hypergravity_attention_blocks",
    input_names=[
        "q", "k", "v", "k_scales", "v_scales", "scale", "tokens", "block_size",
        "causal", "window", "valid", "base", "shift", "first_block",
    ],
    # Keys and values are parts of a longer buffer and are read where they are.
    output_names=["found", "highest", "sums"], source=_BLOCKS, ensure_row_contiguous=False,
)
_together = mx.fast.metal_kernel(
    name="hypergravity_attention_together", input_names=["found", "highest", "sums"], output_names=["out"], source=_TOGETHER,
)
_join = mx.fast.metal_kernel(
    name="hypergravity_attention_join",
    input_names=["acc_val", "acc_most", "acc_sum", "found", "highest", "sums"],
    output_names=["out_val", "out_most", "out_sum"], source=_JOIN,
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
    dummy = mx.zeros((1, 1, 1, 1), q.dtype)
    found = _blocks(
        inputs=[mx.contiguous(asked), k, v, dummy, dummy, scale, tokens, keys, int(causal), window, length, length - tokens, 0, 0],
        # The number of groups only matters where two of them share the rows.
        template=[("T", q.dtype), ("HD", size), ("PARTS", parts), ("GROUPS", groups if parts > 1 else 1), ("PACKED", False)],
        grid=(shared * 32 * groups, batch, count), threadgroup=(32 * groups, 1, 1),
        output_shapes=[(batch, shared, count, rows, size), (batch, shared, count, rows), (batch, shared, count, rows)],
        output_dtypes=[mx.float32] * 3,
    )
    return _together(
        inputs=list(found), template=[("T", q.dtype), ("HD", size)],
        grid=(size, wanted, batch * shared), threadgroup=(size, 1, 1),
        output_shapes=[q.shape], output_dtypes=[q.dtype],
    )[0]


def parts(
    q: mx.array,
    closed: Sequence[tuple[mx.array, mx.array, mx.array, mx.array]],
    opened: tuple[mx.array, mx.array, int] | None,
    scale: float,
    *,
    last: bool = False,
) -> mx.array:
    """Causal attention over closed 8-bit parts followed by an open 16-bit buffer."""
    if last:
        q = q[:, :, -1:]
    _, heads, total_tokens, size = q.shape
    shared = closed[0][0].shape[1] if closed else opened[0].shape[1]  # type: ignore[index]
    per_kv = heads // shared
    split = 2 if size > 128 else 1
    # A threadgroup holds at most 32 SIMD groups (1024 threads).
    max_group = max(1, min(MOST_ROWS, (32 // split * 8) // per_kv))
    group_tokens = min(total_tokens, max_group)
    groups = -(-total_tokens // group_tokens)
    padded_tokens = groups * group_tokens
    asked = q if padded_tokens == total_tokens else mx.pad(q, [(0, 0), (0, 0), (0, padded_tokens - total_tokens), (0, 0)])
    wanted = per_kv * group_tokens
    rows = -(-wanted // 8) * 8
    asked = asked.reshape(shared, per_kv, groups, group_tokens, size).transpose(2, 0, 1, 3, 4).reshape(groups, shared, wanted, size)
    if rows != wanted:
        asked = mx.pad(asked, [(0, 0), (0, 0), (0, rows - wanted), (0, 0)])
    asked = mx.contiguous(asked)

    simd_groups = rows // 8 * split
    dummy = mx.zeros((1, 1, 1, 1), q.dtype)
    empty = mx.zeros((1,), mx.float32)

    pieces: list[tuple[mx.array, mx.array, mx.array, mx.array, int, bool, int, int]] = []
    pos = 0
    for k, ks, v, vs in closed:
        length = k.shape[2]
        if groups > 1:
            k = mx.broadcast_to(k, (groups, *k.shape[1:]))
            v = mx.broadcast_to(v, (groups, *v.shape[1:]))
            ks = mx.broadcast_to(ks, (groups, *ks.shape[1:]))
            vs = mx.broadcast_to(vs, (groups, *vs.shape[1:]))
        pieces.append((k, v, ks, vs, length, True, pos, pos + length))
        pos += length
    if opened is not None and opened[2] > 0:
        open_k, open_v, open_len = opened
        padded = -(-open_len // 16) * 16
        if open_k.shape[2] >= padded:
            ok, ov = open_k[..., :padded, :], open_v[..., :padded, :]
        else:
            pad = [(0, 0), (0, 0), (0, padded - open_k.shape[2]), (0, 0)]
            ok, ov = mx.pad(open_k, pad), mx.pad(open_v, pad)
        if groups > 1:
            ok = mx.broadcast_to(ok, (groups, *ok.shape[1:]))
            ov = mx.broadcast_to(ov, (groups, *ov.shape[1:]))
        pieces.append((ok, ov, dummy, dummy, open_len, False, pos, pos + open_len))
        pos += open_len

    q_start = pos - total_tokens
    per_block = groups * shared * rows * (size + 2) * 4
    step = max(1, _STEP_BYTES // per_block)
    acc: tuple[mx.array, mx.array, mx.array] | None = None
    pending = 0
    for k, v, ks, vs, valid, packed, p_start, p_end in pieces:
        # Parts whose keys all precede or equal the first query need no mask.
        causal = total_tokens > 1 and p_end > q_start + 1
        base = q_start - p_start
        count = -(-valid // _LONG_BLOCK)
        for first_block in range(0, count, step):
            take = min(step, count - first_block)
            if acc is not None and pending + take * per_block > _STEP_BYTES:
                mx.eval(*acc)
                pending = 0
            found = _blocks(
                inputs=[
                    asked, k, v, ks, vs, scale, group_tokens, _LONG_BLOCK,
                    int(causal), 0, valid, base, group_tokens, first_block,
                ],
                template=[
                    ("T", q.dtype), ("HD", size), ("PARTS", split),
                    ("GROUPS", simd_groups if split > 1 else 1), ("PACKED", packed),
                ],
                grid=(shared * 32 * simd_groups, groups, take), threadgroup=(32 * simd_groups, 1, 1),
                output_shapes=[(groups, shared, take, rows, size), (groups, shared, take, rows), (groups, shared, take, rows)],
                output_dtypes=[mx.float32] * 3,
            )
            acc_in = (empty, empty, empty) if acc is None else acc
            joined = _join(
                inputs=[*acc_in, *found], template=[("HD", size), ("FIRST", acc is None)],
                grid=(size, wanted, groups * shared), threadgroup=(size, 1, 1),
                output_shapes=[(groups, shared, wanted, size), (groups, shared, wanted), (groups, shared, wanted)],
                output_dtypes=[mx.float32] * 3,
            )
            acc = (joined[0], joined[1], joined[2])
            pending += take * per_block

    assert acc is not None
    # Flush the last step before normalizing so large chunks free `found` and `asked` first.
    if pending + 2 * per_block > _STEP_BYTES:
        mx.eval(*acc)
    out = (acc[0] / acc[2][..., None]).astype(q.dtype)
    out = out.reshape(groups, shared, per_kv, group_tokens, size).transpose(1, 2, 0, 3, 4).reshape(1, heads, padded_tokens, size)
    return out[:, :, :total_tokens, :] if padded_tokens != total_tokens else out


def fits(q: mx.array, k: Any, v: Any, *, window: bool) -> bool:
    """Whether this is a case where MLX is slower."""
    if not isinstance(k, mx.array) or not isinstance(v, mx.array) or q.ndim != 4 or q.dtype not in (mx.bfloat16, mx.float16):
        return False
    heads, tokens, size = q.shape[1:]
    shared, length = k.shape[1], k.shape[2]
    wanted = heads // shared * tokens
    return (
        3 <= tokens <= MOST_ROWS and length >= _LEAST_KEYS
        # Splitting heads larger than 128 across two SIMD groups adds a barrier per 16 keys and loses to MLX 0.33 SDPA.
        # For head sizes <= 128, MLX switches at 48 total query rows per KV head: faster for full attention, slower for windows.
        and size <= 128 and size % 8 == 0 and heads % shared == 0
        and (wanted >= 48 if window else wanted < 48)
        and k.dtype == v.dtype == q.dtype and k.shape == v.shape and k.shape[-1] == size
        # A group of threads may have 1024 of them.
        and -(-wanted // 8) <= 32
    )
