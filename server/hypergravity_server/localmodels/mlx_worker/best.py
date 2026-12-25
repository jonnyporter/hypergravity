"""The best few of many words. MLX sorts all 200,000 of them for that, for every token."""

from __future__ import annotations

import mlx.core as mx

_GROUP = 256
# Room for all that are as good as the last one wanted.
_ROOM = 1024

_COLLECT = r"""
    const uint word = thread_position_in_grid.x, row = thread_position_in_grid.y;
    if (x[row * WORDS + word] >= least[row]) {
        const uint place = atomic_fetch_add_explicit(&count[row], 1, memory_order_relaxed);
        if (place < ROOM) atomic_store_explicit(&found[row * ROOM + place], word + 1, memory_order_relaxed);
    }
"""

_collect = mx.fast.metal_kernel(
    name="hypergravity_collect", input_names=["x", "least"], output_names=["count", "found"], source=_COLLECT, atomic_outputs=True,
)


def best(x: mx.array, count: int) -> tuple[mx.array, mx.array]:
    """The `count` best of each row (rows, words): which they are, and their values, best first.

    Of equal ones the first come first, so the result is always the same.
    """
    rows, words = x.shape
    if x.dtype != mx.bfloat16 or words < 16 * _GROUP or count > 64 or mx.default_device() != mx.gpu:
        ids = mx.argsort(-x.astype(mx.float32), axis=-1)[:, :count]
        return ids, mx.take_along_axis(x, ids, axis=-1)
    # As many are at least this good, because so many groups have one that is.
    whole = words // _GROUP * _GROUP
    tops = mx.max(x[:, :whole].reshape(rows, -1, _GROUP), axis=-1)
    least = mx.sort(tops, axis=-1)[:, -count]
    _, found = _collect(
        inputs=[x, least], template=[("WORDS", words), ("ROOM", _ROOM)], grid=(words, rows, 1), threadgroup=(_GROUP, 1, 1),
        output_shapes=[(rows,), (rows, _ROOM)], output_dtypes=[mx.uint32] * 2, init_value=0,
    )
    # They were found in any order. Free places hold a zero, and come first now.
    ids = mx.sort(found, axis=-1)
    there = ids > 0
    ids = mx.maximum(ids, 1) - 1
    # A number of 16 bits that sorts like the value, and behind it the place among the ids.
    bits = mx.view(mx.take_along_axis(x, ids, axis=-1), mx.uint16).astype(mx.uint32)
    order = mx.where(bits >= 0x8000, 0xFFFF - bits, bits + 0x8000)
    keys = mx.where(there, order * _ROOM + (_ROOM - 1 - mx.arange(_ROOM, dtype=mx.uint32)), mx.array(0, mx.uint32))
    places = _ROOM - 1 - mx.sort(keys, axis=-1)[:, ::-1][:, :count] % _ROOM
    ids = mx.take_along_axis(ids, places, axis=-1)
    return ids, mx.take_along_axis(x, ids, axis=-1)
