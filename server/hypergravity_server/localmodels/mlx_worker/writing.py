"""Writes an answer, token by token or some at once."""

from __future__ import annotations

import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

import mlx.core as mx
import numpy as np

from .best import best
from .drafts import MOST, NOTHING, Plan
from .state import Mark, State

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
        if self.temperature <= 0 or self.top_p <= 0:
            return mx.argmax(logits, axis=-1)
        # What stands behind these has no chance in practice, also where the model sets no limit.
        ids, kept = best(logits, min(self.top_k or 64, 64, logits.shape[-1]))
        kept = kept.astype(mx.float32)
        if self.top_p < 1:
            chances = mx.exp(kept - mx.logsumexp(logits.astype(mx.float32), axis=-1, keepdims=True))
            before = mx.cumsum(chances, axis=-1) - chances
            kept = mx.where(before < self.top_p, kept, -mx.inf)
        places = mx.arange(number, number + logits.shape[0], dtype=mx.uint32)[:, None]
        luck = _dice(ids.astype(mx.uint32), places, mx.array(self.seed & 0xFFFFFFFF, mx.uint32))
        chosen = mx.argmax(kept / self.temperature + luck, axis=-1)
        return mx.take_along_axis(ids, chosen[..., None], axis=-1)[..., 0]


def _mixed(n: mx.array) -> mx.array:
    """Another number of 32 bits, that says nothing about this one."""
    n = (n ^ (n >> 16)) * mx.array(0x7FEB352D, mx.uint32)
    n = (n ^ (n >> 15)) * mx.array(0x846CA68B, mx.uint32)
    return n ^ (n >> 16)


@mx.compile
def _dice(words: mx.array, places: mx.array, seed: mx.array) -> mx.array:
    """What luck adds to each of these words at its place. The largest sum wins, and that chooses each word as
    often as its chance says (the Gumbel trick)."""
    share = (_mixed(words + _mixed(places + _mixed(seed))).astype(mx.float32) + 0.5) / 2**32
    return -mx.log(-mx.log1p(-share))


class Coming(NamedTuple):
    """A token that is on its way: what was chosen, from what, and its place in the answer."""

    chosen: mx.array
    logits: mx.array
    number: int
    # Where the model was before it began with this one. The first needs no step of its own.
    before: Mark | None = None


