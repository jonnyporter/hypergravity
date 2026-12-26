"""What a layer keeps that only looks at the last tokens."""

from __future__ import annotations

from typing import Any

import mlx.core as mx
from mlx_vlm.models.cache import AttentionSinkKVCache, RotatingKVCache

from .attention import few_rows, fits

# How far a conversation can always go back without a copy.
BACK = 256
# Room for single steps, until everything moves to the front of a new buffer.
_ROOM = 768


class _Band:
    """The mask made last, and the window it stands for. All layers of a pass share one."""

    mask: mx.array | None = None
    window = 0


_usual = mx.fast.scaled_dot_product_attention


def _attention(q: mx.array, k: Any, v: Any, *, scale: float, mask: Any = None, **more: Any) -> mx.array:
    window = _Band.window if mask is not None and mask is _Band.mask else 0
    if (
        (window or mask is None or isinstance(mask, str))
        and more.get("sinks") is None
        and fits(q, k, v, window=window > 0)
    ):
        return few_rows(q, k, v, scale, causal=mask is not None, window=window)
    if window:
        return _usual(q, k, v, scale=scale, mask="causal", window_size=window, **more)
    return _usual(q, k, v, scale=scale, mask=mask, **more)


def causal(q: mx.array, k: mx.array, v: mx.array, *, scale: float, window: int) -> mx.array:
    """Each token looks at itself and at those before it, but only at the last `window` of them. The last keys
    belong to these tokens."""
    if k.shape[2] <= window:
        window = 0
    if fits(q, k, v, window=window > 0):
        return few_rows(q, k, v, scale, causal=True, window=window)
    if window:
        return _usual(q, k, v, scale=scale, mask="causal", window_size=window)
    return _usual(q, k, v, scale=scale, mask="causal" if q.shape[2] > 1 else None)


def _piece(q: mx.array, k: mx.array, v: mx.array, scale: float) -> mx.array:
    """A piece after earlier keys. All heads share one mask for the future."""
    rows, keys = q.shape[2], k.shape[2]
    visible = mx.arange(keys) <= mx.arange(keys - rows, keys)[:, None]

    if rows <= 512:
        # Keep both groups in the same products. Splitting can change the last digits.
        scores = (q.reshape(1, 2, 8, rows, 256) * scale) @ k[:, :, None].swapaxes(-1, -2)
        weights = mx.softmax(mx.where(visible, scores, -mx.inf), axis=-1, precise=True)
        return (weights @ v[:, :, None]).reshape(q.shape)

    def group(i: int) -> mx.array:
        scores = (q[:, i * 8 : i * 8 + 8] * scale) @ k[:, i : i + 1].swapaxes(-1, -2)
        weights = mx.softmax(mx.where(visible, scores, -mx.inf), axis=-1, precise=True)
        return weights @ v[:, i : i + 1]

    first = group(0)
    mx.eval(first)
    return mx.concatenate([first, group(1)], axis=1)


def _mixture_attention(q: mx.array, k: Any, v: Any, *, scale: float, mask: Any = None, **more: Any) -> mx.array:
    # For long reads MLX can build the entire score matrix. Finish one group of
    # heads before allocating the other, without cutting any of the sums.
    if (
        isinstance(mask, str) and mask == "causal" and more.get("sinks") is None
        and isinstance(k, mx.array) and isinstance(v, mx.array) and q.ndim == k.ndim == 4
        and q.shape[:2] == (1, 16) and k.shape[:2] == (1, 2) and v.shape == k.shape
        and q.shape[-1] == k.shape[-1] == 256 and q.dtype == k.dtype == v.dtype == mx.bfloat16
    ):
        rows, keys = q.shape[2], k.shape[2]
        if (16 < rows <= 512 or rows == 2048) and keys >= 4096 and scale == 0.0625 and more.keys() <= {"sinks"}:
            return _piece(q, k, v, scale)
        if rows >= 1024 and rows * keys >= 8 * 1024**2:
            first = _usual(q[:, :8], k[:, :1], v[:, :1], scale=scale, mask=mask, **more)
            mx.eval(first)
            second = _usual(q[:, 8:], k[:, 1:], v[:, 1:], scale=scale, mask=mask, **more)
            return mx.concatenate([first, second], axis=1)
    return _attention(q, k, v, scale=scale, mask=mask, **more)


def teach_attention(*, mixture: bool = False) -> None:
    """The families hand a window to MLX as an array of yes and no, and that takes the long way.
    There is a quicker one for whoever knows that it is a window."""
    if mx.default_device() == mx.gpu:
        mx.fast.scaled_dot_product_attention = _mixture_attention if mixture else _attention


