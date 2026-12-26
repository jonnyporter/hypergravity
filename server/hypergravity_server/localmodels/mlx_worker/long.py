"""What a full-attention layer keeps for a very long conversation.

Older tokens are packed into fixed closed parts of 8-bit codes with one 16-bit factor per row.
Closed parts never change or move, so branches share them without copying. Newest tokens stay in
16 bits in one pre-allocated open buffer until enough have gathered to close the next part.
"""

from __future__ import annotations

import secrets
from typing import NamedTuple

import mlx.core as mx
from mlx_vlm.models.cache import KVCache

from . import attention

# Tokens in one closed part.
PART = 32768
# Tokens that stay in 16 bits behind a full part before it closes.
LATE = 8192
# Extra room in the open buffer for one full reading chunk and guesses.
_EXTRA = 2048 + 256


class _Part(NamedTuple):
    """One closed part: 8-bit codes and one 16-bit factor per row, for keys and values."""

    k: mx.array
    ks: mx.array
    v: mx.array
    vs: mx.array


def pack(x: mx.array) -> tuple[mx.array, mx.array]:
    """Packs each row into int8 codes with one 16-bit factor. A row of zeros gets factor 1."""
    scale_dtype = x.dtype if x.dtype in (mx.float16, mx.bfloat16) else mx.bfloat16
    x32 = x.astype(mx.float32)
    top = mx.max(mx.abs(x32), axis=-1, keepdims=True)
    raw = (top / 127.0).astype(scale_dtype)
    # Next representable 16-bit float up; keeps |x| / factor < 127.5 even for float16 subnormals.
    up = mx.view(mx.view(raw, mx.uint16) + mx.array(1, mx.uint16), scale_dtype)
    needed = mx.where(top >= 127.5 * raw.astype(mx.float32), up, raw)
    factor = mx.where(top > 0, needed, mx.array(1.0, scale_dtype))
    codes = mx.clip(mx.round(x32 / factor.astype(mx.float32)), -127, 127).astype(mx.int8)
    return codes, factor


def unpack(codes: mx.array, factors: mx.array, dtype: mx.Dtype) -> mx.array:
    """Restores packed rows to `dtype`."""
    return (codes.astype(mx.float32) * factors.astype(mx.float32)).astype(dtype)


