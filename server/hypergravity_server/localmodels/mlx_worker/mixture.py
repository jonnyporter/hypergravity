"""The layers of the mixture family, with the many small steps between its matrices put together.

Three of four layers keep a sum of the text so far, one of four looks back into the text itself, and
each asks 8 of 256 experts. The library takes about 30 steps for a layer, and each waits for the one
before it. One token needs only 1.7 GB from memory, so most of the time the chip would wait for
itself. Here a layer has six steps:

    products   the token with the matrices in front, side by side
    summed     what the text so far says to it, and the text with the token in it
    (or: heads, the kept words in blocks, and the blocks together)
    leave      the matrix behind, added to the token
    products   who is asked, and the expert that everybody asks
    asked      the first half of the experts that were chosen
    answered   the second half, added to the token

A token goes through the same chain of sums whether it is alone or one of 32, so guesses change
nothing about what is written.

The kernels for the experts and the delta rule follow those of mlx-serve (MIT, see mac/licenses). New
are the choice of experts inside of the kernel that uses it, the size of a token that travels with
it, several tokens at once with the same numbers, and that a guess is taken back without a copy.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from typing import Any

import mlx.core as mx
from mlx.utils import tree_flatten
from mlx_vlm.models.cache import ArraysCache, KVCache

# Keep the reading boundary. Verification uses the same sums up to 32 rows.
READ, MOST = 16, 32
# Rows of the ring that the delta rule reads the last tokens from: three before the first, those of
# the last step that may still count, the new ones, and as many again that are on their way.
RING = 128
# How many outputs of a matrix one SIMD group computes. Never by the number of tokens: the sums of
# squares come in these parts, and in another order the last digits would differ.
EACH = 4
# From two tokens on, share expert weights within each group of up to eight.
SHARING = 2
# How many tokens more get a place at once when the kept words need more room.
ROOM = 1024
# The kept words are looked through in parts of so many, and the first ones each by a group of threads of
# its own. After those a group takes four parts.
PART, SMALL = 128, 32

# What changes with every step stands in one row of numbers, so that the steps themselves stay the same.
_NOW = r"""
    const int offset = now[0], position = now[1], place = now[2], behind = now[3], sure = now[4];
"""

_COMMON = r"""
#define UNROLL _Pragma("clang loop unroll(full)")

// Eight packed weights, as the numbers they stand for.
// The short conversion below is faster with a single tile.
template <int BITS, bool TILED> inline void eight(const device uint32_t* from, float scale, float bias, thread float* out) {
    if (BITS == 4 && !TILED) {
        // As in MLX quantized.h (Apple, MIT), put two codes in the mantissas of a half2.
        // At 1024 the spacing is one. At 64 it is 1/16, so the high codes need no shift.
        const uint packed = *from;
        UNROLL for (int j = 0; j < 2; ++j) {
            const uint pair = packed >> (8 * j);
            const half2 low = as_type<half2>((pair & 0x000f000fu) | 0x64006400u) - half2(1024.0h);
            const half2 high = as_type<half2>((pair & 0x00f000f0u) | 0x54005400u) - half2(64.0h);
            out[2 * j] = fma(float(low.x), scale, bias);
            out[2 * j + 1] = fma(float(high.x), scale, bias);
            out[2 * j + 4] = fma(float(low.y), scale, bias);
            out[2 * j + 5] = fma(float(high.y), scale, bias);
        }
        return;
    }
    UNROLL for (int j = 0; j < 8; ++j)
        out[j] = fma(float(extract_bits(from[j * BITS / 32], uint(j * BITS % 32), uint(BITS))), scale, bias);
}

// The sum goes on with eight more numbers. Always in this order, and always one rounding for each.
inline float chain(thread const float* w, float4 a, float4 b, float sum) {
    UNROLL for (int j = 0; j < 4; ++j) sum = fma(w[j], a[j], sum);
    UNROLL for (int j = 0; j < 4; ++j) sum = fma(w[4 + j], b[j], sum);
    return sum;
}

// What a token has to be multiplied with to have the size 1. The parts are sums of its squares.
inline float to_size(const device float* parts, int count, int size, float eps, int lane) {
    float sum = 0.0f;
    for (int i = lane; i < count; i += 32) sum += parts[i];
    return precise::rsqrt(simd_sum(sum) / float(size) + eps);
}

inline float opened(float x) { return x / (1.0f + precise::exp(-x)); }
inline float door(float x) { return 1.0f / (1.0f + precise::exp(-x)); }
"""

# The new token `now` of number n at `begin + e`: kept as it is, prepared for the next matrices, and its
# part of the sum of squares.
_ADD = r"""
    UNROLL for (int n = 0; n < TOKENS; ++n) {
        float square = 0.0f;
        UNROLL for (int e = 0; e < EACH; ++e) {
            const size_t place = size_t(FIRST + n) * WIDE + begin + e;
            const T now = T(float(before[place]) + simd_sum(sum[e][n]));
            square = fma(float(now), float(now), square);
            if (lane == 0) {
                after[place] = now;
                next[place] = T(float(now) * float(norm[begin + e]));
            }
        }
        if (lane == 0) parts[(size_t(FIRST + n) * WIDE + begin) / EACH] = square;
    }
"""

# A single token has little parallel work. Give each output a SIMD group of its
# own, then sum the squares in the same groups of four as for several tokens.
_ADD_ONE = r"""
    threadgroup float values[8];
    const int group = int(simdgroup_index_in_threadgroup);
    const T now = T(float(before[begin]) + simd_sum(sum[0][0]));
    if (lane == 0) {
        after[begin] = now;
        next[begin] = T(float(now) * float(norm[begin]));
        values[group] = float(now);
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (group == 0 && lane < 2) {
        float square = 0.0f;
        UNROLL for (int e = 0; e < 4; ++e) {
            const float one = values[lane * 4 + e];
            square = fma(one, one, square);
        }
        parts[begin / 4 + lane] = square;
    }
"""

_PREPARE = r"""
    const size_t place = (size_t(thread_position_in_grid.y) * WIDE) + thread_position_in_grid.x * EACH;
    float square = 0.0f;
    UNROLL for (int e = 0; e < EACH; ++e) {
        const float now = float(x[place + e]);
        square = fma(now, now, square);
        next[place + e] = T(now * float(norm[thread_position_in_grid.x * EACH + e]));
    }
    parts[place / EACH] = square;
"""

# Tokens with a packed matrix. A lane takes 16 numbers of each 512, eight at a time.
_PRODUCT = r"""
    const int FIRST = (TILED ? int(thread_position_in_grid.z) * TOKENS : 0);
    const int lane = int(thread_index_in_simdgroup), begin = int(thread_position_in_grid.y) * EACH;
    float sum[EACH][TOKENS];
    UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int n = 0; n < TOKENS; ++n) sum[e][n] = 0.0f;
    for (int at = lane * 16; at < SIZE; at += 512) {
        UNROLL for (int two = 0; two < 2; ++two) {
            float weights[EACH][8];
            UNROLL for (int e = 0; e < EACH; ++e) {
                const size_t row = size_t(begin + e), group = row * (SIZE / 64) + at / 64;
                eight<BITS, TILED>(w + row * (SIZE / 32 * BITS) + (at / 8 + two) * BITS / 4, float(scales[group]), float(biases[group]), weights[e]);
            }
            UNROLL for (int n = 0; n < TOKENS; ++n) {
                const device vec<T, 4>* from = (const device vec<T, 4>*)(x + size_t(FIRST + n) * SIZE + at + 8 * two);
                const float4 a = float4(from[0]), b = float4(from[1]);
                UNROLL for (int e = 0; e < EACH; ++e) sum[e][n] = chain(weights[e], a, b, sum[e][n]);
            }
        }
    }