class Writer:
    def __init__(self, machine: Machine, state: State, first: mx.array, how: How) -> None:
        self._machine, self._state, self._first = machine, state, first
        self._guesser, self._ends, self._most, self._stopped = how.guesser, how.ends, how.most, how.stopped
        self._taste, self._rules = Taste(how.temperature, how.top_p, how.top_k, how.seed), how.rules
        # What the helper model has not taken up yet.
        self._unseen: list[list[mx.array]] = []
        # What it guesses already for the next step.
        self._ahead: mx.array | None = None
        # When the last result came.
        self._since = 0.0
        self.written = 0
        self.guessed = 0
        self.steps = 0

    def run(self) -> Iterator[list[int]]:
        """New tokens as they come. Of the last one given the model has not read anything yet."""
        try:
            yield from self._run()
        finally:
            self._settle()

    def _run(self) -> Iterator[list[int]]:
        token = self._arrived(Coming(self._taste(self._first, 0), self._first, 0))
        self._took()
        yield self._new([token])
        coming: Coming | None = None
        while self.written < self._most and token not in self._ends and not self._stopped():
            room = self._most - self.written - 1
            sure = self._rules.certain(min(room, MOST)) if self._rules and room else []
            plan = self._guesser.plan(room, sure)
            if plan is NOTHING:
                token, coming = self._one(token, coming)
                yield self._new([token])
                continue
            if coming is not None:
                # This one is on its way already. The guesses have to agree with it first.
                token, coming = self._arrived(coming), None
                self._guesser.learn(NOTHING, 0, self._took())
                yield self._new([token])
                continue
            new = self._several(token, plan, len(sure))
            token = new[-1]
            yield self._new(new)
        if coming is not None:
            self._take_back(coming)

    def _took(self) -> float:
        """How many seconds passed between the last result and this one."""
        before, self._since = self._since, time.perf_counter()
        return self._since - before

    def _new(self, tokens: list[int]) -> list[int]:
        self.written += len(tokens)
        self._guesser.lookup.said(tokens)
        return tokens

    def _arrived(self, coming: Coming) -> int:
        return self._fitting(int(coming.chosen.item()), coming.logits, coming.number)

    def _fitting(self, token: int, logits: mx.array, number: int) -> int:
        """This token, or the best one that can stand there, where it can't.

        The choice is free first, and that is the same as if only fitting ones had been there: the
        best of all, if it fits, is also the best of those that do.
        """
        rules = self._rules
        if rules is None or rules.take(token):
            return token
        allowed = np.zeros(logits.shape[-1], np.bool_)
        fitting = rules.allowed()[: len(allowed)]
        allowed[: len(fitting)] = fitting
        if not allowed.any():
            self._rules = None
            return token
        token = int(self._taste(mx.where(mx.array(allowed), logits, -mx.inf), number).item())
        rules.take(token)
        return token

    def _one(self, token: int, coming: Coming | None) -> tuple[int, Coming | None]:
        """The next token. While it is computed, the one after it is prepared already."""
        self._ahead = None
        if coming is None:
            coming = self._launch(mx.array([token]), self.written)
        after = self._launch(coming.chosen, self.written + 1) if self.written + 1 < self._most else None
        wished = int(coming.chosen.item())
        self._guesser.learn(NOTHING, 0, self._took())
        value = self._fitting(wished, coming.logits, coming.number)
        if after is not None and (value in self._ends or value != wished):
            # Nothing comes after it, or something else.
            self._take_back(after)
            after = None
        return value, after

    def _take_back(self, coming: Coming) -> None:
        """This one began too early."""
        assert coming.before
        mx.eval(coming.chosen)
        self._state.return_to(coming.before)
        if self._unseen:
            self._unseen.pop()

    def _launch(self, token: mx.array, number: int) -> Coming:
        before = self._state.place()
        logits = self._machine.step(self._state, token)
        if self._machine.helper:
            self._unseen.append(self._machine.watch.taken())
        chosen = self._taste(logits, number)
        mx.async_eval(chosen, self._state.arrays())
        self.steps += 1
        return Coming(chosen, logits, number, before)

    def _several(self, token: int, plan: Plan, sure: int = 0) -> list[int]:
        """One step with guesses. Gives back those that were right, and one more.

        The first `sure` ones are no guesses: nothing else can stand there.
        """
        state, machine = self._state, self._machine
        first, ahead, self._ahead = mx.array([token]), self._ahead, None
        if plan.source != "helper":
            guesses = mx.array(plan.tokens)
        elif ahead is None:
            guesses = self._ask_helper(first, plan.count)
        else:
            guesses = ahead[: plan.count]
            plan = plan.of(guesses.size)
        rows = plan.count + 1
        state.try_rows(rows)
        logits = machine.step(state, mx.concatenate([first, guesses]))
        seen = machine.watch.taken()
        chosen = self._taste(logits, self.written)
        mx.async_eval(chosen, guesses)
        ahead = self._guess_ahead(guesses, chosen, seen, plan.ahead)
        guessed, wished = guesses.tolist(), chosen.tolist()
        seconds = self._took()
        new = self._agreed(guessed, wished, logits, sure)
        state.keep_rows(len(new), rows)
        if ahead is not None:
            # On the chip the text went on behind the first guess that was wrong.
            kept = next((n for n, pair in enumerate(zip(guessed, wished, strict=False), 1) if pair[0] != pair[1]), rows)
            if new == wished[:kept]:
                self._ahead, seen = ahead, []
            self._forget(rows if seen else rows - kept)
        if seen:
            self._unseen.append([layer[:, : len(new)] for layer in seen])
        self.steps += 1
        self.guessed += len(new) - 1
        self._guesser.learn(plan, sum(a == b for a, b in zip(guessed, new, strict=False)), seconds)
        return new

    def _guess_ahead(self, guesses: mx.array, chosen: mx.array, seen: list[mx.array], count: int) -> mx.array | None:
        """Lets the helper guess what comes after a step that is still being computed. How many tokens of
        that step are right, and which one comes then, only the chip knows so far. So it never waits."""
        rows = chosen.size
        count = min(count, self._most - self.written - rows - 1)
        if count <= 0:
            return None
        helper = self._machine.helper
        assert helper
        helper.follow(self._state, seen)
        right = mx.cumprod((guesses == chosen[:-1]).astype(mx.int32)).sum()
        ahead = helper.guess(self._state, chosen[right].astype(mx.int32), count, rows - 1 - right)
        mx.async_eval(ahead)
        return ahead

    def _forget(self, rows: int) -> None:
        """The last tokens that the helper has followed are not part of the text."""
        for cache in self._state.helper:
            cache.trim(rows)

    def _agreed(self, guesses: Sequence[int], chosen: Sequence[int], logits: mx.array, sure: int) -> list[int]:
        new: list[int] = []
        for row, (guess, choice) in enumerate(zip([*guesses, -1], chosen, strict=True)):
            if row < sure and self._rules and self._rules.take(guess):
                new.append(guess)
                continue
            new.append(self._fitting(choice, logits[row : row + 1], self.written + row))
            if new[-1] != guess or guess in self._ends:
                break
        return new

    def _ask_helper(self, token: mx.array, count: int) -> mx.array:
        helper = self._machine.helper
        assert helper
        self._settle()
        guesses = helper.guess(self._state, token, count)
        mx.async_eval(guesses)
        return guesses

    def _settle(self) -> None:
        """Lets the helper model take up what the large one has read since."""
        if self._machine.helper and self._unseen:
            layers = [mx.concatenate(parts, axis=1) for parts in zip(*self._unseen, strict=True)]
            self._machine.helper.follow(self._state, layers)
        self._unseen = []
