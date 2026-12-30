"""Writes an answer, token by token or some at once."""

from __future__ import annotations

import time
from collections.abc import Generator, Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

import mlx.core as mx
import numpy as np

from . import verification
from .best import best
from .drafts import MOST, NOTHING, Plan
from .prompt import Refused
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
            chosen = mx.argmax(logits, axis=-1)
        else:
            chosen = self._sample(logits, number)
        score = mx.take_along_axis(logits, chosen[:, None], axis=-1)[:, 0]
        return mx.where(mx.isfinite(score), chosen.astype(mx.int32), -1)

    def _sample(self, logits: mx.array, number: int) -> mx.array:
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
    # Rounding to one would add infinity even to a word with no chance.
    return -mx.log(-mx.log1p(-mx.minimum(share, 1 - 2**-24)))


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
        self.written = 0
        self.guessed = 0
        self.steps = 0
        self.metal_steps = self.tree_steps = self.compactions = 0
        mode = getattr(machine, "verification", "reference")
        self._metal = (
            mode != "reference" and self._rules is None and not machine.mixture and mx.default_device() == mx.gpu
            and (how.temperature <= 0 or how.top_p <= 0)
        )
        self._tree = self._metal and mode in ("auto", "tree") and machine.can_branch(state)
        self._adaptive = self._tree and mode == "auto"

    def run(self) -> Generator[list[int], None, None]:
        """New tokens as they come. Of the last one given the model has not read anything yet."""
        try:
            yield from self._run()
        finally:
            self._settle()

    def _run(self) -> Iterator[list[int]]:
        token = self._arrived(Coming(self._taste(self._first, 0), self._first, 0))
        yield self._new([token])
        coming: Coming | None = None
        while self.written < self._most and token not in self._ends and not self._stopped():
            room = self._most - self.written - 1
            sure = self._rules.certain(min(room, MOST)) if self._rules and room else []
            plan = self._guesser.plan(room, sure)
            if self._adaptive:
                plan = self._guesser.widen(plan, room)
            if plan is NOTHING:
                token, coming = self._one(token, coming)
                yield self._new([token])
                continue
            if coming is not None:
                # This one is on its way already. The guesses have to agree with it first.
                token, coming = self._arrived(coming), None
                yield self._new([token])
                continue
            # Fixed bytes can still be written with different tokens. Check the mixture's
            # grammar guesses with the same sampler as a single row.
            forced = 0 if self._guesser.costs.mixture else min(len(sure), plan.count)
            new = self._several(token, plan, forced)
            token = new[-1]
            yield self._new(new)
        if coming is not None:
            self._take_back(coming)

    def _new(self, tokens: list[int]) -> list[int]:
        self.written += len(tokens)
        self._guesser.said(tokens)
        return tokens

    def _arrived(self, coming: Coming) -> int:
        return self._fitting(int(coming.chosen.item()), coming.logits, coming.number)

    def _fitting(self, token: int, logits: mx.array, number: int) -> int:
        """This token, or the best one that can stand there, where it can't.

        The choice is free first, and that is the same as if only fitting ones had been there: the
        best of all, if it fits, is also the best of those that do.
        """
        rules = self._rules
        if token < 0:
            raise Refused("The model gave no usable score for the next word.")  # words: draft
        if rules is None or rules.take(token):
            return token
        fitting = rules.allowed()
        allowed = np.zeros(logits.shape[-1], np.bool_)
        if fitting is not None:
            allowed[: len(fitting)] = fitting[: len(allowed)]
        if allowed.any():
            token = int(self._taste(mx.where(mx.array(allowed), logits, -mx.inf), number).item())
            if token >= 0 and rules.take(token):
                return token
        raise Refused("The model could not complete a valid tool call.")  # words: draft

    def _one(self, token: int, coming: Coming | None) -> tuple[int, Coming | None]:
        """The next token. While it is computed, the one after it is prepared already."""
        began = time.perf_counter()
        if coming is None:
            coming = self._launch(mx.array([token]), self.written)
        # A failed choice must never reach the embedding table as an index.
        after = self._launch(mx.maximum(coming.chosen, 0), self.written + 1) if self.written + 1 < self._most else None
        wished = int(coming.chosen.item())
        self._guesser.learn(NOTHING, 0, time.perf_counter() - began)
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
        began = time.perf_counter()
        first = mx.array([token])
        if self._tree and plan.source == "helper" and plan.count == verification.ROWS - 1:
            return self._branches(first, plan, began)
        if plan.source == "helper":
            guesses = self._ask_helper(first, plan.count)
        else:
            guesses = mx.array(plan.tokens)
        rows = plan.count + 1
        state.try_rows(rows)
        inputs = mx.concatenate([first, guesses])
        logits = machine.step(state, inputs)
        seen = machine.watch.taken()
        if self._metal and rows <= 32 and logits.dtype in (mx.float16, mx.bfloat16, mx.float32):
            _, new = verification.accept(logits, inputs, self._ends)
            if new[-1] < 0:
                state.keep_rows(0, rows)
                raise Refused("The model gave no usable score for the next word.")  # words: draft
            self.metal_steps += 1
            right = len(new) - 1
            if new[-1] in self._ends and right < plan.count and guesses[right].item() == new[-1]:
                right += 1
        else:
            chosen = self._taste(logits, self.written)
            mx.async_eval(chosen, guesses)
            proposed = guesses.tolist()
            new = self._agreed(proposed, chosen.tolist(), logits, sure)
            right = sum(a == b for a, b in zip(plan.tokens or proposed, new, strict=False))
        state.keep_rows(len(new), rows)
        if seen:
            self._unseen.append([layer[:, : len(new)] for layer in seen])
        self.steps += 1
        self.guessed += len(new) - 1
        self._guesser.learn(plan, right, time.perf_counter() - began)
        return new

    def _branches(self, token: mx.array, plan: Plan, began: float) -> list[int]:
        state, machine = self._state, self._machine
        assert machine.helper is not None
        self._settle()
        tree = machine.helper.tree(state, token)
        mx.async_eval(tree.tokens, tree.parents, tree.depth, tree.bits)
        before = state.place()
        try:
            logits = machine.step_tree(state, tree)
            seen = machine.watch.taken()
            path, new = verification.accept(logits, tree.tokens, self._ends, tree.parents)
            if new[-1] < 0:
                raise Refused("The model gave no usable score for the next word.")  # words: draft
            kept = state.keep_path(path, verification.ROWS, seen)
        except BaseException:
            state.return_to(before)
            raise
        if kept:
            self._unseen.append(kept)
        self.steps += 1
        self.metal_steps += 1
        self.tree_steps += 1
        self.compactions += int(path[-1] != len(path) - 1)
        self.guessed += len(new) - 1
        self._guesser.learn(plan, len(new) - 1, time.perf_counter() - began)
        return new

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
