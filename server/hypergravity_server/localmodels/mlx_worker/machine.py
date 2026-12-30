"""A loaded model: it reads tokens, and says after each one what it would write next."""

from __future__ import annotations

import math
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import mlx.core as mx

from . import experts, mixture, muse, pair, verification
from .drafts import Costs
from .helper import Helper
from .long import Long
from .networks import open_networks
from .neural import NoNeural
from .pictures import Eyes
from .prompt import whole
from .state import State
from .watch import Watch
from .window import Window, teach_attention
from .writing import Writer

if TYPE_CHECKING:
    from .work import How

# How many tokens go through the model at once while it reads.
AT_ONCE = 2048
# So much freed memory MLX may keep for the next step. Without a limit it was three times that while reading, and no quicker.
_HELD_BACK = 512 * 2**20
# The mixture writes into its own buffers and needs no second copy of the conversation.
_MIXTURE_CACHE = 256 * 2**20
# Conversations longer than this keep full-attention layers in 8-bit parts.
_LONG = 131072


class Machine:
    def __init__(self, folder: Path, progress: Callable[[float], None], length: int = 0) -> None:
        self.network = _load(folder, progress)
        self.words = getattr(self.network, "language_model", self.network)
        holder = next(part for part in (self.words, self.words.get("model"), self.words.get("backbone")) if part and "layers" in part)
        self.watch = Watch(holder["layers"])
        self._quick = muse.QuickMuse(holder) if muse.fits(holder) else None
        self._pair_model: Any = None
        if self._quick:
            self.words.model = self._quick
        elif pair.fits_qwen35(holder):
            self._pair_model = pair.PairQwen(holder)
            self.words.model = self._pair_model
        elif pair.fits_gemma4(holder):
            self._pair_model = pair.PairGemma4(holder)
            self.words.model = self._pair_model
        self._length = length
        # The same for a few tokens at once, and for the experts when a long text is read.
        self._few = mixture.QuickMixture(self.words) if mixture.fits(self.words) else None
        self.mixture = self._few is not None
        self.verification = "auto"
        teach_attention(mixture=self.mixture)
        experts.teach(holder["layers"])
        self.helper: Helper | None = None
        self.eyes: Eyes | None = None
        # These count rows and columns of pictures too, and want to be told the positions.
        self._counts_rows = hasattr(self.words, "_rope_deltas")

    def add_helper(self, folder: Path) -> None:
        self.helper = Helper(folder, self.network, pack=self.mixture)
        self.watch.wanted = self.helper.wanted

    def fresh(self) -> State:
        return State(self._caches, self.helper.caches if self.helper else None)

    def _caches(self) -> list[Any]:
        caches = (self._few or self.words).make_cache()
        if self._quick and self._length > _LONG:
            return [cache if layer.is_sliding else Long() for layer, cache in zip(self._quick.layers, caches, strict=True)]
        return caches

    def read(self, state: State, tokens: Sequence[int], told: Callable[[int], None]) -> mx.array | None:
        """Reads all of these, and gives back what the model thinks comes after the last one.

        `told` hears many times a second how many are done. It may raise something to stop this:
        then the state is where the last whole piece ended.
        """
        mx.set_cache_limit(_MIXTURE_CACHE if self.mixture else _HELD_BACK)
        last, start = None, 0
        # Short tool results can take a second to compile. Reuse the writer's
        # widths for the larger ones. Keep smaller reads in a single pass.
        split = self.mixture and max(Costs.VERIFY) < len(tokens) <= mixture.READ and min(tokens) >= 0
        while start < len(tokens):
            end = min(start + AT_ONCE, len(tokens))
            if split:
                end = start + max(n for n in Costs.VERIFY if n <= end - start)
            # A picture stays in one piece where it can.
            end = max(end if (begin := whole(tokens, end)) <= start else begin, start + 1)
            last = self._read_piece(state, tokens[start:end], lambda done, start=start: told(start + done), end == len(tokens))
            if self.helper:
                seen = self.watch.taken()
                if len(tokens) - end < self.helper.window:
                    self.helper.follow(state, seen)
                else:
                    self.helper.skip(state)
            mx.clear_cache()
            told(end)
            start = end
        if self.eyes:
            self.eyes.rest()
        return last

    def _read_piece(self, state: State, tokens: Sequence[int], told: Callable[[int], None], is_last: bool) -> mx.array:
        place = state.place()
        try:
            if self.eyes and min(tokens) < 0:
                ids, given, spots = self.eyes.meaning(tokens, lambda: told(0))
                state.spots += [spot._replace(begin=state.length + spot.begin) for spot in spots]
            else:
                ids, given = mx.array([tokens]), {}
            self.watch.begin(lambda share: told(int(share * len(tokens))))
            logits = self._pass(state, ids, last_only=True, **given)
            mx.eval(*([logits] if is_last else []), state.arrays())
        except NoNeural as why:
            # The graphics chip does it alone from now on.
            print(f"without the Neural Engine: {why}", file=sys.stderr, flush=True)
            state.return_to(place)
            if self._quick:
                self._quick.pair = None
            if self._pair_model:
                self._pair_model.pair = None
            return self._read_piece(state, tokens, told, is_last)
        except BaseException:
            state.return_to(place)
            raise
        finally:
            self.watch.end()
        state.length += len(tokens)
        return logits[0]

    def step(self, state: State, rows: mx.array) -> mx.array:
        """What comes after each of these tokens. They count as read. Computed later, by itself."""
        logits = self._pass(state, rows[None])[0]
        state.length += rows.size
        return logits

    def can_branch(self, state: State) -> bool:
        from mlx_vlm.models import cache as storage

        # An attention sink also inherits KVCache, but the last row belongs to
        # the sink. Only these single-sequence layouts have a plain writable tail.
        layouts = (Window, storage.KVCache, getattr(storage, "RaggedKVCache", None))
        return bool(
            self._quick and self.helper and self.helper.can_branch()
            and all(type(cache) in layouts for cache in state.caches)
        )

    def step_tree(self, state: State, tree: verification.Tree) -> mx.array:
        assert self._quick is not None
        self._quick.tree = tree
        try:
            return self.step(state, tree.tokens)
        finally:
            self._quick.tree = None

    def measure(self, state: State, tokens: Sequence[int], halt: Callable[[], bool]) -> list[tuple[int, float, float]]:
        """For each number of tokens how long a step takes here, and the helper's guesses for it. `tokens` is what
        was read, and the state stays as it is. Nothing if somebody comes who wants something."""
        sizes = Costs.VERIFY if self.mixture else Costs.SIZES
        least = dict.fromkeys(sizes if len(tokens) >= max(sizes) else (), (math.inf, math.inf))
        for size in [*least] * 3:
            if halt():
                return []
            alone, helped = self._timed(state, mx.array(tokens[-size:]))
            least[size] = min(least[size][0], alone), min(least[size][1], helped)
        return [(size, *both) for size, both in least.items()]

    def _timed(self, state: State, tokens: mx.array) -> tuple[float, float]:
        def seconds(work: mx.array) -> float:
            """Without the time to prepare it: that goes on while the chip still has the step before."""
            began = time.perf_counter()
            mx.eval(work)
            return time.perf_counter() - began

        place = state.place()
        alone = seconds(mx.argmax(self.step(state, tokens), axis=-1))
        self.watch.taken()
        state.return_to(place)
        if self.helper is None or not 1 < tokens.size <= self.helper.most + 1:
            return alone, 0.0
        return alone, seconds(self.helper.guess(state, tokens[-1:], tokens.size - 1))

    @property
    def helper_most(self) -> int:
        return self.helper.most if self.helper else 0

    def rest(self) -> None:
        """Gives back the memory that only makes things quicker, until somebody wants something."""
        for runner in (self._quick, self._pair_model):
            if runner and runner.pair:
                runner.pair.rest()
        mx.clear_cache()

    def write(self, state: State, first: mx.array, how: How) -> Writer:
        # A step may copy all that is kept, and needs that much again for the next copy.
        mx.set_cache_limit(_MIXTURE_CACHE if self.mixture else _HELD_BACK + state.bytes)
        return Writer(self, state, first, how)

    def _pass(self, state: State, tokens: mx.array, last_only: bool = False, **given: Any) -> mx.array:
        if self._few and tokens.shape[1] <= (mixture.READ if last_only else mixture.MOST) and not given:
            return self._few(tokens[0], state.caches, state.position, last_only=last_only)[None]
        if self._counts_rows:
            given["position_ids"] = state.positions(tokens.shape[1])
        if last_only and hasattr(self.words, "_logits_from_norm"):
            # This family would look up all words for every token it reads.
            hidden = self.words(tokens, cache=state.caches, skip_logits=True, return_hidden=True, **given).hidden_states[0]
            return self.words._logits_from_norm(self.words.model.norm(hidden[:, -1:]))
        if last_only:
            given["logits_to_keep"] = 1
        if self._quick:
            self._quick.last_only = last_only
        elif self._pair_model:
            self._pair_model.last_only = last_only
        logits = self.words(tokens, cache=state.caches, **given).logits
        # Some models accept logits_to_keep but still return every prompt row.
        # Verification needs all rows. Only a prompt read needs the final one.
        return logits[:, -1:] if last_only and logits.shape[1] != 1 else logits


def _load(folder: Path, progress: Callable[[float], None]) -> Any:
    open_networks()
    from mlx_vlm.utils import load_model

    network = load_model(folder, lazy=True)
    # What sees and hears stays on the disk until it is needed.
    words = getattr(network, "language_model", network)
    for number, layer in enumerate(words.layers):
        mx.eval(layer.parameters())
        progress((number + 1) / len(words.layers))
    mx.eval(words.parameters())
    return network