"""
_AS_IT_IS = r"""
    UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int n = 0; n < TOKENS; ++n) {
        const float found = simd_sum(sum[e][n]);
        if (lane == 0) out[size_t(FIRST + n) * WIDE + begin + e] = OUT(found);
    }
"""

# Whom token n asks: the experts with the highest wishes, and how much each of them counts. With a tie the
# lower number is asked.
CHOICE = r"""
    int asked[SLOTS - 1];
    float worth[SLOTS - 1], all = 0.0f;
    {
        float wish[(EXPERTS + 31) / 32], first = 0.0f;
        UNROLL for (int i = 0; i < (EXPERTS + 31) / 32; ++i) wish[i] = i * 32 + lane < EXPERTS ? wishes[n * EXPERTS + i * 32 + lane] : -INFINITY;
        UNROLL for (int k = 0; k < SLOTS - 1; ++k) {
            float most = -INFINITY;
            int where = EXPERTS - 1;
            UNROLL for (int i = 0; i < (EXPERTS + 31) / 32; ++i) if (wish[i] > most) { most = wish[i]; where = i * 32 + lane; }
            const float best = simd_max(most);
            const int one = simd_min(most == best ? where : EXPERTS - 1);
            UNROLL for (int i = 0; i < (EXPERTS + 31) / 32; ++i) if (i * 32 + lane == one) wish[i] = -INFINITY;
            if (k == 0) first = best;
            asked[k] = one;
            worth[k] = precise::exp((best - first) * by);
            all += worth[k];
        }
    }
"""

# Each SIMD group takes one of the chosen experts, the one with the lowest number first, and finds out by
# itself which that is.
_ASKED = r"""
    const int lane = int(thread_index_in_simdgroup), begin = int(thread_position_in_grid.y) * EACH;
    const int n = int(thread_position_in_grid.z) / SLOTS, slot = int(thread_position_in_grid.z) % SLOTS;
    const float by = to_size(parts + size_t(n) * PARTS, PARTS, SIZE, eps, lane);
    const size_t to = size_t(n * SLOTS + slot) * WIDE + begin;
    if (slot == SLOTS - 1) {
        // Everybody asks this one, and its products were made beside those for the choice.
        if (lane < EACH) out[to + lane] = T(opened(shared_gate[size_t(n) * WIDE + begin + lane] * by) * (shared_up[size_t(n) * WIDE + begin + lane] * by));
        if (lane == 0 && begin == 0) shares[n * SLOTS + slot] = door(shared_door[n] * by);
        return;
    }
"""
_ASKED_ALONE = r"""
    int expert = 0;
    float share = 0.0f;
    UNROLL for (int k = 0; k < SLOTS - 1; ++k) {
        int before = 0;
        UNROLL for (int j = 0; j < SLOTS - 1; ++j) before += asked[j] < asked[k];
        if (before == slot) { expert = asked[k]; share = worth[k]; }
    }
    float open[EACH][1], up[EACH][1];
    const int who[1] = {n};
    curls<T, BITS, SIZE, WIDE, EACH, 1, TILED>(x, who, expert, begin, lane, gate_w, gate_scales, gate_biases, up_w, up_scales, up_biases, open, up);
    UNROLL for (int e = 0; e < EACH; ++e) {
        const float one = simd_sum(open[e][0]) * by, other = simd_sum(up[e][0]) * by;
        if (lane == 0) out[to + e] = T(opened(one) * other);
    }
    if (lane == 0 && begin == 0) {
        experts[n * SLOTS + slot] = expert;
        shares[n * SLOTS + slot] = share / all;
    }
"""

# Some tokens, of which several often ask the same expert. First the list of experts that anybody asks, by
# their numbers, and which token has which of them at which place.
_ROUTES = r"""
    const int first = (TILED ? int(threadgroup_position_in_grid.y) * TOKENS : 0);
    parts += first * PARTS;
    wishes += first * EXPERTS;
    shared_door += first;
    shares += first * SLOTS;
    experts += first * (SLOTS - 1);
    asks += first * (SLOTS - 1);
    places += first * (SLOTS - 1) * TOKENS;
    const int lane = int(thread_index_in_simdgroup), n = int(simdgroup_index_in_threadgroup);
    const float by = to_size(parts + size_t(n) * PARTS, PARTS, SIZE, eps, lane);
"""
_LISTED = r"""
    threadgroup int chosen[TOKENS * (SLOTS - 1)];
    threadgroup float given[TOKENS * (SLOTS - 1)];
    if (lane < SLOTS - 1) UNROLL for (int k = 0; k < SLOTS - 1; ++k) if (k == lane) {
        chosen[n * (SLOTS - 1) + k] = asked[k];
        given[n * (SLOTS - 1) + k] = worth[k] / all;
    }
    if (lane == 0) shares[n * SLOTS + SLOTS - 1] = door(shared_door[n] * by);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (n) return;
    int many = 0, taken[TOKENS];
    UNROLL for (int r = 0; r < TOKENS; ++r) taken[r] = 0;
    for (int i = 0; i < EXPERTS; i += 32) {
        const int expert = i + lane;
        int who = 0;
        float share[TOKENS];
        UNROLL for (int r = 0; r < TOKENS; ++r) {
            share[r] = 0.0f;
            UNROLL for (int k = 0; k < SLOTS - 1; ++k) if (chosen[r * (SLOTS - 1) + k] == expert) { who |= 1 << r; share[r] = given[r * (SLOTS - 1) + k]; }
        }
        const int spot = many + simd_prefix_exclusive_sum(int(who != 0));
        many += simd_sum(int(who != 0));
        if (who) { experts[spot] = expert; asks[spot] = who; }
        UNROLL for (int r = 0; r < TOKENS; ++r) {
            const int mine = who >> r & 1, slot = taken[r] + simd_prefix_exclusive_sum(mine);
            taken[r] += simd_sum(mine);
            if (mine) { places[spot * TOKENS + r] = slot; shares[r * SLOTS + slot] = share[r]; }
        }
    }
    // The rest of the list says that nobody is there.
    for (int i = many + lane; i < TOKENS * (SLOTS - 1); i += 32) asks[i] = 0;
"""

# Each group of threads takes one expert of that list, with all tokens that ask it.
_ASKED_BY_SOME = r"""
    const int lane = int(thread_index_in_simdgroup), begin = int(thread_position_in_grid.y) * EACH;
    const int at = int(thread_position_in_grid.z), spot = TILED ? at % (TOKENS * SLOTS) : at;
    const int first = TILED ? at / (TOKENS * SLOTS) * TOKENS : 0;
    x += first * SIZE;
    parts += first * PARTS;
    shared_gate += first * WIDE;
    shared_up += first * WIDE;
    out += first * SLOTS * WIDE;
    experts += first * (SLOTS - 1);
    asks += first * (SLOTS - 1);
    places += first * (SLOTS - 1) * TOKENS;
    if (spot >= TOKENS * (SLOTS - 1)) {
        // The one that everybody asks.
        const int n = spot - TOKENS * (SLOTS - 1);
        const float by = to_size(parts + size_t(n) * PARTS, PARTS, SIZE, eps, lane);
        const size_t from = size_t(n) * WIDE + begin + lane;
        if (lane < EACH) out[size_t(n * SLOTS + SLOTS - 1) * WIDE + begin + lane] = T(opened(shared_gate[from] * by) * (shared_up[from] * by));
        return;
    }
    const int all = asks[spot], expert = experts[spot];
    for (int left = all; left;) {
        // Up to four tokens at once.
        int who[4], many = 0;
        UNROLL for (int i = 0; i < 4; ++i) {
            who[i] = left ? int(ctz(uint(left))) : i ? who[i - 1] : 0;
            many += left != 0;
            left &= left - 1;
        }
        float open[EACH][4], up[EACH][4];
        #define CURLS(MANY) { float a[EACH][MANY], b[EACH][MANY]; \
            curls<T, BITS, SIZE, WIDE, EACH, MANY, TILED>(x, who, expert, begin, lane, gate_w, gate_scales, gate_biases, up_w, up_scales, up_biases, a, b); \
            UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int i = 0; i < MANY; ++i) { open[e][i] = a[e][i]; up[e][i] = b[e][i]; } }
        if (many == 1) CURLS(1) else if (many == 2) CURLS(2) else CURLS(4)
        UNROLL for (int i = 0; i < 4; ++i) {
            if (i >= many) break;
            const int n = who[i];
            const float by = to_size(parts + size_t(n) * PARTS, PARTS, SIZE, eps, lane);
            const size_t to = size_t(n * SLOTS + places[spot * TOKENS + n]) * WIDE + begin;
            UNROLL for (int e = 0; e < EACH; ++e) {
                const float one = simd_sum(open[e][i]) * by, other = simd_sum(up[e][i]) * by;
                if (lane == 0) out[to + e] = T(opened(one) * other);
            }
        }
    }
