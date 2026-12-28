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
from .window import Window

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


def _tile(rows: int, size: int, activation: str = "silu") -> Program:
    """`before + down(act(gate(x)) * up(x))`, for some units. The weights come in like the numbers."""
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

    opened = product(gate)
    if activation == "gelu_approx":
        # CoreML's built-in gelu uses a coarse table; explicit clipped tanh is ~3x closer and avoids fp16 x^3 overflow.
        clipped = p("clip", inner, x=opened, alpha=-10.0, beta=10.0)
        sq = p("mul", inner, x=clipped, y=clipped)
        cubic = p("mul", inner, x=p("mul", inner, x=sq, y=0.044715), y=clipped)
        curve = p("tanh", inner, x=p("mul", inner, x=p("add", inner, x=clipped, y=cubic), y=0.79788456))
        opened = p("mul", inner, x=p("mul", inner, x=opened, y=0.5), y=p("add", inner, x=curve, y=1.0))
    else:
        # Its own `silu` comes from a coarse table.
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
    """`layers` are those of a network whose feed forward part is `down(act(gate(x)) * up(x))`."""

    def __init__(self, layers: Sequence[Any], *, activation: str = "silu") -> None:
        self._layers = layers
        self._activation = activation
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
        self._programs = {
            high: self._runners.submit(lambda high=high: Ready(_tile(high, size, activation))) for high in (HIGH, LOW)
        }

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

    def read(
        self, hidden: mx.array, caches: Sequence[Any], attend: Attend, join: Callable[..., Any], watch: Any,
        *, slice_attend: bool = False,
    ) -> list[tuple[mx.array, mx.array]]:
        """Takes `LEAST` to `MOST` tokens through all layers but the last.

        Gives back both pieces as the last one gets them: the sum of everything before, and the same
        brought to its size. `attend` does the attention of a layer, and `join` adds what a part of a
        layer has found and prepares it for the next.
        """
        desk = self._prepare(hidden.shape[1])
        work = _Pass(self, desk, hidden.shape[1])
        try:
            found = work.run(hidden, caches, attend, join, watch, slice_attend=slice_attend)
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

    def run(
        self, hidden: mx.array, caches: Sequence[Any], attend: Attend, join: Callable[..., Any], watch: Any,
        *, slice_attend: bool = False,
    ) -> list[tuple[mx.array, mx.array]]:
        layers, clock = self._pair._layers, time.perf_counter
        has_post = hasattr(layers[0], "pre_feedforward_layernorm")
        pieces = [(one, layers[0].input_layernorm(one)) for one in (hidden[:, : self._first], hidden[:, self._first :])]
        seen: dict[int, list[mx.array]] = {n: [] for n in watch.wanted}

        def finish(n: int, piece: int) -> None:
            """Puts together what both chips have found in layer `n`."""
            for job in self._jobs[piece]:
                job.result()
            before = pieces[piece][0]
            whole = _together(self._others[piece], self._desk.back[piece][: before.shape[1]])[None]
            scalar = getattr(layers[n], "layer_scalar", None)
            if scalar is not None:
                hidden_n = (before + layers[n].post_feedforward_layernorm(whole)) * scalar
                pieces[piece] = (hidden_n, layers[n + 1].input_layernorm(hidden_n))
            else:
                post = layers[n].post_feedforward_layernorm if has_post else None
                pieces[piece] = join(before, whole, post, layers[n + 1].input_layernorm)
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
                found = attend(layer, x, caches[n], piece, self._first) if slice_attend else attend(layer, x, caches[n])
                if has_post:
                    pieces[piece] = join(before, found, layer.post_attention_layernorm, layer.pre_feedforward_layernorm)
                else:
                    pieces[piece] = join(before, found, None, layer.post_attention_layernorm)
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
        self._others[piece] = _rest(self._pair._layers[n].mlp, x, (end - begin) * UNITS, self._pair._activation)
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


@mx.compile
def _opened_gelu(gate: mx.array, up: mx.array) -> mx.array:
    return nn.gelu_approx(gate) * up


