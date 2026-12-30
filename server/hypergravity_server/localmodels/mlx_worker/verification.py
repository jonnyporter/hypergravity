"""Native greedy verification and an eight-row draft for Muse Glimmer on Metal.

All guesses must be verified by the target. Row zero is the anchor, already emitted
but not yet read. An accepted row emits the target's next token. That token may end
the turn, lead to a child in the draft, or become the next anchor.
"""

from __future__ import annotations

import mlx.core as mx

ROWS = 8

# One SIMD group expands a frontier in decreasing order of path probability.
# Each lane owns one possible word for each parent. Its score includes the
# predecessor-dependent adjustment learned by the assistant.
_expand = mx.fast.metal_kernel(
    name="perigee_expand_tree",
    input_names=["anchor", "words", "alone", "first", "pairs"],
    output_names=["tokens", "parents", "depth", "bits"],
    source=r"""
        const uint lane = thread_index_in_simdgroup;
        float frontier[8];
        float reach = 0;
        int level = 0, previous = 0, ancestors = 1;
        if (lane == 0) {
            tokens[0] = int(anchor[0]);
            parents[0] = -1;
            depth[0] = 0;
            bits[0] = 1;
        }
        threadgroup int levels[8], paths[8];
        for (int i = 0; i < 7; ++i) {
            if (lane == 0) { levels[i] = level; paths[i] = ancestors; }
            float score = -INFINITY;
            if (lane < 16) {
                const float edge = level ? float(pairs[((level-1)*16+previous)*16+lane]) : float(first[lane]);
                score = float(alone[level*16+lane]) + edge;
                if ((as_type<uint>(score) & 0x7f800000u) == 0x7f800000u) score = -1e20f;
            }
            // Give near misses some room. This changes draft ranking only.
            score = (score - simd_max(score)) * 0.6f;
            frontier[i] = reach + score - fast::log(simd_sum(fast::exp(score)));
            float best = -INFINITY;
            int parent = 0;
            for (int j = 0; j <= i; ++j) {
                if (frontier[j] > best) { best = frontier[j]; parent = j; }
            }
            reach = simd_max(best);
            const uint pick = simd_min(best == reach ? uint(parent * 32) + lane : 0xffffffffu);
            parent = int(pick / 32);
            previous = int(pick % 32);
            if (lane == uint(previous)) frontier[parent] = -INFINITY;
            simdgroup_barrier(mem_flags::mem_threadgroup);
            level = levels[parent] + 1;
            ancestors = paths[parent] | (1 << (i+1));
            if (lane == 0) {
                tokens[i+1] = int(words[(level-1)*16 + previous]);
                parents[i+1] = parent;
                depth[i+1] = level;
                bits[i+1] = ancestors;
            }
        }
    """,
)


class Tree:
    def __init__(self, tokens: mx.array, parents: mx.array, depth: mx.array, bits: mx.array) -> None:
        self.tokens, self.parents, self.depth, self.bits = tokens, parents, depth, bits
        self._masks: dict[tuple[int, int], mx.array] = {}
        self._positions: dict[int, mx.array] = {}

    def positions(self, offset: int) -> mx.array:
        if offset not in self._positions:
            self._positions[offset] = (self.depth + offset).astype(mx.float32)
        return self._positions[offset]

    def mask(self, length: int, window: int) -> mx.array:
        """Keys before the anchor are shared. Other keys must be on this path."""
        if length <= window:
            window = 0
        key = length, window
        if key not in self._masks:
            columns = mx.arange(length) - (length - ROWS)
            visible = (columns < 0) | ((self.bits[:, None] >> mx.maximum(columns, 0)) & 1).astype(mx.bool_)
            if window:
                # Siblings occupy different slots but have the same logical position.
                positions = mx.concatenate([columns[:-ROWS], self.depth]) if window < ROWS else columns
                visible = visible & (positions > self.depth[:, None] - window)
            self._masks[key] = visible
        return self._masks[key]


def expand(anchor: mx.array, words: mx.array, alone: mx.array, first: mx.array, pairs: mx.array) -> Tree:
    if (anchor.size != 1 or words.shape != (7, 16) or alone.shape != words.shape
            or first.size != 16 or pairs.shape != (6, 16, 16)):
        raise ValueError("Expected seven positions with sixteen candidates each")
    return Tree(*_expand(
        inputs=[anchor, words, alone, first, pairs], grid=(32, 1, 1), threadgroup=(32, 1, 1),
        output_shapes=[(ROWS,)] * 4, output_dtypes=[mx.int32] * 4,
    ))


