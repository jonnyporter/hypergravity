"""Writes an answer, token by token or some at once."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

import mlx.core as mx

from .drafts import NOTHING, Plan
from .state import State

if TYPE_CHECKING:
    from .machine import Machine
    from .work import How


@dataclass(frozen=True)
class Taste:
    """How the next token is chosen from what the model thinks of all of them."""

    temperature: float = 0.0
    top_p: float = 1.0
    top_k: int = 0
    seed: int = 0

    def __call__(self, logits: mx.array, number: int) -> mx.array:
        """One token for each row. `number` is the place in the answer of the first.

        The dice for a place are always the same, whether its row was computed alone or behind
        guesses. So guesses do not change what is written, only how fast.
        """
        if self.temperature <= 0:
            return mx.argmax(logits, axis=-1)
        logits = logits.astype(mx.float32)
        logits = logits - mx.logsumexp(logits, axis=-1, keepdims=True)
        size = logits.shape[-1]
        most = min(self.top_k or 256, size)
        ids = mx.argpartition(-logits, most - 1, axis=-1)[..., :most]
        kept = mx.take_along_axis(logits, ids, axis=-1)
        order = mx.argsort(-kept, axis=-1)
        ids, kept = mx.take_along_axis(ids, order, axis=-1), mx.take_along_axis(kept, order, axis=-1)
        if self.top_p < 1:
            chances = mx.exp(kept)
            before = mx.cumsum(chances, axis=-1) - chances
            kept = mx.where(before < self.top_p, kept, -mx.inf)
        dice = mx.stack([
            mx.random.gumbel((size,), key=mx.random.key(self.seed * 1_000_003 + number + row))
            for row in range(logits.shape[0])
        ])
        best = mx.argmax(kept / self.temperature + mx.take_along_axis(dice, ids, axis=-1), axis=-1)
        return mx.take_along_axis(ids, best[..., None], axis=-1)[..., 0]


class Writer:
    def __init__(self, machine: Machine, state: State, first: mx.array, how: How) -> None:
        self._machine, self._state, self._first = machine, state, first
        self._guesser, self._ends, self._most, self._stopped = how.guesser, how.ends, how.most, how.stopped
        self._taste = Taste(how.temperature, how.top_p, how.top_k, how.seed)
        # What the helper model has not taken up yet.
        self._unseen: list[list[mx.array]] = []
        self.written = 0
        self.guessed = 0
        self.steps = 0

    def run(self) -> Iterator[list[int]]:
        """New tokens as they come. Of the last one given the model has not read anything yet."""
        token = int(self._taste(self._first, 0).item())
        yield self._new([token])
        coming: mx.array | None = None
        while self.written < self._most and token not in self._ends and not self._stopped():
            plan = self._guesser.plan(self._most - self.written - 1)
            if plan is NOTHING:
                token, coming = self._one(token, coming)
                yield self._new([token])
                continue
            if coming is not None:
                # This one is on its way already. The guesses have to agree with it first.
                token, coming = int(coming.item()), None
                yield self._new([token])
                continue
            new = self._several(token, plan)
            token = new[-1]
            yield self._new(new)
        if coming is not None:
            mx.eval(coming)

    def _new(self, tokens: list[int]) -> list[int]:
        self.written += len(tokens)
        self._guesser.lookup.said(tokens)
        return tokens

    def _one(self, token: int, coming: mx.array | None) -> tuple[int, mx.array | None]:
        """The next token. While it is computed, the one after it is prepared already."""
        began = time.perf_counter()
        if coming is None:
            coming = self._launch(mx.array([token]), self.written)
        place = self._state.place()
        after = self._launch(coming, self.written + 1) if self.written + 1 < self._most else None
        value = int(coming.item())
        self._guesser.learn(NOTHING, 0, time.perf_counter() - began)
        if value in self._ends and after is not None:
            mx.eval(after)
            self._state.return_to(place)
            after = None
        return value, after

    def _launch(self, token: mx.array, number: int) -> mx.array:
        logits = self._machine.step(self._state, token)
        self._look()
        chosen = self._taste(logits, number)
        mx.async_eval(chosen, self._state.arrays())
        self.steps += 1
        return chosen

    def _several(self, token: int, plan: Plan) -> list[int]:
        """One step with guesses. Gives back those that were right, and one more."""
        state, machine = self._state, self._machine
        began = time.perf_counter()
        first = mx.array([token])
        if plan.source == "helper":
            guesses = self._ask_helper(first, plan.count)
        else:
            guesses = mx.array(plan.tokens)
        rows = plan.count + 1
        state.try_rows(rows)
        logits = machine.step(state, mx.concatenate([first, guesses]))
        seen = machine.watch.taken()
        chosen = self._taste(logits, self.written)
        mx.async_eval(chosen, guesses)
        said, meant = guesses.tolist(), chosen.tolist()
        right = next((n for n, (a, b) in enumerate(zip(said, meant, strict=False)) if a != b), len(said))
        new = meant[: right + 1]
        ended = next((n for n, one in enumerate(new) if one in self._ends), None)
        if ended is not None:
            new = new[: ended + 1]
        state.keep_rows(len(new), rows)
        if seen:
            self._unseen.append([layer[:, : len(new)] for layer in seen])
        self.steps += 1
        self.guessed += len(new) - 1
        self._guesser.learn(plan, right, time.perf_counter() - began)
        return new

    def _look(self) -> None:
        if self._machine.helper:
            self._unseen.append(self._machine.watch.taken())

    def _ask_helper(self, token: mx.array, count: int) -> mx.array:
        helper = self._machine.helper
        assert helper
        self.settle()
        guesses = helper.guess(self._state, token, count)
        mx.async_eval(guesses)
        return guesses

    def settle(self) -> None:
        """Lets the helper model take up what the large one has read since."""
        if self._machine.helper and self._unseen:
            layers = [mx.concatenate(parts, axis=1) for parts in zip(*self._unseen, strict=True)]
            self._machine.helper.follow(self._state, layers)
        self._unseen = []
