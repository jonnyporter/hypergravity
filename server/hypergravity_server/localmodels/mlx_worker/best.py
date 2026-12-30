"""Find the best few words without sorting the whole vocabulary."""

from __future__ import annotations

import mlx.core as mx

_GROUP = 64


def best(x: mx.array, count: int) -> tuple[mx.array, mx.array]:
    """The best words of each row, in order. Of equal ones the first come first."""
    rows, words = x.shape
    if x.dtype not in (mx.bfloat16, mx.float16) or words < count * _GROUP or count > 64 or mx.default_device() != mx.gpu:
        ids = mx.argsort(-x.astype(mx.float32), axis=-1)[:, :count]
        return ids, mx.take_along_axis(x, ids, axis=-1)
    # Keep whole groups. Each discarded group loses to at least one word in
    # each kept group, even if almost every score is minus infinity.
    whole = words // _GROUP * _GROUP
    tops = mx.max(x[:, :whole].reshape(rows, -1, _GROUP), axis=-1)
    groups = mx.argsort(-tops, axis=-1)[:, :count]
    # Put candidates back in token order before the second stable sort.
    starts = mx.sort(groups, axis=-1)[:, :, None] * _GROUP
    ids = (starts + mx.arange(_GROUP, dtype=mx.uint32)).reshape(rows, -1)
    if whole < words:
        tail = mx.broadcast_to(mx.arange(whole, words, dtype=mx.uint32), (rows, words - whole))
        ids = mx.concatenate([ids, tail], axis=-1)
    scores = mx.take_along_axis(x, ids, axis=-1)
    places = mx.argsort(-scores, axis=-1)[:, :count]
    ids = mx.take_along_axis(ids, places, axis=-1)
    return ids, mx.take_along_axis(x, ids, axis=-1)