"""

# What one expert's first two matrices make of some tokens, up to the sum over the lanes.
_CURLS = r"""
template <typename T, int BITS, int SIZE, int WIDE, int EACH, int MANY, bool TILED> inline void curls(
    const device T* x, thread const int* who, int expert, int begin, int lane,
    const device uint32_t* gate_w, const device T* gate_scales, const device T* gate_biases,
    const device uint32_t* up_w, const device T* up_scales, const device T* up_biases,
    thread float (&open)[EACH][MANY], thread float (&up)[EACH][MANY]) {
    UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int i = 0; i < MANY; ++i) open[e][i] = up[e][i] = 0.0f;
    for (int at = lane * 16; at < SIZE; at += 512) {
        UNROLL for (int two = 0; two < 2; ++two) {
            float4 a[MANY], b[MANY];
            UNROLL for (int i = 0; i < MANY; ++i) {
                const device vec<T, 4>* from = (const device vec<T, 4>*)(x + size_t(who[i]) * SIZE + at + 8 * two);
                a[i] = float4(from[0]);
                b[i] = float4(from[1]);
            }
            UNROLL for (int e = 0; e < EACH; ++e) {
                const size_t row = size_t(expert) * WIDE + begin + e, group = row * (SIZE / 64) + at / 64;
                const size_t place = row * (SIZE / 32 * BITS) + (at / 8 + two) * BITS / 4;
                float weights[8];
                eight<BITS, TILED>(gate_w + place, float(gate_scales[group]), float(gate_biases[group]), weights);
                UNROLL for (int i = 0; i < MANY; ++i) open[e][i] = chain(weights, a[i], b[i], open[e][i]);
                eight<BITS, TILED>(up_w + place, float(up_scales[group]), float(up_biases[group]), weights);
                UNROLL for (int i = 0; i < MANY; ++i) up[e][i] = chain(weights, a[i], b[i], up[e][i]);
            }
        }
    }
}
"""

# One token. All experts it asked, by their numbers, each with its share.
_ANSWERED = r"""
    const int lane = int(thread_index_in_simdgroup), begin = int(thread_position_in_grid.y) * EACH;
    const int FIRST = int(thread_position_in_grid.z);
    constexpr int TOKENS = 1;
    float sum[EACH][1];
    UNROLL for (int e = 0; e < EACH; ++e) sum[e][0] = 0.0f;
    for (int slot = 0; slot < SLOTS; ++slot) {
        const bool all = slot == SLOTS - 1;
        const device uint32_t* w = all ? shared_w : down_w;
        const device T* scales = all ? shared_scales : down_scales;
        const device T* biases = all ? shared_biases : down_biases;
        const size_t first = (all ? 0 : size_t(experts[FIRST * SLOTS + slot]) * WIDE) + begin;
        const float share = shares[FIRST * SLOTS + slot];
        for (int at = lane * 16; at < SIZE; at += 512) {
            UNROLL for (int two = 0; two < 2; ++two) {
                const device vec<T, 4>* from = (const device vec<T, 4>*)(x + size_t(FIRST * SLOTS + slot) * SIZE + at + 8 * two);
                const float4 a = float4(from[0]) * share, b = float4(from[1]) * share;
                UNROLL for (int e = 0; e < EACH; ++e) {
                    const size_t row = first + e, group = row * (SIZE / 64) + at / 64;
                    float weights[8];
                    eight<BITS, TILED>(w + row * (SIZE / 32 * BITS) + (at / 8 + two) * BITS / 4, float(scales[group]), float(biases[group]), weights);
                    sum[e][0] = chain(weights, a, b, sum[e][0]);
                }
            }
        }
    }
"""

# The same for some tokens, where each expert is read only once.
_ANSWERED_TO_SOME = r"""
    const int lane = int(thread_index_in_simdgroup), begin = int(thread_position_in_grid.y) * EACH;
    const int FIRST = (TILED ? int(thread_position_in_grid.z) * TOKENS : 0);
    x += FIRST * SLOTS * SIZE;
    shares += FIRST * SLOTS;
    experts += FIRST * (SLOTS - 1);
    asks += FIRST * (SLOTS - 1);
    places += FIRST * (SLOTS - 1) * TOKENS;
    float sum[EACH][TOKENS];
    UNROLL for (int e = 0; e < EACH; ++e) UNROLL for (int n = 0; n < TOKENS; ++n) sum[e][n] = 0.0f;
    for (int spot = 0; spot <= TOKENS * (SLOTS - 1); ++spot) {
        const bool last = spot == TOKENS * (SLOTS - 1);
        const int who = last ? (1 << TOKENS) - 1 : asks[spot];
        if (!who) { spot = TOKENS * (SLOTS - 1) - 1; continue; }
        const device uint32_t* w = last ? shared_w : down_w;
        const device T* scales = last ? shared_scales : down_scales;
        const device T* biases = last ? shared_biases : down_biases;
        const size_t first = (last ? 0 : size_t(experts[spot]) * WIDE) + begin;
        for (int at = lane * 16; at < SIZE; at += 512) {
            UNROLL for (int two = 0; two < 2; ++two) {
                float weights[EACH][8];
                UNROLL for (int e = 0; e < EACH; ++e) {
                    const size_t row = first + e, group = row * (SIZE / 64) + at / 64;
                    eight<BITS, TILED>(w + row * (SIZE / 32 * BITS) + (at / 8 + two) * BITS / 4, float(scales[group]), float(biases[group]), weights[e]);
                }
                UNROLL for (int n = 0; n < TOKENS; ++n) if (who >> n & 1) {
                    const int slot = n * SLOTS + (last ? SLOTS - 1 : places[spot * TOKENS + n]);
                    const float share = shares[slot];
                    const device vec<T, 4>* from = (const device vec<T, 4>*)(x + size_t(slot) * SIZE + at + 8 * two);
                    const float4 a = float4(from[0]) * share, b = float4(from[1]) * share;
                    UNROLL for (int e = 0; e < EACH; ++e) sum[e][n] = chain(weights[e], a, b, sum[e][n]);
                }
            }
        }
    }
