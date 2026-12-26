"""Lets a long pass through a network go on in small pieces."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import mlx.core as mx


class Watch:
    """Stands behind each layer of a network.

    A model needs many seconds for 2048 tokens. With this one layer is computed while the next is
    prepared, and between two of them there is time to say how far it is, or to stop.
    """

    def __init__(self, layers: list[Any]) -> None:
        self.count = len(layers)
        # Layers whose output the helper model needs, and that output.
        self.wanted: tuple[int, ...] = ()
        self.seen: dict[int, mx.array] = {}
        self._tell: Callable[[float], None] | None = None
        self._before: mx.array | None = None
        layers[:] = [_Layer(layer, n, self) for n, layer in enumerate(layers)]

    def begin(self, tell: Callable[[float], None]) -> None:
        self._tell, self._before = tell, None

    def end(self) -> None:
        self._tell = self._before = None

    def passed(self, index: int, hidden: mx.array) -> None:
        if index in self.wanted:
            self.seen[index] = hidden
        if self._tell is None:
            return
        mx.async_eval(hidden)
        if self._before is not None:
            mx.eval(self._before)
            self._tell(index / self.count)
        self._before = hidden

    def tell(self, share: float) -> None:
        """For whoever takes the layers in another order."""
        if self._tell is not None:
            self._tell(share)

    def taken(self) -> list[mx.array]:
        """What the helper model needs from the last pass."""
        seen, self.seen = self.seen, {}
        return [seen[index] for index in self.wanted]


class _Layer:
    """A layer of the network, with the watch behind it."""

    def __init__(self, layer: Any, index: int, watch: Watch) -> None:
        self.layer, self.index, self.watch = layer, index, watch

    def __getattr__(self, name: str) -> Any:
        return getattr(self.layer, name)

    def __call__(self, *given: Any, **named: Any) -> Any:
        out = self.layer(*given, **named)
        self.watch.passed(self.index, out if isinstance(out, mx.array) else out[0])
        return out