def _rest(mlp: Any, x: mx.array, first: int, activation: str = "silu") -> mx.array:
    """The units from `first` on, by the graphics chip."""
    units = slice(first, None)
    fn = _opened_gelu if activation == "gelu_approx" else _opened
    inside = fn(_product(mlp.gate_proj, x, rows=units), _product(mlp.up_proj, x, rows=units))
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


def _pre_norm_join(before: mx.array, found: mx.array, _post: Any, norm: Any) -> tuple[mx.array, mx.array]:
    """Residual add followed by pre-norm for standard pre-norm layers."""
    hidden = before + found
    return hidden, norm(hidden)


class PairQwen:
    """Wraps a dense Qwen3.5 text model to read long chunks with both the GPU and Neural Engine."""

    def __init__(self, model: Any) -> None:
        self._model = model
        self.layers = model.layers
        self.last_only = False
        self.pair: Pair | None = Pair(self.layers)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)

    def __call__(
        self,
        inputs: mx.array,
        inputs_embeds: mx.array | None = None,
        mask: mx.array | None = None,
        cache: Any = None,
        position_ids: mx.array | None = None,
        capture_layer_ids: list[int] | None = None,
        hidden_sink: list[Any] | None = None,
    ) -> mx.array:
        watch, end = self.layers[0].watch, len(self.layers) - 1
        hidden = self._model.embed_tokens(inputs) if inputs_embeds is None else inputs_embeds
        only = self.last_only and hidden_sink is None and end not in watch.wanted
        if (
            only and self.pair is not None and hidden.shape[0] == 1 and mask is None
            and cache is not None and self.pair.takes(hidden.shape[1])
            and not any(getattr(c, "left_padding", None) is not None for c in cache if c is not None)
        ):
            return self._read_with_both(hidden, cache, position_ids, watch)
        return self._model(
            inputs, inputs_embeds=hidden, mask=mask, cache=cache, position_ids=position_ids,
            capture_layer_ids=capture_layer_ids, hidden_sink=hidden_sink,
        )

    def _read_with_both(
        self, hidden: mx.array, caches: Sequence[Any], position_ids: mx.array | None, watch: Any,
    ) -> mx.array:
        position_embeddings = None
        if position_ids is not None:
            for layer in self.layers:
                if not layer.is_linear:
                    if not layer.self_attn.rotary_emb.fused_apply:
                        position_embeddings = layer.self_attn.rotary_emb(hidden, position_ids)
                    break

        def attend(layer: Any, x: mx.array, c: Any, piece: int, first: int) -> mx.array:
            if layer.is_linear:
                return layer.linear_attn(x, mask=None, cache=c)
            part = slice(None, first) if piece == 0 else slice(first, None)
            pos = position_ids[..., part] if position_ids is not None else None
            emb = (position_embeddings[0][:, part], position_embeddings[1][:, part]) if position_embeddings is not None else None
            fa_mask = "causal" if x.shape[1] > 1 else None
            return layer.self_attn(x, mask=fa_mask, cache=c, position_ids=pos, position_embeddings=emb)

        assert self.pair is not None
        pieces = self.pair.read(hidden, caches, attend, _pre_norm_join, watch, slice_attend=True)
        last, first = self.layers[-1], pieces[0][0].shape[1]
        # Piece 0 only needs to update the last layer's cache; its MLP output is unused.
        attend(last, pieces[0][1], caches[-1], 0, first)
        before, x = pieces[1]
        found = attend(last, x, caches[-1], 1, first)
        tail = before[:, -1:] + found[:, -1:]
        tail = tail + last.mlp(last.post_attention_layernorm(tail))
        return self._model.norm(tail)


def _post_norm_join(before: mx.array, found: mx.array, post: Any, norm: Any) -> tuple[mx.array, mx.array]:
    """Post-norm residual add followed by next pre-norm."""
    hidden = before + post(found)
    return hidden, norm(hidden)