class Long(KVCache):
    """Keys and values for up to a million tokens: closed 8-bit parts plus one 16-bit open buffer."""

    def __init__(self) -> None:
        self.offset = 0
        self._parts: list[_Part] = []
        self._ids: list[str] = []
        self._open_k: mx.array | None = None
        self._open_v: mx.array | None = None
        self._open = 0
        self._dtype: mx.Dtype | None = None

    def _ensure_open(self, like: mx.array, dtype: mx.Dtype, least: int = 0) -> None:
        room = max(PART + LATE + _EXTRA, least)
        if self._open_k is None or self._open_k.shape[2] < least:
            shape = (*like.shape[:2], room, like.shape[3])
            self._open_k = mx.zeros(shape, dtype)
            self._open_v = mx.zeros(shape, dtype)

    def add(self, keys: mx.array, values: mx.array) -> None:
        """Takes up new rows in 16 bits, closing full parts when the open buffer passes `PART + LATE`."""
        new = keys.shape[2]
        if not new:
            return
        self._dtype = keys.dtype
        self._ensure_open(keys, keys.dtype)
        assert self._open_k is not None and self._open_v is not None
        room = self._open_k.shape[2]
        at = 0
        while at < new:
            take = min(new - at, room - self._open)
            end = self._open + take
            chunk_k = keys if at == 0 and take == new else keys[..., at : at + take, :]
            chunk_v = values if at == 0 and take == new else values[..., at : at + take, :]
            self._open_k[..., self._open : end, :] = chunk_k
            self._open_v[..., self._open : end, :] = chunk_v
            self._open = end
            self.offset += take
            at += take
            self._close()

    def _close(self) -> None:
        if self._open <= PART + LATE:
            return
        assert self._open_k is not None and self._open_v is not None
        count = (self._open - LATE - 1) // PART
        for n in range(count):
            first, end = n * PART, (n + 1) * PART
            k, ks = pack(self._open_k[..., first:end, :])
            v, vs = pack(self._open_v[..., first:end, :])
            self._parts.append(_Part(k, ks, v, vs))
            self._ids.append(secrets.token_hex(16))
        moved = count * PART
        rest = self._open - moved
        if rest:
            tail_k = self._open_k[..., moved : self._open, :]
            tail_v = self._open_v[..., moved : self._open, :]
            if rest > moved:
                # Separate buffers so overlapping ranges never alias on update.
                tail_k, tail_v = tail_k + 0, tail_v + 0
            self._open_k[..., :rest, :] = tail_k
            self._open_v[..., :rest, :] = tail_v
        self._open = rest

    def find(self, queries: mx.array, scale: float, last: bool = False) -> mx.array:
        """Causal attention over all kept tokens. With `last`, only the last token asks."""
        opened = (self._open_k, self._open_v, self._open) if self._open and self._open_k is not None and self._open_v is not None else None
        return attention.parts(queries, self._parts, opened, scale, last=last)

    def update_and_fetch(self, keys: mx.array, values: mx.array) -> tuple[mx.array, mx.array]:
        self.add(keys, values)
        k, v = self.keys, self.values
        assert k is not None and v is not None
        return k, v

    def empty(self) -> bool:
        return self.offset == 0

    def trim(self, n: int) -> int:
        """Rolls back `n` tokens, unpacking a closed part back into the open buffer when cut."""
        n = min(n, self.offset)
        if n <= 0:
            return 0
        target = self.offset - n
        closed = self.offset - self._open
        if target >= closed:
            self._open = target - closed
            self.offset = target
            return n
        pos, keep_parts, keep_ids, cut, kept = 0, [], [], None, 0
        for part, pid in zip(self._parts, self._ids, strict=True):
            length = part.k.shape[2]
            if pos + length <= target:
                keep_parts.append(part)
                keep_ids.append(pid)
                pos += length
            else:
                cut, kept = part, target - pos
                break
        self._parts = keep_parts
        self._ids = keep_ids
        self._open = kept
        self.offset = target
        if cut is not None and kept > 0:
            dtype = self._dtype or cut.ks.dtype
            self._ensure_open(cut.k, dtype, kept)
            assert self._open_k is not None and self._open_v is not None
            self._open_k[..., :kept, :] = unpack(cut.k[..., :kept, :], cut.ks[..., :kept, :], dtype)
            self._open_v[..., :kept, :] = unpack(cut.v[..., :kept, :], cut.vs[..., :kept, :], dtype)
        return n

    @property
    def nbytes(self) -> int:
        total = sum(a.nbytes for part in self._parts for a in part)
        if self._open_k is not None and self._open_v is not None:
            total += self._open_k.nbytes + self._open_v.nbytes
        return total

    def _whole(self, which: int) -> mx.array | None:
        if not self.offset:
            return None
        dtype = self._dtype or self._parts[0].ks.dtype
        pieces = [unpack(part[which], part[which + 1], dtype) for part in self._parts]
        buf = self._open_k if which == 0 else self._open_v
        if self._open and buf is not None:
            pieces.append(buf[..., : self._open, :])
        return pieces[0] if len(pieces) == 1 else mx.concatenate(pieces, axis=2)

    @property
    def keys(self) -> mx.array | None:
        return self._whole(0)

    @property
    def values(self) -> mx.array | None:
        return self._whole(2)

    @property
    def state(self) -> tuple[mx.array | None, mx.array | None]:
        return self.keys, self.values

    @state.setter
    def state(self, pair: tuple[mx.array | None, mx.array | None]) -> None:
        self._parts = []
        self._ids = []
        self._open_k = self._open_v = None
        self._open = self.offset = 0
        self._dtype = None
        if pair[0] is not None and pair[1] is not None and pair[0].shape[2] > 0:
            self.add(pair[0], pair[1])

    # --- What `State` needs ---

    def arrays(self) -> list[mx.array]:
        """Arrays held in memory, without unpacking closed parts."""
        held = [a for part in self._parts for a in part]
        if self._open_k is not None and self._open_v is not None:
            held += [self._open_k, self._open_v]
        return held

    def branch(self, at: int, into: Long | None = None) -> Long:
        """Fills `into` (or a new `Long`) up to `at` tokens, sharing closed parts without copying."""
        other = Long() if into is None else into
        other._parts = []
        other._ids = []
        other._open_k = other._open_v = None
        other._open = other.offset = 0
        other._dtype = self._dtype
        at = min(at, self.offset)
        if at <= 0:
            return other
        pos = 0
        for part, pid in zip(self._parts, self._ids, strict=True):
            length = part.k.shape[2]
            if pos + length <= at:
                other._parts.append(part)
                other._ids.append(pid)
                pos += length
            else:
                kept = at - pos
                if kept > 0:
                    dtype = self._dtype or part.ks.dtype
                    other._ensure_open(part.k, dtype, kept)
                    assert other._open_k is not None and other._open_v is not None
                    other._open_k[..., :kept, :] = unpack(part.k[..., :kept, :], part.ks[..., :kept, :], dtype)
                    other._open_v[..., :kept, :] = unpack(part.v[..., :kept, :], part.vs[..., :kept, :], dtype)
                    other._open = kept
                pos = at
                break
        if pos < at:
            assert self._open_k is not None and self._open_v is not None
            kept = at - pos
            dtype = self._dtype or self._open_k.dtype
            other._ensure_open(self._open_k, dtype, kept)
            assert other._open_k is not None and other._open_v is not None
            other._open_k[..., :kept, :] = self._open_k[..., :kept, :]
            other._open_v[..., :kept, :] = self._open_v[..., :kept, :]
            other._open = kept
        other.offset = at
        return other

    def save(self, prefix: str, end: int) -> dict[str, mx.array]:
        """Tensors up to `end`, keeping closed parts as int8."""
        end = min(end, self.offset)
        if end <= 0:
            return {}
        out: dict[str, mx.array] = {}
        pos = 0
        for number, part in enumerate(self._parts):
            length = part.k.shape[2]
            if pos + length <= end:
                out |= {
                    f"{prefix}.p.{number}.k": part.k, f"{prefix}.p.{number}.ks": part.ks,
                    f"{prefix}.p.{number}.v": part.v, f"{prefix}.p.{number}.vs": part.vs,
                }
                pos += length
            else:
                kept = end - pos
                if kept > 0:
                    dtype = self._dtype or part.ks.dtype
                    out[f"{prefix}.open.0"] = unpack(part.k[..., :kept, :], part.ks[..., :kept, :], dtype)
                    out[f"{prefix}.open.1"] = unpack(part.v[..., :kept, :], part.vs[..., :kept, :], dtype)
                pos = end
                break
        if pos < end:
            assert self._open_k is not None and self._open_v is not None
            kept = end - pos
            out[f"{prefix}.open.0"] = self._open_k[..., :kept, :]
            out[f"{prefix}.open.1"] = self._open_v[..., :kept, :]
        return out

    def closed_before(self, end: int) -> list[tuple[str, _Part]]:
        """Closed parts wholly within `end`."""
        end = min(end, self.offset)
        found: list[tuple[str, _Part]] = []
        pos = 0
        for part, pid in zip(self._parts, self._ids, strict=True):
            length = part.k.shape[2]
            if pos + length <= end:
                found.append((pid, part))
                pos += length
            else:
                break
        return found

    def save_open(self, prefix: str, start: int, end: int) -> dict[str, mx.array]:
        """Rows in `[start, end)` in 16 bits, after the closed parts up to `start`."""
        end = min(end, self.offset)
        if end <= start:
            return {}
        ks: list[mx.array] = []
        vs: list[mx.array] = []
        pos = 0
        for part in self._parts:
            part_end = pos + part.k.shape[2]
            if part_end > start and pos < end:
                first, stop = max(start, pos) - pos, min(end, part_end) - pos
                dtype = self._dtype or part.ks.dtype
                ks.append(unpack(part.k[..., first:stop, :], part.ks[..., first:stop, :], dtype))
                vs.append(unpack(part.v[..., first:stop, :], part.vs[..., first:stop, :], dtype))
            pos = part_end
        if pos < end:
            assert self._open_k is not None and self._open_v is not None
            first, stop = max(start, pos) - pos, end - pos
            ks.append(self._open_k[..., first:stop, :])
            vs.append(self._open_v[..., first:stop, :])
        k = ks[0] if len(ks) == 1 else mx.concatenate(ks, axis=2)
        v = vs[0] if len(vs) == 1 else mx.concatenate(vs, axis=2)
        return {f"{prefix}.open.0": k, f"{prefix}.open.1": v}

    def load_parts(self, parts: list[tuple[str, _Part]], named: dict[str, mx.array], prefix: str) -> None:
        """Loads closed parts from separate files and any trailing open rows from `named`."""
        self._parts = []
        self._ids = []
        self._open_k = self._open_v = None
        self._open = self.offset = 0
        self._dtype = None
        expected = None
        for pid, part in parts:
            if (
                part.k.dtype != mx.int8 or part.v.dtype != mx.int8
                or part.ks.dtype not in (mx.float16, mx.bfloat16) or part.vs.dtype != part.ks.dtype
                or part.k.ndim != 4 or part.v.shape != part.k.shape or part.k.shape[2] <= 0
                or part.ks.shape != (*part.k.shape[:3], 1) or part.vs.shape != part.ks.shape
            ):
                raise ValueError("broken packed part")
            shape = (part.k.shape[0], part.k.shape[1], part.k.shape[3])
            if expected is not None and shape != expected:
                raise ValueError("part shape changed")
            expected = shape
            self._parts.append(part)
            self._ids.append(pid)
            self.offset += part.k.shape[2]
            self._dtype = part.ks.dtype
        if (open_k := named.get(f"{prefix}.open.0")) is not None:
            open_v = named[f"{prefix}.open.1"]
            if open_k.ndim != 4 or open_v.shape != open_k.shape:
                raise ValueError("broken open buffer")
            if expected is not None and (open_k.shape[0], open_k.shape[1], open_k.shape[3]) != expected:
                raise ValueError("open buffer shape does not match parts")
            self.add(open_k, open_v)

    def load(self, named: dict[str, mx.array], prefix: str) -> None:
        """Loads closed parts as int8 and any trailing open rows from `named`."""
        self._parts = []
        self._ids = []
        self._open_k = self._open_v = None
        self._open = self.offset = 0
        self._dtype = None
        number = 0
        while (k := named.get(f"{prefix}.p.{number}.k")) is not None:
            part = _Part(k, named[f"{prefix}.p.{number}.ks"], named[f"{prefix}.p.{number}.v"], named[f"{prefix}.p.{number}.vs"])
            self._parts.append(part)
            self._ids.append(secrets.token_hex(16))
            self.offset += k.shape[2]
            self._dtype = part.ks.dtype
            number += 1
        if (open_k := named.get(f"{prefix}.open.0")) is not None:
            self.add(open_k, named[f"{prefix}.open.1"])
        elif (open_k := named.get(f"{prefix}.0")) is not None:
            self.add(open_k, named[f"{prefix}.1"])