# Split each row into 32 independent reductions. Compare indices on every
# tie, including across threadgroups. A non-finite winner cannot be emitted.
_best = mx.fast.metal_kernel(
    name="perigee_verify_scores",
    input_names=["scores"], output_names=["values", "indices"],
    source=r"""
        const uint row = threadgroup_position_in_grid.y, block = threadgroup_position_in_grid.x;
        const uint lane = thread_index_in_simdgroup, group = simdgroup_index_in_threadgroup;
        const uint width = uint(scores_shape[1]);
        float high = -INFINITY;
        uint winner = 0xffffffffu;
        for (uint k = thread_position_in_grid.x; k < width; k += 8192) {
            float v = float(scores[row * width + k]);
            if ((as_type<uint>(v) & 0x7fffffffu) > 0x7f800000u) v = INFINITY;
            if (v > high) { high = v; winner = k; }
        }
        threadgroup float tops[8];
        threadgroup uint ids[8];
        const float top = simd_max(high);
        const uint id = simd_min(high == top ? winner : 0xffffffffu);
        if (lane == 0) { tops[group] = top; ids[group] = id; }
        threadgroup_barrier(mem_flags::mem_threadgroup);
        if (group == 0) {
            const float part = lane < 8 ? tops[lane] : -INFINITY;
            const float value = simd_max(part);
            const uint word = simd_min(lane < 8 && part == value ? ids[lane] : 0xffffffffu);
            if (lane == 0) { values[row * 32 + block] = value; indices[row * 32 + block] = word; }
        }
    """,
)

_walk = mx.fast.metal_kernel(
    name="perigee_verify_path",
    input_names=["values", "indices", "tokens", "parents", "ends"], output_names=["result"],
    source=r"""
        const int row = int(simdgroup_index_in_threadgroup);
        const int lane = int(thread_index_in_simdgroup);
        const int rows = int(tokens_shape[0]);
        const int index = row*32+lane;
        threadgroup int choice[32];
        const float value = values[index], high = simd_max(value);
        const uint word = simd_min(value == high ? indices[index] : 0xffffffffu);
        if (lane == 0) choice[row] = (as_type<uint>(high) & 0x7f800000u) == 0x7f800000u ? -1 : int(word);
        threadgroup_barrier(mem_flags::mem_threadgroup);
        if (lane == 0 && row == 0) {
            int node = 0, size = 0;
            for (int i = 0; i < rows; ++i) {
                int token = choice[node];
                result[1+size] = node;
                result[1+rows+size] = token;
                ++size;
                bool stop = token < 0;
                for (int e = 0; e < int(ends_shape[0]); ++e) stop |= token == int(ends[e]);
                if (stop) break;
                int next = -1;
                for (int j = node+1; j < rows; ++j) {
                    if (parents[j] == node && tokens[j] == token) { next = j; break; }
                }
                if (next < 0) break;
                node = next;
            }
            for (int i = size; i < rows; ++i) {
                result[1+i] = 0;
                result[1+rows+i] = 0;
            }
            result[0] = size;
        }
    """,
)


def accept(
    logits: mx.array, tokens: mx.array, ends: frozenset[int], parents: mx.array | None = None,
) -> tuple[list[int], list[int]]:
    rows = tokens.size
    if tokens.shape != (rows,) or not 1 <= rows <= 32 or logits.ndim != 2 or logits.shape[0] != rows:
        raise ValueError("Expected one target row per token")
    if parents is None:
        parents = mx.arange(-1, rows - 1)
    if parents.shape != tokens.shape:
        raise ValueError("Expected one parent per token")
    values, indices = _best(
        inputs=[logits], grid=(8192, rows, 1), threadgroup=(256, 1, 1),
        output_shapes=[(rows, 32)] * 2, output_dtypes=[mx.float32, mx.uint32],
    )
    result = _walk(
        inputs=[values, indices, tokens, parents, mx.array(list(ends) or [-1], mx.int32)],
        grid=(32 * rows, 1, 1), threadgroup=(32 * rows, 1, 1),
        output_shapes=[(2 * rows + 1,)], output_dtypes=[mx.int32],
    )[0].tolist()
    count = result[0]
    return result[1 : 1 + count], result[1 + rows : 1 + rows + count]
