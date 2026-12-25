"""A loaded model: it reads tokens, and says after each one what it would write next."""

from __future__ import annotations

import sys
import time
import types
from collections.abc import Callable, Sequence
from importlib.util import find_spec
from pathlib import Path
from typing import TYPE_CHECKING, Any

import mlx.core as mx

from . import muse
from .helper import Helper
from .state import State
from .window import teach_attention
from .writing import Writer

if TYPE_CHECKING:
    from .work import How

# How many tokens go through the model at once while it reads.
AT_ONCE = 2048


class _Watch:
    """Stands behind each layer, and lets the work go on in small pieces.

    A model needs many seconds for 2048 tokens. With this one layer is computed while the next is
    prepared, and between two of them there is time to say how far it is, or to stop.
    """

    def __init__(self, count: int) -> None:
        self.count = count
        # Layers whose output the helper model needs, and that output.
        self.wanted: tuple[int, ...] = ()
        self.seen: dict[int, mx.array] = {}
        self._tell: Callable[[float], None] | None = None
        self._before: mx.array | None = None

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

    def taken(self) -> list[mx.array]:
        """What the helper model needs from the last pass."""
        seen, self.seen = self.seen, {}
        return [seen[index] for index in self.wanted]


class _Layer:
    """A layer of the model, with the watch behind it."""

    def __init__(self, layer: Any, index: int, watch: _Watch) -> None:
        self.layer, self.index, self.watch = layer, index, watch

    def __getattr__(self, name: str) -> Any:
        return getattr(self.layer, name)

    def __call__(self, *given: Any, **named: Any) -> Any:
        out = self.layer(*given, **named)
        self.watch.passed(self.index, out if isinstance(out, mx.array) else out[0])
        return out


class Machine:
    def __init__(self, folder: Path, progress: Callable[[float], None]) -> None:
        self.network = _load(folder, progress)
        self.words = getattr(self.network, "language_model", self.network)
        holder = next(part for part in (self.words, self.words.get("model"), self.words.get("backbone")) if part and "layers" in part)
        self.watch = _Watch(len(holder["layers"]))
        holder["layers"] = [_Layer(layer, n, self.watch) for n, layer in enumerate(holder["layers"])]
        if muse.fits(holder):
            self.words.model = muse.QuickMuse(holder)
        self.helper: Helper | None = None

    def add_helper(self, folder: Path) -> None:
        self.helper = Helper(folder, self.network)
        self.watch.wanted = self.helper.wanted

    def fresh(self) -> State:
        return State(self.words.make_cache, self.helper.caches if self.helper else None)

    def read(self, state: State, tokens: Sequence[int], told: Callable[[int], None]) -> mx.array | None:
        """Reads all of these, and gives back what the model thinks comes after the last one.

        `told` hears many times a second how many are done. It may raise something to stop this:
        then the state is where the last whole piece ended.
        """
        last = None
        for start in range(0, len(tokens), AT_ONCE):
            part = tokens[start : start + AT_ONCE]
            place = state.place()

            def tell(share: float, start: int = start, size: int = len(part)) -> None:
                told(start + int(share * size))

            self.watch.begin(tell)
            try:
                logits = self._pass(state, mx.array([part]), last_only=True)
                ends = start + len(part) == len(tokens)
                mx.eval(*([logits] if ends else []), state.arrays())
            except BaseException:
                state.return_to(place)
                raise
            finally:
                self.watch.end()
            state.length += len(part)
            if self.helper:
                seen = self.watch.taken()
                if len(tokens) - start - len(part) < self.helper.window:
                    self.helper.follow(state, seen)
                else:
                    self.helper.skip(state)
            last = logits[0, -1:]
            mx.clear_cache()
            told(start + len(part))
        return last

    def step(self, state: State, rows: mx.array) -> mx.array:
        """What comes after each of these tokens. They count as read. Computed later, by itself."""
        logits = self._pass(state, rows[None])[0]
        state.length += rows.size
        return logits

    @property
    def helper_most(self) -> int:
        return self.helper.most if self.helper else 0

    def write(self, state: State, first: mx.array, how: How) -> Writer:
        return Writer(self, state, first, how)

    def _pass(self, state: State, tokens: mx.array, last_only: bool = False) -> mx.array:
        for name in ("_rope_deltas", "_position_ids"):
            if hasattr(self.words, name):
                setattr(self.words, name, state.extra.get(name))
        more = {"logits_to_keep": 1} if last_only else {}
        return self.words(tokens, cache=state.caches, **more).logits


def _open_library() -> None:
    """Its front door opens all of mlx-vlm, with servers and downloads. Two rooms of it are enough."""
    if "mlx_vlm" not in sys.modules:
        spec = find_spec("mlx_vlm")
        assert spec
        front = types.ModuleType("mlx_vlm")
        front.__path__, front.__version__ = list(spec.submodule_search_locations or []), "0"  # type: ignore[attr-defined]
        sys.modules["mlx_vlm"] = front


def _load(folder: Path, progress: Callable[[float], None]) -> Any:
    _open_library()
    teach_attention()
    from mlx_vlm.utils import load_model

    said = 0.0

    def told(stage: dict[str, Any]) -> None:
        nonlocal said
        done, whole = stage.get("completed_layers"), stage.get("total_layers")
        if done and whole and time.monotonic() - said > 0.1:
            said = time.monotonic()
            progress(done / whole)

    return load_model(folder, progress_callback=told)