"""

# The delta rule: the sum of the text forgets a little, is told how far it was off about this token, and
# answers it. A group of threads for each head of values, and each of its SIMD groups keeps EACH rows of
# the sum. The tokens go through one after the other, first those of the last step that turned out right.
_SUMMED_HEAD = r"""
// One channel of the last four tokens, mixed. Those before the new ones are in the ring.
template <typename T, int CHANNELS, int RING> inline float mixed(
    int channel, int token, int place, const device T* ring, const device float* fresh, const device T* conv, const threadgroup float* by) {
    float sum = 0.0f;
    UNROLL for (int i = 0; i < 4; ++i) {
        const int row = token - 3 + i;
        const float one = row < 0 ? float(ring[size_t((place + row) & (RING - 1)) * CHANNELS + channel])
                                  : float(T(fresh[size_t(row) * CHANNELS + channel] * by[row]));
        sum = fma(one, float(conv[channel * 4 + i]), sum);
    }
    return opened(sum);
}
"""
_SUMMED = r"""
    constexpr int GROUPS = VALUE / EACH_ROW, MINE = KEY / 32, CHANNELS = 2 * KEYS * KEY + VALUES * VALUE;
    const int lane = int(thread_index_in_simdgroup), group = int(simdgroup_index_in_threadgroup);
    const int head = int(threadgroup_position_in_grid.x), key_head = head / (VALUES / KEYS), first = group * EACH_ROW;
    device T* own_ring = (device T*)ring;
    device float* own_pace = (device float*)pace;

    threadgroup float by[MOST];
    for (int n = group; n < TOKENS; n += GROUPS) {
        const float one = to_size(parts + size_t(n) * PARTS, PARTS, SIZE, eps, lane);
        if (lane == 0) by[n] = one;
    }
    threadgroup float found[MOST * VALUE];
    threadgroup_barrier(mem_flags::mem_threadgroup);

    float sum[EACH_ROW][MINE];
    const size_t from = (size_t(head) * VALUE + first) * KEY + lane * MINE;
    UNROLL for (int e = 0; e < EACH_ROW; ++e) UNROLL for (int i = 0; i < MINE; ++i) sum[e][i] = before[from + e * KEY + i];

    for (int token = -behind; token < TOKENS; ++token) {
        const size_t row = size_t((place + token) & (RING - 1));
        float key[MINE], query[MINE], size = 0.0f, other = 0.0f;
        UNROLL for (int i = 0; i < MINE; ++i) {
            key[i] = mixed<T, CHANNELS, RING>((KEYS + key_head) * KEY + lane * MINE + i, token, place, ring, fresh, conv, by);
            size = fma(key[i], key[i], size);
        }
        size = precise::rsqrt(simd_sum(size) + 1e-6f);
        UNROLL for (int i = 0; i < MINE; ++i) key[i] *= size;
        if (token >= 0) {
            UNROLL for (int i = 0; i < MINE; ++i) {
                query[i] = mixed<T, CHANNELS, RING>(key_head * KEY + lane * MINE + i, token, place, ring, fresh, conv, by);
                other = fma(query[i], query[i], other);
            }
            other = precise::rsqrt(simd_sum(other) + 1e-6f) * precise::rsqrt(float(KEY));
            UNROLL for (int i = 0; i < MINE; ++i) query[i] *= other;
        }
        const int channel = 2 * KEYS * KEY + head * VALUE + first + lane;
        const float value = lane < EACH_ROW ? mixed<T, CHANNELS, RING>(channel, token, place, ring, fresh, conv, by) : 0.0f;

        // How much is forgotten, and how much is learnt.
        float2 speed;
        if (token < 0) {
            speed = float2(pace[(row * VALUES + head) * 2], pace[(row * VALUES + head) * 2 + 1]);
        } else {
            const float x = float(T(forget[size_t(token) * VALUES + head] * by[token])) + float(bias[head]);
            const float small = precise::exp(-abs(x)), more = 1.0f + small;
            const float soft = max(x, 0.0f) + (more == 1.0f ? small : small * (precise::log(more) / (more - 1.0f)));
            speed = float2(precise::exp(-precise::exp(float(decay[head])) * soft), door(learn[size_t(token) * VALUES + head] * by[token]));
            if (group == 0 && lane == 0) {
                own_pace[(row * VALUES + head) * 2] = speed.x;
                own_pace[(row * VALUES + head) * 2 + 1] = speed.y;
            }
            // The token goes into the ring, in case a later step needs it.
            if (group == 0 && head % (VALUES / KEYS) == 0) UNROLL for (int i = 0; i < MINE; ++i) {
                const int q = key_head * KEY + lane * MINE + i, k = KEYS * KEY + q;
                own_ring[row * CHANNELS + q] = T(fresh[size_t(token) * CHANNELS + q] * by[token]);
                own_ring[row * CHANNELS + k] = T(fresh[size_t(token) * CHANNELS + k] * by[token]);
            }
            if (lane < EACH_ROW) own_ring[row * CHANNELS + channel] = T(fresh[size_t(token) * CHANNELS + channel] * by[token]);
        }

        UNROLL for (int e = 0; e < EACH_ROW; ++e) {
            float old = 0.0f;
            UNROLL for (int i = 0; i < MINE; ++i) {
                sum[e][i] *= speed.x;
                old = fma(sum[e][i], key[i], old);
            }
            const float change = (simd_shuffle(value, ushort(e)) - simd_sum(old)) * speed.y;
            UNROLL for (int i = 0; i < MINE; ++i) sum[e][i] = fma(key[i], change, sum[e][i]);
            if (token >= 0) {
                float answer = 0.0f;
                UNROLL for (int i = 0; i < MINE; ++i) answer = fma(sum[e][i], query[i], answer);
                answer = simd_sum(answer);
                if (lane == 0) found[token * VALUE + first + e] = answer;
            }
        }
        // Up to here nothing can be taken back any more.
        if (token + 1 == sure) UNROLL for (int e = 0; e < EACH_ROW; ++e) UNROLL for (int i = 0; i < MINE; ++i) after[from + e * KEY + i] = sum[e][i];
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (int n = group; n < TOKENS; n += GROUPS) {
        float answer[VALUE / 32], size = 0.0f;
        UNROLL for (int i = 0; i < VALUE / 32; ++i) {
            answer[i] = found[n * VALUE + lane * (VALUE / 32) + i];
            size = fma(answer[i], answer[i], size);
        }
        size = precise::rsqrt(simd_sum(size) / float(VALUE) + eps);
        UNROLL for (int i = 0; i < VALUE / 32; ++i) {
            const int at = lane * (VALUE / 32) + i;
            const size_t to = (size_t(n) * VALUES + head) * VALUE + at;
            out[to] = T((answer[i] * size * float(norm[at])) * opened(gate[to] * by[n]));
        }
    }
"""

# Cuts tokens into heads, brings queries and keys to their size, and turns them by their place. Keys and
# values go straight into the room that is kept for them, see `Kept`. Whoever reads them takes the queries
# from here too, and so waits until all of this is written.
_HEADS = r"""
    const int lane = int(thread_index_in_simdgroup), n = int(thread_position_in_grid.z);
    const bool kept = int(thread_position_in_grid.y) >= HEADS;
    const int head = int(thread_position_in_grid.y) - (kept ? HEADS : 0);
    const float by = to_size(parts + size_t(n) * PARTS, PARTS, SIZE, eps, lane);
    const device float* from = kept ? keys + size_t(n * KEPT + head) * HEAD : queries + size_t(n * HEADS + head) * 2 * HEAD;
    const device T* norm = kept ? key_norm : query_norm;
    const size_t spot = size_t(head) * kept_keys_shape[2] + offset + n;
    device T* to = kept ? (device T*)kept_keys + spot * HEAD : out + size_t(n * HEADS + head) * HEAD;
    float size = 0.0f;
    for (int i = lane; i < HEAD; i += 32) { const float one = from[i] * by; size = fma(one, one, size); }
    size = by * precise::rsqrt(simd_sum(size) / float(HEAD) + eps);
    for (int i = lane; i < TURNED / 2; i += 32) {
        const int j = i + TURNED / 2;
        const float a = from[i] * size * float(norm[i]), b = from[j] * size * float(norm[j]);
        const float angle = float(position + n) * turns[i];
        const float c = precise::cos(angle), s = precise::sin(angle);
        to[i] = T(fma(a, c, -(b * s)));
        to[j] = T(fma(b, c, a * s));
    }
    for (int i = TURNED + lane; i < HEAD; i += 32) to[i] = T(from[i] * size * float(norm[i]));
    if (kept) {
        for (int i = lane; i < HEAD; i += 32) ((device T*)kept_values)[spot * HEAD + i] = T(values[size_t(n * KEPT + head) * HEAD + i] * by);
    } else {
        for (int i = lane; i < HEAD; i += 32) doors[size_t(n * HEADS + head) * HEAD + i] = door(from[HEAD + i] * by);
    }
"""

# Looks through one block of the kept words, for up to four tokens and all heads that share the words.
# The blocks lie at the same places however long the text is and however many tokens look, or the last
# digits would change with it. For each part of a block every SIMD group first takes some of the words
# and all of the head, to learn how much each word matters, and then all words and some of the head.
_LOOKED = r"""
    constexpr int GROUPS = 8, SPAN = PART / GROUPS / 8, TILES = HEAD / 8, WIDTH = TILES < GROUPS ? 1 : TILES / GROUPS;
    const int lane = int(thread_index_in_simdgroup), group = int(simdgroup_index_in_threadgroup);
    const int head = int(threadgroup_position_in_grid.y), block = int(threadgroup_position_in_grid.z);
    const int few = int(threadgroup_position_in_grid.x) * TOKENS, length = offset + ALL;
    // The first ones are small, so that a short text keeps all cores busy. Those behind the text find nothing.
    const int begin = (block < SMALL ? block : SMALL + (block - SMALL) * 4) * PART, end = min(length, begin + (block < SMALL ? 1 : 4) * PART);
    const device T* own_keys = keys + size_t(head) * keys_shape[2] * HEAD;
    const device T* own_values = values + size_t(head) * keys_shape[2] * HEAD;
    // Each lane holds two neighbours of a matrix of 8 x 8: this row, and these columns.
    const int quarter = lane / 4, row = (quarter & 4) + (lane / 2) % 4, column = (quarter & 2) * 2 + (lane % 2) * 2;
    const float by = scale * 1.4426950408889634f;

    threadgroup float shares[TOKENS * 8 * PART], highest[TOKENS * 8 * GROUPS], sums[TOKENS * 8 * GROUPS];
    simdgroup_matrix<float, 8, 8> answer[TOKENS][WIDTH];
    float most[TOKENS], all[TOKENS];
    UNROLL for (int n = 0; n < TOKENS; ++n) {
        most[n] = -1e30f;
        all[n] = 0.0f;
        UNROLL for (int w = 0; w < WIDTH; ++w) answer[n][w] = simdgroup_matrix<float, 8, 8>(0.0f);
    }
    for (int at = begin; at < end; at += PART) {
        float score[TOKENS][SPAN][2];
        UNROLL for (int s = 0; s < SPAN; ++s) {
            const int here = at + (group * SPAN + s) * 8;
            simdgroup_matrix<float, 8, 8> found[TOKENS];
            UNROLL for (int n = 0; n < TOKENS; ++n) found[n] = simdgroup_matrix<float, 8, 8>(0.0f);
            for (int tile = 0; tile < TILES; ++tile) {
                simdgroup_matrix<T, 8, 8> word, asked;
                simdgroup_load(word, own_keys + size_t(here) * HEAD + tile * 8, HEAD, ulong2(0, 0), true);
                UNROLL for (int n = 0; n < TOKENS; ++n) {
                    simdgroup_load(asked, queries + size_t(min(few + n, ALL - 1) * HEADS + head * 8) * HEAD + tile * 8, HEAD);
                    simdgroup_multiply_accumulate(found[n], asked, word, found[n]);
                }
            }
            // A token does not see those after it.
            UNROLL for (int n = 0; n < TOKENS; ++n) UNROLL for (int e = 0; e < 2; ++e)
                score[n][s][e] = here + column + e <= offset + few + n ? found[n].thread_elements()[e] * by : -INFINITY;
        }
        UNROLL for (int n = 0; n < TOKENS; ++n) {
            float high = -1e30f, sum = 0.0f;
            UNROLL for (int s = 0; s < SPAN; ++s) high = max(high, max(score[n][s][0], score[n][s][1]));
            high = max(high, simd_shuffle_xor(high, ushort(1)));
            high = max(high, simd_shuffle_xor(high, ushort(8)));
            UNROLL for (int s = 0; s < SPAN; ++s) UNROLL for (int e = 0; e < 2; ++e) {
                const float share = exp2(score[n][s][e] - high);
                shares[(n * 8 + row) * PART + (group * SPAN + s) * 8 + column + e] = share;
                sum += share;
            }
            sum += simd_shuffle_xor(sum, ushort(1));
            sum += simd_shuffle_xor(sum, ushort(8));
            if (column == 0) {
                highest[(n * 8 + row) * GROUPS + group] = high;
                sums[(n * 8 + row) * GROUPS + group] = sum;
            }
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
        UNROLL for (int n = 0; n < TOKENS; ++n) {
            float now = most[n];
            UNROLL for (int g = 0; g < GROUPS; ++g) now = max(now, highest[(n * 8 + row) * GROUPS + g]);
            const float less = exp2(most[n] - now);
            all[n] *= less;
            UNROLL for (int w = 0; w < WIDTH; ++w) UNROLL for (int e = 0; e < 2; ++e) answer[n][w].thread_elements()[e] *= less;
            most[n] = now;
        }
        for (int g = 0; g < GROUPS; ++g) {
            float less[TOKENS];
            UNROLL for (int n = 0; n < TOKENS; ++n) {
                less[n] = exp2(highest[(n * 8 + row) * GROUPS + g] - most[n]);
                all[n] = fma(less[n], sums[(n * 8 + row) * GROUPS + g], all[n]);
            }
            UNROLL for (int s = 0; s < SPAN; ++s) {
                simdgroup_matrix<float, 8, 8> share[TOKENS];
                UNROLL for (int n = 0; n < TOKENS; ++n) UNROLL for (int e = 0; e < 2; ++e)
                    share[n].thread_elements()[e] = shares[(n * 8 + row) * PART + (g * SPAN + s) * 8 + column + e] * less[n];
                UNROLL for (int w = 0; w < WIDTH; ++w) {
                    if (group * WIDTH + w >= TILES) continue;
                    simdgroup_matrix<T, 8, 8> packed;
                    simdgroup_load(packed, own_values + size_t(at + (g * SPAN + s) * 8) * HEAD + (group * WIDTH + w) * 8, HEAD);
                    simdgroup_matrix<float, 8, 8> value;
                    UNROLL for (int e = 0; e < 2; ++e) value.thread_elements()[e] = float(packed.thread_elements()[e]);
                    UNROLL for (int n = 0; n < TOKENS; ++n) simdgroup_multiply_accumulate(answer[n][w], share[n], value, answer[n][w]);
                }
            }
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    const size_t to = (size_t(head) * int(threadgroups_per_grid.z) + block) * int(threadgroups_per_grid.x) * TOKENS + few;
    UNROLL for (int n = 0; n < TOKENS; ++n) {
        UNROLL for (int w = 0; w < WIDTH; ++w)
            if (group * WIDTH + w < TILES) simdgroup_store(answer[n][w], out + (to + n) * 8 * HEAD + (group * WIDTH + w) * 8, HEAD);
        if (group == 0 && column == 0) { tops[(to + n) * 8 + row] = most[n]; totals[(to + n) * 8 + row] = all[n]; }
    }
"""

# Puts the blocks together, each with its share, and closes the doors.
_TOGETHER = r"""
    const int count = tops_shape[1], rows = tops_shape[2];
    const int at = int(thread_position_in_grid.x), row = int(thread_position_in_grid.y), head = int(thread_position_in_grid.z);
    const size_t place = size_t(head) * count * rows + row;
    float most = -1e30f, all = 0.0f, value = 0.0f;
    for (int b = 0; b < count; ++b) most = max(most, tops[place + b * rows]);
    for (int b = 0; b < count; ++b) {
        const float share = exp2(tops[place + b * rows] - most);
        all = fma(share, totals[place + b * rows], all);
        value = fma(share, found[(place + b * rows) * HEAD + at], value);
    }
    const size_t to = (size_t(row / 8) * HEADS + head * 8 + row % 8) * HEAD + at;
    out[to] = T(value / all * doors[to]);
"""


@lru_cache
def kernel(name: str, inputs: str, outputs: str, *source: str, head: str = "", atomic: bool = False) -> Any:
    return mx.fast.metal_kernel(
        name=f"hypergravity_mixture_{name}", input_names=inputs.split(), output_names=outputs.split(),
        header=_COMMON + head, source="".join(source), atomic_outputs=atomic,
    )


class Token:
    """Some tokens between two layers: as they are, times the next norm's weights, and how large they are."""

    __slots__ = ("next", "now", "parts")

    def __init__(self, now: mx.array, following: mx.array, parts: mx.array) -> None:
        self.now, self.next, self.parts = now, following, parts


def prepare(x: mx.array, norm: Any) -> Token:
    tokens, wide = x.shape
    following, parts = kernel("prepare", "x norm", "next parts", _PREPARE)(
        inputs=[x, norm.weight], template=[("T", x.dtype), ("WIDE", wide), ("EACH", EACH)],
        grid=(wide // EACH, tokens, 1), threadgroup=(min(256, wide // EACH), 1, 1),
        output_shapes=[x.shape, (tokens, wide // EACH)], output_dtypes=[x.dtype, mx.float32],
    )
    return Token(x, following, parts)


@lru_cache
def _tile(tokens: int) -> int:
    """Split wide batches evenly. More than eight sets of sums spill out of registers."""
    return next(n for n in range(min(tokens, 8), 0, -1) if tokens % n == 0)


def product(x: mx.array, layer: Any, kind: Any = mx.float32) -> mx.array:
    """The tokens with one packed matrix."""
    tokens, size = x.shape
    tile = _tile(tokens)
    wide = layer.weight.shape[0]
    each = EACH if tokens > 1 and wide % EACH == 0 else 1
    return kernel("product", "x w scales biases", "out", _PRODUCT, _AS_IT_IS)(
        inputs=[x, layer.weight, layer.scales, layer.biases],
        template=[
            ("T", x.dtype), ("OUT", kind), ("BITS", layer.bits), ("SIZE", size), ("WIDE", wide),
            ("EACH", each), ("TOKENS", tile), ("TILED", tile != tokens),
        ],
        grid=(32, wide // each, tokens // tile), threadgroup=(32, min(8, wide // each), 1),
        # MLX hands over less than eight numbers in another way, and would compile the next kernel again and again.
        output_shapes=[(max(tokens, -(-8 // wide)), wide)], output_dtypes=[kind],
    )[0]


def leave(x: mx.array, layer: Any, before: mx.array, norm: Any) -> Token:
    """The tokens, and what this matrix makes of `x` added to them."""
    tokens, size = x.shape
    tile = _tile(tokens)
    wide = before.shape[1]
    each = 1 if tokens == 1 else EACH
    after = kernel("leave", "x w scales biases before norm", "after next parts", _PRODUCT, _ADD_ONE if tokens == 1 else _ADD)(
        inputs=[x, layer.weight, layer.scales, layer.biases, before, norm.weight],
        template=[("T", x.dtype), ("BITS", layer.bits), ("SIZE", size), ("WIDE", wide), ("EACH", each), ("TOKENS", tile), ("TILED", tile != tokens)],
        grid=(32, wide // each, tokens // tile), threadgroup=(32, 8, 1),
        output_shapes=[before.shape, before.shape, (tokens, wide // EACH)], output_dtypes=[x.dtype, x.dtype, mx.float32],
    )
    return Token(*after)


def ask(token: Token, mlp: Any, eps: float, norm: Any) -> Token:
    """The tokens, and what their experts say added to them."""
    x, shared, many = token.next, mlp.shared_expert, mlp.switch_mlp
    tokens, size = x.shape
    tile = _tile(tokens)
    slots, count = mlp.top_k + 1, many.num_experts
    wide = shared.gate_proj.weight.shape[0]
    wishes, *beside = (product(x, layer) for layer in (mlp.gate, shared.gate_proj, shared.up_proj, mlp.shared_expert_gate))
    experts = [a for layer in (many.gate_proj, many.up_proj) for a in (layer.weight, layer.scales, layer.biases)]
    down = [a for layer in (many.down_proj, shared.down_proj) for a in (layer.weight, layer.scales, layer.biases)]
    kind = [("T", x.dtype), ("BITS", many.gate_proj.bits), ("SLOTS", slots), ("TOKENS", tile), ("TILED", tile != tokens)]
    before = [*kind, ("EACH", EACH), ("SIZE", size), ("WIDE", wide), ("EXPERTS", count), ("PARTS", size // EACH)]
    behind = [*kind, ("EACH", 1 if tokens == 1 else EACH), ("SIZE", wide), ("WIDE", size)]
    into = "gate_w gate_scales gate_biases up_w up_scales up_biases"
    out_of = "down_w down_scales down_biases shared_w shared_scales shared_biases before norm"
    given: dict[str, Any] = {
        "output_shapes": [x.shape, x.shape, (tokens, size // EACH)], "output_dtypes": [x.dtype, x.dtype, mx.float32],
    }
    if tokens < SHARING:
        found, whom, shares = kernel(
            "asked", f"x parts wishes shared_gate shared_up shared_door {into} eps", "out experts shares", _ASKED, CHOICE, _ASKED_ALONE, head=_CURLS,
        )(
            inputs=[x, token.parts, wishes, *beside, *experts, eps], template=before,
            grid=(32, wide // EACH, slots * tokens), threadgroup=(32, 8, 1),
            output_shapes=[(tokens, slots, wide), (tokens, slots), (tokens, slots)], output_dtypes=[x.dtype, mx.int32, mx.float32],
        )
        return Token(*kernel("answered", f"x experts shares {out_of}", "after next parts", _ANSWERED, _ADD_ONE)(
            inputs=[found, whom, shares, *down, token.now, norm.weight], template=[one for one in behind if one[0] != "TOKENS"],
            grid=(32, size, tokens), threadgroup=(32, 8, 1), **given,
        ))
    most = tokens * (slots - 1)
    whom, asks, places, shares = kernel(
        "routes", "parts wishes shared_door eps", "experts asks places shares", _ROUTES, CHOICE, _LISTED,
    )(
        inputs=[token.parts, wishes, beside[2], eps], template=before, grid=(32 * tile, tokens // tile, 1), threadgroup=(32 * tile, 1, 1),
        output_shapes=[(most,), (most,), (most, tile), (tokens, slots)], output_dtypes=[mx.int32, mx.int32, mx.int32, mx.float32],
    )
    found = kernel(
        "asked_by_some", f"x parts experts asks places shared_gate shared_up {into} eps", "out", _ASKED_BY_SOME, head=_CURLS,
    )(
        inputs=[x, token.parts, whom, asks, places, *beside[:2], *experts, eps], template=before,
        grid=(32, wide // EACH, most + tokens), threadgroup=(32, 8, 1), output_shapes=[(tokens, slots, wide)], output_dtypes=[x.dtype],
    )[0]
    return Token(*kernel("answered_to_some", f"x experts asks places shares {out_of}", "after next parts", _ANSWERED_TO_SOME, _ADD)(
        inputs=[found, whom, asks, places, shares, *down, token.now, norm.weight], template=behind,
        grid=(32, size // EACH, tokens // tile), threadgroup=(32, 8, 1), **given,
    ))


class Summary(ArraysCache):
    """The sum of the text that a layer keeps, and the last tokens that are not in it for good yet.

    There are two forms. In the library's own there are the last three tokens as they came from the
    matrix, and the sum. Whoever asks for `cache` gets that. In the quick one the tokens stand in a
    ring, and the sum may be some tokens behind: guesses that turned out right go into it with the
    next step. So a wrong guess costs nothing, and nothing is copied.
    """

    def __init__(self, layer: Any) -> None:
        self._layer = layer
        self._plain: list[mx.array | None] = [None, None]
        # The sum, the ring, and how fast each token in it was learnt.
        self._quick: tuple[mx.array, mx.array, mx.array] | None = None
        # The next place in the ring, and how many tokens before it are not in the sum yet.
        self._place = self._behind = 0
        self._guessed = False

    # --- The library's form ---

    @property
    def cache(self) -> list[mx.array | None]:
        if self._quick is not None:
            total, ring, pace = self._quick
            # The step that wrote the sum wrote into the ring too, and MLX does not know that.
            mx.eval(total)
            if self._behind:
                _, total = summed(self._layer, (total, ring, pace), self.now(), None)
            rows = mx.array([(self._place - 3 + i) % RING for i in range(3)])
            self._plain = [ring[rows][None], total[None]]
            mx.eval(self._plain)
            self._quick = None
        return self._plain

    @cache.setter
    def cache(self, parts: Sequence[mx.array | None]) -> None:
        self._plain, self._quick, self._behind = list(parts), None, 0

    def update_window(self, index: int, source: mx.array, width: int, *, lengths: mx.array | None = None) -> mx.array:
        tail = super().update_window(index, source, width, lengths=lengths)
        # A pending slice keeps the whole convolution input alive through all the layers.
        mx.async_eval(tail)
        return tail

    # --- The quick form ---

    def places(self, kind: Any) -> tuple[mx.array, mx.array, mx.array]:
        if self._quick is None:
            how = self._layer
            tokens, total = self._plain
            ring = mx.zeros((RING, how.conv_dim), kind)
            if tokens is not None:
                ring[:3] = tokens[0].astype(kind)
            total = mx.zeros((how.num_v_heads, how.head_v_dim, how.head_k_dim)) if total is None else total[0]
            self._quick = total, ring, mx.zeros((RING, how.num_v_heads, 2))
            # Nobody else may still count on what stands in the ring.
            mx.eval(self._quick)
            self._place, self._behind, self._plain = 3, 0, [None, None]
        return self._quick

    def now(self, offset: int = 0, position: int = 0, tokens: int = 0) -> mx.array:
        return mx.array([offset, position, self._place % RING, self._behind, 1 if self._guessed else tokens, 0, 0, 0], mx.int32)

    def at(self) -> tuple[int, int, bool]:
        return self._place % RING, self._behind, self._guessed

    def wrote(self, tokens: int, total: mx.array) -> None:
        assert self._quick is not None
        self._quick = total, *self._quick[1:]
        self._place += tokens
        self._behind = tokens - 1 if self._guessed else 0

    def parts(self) -> tuple[Any, ...]:
        """Everything it holds now, as it is. For coming back very soon."""
        return tuple(self._plain) if self._quick is None else (self._quick, self._place, self._behind)

    def back_to(self, parts: tuple[Any, ...]) -> None:
        if len(parts) == 2:
            self.cache = parts
        else:
            self._quick, self._place, self._behind = parts

    def held(self) -> list[mx.array]:
        return [a for a in (self._quick[:1] if self._quick else self._plain) if a is not None]

    @property
    def nbytes(self) -> int:
        return sum(a.nbytes for a in self._quick or self._plain if a is not None)

    # --- Guesses ---

    def start_speculation(self, length: int) -> int:
        if length > MOST:
            return super().start_speculation(length)
        self._guessed = True
        return length

    def commit_speculation(self, accepted: Sequence[int], number: int) -> None:
        if not self._guessed:
            super().commit_speculation(accepted, number)
            return
        self._guessed = False
        self._place -= number - accepted[0]
        self._behind = accepted[0] - 1


def summed(how: Any, kept: Sequence[mx.array], now: mx.array, token: Token | None, eps: float = 1e-6) -> tuple[mx.array, mx.array]:
    """What the text so far says to these tokens, and the new sum. Without a token only the sum is brought up to date."""
    total, ring, pace = kept
    kind, tokens = ring.dtype, 0 if token is None else token.next.shape[0]
    nothing = mx.zeros((8,))
    if token is None:
        fresh = gate = forget = learn = parts = nothing
    else:
        parts = token.parts
        fresh, gate, forget, learn = (product(token.next, layer) for layer in (how.in_proj_qkv, how.in_proj_z, how.in_proj_a, how.in_proj_b))
    keys, values, key, value, size = how.num_k_heads, how.num_v_heads, how.head_k_dim, how.head_v_dim, how.hidden_size
    each = min(8, value // 4)
    out, after = kernel(
        "summed", "before ring pace fresh gate forget learn parts conv decay bias norm now eps", "out after", _NOW, _SUMMED, head=_SUMMED_HEAD,
    )(
        inputs=[total, ring, pace, fresh, gate, forget, learn, parts, how.conv1d.weight, how.A_log, how.dt_bias, how.norm.weight, now, eps],
        template=[
            ("T", kind), ("SIZE", size), ("PARTS", size // EACH), ("KEYS", keys), ("KEY", key), ("VALUES", values), ("VALUE", value),
            ("EACH_ROW", each), ("RING", RING), ("MOST", max(1, tokens)), ("TOKENS", tokens),
        ],
        grid=(values * (value // each) * 32, 1, 1), threadgroup=(value // each * 32, 1, 1),
        output_shapes=[(max(tokens, 1), values * value), total.shape], output_dtypes=[kind, mx.float32],
    )
    return out, after


class Kept(KVCache):
    """Keys and values of all tokens, in room for more of them.

    The quick layers write new ones right where they stay. MLX would copy everything that is kept
    whenever the step before is still running. It knows nothing about this, so each step takes
    something from the one before it, and whoever else asks for `keys` or `values` waits for the last.
    """

    def __init__(self) -> None:
        self._both: list[mx.array | None] = [None, None]
        self._last: mx.array | None = None
        # Whether nobody else may be reading what is kept here.
        self._own = False
        super().__init__()

    def _settled(self) -> list[mx.array | None]:
        if self._last is not None:
            mx.eval(self._last)
            self._last = None
        return self._both

    @property
    def keys(self) -> mx.array | None:
        return self._settled()[0]

    @keys.setter
    def keys(self, new: mx.array | None) -> None:
        self._settled()[0], self._own = new, False

    @property
    def values(self) -> mx.array | None:
        return self._settled()[1]

    @values.setter
    def values(self, new: mx.array | None) -> None:
        self._settled()[1], self._own = new, False

    def held(self) -> list[mx.array]:
        return [a for a in (*self._both, self._last) if a is not None]

    @property
    def nbytes(self) -> int:
        return sum(a.nbytes for a in self._both if a is not None)

    def update_and_fetch(self, keys: mx.array, values: mx.array) -> tuple[mx.array, mx.array]:
        self.make_room(keys.shape[2], keys.shape[1], keys.shape[3], keys.dtype)
        return super().update_and_fetch(keys, values)

    def make_room(self, tokens: int, heads: int, size: int, kind: Any) -> None:
        """Sees to it that so many more tokens have their place. It is always whole parts, because the
        last one is read to its end."""
        old, needed = self._both, self.offset + tokens
        if self._own and old[0] is not None and needed <= old[0].shape[2]:
            return
        self._settled()
        both = [mx.zeros((1, heads, -(-needed // ROOM) * ROOM, size), kind) for _ in range(2)]
        if self.offset:
            for new, a in zip(both, old, strict=True):
                assert a is not None
                new[..., : self.offset, :] = a[..., : self.offset, :]
        mx.eval(both)
        self._both, self._own = list(both), True

    @property
    def room(self) -> int:
        return 0 if self._both[0] is None else self._both[0].shape[2]

    def places(self, kind: Any) -> tuple[mx.array, mx.array, mx.array]:
        """Where to write, and what the step before this one gave."""
        keys, values = self._both
        assert self._own and keys is not None and values is not None
        return keys, values, self._last if self._last is not None else mx.zeros((8,), kind)

    def wrote(self, tokens: int, last: mx.array) -> None:
        self.offset += tokens
        self._last = last


def looked_up(how: Any, kept: Sequence[mx.array], now: mx.array, token: Token, eps: float) -> tuple[mx.array, mx.array]:
    """What each token finds in the text before it, and something that is there when it has been written down."""
    x = token.next
    tokens, wide = x.shape
    heads, shared, size = how.num_attention_heads, how.num_key_value_heads, how.head_dim
    kept_keys, kept_values, last = kept
    asked, keys, values = (product(x, layer) for layer in (how.q_proj, how.k_proj, how.v_proj))
    turns = how.rotary_emb.inv_freq
    queries, doors = kernel(
        "heads", "queries keys values parts query_norm key_norm turns kept_keys kept_values now eps last", "out doors", _NOW, _HEADS,
    )(
        inputs=[
            asked, keys, values, token.parts, how.q_norm.weight, how.k_norm.weight, turns, kept_keys, kept_values, now, eps, last,
        ],
        template=[
            ("T", x.dtype), ("SIZE", wide), ("PARTS", wide // EACH), ("HEADS", heads), ("KEPT", shared), ("HEAD", size),
            ("TURNED", turns.size * 2),
        ],
        grid=(32, heads + shared, tokens), threadgroup=(32, 1, 1),
        output_shapes=[(tokens, heads, size), (tokens, heads, size)], output_dtypes=[x.dtype, mx.float32],
    )
    parts = kept_keys.shape[2] // PART
    blocks = min(parts, SMALL) + -(-max(0, parts - SMALL) // 4)
    groups = -(-tokens // 4)
    each = -(-tokens // groups)
    rows = groups * each * 8
    found = kernel("looked", "queries keys values now scale", "out tops totals", _NOW, _LOOKED)(
        inputs=[queries, kept_keys, kept_values, now, how.scale],
        template=[
            ("T", x.dtype), ("HEADS", heads), ("HEAD", size), ("ALL", tokens), ("TOKENS", each), ("PART", PART), ("SMALL", SMALL),
        ],
        grid=(groups * 256, shared, blocks), threadgroup=(256, 1, 1),
        output_shapes=[(shared, blocks, rows, size), (shared, blocks, rows), (shared, blocks, rows)], output_dtypes=[mx.float32] * 3,
    )
    out = kernel("together", "found tops totals doors", "out", _TOGETHER)(
        inputs=[*found, doors], template=[("T", x.dtype), ("HEADS", heads), ("HEAD", size)],
        grid=(size, tokens * 8, shared), threadgroup=(size, 1, 1),
        output_shapes=[(tokens, heads * size)], output_dtypes=[x.dtype],
    )[0]
    # The next step needs only the dependency on the write to the cache. Keep its
    # shape fixed so MLX can reuse the plan whatever the previous step's width.
    return out, queries[0, 0, :8]


class QuickMixture:
    """What the model would write after each of up to 32 tokens of text, with the library's weights."""

    def __init__(self, words: Any) -> None:
        self._words, self._layers = words, words.model.layers
        # For every number of tokens and every size of room there is a plan of all the kernels, which
        # MLX goes through again without any Python. Making one takes as long as a few steps.
        self._plan = lru_cache(32)(lambda *_: mx.compile(self._pass))

    def __call__(self, tokens: mx.array, caches: list[Any], position: int, *, last_only: bool = False) -> mx.array:
        """`position` is where the first of them stands. That is less than how many there were before it
        when there were pictures among them."""
        kind = self._words.lm_head.scales.dtype
        sums = [cache for cache in caches if isinstance(cache, Summary)]
        looks = [cache for cache in caches if isinstance(cache, Kept)]
        if len({cache.at() for cache in sums}) > 1:
            # Somebody has asked only some of them for the library's form, and those begin anew.
            for cache in sums:
                cache.cache = cache.cache
        for layer, cache in zip(self._layers, caches, strict=True):
            if isinstance(cache, Kept):
                cache.make_room(tokens.size, layer.self_attn.num_key_value_heads, layer.self_attn.head_dim, kind)
        kept = [cache.places(kind) for cache in caches]
        now = sums[0].now(looks[0].offset, position, tokens.size)
        watch = self._layers[0].watch
        step = self._plan(tokens.size, last_only, looks[0].room, watch.wanted)
        out, seen, new = step(tokens, now, kept, int(last_only))
        for cache, one in zip(caches, new, strict=True):
            cache.wrote(tokens.size, one)
        watch.seen |= seen
        return out

    def _pass(self, tokens: mx.array, now: mx.array, kept: list[Any], last_only: int) -> tuple[mx.array, dict[int, mx.array], list[mx.array]]:
        model, layers = self._words.model, self._layers
        token, seen, new = prepare(model.embed_tokens(tokens), layers[0].input_layernorm), {}, []
        for number, (layer, own) in enumerate(zip(layers, kept, strict=True)):
            eps = layer.input_layernorm.eps
            if layer.is_linear:
                how = layer.linear_attn
                (found, one), last = summed(how, own, now, token, eps), how.out_proj
            else:
                how = layer.self_attn
                (found, one), last = looked_up(how, own, now, token, eps), how.o_proj
            new.append(one)
            token = leave(found, last, token.now, layer.post_attention_layernorm)
            token = ask(token, layer.mlp, eps, layers[number + 1].input_layernorm if number + 1 < len(layers) else model.norm)
            if number in layer.watch.wanted:
                seen[number] = token.now[None]
        x = token.now[-1:] if last_only else token.now
        return product(model.norm(x), self._words.lm_head, x.dtype), seen, new

    def make_cache(self) -> list[Any]:
        return [Summary(layer.linear_attn) if layer.is_linear else Kept() for layer in self._layers]


def fits(words: Any) -> bool:
    """Whether this is the family, packed the way these kernels were written for."""
    if type(words).__module__ != "mlx_vlm.models.qwen3_5_moe.language" or mx.default_device() != mx.gpu:
        return False

    def packed(layer: Any) -> bool:
        return (
            getattr(layer, "bits", 0) in (4, 8) and layer.group_size == 64 and getattr(layer, "mode", "affine") == "affine"
            and layer.get("biases") is not None and "bias" not in layer
        )

    # The kernels know one kind of numbers for everything that isn't packed.
    kinds = {a.dtype for _, a in tree_flatten(words.parameters()) if mx.issubdtype(a.dtype, mx.floating)}
    if len(kinds) != 1 or not packed(words.get("lm_head")):
        return False
    for layer in words.model.layers:
        mlp = layer.mlp
        experts = [mlp.switch_mlp.gate_proj, mlp.switch_mlp.up_proj, mlp.switch_mlp.down_proj, mlp.shared_expert.down_proj]
        beside = [mlp.gate, mlp.shared_expert_gate, mlp.shared_expert.gate_proj, mlp.shared_expert.up_proj]
        if layer.is_linear:
            how = layer.linear_attn
            own = [how.in_proj_qkv, how.in_proj_z, how.in_proj_a, how.in_proj_b, how.out_proj]
            shape = how.conv_kernel_size == 4 and how.head_k_dim % 32 == 0 and how.head_v_dim % 32 == 0
        else:
            how = layer.self_attn
            own = [how.q_proj, how.k_proj, how.v_proj, how.o_proj]
            shape = (
                how.head_dim in (32, 64, 128, 256) and how.rotary_emb.attention_scaling == 1
                and how.num_attention_heads == 8 * how.num_key_value_heads
            )
        if not (shape and mlp.norm_topk_prob and all(packed(one) for one in (*experts, *beside, *own))):
            return False
        if len({one.bits for one in experts}) != 1 or mlp.shared_expert.gate_proj.weight.shape[0] != experts[0].weight.shape[1]:
            return False
    return True