class PairGemma4:
    """Wraps a dense Gemma 4 text model to read long chunks with both the GPU and Neural Engine."""

    def __init__(self, model: Any) -> None:
        self._model = model
        self.layers = model.layers
        self.last_only = False
        self.pair: Pair | None = Pair(self.layers, activation="gelu_approx")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)

    def __call__(
        self,
        inputs: mx.array | None = None,
        inputs_embeds: mx.array | None = None,
        mask: mx.array | None = None,
        cache: Any = None,
        per_layer_inputs: mx.array | None = None,
        mm_token_type_ids: mx.array | None = None,
        token_type_ids: mx.array | None = None,
        capture_layer_ids: list[int] | None = None,
        hidden_sink: list[Any] | None = None,
        shared_kv_sink: dict[str, Any] | None = None,
        logits_to_keep: int | None = None,
        **kwargs: Any,
    ) -> mx.array:
        watch, end = self.layers[0].watch, len(self.layers) - 1
        only = (
            self.last_only and hidden_sink is None and shared_kv_sink is None
            and end not in watch.wanted and not kwargs.get("skip_final_norm", False)
        )
        has_vision = mm_token_type_ids is not None or token_type_ids is not None
        hidden = self._model.embed_tokens(inputs) * self._model.embed_scale if inputs_embeds is None else inputs_embeds
        if (
            only and self.pair is not None and hidden.shape[0] == 1 and mask is None
            and not has_vision and cache is not None and self.pair.takes(hidden.shape[1])
            and not any(getattr(c, "left_padding", None) is not None for c in cache if c is not None)
        ):
            return self._read_with_both(hidden, cache, watch)
        return self._model(
            inputs, inputs_embeds=hidden, mask=mask, cache=cache, per_layer_inputs=per_layer_inputs,
            mm_token_type_ids=mm_token_type_ids, token_type_ids=token_type_ids,
            capture_layer_ids=capture_layer_ids, hidden_sink=hidden_sink,
            shared_kv_sink=shared_kv_sink, logits_to_keep=logits_to_keep, **kwargs,
        )

    def _read_with_both(self, hidden: mx.array, caches: Sequence[Any], watch: Any) -> mx.array:
        for kept in caches:
            if isinstance(kept, Window):
                kept.make_room(hidden.shape[1])

        def attend(layer: Any, x: mx.array, c: Any) -> mx.array:
            if layer.layer_type == "sliding_attention":
                m = c.make_mask(x.shape[1], window_size=self._model.window_size)
            else:
                m = "causal" if x.shape[1] > 1 else None
            out, _, _ = layer.self_attn(x, m, c)
            return out

        assert self.pair is not None
        pieces = self.pair.read(hidden, caches, attend, _post_norm_join, watch)
        last = self.layers[-1]
        attend(last, pieces[0][1], caches[-1])
        before, x = pieces[1]
        found = attend(last, x, caches[-1])
        tail = before[:, -1:] + last.post_attention_layernorm(found[:, -1:])
        tail = tail + last.post_feedforward_layernorm(last.mlp(last.pre_feedforward_layernorm(tail)))
        if last.layer_scalar is not None:
            tail = tail * last.layer_scalar
        return self._model.norm(tail)


def fits_gemma4(model: Any) -> bool:
    """Whether this is a dense Gemma 4 text model compatible with dual-chip reading."""
    cfg = getattr(model, "config", None)
    return (
        type(model).__module__ == "mlx_vlm.models.gemma4.language"
        and mx.default_device() == mx.gpu
        and cfg is not None
        and len(model.layers) >= 2
        and not getattr(cfg, "enable_moe_block", False)
        and not getattr(model, "hidden_size_per_layer_input", 0)
        and getattr(cfg, "num_kv_shared_layers", 0) == 0
        and getattr(cfg, "hidden_activation", "gelu_pytorch_tanh") in ("gelu_pytorch_tanh", "gelu_approx")
        and fits(model.layers)
    )


def fits_qwen35(model: Any) -> bool:
    """Whether this is a dense Qwen3.5 text model compatible with dual-chip reading."""
    return (
        type(model).__module__ == "mlx_vlm.models.qwen3_5.language"
        and mx.default_device() == mx.gpu
        and len(model.layers) >= 2
        and fits(model.layers)
    )
