"""Reading with both chips.

Two pieces of a text follow each other through the layers, the second half a layer behind. While the
Neural Engine computes its share of a feed forward part for one piece, the graphics chip does the
attention of the other and the rest of the feed forward part. So neither waits for the other.

The Neural Engine takes the units of a layer in tiles, one after the other. Its weights are unpacked by
the processor just before they are needed, into memory that is used again for the next layer.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, NamedTuple

import mlx.core as mx
import mlx.nn as nn
import numpy as np

from .neural import Board, Memory, NoNeural, Packed, Ready, Way
from .programs import Name, Program

# The units of a tile, and the rows that go through one at a time.
UNITS, HIGH, LOW = 2048, 512, 256
# A piece is at most so many of these blocks.
BLOCKS = 2
MOST = 2 * BLOCKS * HIGH
# Fewer rows are not worth the trouble.
LEAST = LOW + 1
# Up to here the low blocks waste less.
_FEW = 3 * LOW
# The sums of the Neural Engine are off by up to 0.0004, no matter how small the numbers are. So `up` goes in this
# much larger.
_LARGER = 8.0
# In how many parts a product goes to the Neural Engine. It is quickest with these.
_PARTS = 4
# How many threads unpack.
_THREADS = 4

Attend = Callable[[Any, mx.array, Any], mx.array]


def _tile(rows: int, size: int) -> Program:
    """`before + down(silu(gate(x)) * up(x))`, for some units. The weights come in like the numbers."""
    p = Program()
    x, gate, up = p.take("x", 1, rows, size), p.take("gate", 1, size, UNITS), p.take("up", 1, size, UNITS)
    down, before = p.take("down", 1, UNITS, size), p.take("before", 1, rows, size)
    part, inner = size // _PARTS, (1, rows, UNITS)

    def cut(what: Name, axis: int, *shape: int) -> list[Name]:
        return p("split", *[shape] * _PARTS, x=what, num_splits=_PARTS, axis=axis)

    def times(a: Name, b: Name, *shape: int) -> Name:
        return p("matmul", shape, x=a, y=b, transpose_x=False, transpose_y=False)

    pieces = cut(x, 2, 1, rows, part)

    def product(weights: Name) -> Name:
        total, *others = (times(a, b, *inner) for a, b in zip(pieces, cut(weights, 1, 1, part, UNITS), strict=True))
        for one in others:
            total = p("add", inner, x=total, y=one)
        return total

    # Its own `silu` comes from a coarse table.
    opened = product(gate)
    opened = p("mul", inner, x=opened, y=p("sigmoid", inner, x=opened))
    inside = p("mul", inner, x=opened, y=product(up))
    found = [times(inside, one, 1, rows, part) for one in cut(down, 2, 1, UNITS, part)]
    whole = p("concat", (1, rows, size), values=found, axis=2, interleave=False)
    p.give(p("add", (1, rows, size), name="y", x=before, y=whole))
    return p


class _Slot(NamedTuple):
    """The unpacked weights of one tile."""

    gate: Memory
    up: Memory
    down: Memory


class _Desk:
    """Where the rows of two pieces lie for the Neural Engine, in blocks of the same height."""

    def __init__(self, ready: Ready, high: int, size: int) -> None:
        self.high, self._ready = high, ready
        self._nothing = Memory(high, size)
        self._into = [[Memory(high, size) for _ in range(BLOCKS)] for _ in range(2)]
        self._out = [[(Memory(high, size), Memory(high, size)) for _ in range(BLOCKS)] for _ in range(2)]
        # What comes back, for the graphics chip and for the processor.
        self.back = [mx.zeros((BLOCKS * high, size), mx.float16) for _ in range(2)]
        mx.eval(self.back)
        self._views = [np.array(a, copy=False) for a in self.back]
        self._calls: dict[tuple[int, ...], Any] = {}

    def way(self, piece: int, block: int, slots: Sequence[_Slot]) -> Way:
        """Through the tiles in these slots. Each adds to what the one before has found."""
        into, out = self._into[piece][block], self._out[piece][block]
        calls = []
        for n, slot in enumerate(slots):
            key = (id(slot), n and 1 + n % 2, piece, block)
            if key not in self._calls:
                self._calls[key] = self._ready.call(
                    x=into, **slot._asdict(), before=out[(n + 1) % 2] if n else self._nothing, y=out[n % 2],
                )
            calls.append(self._calls[key])
        return Way(calls, into, out[(len(slots) - 1) % 2])

    def place(self, piece: int, block: int, rows: int) -> np.ndarray:
        """Where the result of a block goes."""
        return self._views[piece][block * self.high :][:rows]


class Share:
    """How many tiles the Neural Engine takes: so many that both chips are done at the same time.

    A hot graphics chip is slower, and then more of them pay. So it goes by how long each layer took.
    """

    def __init__(self, part: float, most: int) -> None:
        # What a tile takes off the graphics chip, as a part of its work for a layer.
        self._part, self.most = part, most
        # Seconds for a tile and one row, and for a row of a whole layer without help.
        self._neural, self._graphics = 11e-6, 140e-6

    def tiles(self, rows: int, padded: int, most: int) -> int:
        """`padded` are the rows the Neural Engine computes, with those that only fill up a block."""
        def seconds(tiles: int) -> float:
            return max(self._neural * padded * tiles, self._graphics * rows * (1 - self._part * tiles))

        return min(range(1, most + 1), key=seconds)

    def learn(self, rows: int, padded: int, tiles: float, seconds: float, idle: float) -> None:
        """A layer took so long, and for a part of that the Neural Engine had nothing to do."""
        self._neural += 0.3 * ((seconds - idle) / padded / tiles - self._neural)
        alone = seconds / rows / (1 - self._part * tiles)
        if idle > 0.05 * seconds:
            self._graphics += 0.3 * (alone - self._graphics)
        else:
            # The graphics chip has waited, nobody knows how long. Now and then one tile less shows it.
            self._graphics = min(0.995 * self._graphics, alone)


def _high(rows: int) -> int:
    """How many rows go through one at a time."""
    return LOW if rows <= _FEW else HIGH


class Pair:
    """`layers` are those of a network whose feed forward part is `down(silu(gate(x)) * up(x))`."""

    def __init__(self, layers: Sequence[Any]) -> None:
        self._layers = layers
        self._units, size = layers[0].mlp.gate_proj.weight.shape[0], layers[0].mlp.down_proj.weight.shape[0]
        self._size = size
        weights = [part.weight.size for part in _matrices(layers[0])]
        # The products are most of the work, but not all of it.
        self._share = Share(0.75 * 3 * UNITS * size / (8 * sum(weights)), min(9, (self._units - 1) // UNITS))
        self._slots: list[_Slot] = []
        self._desks: dict[int, _Desk] = {}
        self._packed: list[tuple[Packed, Packed, Packed]] = []
        self._runners, self._filler = ThreadPoolExecutor(2 * BLOCKS), ThreadPoolExecutor(1)
        # macOS builds them the first time on a Mac. That takes half a second or far longer, and nobody waits for it.
        self._programs = {high: self._runners.submit(lambda high=high: Ready(_tile(high, size))) for high in (HIGH, LOW)}

    def rest(self) -> None:
        """Gives back the memory, until there is something to read again."""
        self._slots, self._desks = [], {}

    def takes(self, rows: int) -> bool:
        """Whether it reads so many tokens now. Until its program is there, the graphics chip does it alone."""
        return LEAST <= rows <= MOST and self._programs[_high(rows)].done()

    def _prepare(self, rows: int) -> _Desk:
        high = _high(rows)
        if high not in self._desks:
            self._desks[high] = _Desk(self._programs[high].result(), high, self._size)
        padded = -(-rows // high) * high
        for _ in range(self._share.tiles(rows, padded, self._share.most) - len(self._slots)):
            size = self._size
            self._slots.append(_Slot(Memory(size, UNITS), Memory(size, UNITS), Memory(UNITS, size)))
        if not self._packed:
            self._packed = [
                (Packed(layer.mlp.gate_proj), Packed(layer.mlp.up_proj), Packed(layer.mlp.down_proj)) for layer in self._layers
            ]
        return self._desks[high]

    def read(self, hidden: mx.array, caches: Sequence[Any], attend: Attend, join: Callable[..., Any], watch: Any) -> list[tuple[mx.array, mx.array]]:
        """Takes `LEAST` to `MOST` tokens through all layers but the last.

        Gives back both pieces as the last one gets them: the sum of everything before, and the same
        brought to its size. `attend` does the attention of a layer, and `join` adds what a part of a
        layer has found and prepares it for the next.
        """
        desk = self._prepare(hidden.shape[1])
        work = _Pass(self, desk, hidden.shape[1])
        try:
            found = work.run(hidden, caches, attend, join, watch)
            if not mx.all(mx.isfinite(mx.concatenate([a for a, _ in found], axis=1))).item():
                raise NoNeural("The numbers were too large for it.")
            return found
        except BaseException:
            work.board.stop()
            raise
        finally:
            work.end()


class _Pass:
    """One text on its way through the layers."""

    def __init__(self, pair: Pair, desk: _Desk, rows: int) -> None:
        self._pair, self._desk, self._rows = pair, desk, rows
        blocks = -(-rows // desk.high)
        self._first = max(1, blocks // 2) * desk.high
        self._padded = blocks * desk.high
        # Here the threads of the Neural Engine and the one that unpacks for it wait for each other.
        self.board = Board(len(pair._layers) * len(pair._slots), blocks)
        # The step each layer begins with.
        self._begins = [0]
        self._fills: list[Future[None]] = []
        self._jobs: list[list[Future[None]]] = [[], []]
        self._others: list[mx.array] = [mx.array(0)] * 2

    def end(self) -> None:
        """Waits until all threads are back."""
        for job in (*self._fills, *self._jobs[0], *self._jobs[1]):
            job.exception()
        self.board.end()

    def run(self, hidden: mx.array, caches: Sequence[Any], attend: Attend, join: Callable[..., Any], watch: Any) -> list[tuple[mx.array, mx.array]]:
        layers, clock = self._pair._layers, time.perf_counter
        pieces = [(one, layers[0].input_layernorm(one)) for one in (hidden[:, : self._first], hidden[:, self._first :])]
        seen: dict[int, list[mx.array]] = {n: [] for n in watch.wanted}

        def finish(n: int, piece: int) -> None:
            """Puts together what both chips have found in layer `n`."""
            for job in self._jobs[piece]:
                job.result()
            before = pieces[piece][0]
            whole = _together(self._others[piece], self._desk.back[piece][: before.shape[1]])[None]
            pieces[piece] = join(before, whole, layers[n].post_feedforward_layernorm, layers[n + 1].input_layernorm)
            if n in seen:
                seen[n].append(pieces[piece][0])
                mx.async_eval(pieces[piece][0])

        self._unpack(0)
        began, idle = clock(), 0.0
        for n, layer in enumerate(layers[:-1]):
            if n + 2 < len(layers):
                self._unpack(n + 1)
            for piece in (0, 1):
                if n:
                    finish(n - 1, piece)
                before, x = pieces[piece]
                pieces[piece] = join(before, attend(layer, x, caches[n]), layer.post_attention_layernorm, layer.pre_feedforward_layernorm)
                self._share_out(n, piece, pieces[piece][1][0])
            now, idle_now = clock(), self.board.idle()
            if n:
                tiles = (self._begins[n + 1] - self._begins[n - 1]) / 2
                self._pair._share.learn(self._rows, self._padded, tiles, now - began, idle_now - idle)
            began, idle = now, idle_now
            watch.tell((n + 1) / len(layers))
        for piece in (0, 1):
            finish(len(layers) - 2, piece)
        watch.seen.update({n: mx.concatenate(parts, axis=1) for n, parts in seen.items()})
        return pieces

    def _unpack(self, n: int) -> None:
        """Lets the weights of layer `n` be unpacked, tile by tile, each as soon as there is room."""
        pair, begin = self._pair, self._begins[n]
        slots = pair._slots
        tiles = pair._share.tiles(self._rows, self._padded, len(slots))
        self._begins.append(begin + tiles)

        def fill(tile: int) -> None:
            slot, (gate, up, down) = slots[(begin + tile) % len(slots)], pair._packed[n]
            first = tile * UNITS
            self.board.fill(begin + tile, begin + tile - len(slots), [
                gate.part(first, UNITS, 0, pair._size, 1, slot.gate),
                up.part(first, UNITS, 0, pair._size, _LARGER, slot.up),
                down.part(0, pair._size, first, UNITS, 1, slot.down),
            ], _THREADS)

        self._fills += [pair._filler.submit(fill, tile) for tile in range(tiles)]

    def _share_out(self, n: int, piece: int, x: mx.array) -> None:
        """Gives the feed forward part of layer `n` to both chips."""
        slots, begin, end = self._pair._slots, self._begins[n], self._begins[n + 1]
        given = x.astype(mx.float16)
        mx.async_eval(given)
        self._others[piece] = _rest(self._pair._layers[n].mlp, x, (end - begin) * UNITS)
        mx.async_eval(self._others[piece])
        mx.eval(given)
        numbers, high = np.array(given, copy=False), self._desk.high
        mine = [slots[step % len(slots)] for step in range(begin, end)]
        self._jobs[piece] = [
            self._pair._runners.submit(
                self.board.chain, begin, self._desk.way(piece, block, mine),
                (some := numbers[block * high :][:high]), self._desk.place(piece, block, len(some)),
            )
            for block in range(-(-len(numbers) // high))
        ]


@mx.compile
def _together(mine: mx.array, neural: mx.array) -> mx.array:
    return (mine.astype(mx.float32) + neural.astype(mx.float32) / _LARGER).astype(mine.dtype)


@mx.compile
def _opened(gate: mx.array, up: mx.array) -> mx.array:
    return nn.silu(gate) * up


def _rest(mlp: Any, x: mx.array, first: int) -> mx.array:
    """The units from `first` on, by the graphics chip."""
    units = slice(first, None)
    inside = _opened(_product(mlp.gate_proj, x, rows=units), _product(mlp.up_proj, x, rows=units))
    return _product(mlp.down_proj, inside, first=first)


def _product(layer: Any, x: mx.array, rows: slice = slice(None), first: int = 0) -> mx.array:
    """With some rows of the weights, or with the columns from `first` on."""
    return mx.quantized_matmul(
        x, layer.weight[rows, first // 8 :], layer.scales[rows, first // 64 :], layer.biases[rows, first // 64 :],
        transpose=True, group_size=64, bits=4,
    )


def _matrices(layer: Any) -> list[Any]:
    return [part for _, part in layer.named_modules() if hasattr(part, "weight") and part.weight.ndim == 2]


def fits(layers: Sequence[Any]) -> bool:
    """Whether the feed forward parts have the form this was written for."""
    def plain(part: Any) -> bool:
        return (
            isinstance(part, nn.QuantizedLinear) and part.bits == 4 and part.group_size == 64 and part.mode == "affine"
            and "bias" not in part and part.scales.dtype in (mx.float16, mx.bfloat16)
        )

    return all(
        all(plain(part) for part in (layer.mlp.gate_proj, layer.mlp.up_proj, layer.mlp.down_proj))
        and layer.mlp.gate_proj.weight.shape[0] > UNITS and layer.mlp.down_proj.weight.shape[0] % (64 * _PARTS) == 0
        for layer in layers
    )