class Window(RotatingKVCache):
    """The last tokens in order, and some more before them.

    The library's own window is a ring: the newest token takes the place of the oldest, and then
    nothing can be taken back. Here going back is only a smaller number, as long as a whole window
    is left before it.
    """

    is_speculating = False
    # Rows that have to be free behind the newest token.
    _behind = 0

    def __init__(self, size: int) -> None:
        super().__init__(max_size=size)

    def update_and_fetch(self, keys: mx.array, values: mx.array) -> tuple[mx.array, mx.array]:
        new = keys.shape[2]
        if self.keys is None or self._idx + new + self._behind > self.keys.shape[2]:
            self._move(new, keys, values)
        end = self._idx + new
        self.keys[..., self._idx : end, :] = keys
        self.values[..., self._idx : end, :] = values
        self._idx, self.offset = end, self.offset + new
        first = max(0, end - new - (self.max_size - 1))
        return self.keys[..., first:end, :], self.values[..., first:end, :]

    def make_room(self, new: int) -> None:
        """For rows that come in more than one part. Without it a later part could push out what is needed for going
        back before the first."""
        if self.keys is not None and self._idx + new + self._behind > self.keys.shape[2]:
            self._move(new, self.keys, self.values)

    def _move(self, new: int, keys: mx.array, values: mx.array) -> None:
        kept = min(self._idx, self.max_size - 1 + BACK)
        size = -(-(kept + max(new + self._behind, _ROOM)) // 256) * 256
        self.keys = _longer(self.keys, self._idx - kept, self._idx, size, keys)
        self.values = _longer(self.values, self._idx - kept, self._idx, size, values)
        self._idx = kept

    def make_mask(self, N: int, window_size: int | None = None, return_array: bool = False) -> Any:
        window = window_size or self.max_size
        seen = min(self._idx, self.max_size - 1) + N
        if seen <= window and not return_array:
            return None if N == 1 else "causal"
        rows, columns = mx.arange(seen - N, seen)[:, None], mx.arange(seen)[None]
        _Band.mask, _Band.window = (columns <= rows) & (columns > rows - window), window
        return _Band.mask

    def _temporal_order(self, v: mx.array) -> mx.array:
        return v

    def is_trimmable(self) -> bool:
        return True

    def can_go_back(self, tokens: int) -> bool:
        """Whether a whole window is left then, or everything since the beginning."""
        left = self._idx - tokens
        return left >= 0 and (left >= self.max_size - 1 or left == self.offset - tokens)

    def trim(self, n: int) -> int:
        n = min(n, self._idx)
        self._idx -= n
        self.offset -= n
        return n

    def clear(self, position: int) -> None:
        """Forgets everything, and goes on at this position."""
        self.keys = self.values = None
        self._idx, self.offset = 0, position

    @property
    def state(self) -> tuple[mx.array | None, mx.array | None]:
        if self.keys is None:
            return None, None
        return self.keys[..., : self._idx, :], self.values[..., : self._idx, :]

    @state.setter
    def state(self, pair: tuple[mx.array | None, mx.array | None]) -> None:
        # New names for them: writing into an array also changes it for everybody else who holds it.
        self.keys, self.values = (None if a is None else a[...] for a in pair)
        self._idx = 0 if self.keys is None else self.keys.shape[2]

    # What the library asks for when it takes back guesses that were wrong.

    def start_speculation(self, length: int) -> int:
        self.is_speculating = True
        return self.offset

    def validate_speculation(self, lengths: list[int], began: int) -> None:
        pass

    def commit_speculation(self, lengths: list[int], began: int) -> None:
        self.trim(self.offset - began - lengths[0])
        self.is_speculating = False

    def abort_speculation(self, began: int) -> None:
        self.trim(self.offset - began)
        self.is_speculating = False


class SinkWindow(Window, AttentionSinkKVCache):
    """The same for a family that wants a row of zeros right behind the newest token."""

    _behind = 1
    # Rows that something was written to. Behind them everything is zero.
    _written = 0

    def update_and_fetch(self, keys: mx.array, values: mx.array) -> tuple[mx.array, mx.array]:
        found = super().update_and_fetch(keys, values)
        if (end := self._idx) < self._written:
            self.keys[..., end : end + 1, :] = 0
            self.values[..., end : end + 1, :] = 0
        self._written = max(self._written, end)
        return found

    def _move(self, new: int, keys: mx.array, values: mx.array) -> None:
        super()._move(new, keys, values)
        self._written = self._idx

    def with_sink(self, length: int) -> tuple[mx.array, mx.array]:
        rows = slice(self._idx - length, self._idx + 1)
        return self.keys[..., rows, :], self.values[..., rows, :]


def _longer(old: mx.array | None, first: int, end: int, size: int, like: mx.array) -> mx.array:
    room = mx.zeros((*like.shape[:2], size, like.shape[3]), like.dtype)
    if old is not None and end > first:
        room[..., : end - first, :] = old[..., first:end, :]
    return room
