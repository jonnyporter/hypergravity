"""Guesses about the next tokens, and how many of them are worth it.

A model needs nearly as long for one token as for several, because most of the time goes into
bringing its weights from memory. So it gets guesses along with the last token, and says for each
of them what it would have written there. Those that agree are written at once. The answer is the
same as without guesses, only sooner.

Guesses come from two places: from what was said before, when the answer repeats it, and from a
small helper model that was trained to guess for the large one.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

# The most guesses in one step. More rows than 32 cost the graphics chip too much.
MOST = 31
_GAP = -1


class Lookup:
    """Finds where the last tokens stood before, and guesses that the same comes after them."""

    def __init__(self, *, pairs: bool = False) -> None:
        self._pairs = pairs
        # Everything that was said, and files beside it, with gaps between them.
        self._text: list[int] = []
        # Where each short sequence was followed by something.
        self._after: dict[tuple[int, ...], list[int]] = {}
        # The answer so far with some tokens before it, and where in `_text` it runs along.
        self._said: list[int] = []
        self._at = 0
        # A text that is to come next, from its beginning, though nothing before it agrees.
        self._sure = False

    def __len__(self) -> int:
        return len(self._text)

    def add(self, tokens: Iterable[int], *, apart: bool = False) -> None:
        """Something to look into. `apart` begins a text of its own."""
        text = self._text
        if apart and text:
            text.append(_GAP)
        begin = len(text)
        text.extend(tokens)
        if self._pairs:
            for end in range(max(2, begin), len(text)):
                self._after.setdefault((text[end - 2], text[end - 1]), []).append(end)
            return
        for end in range(max(3, begin), len(text)):
            self._after.setdefault((text[end - 3], text[end - 2], text[end - 1]), []).append(end)

    def begin(self, before: Sequence[int]) -> None:
        """An answer begins, right after these tokens."""
        self._text.append(_GAP)
        self._said, self._at, self._sure = list(before), 0, False

    def follow(self, tokens: Sequence[int]) -> None:
        """A text that the answer is about to repeat, from its beginning."""
        self.add(tokens, apart=True)
        begin = len(self._text) - len(tokens)
        # Some of it may be written already.
        done = next(
            (n for n in range(min(64, len(tokens), len(self._said)), 0, -1) if self._said[-n:] == list(tokens[:n])), 0
        )
        self._at, self._sure = begin + done, not done
        self._text.append(_GAP)

    def said(self, tokens: Sequence[int]) -> None:
        """What the answer went on with."""
        for token in tokens:
            if self._at < len(self._text) and self._text[self._at] == token:
                self._at += 1
            elif self._at:
                self._at = self._near(token) or self._at
        self._sure = False
        self._said.extend(tokens)
        self.add(tokens)

    def _near(self, token: int) -> int:
        """After a change the old text usually goes on a little further down."""
        for at in range(max(0, self._at - 2), min(len(self._text), self._at + 24)):
            if self._text[at] == token:
                return at + 1
        return 0

    def guess(self, most: int) -> tuple[list[int], int]:
        """Up to that many tokens, and how many tokens before them agree with the answer."""
        text, said = self._text, self._said
        if self._sure:
            return self._up_to_gap(self._at, most), 6
        if len(said) < (2 if self._pairs else 3):
            return [], 0
        key = (said[-2], said[-1]) if self._pairs else (said[-3], said[-2], said[-1])
        places = self._after.get(key, ())
        bonus = 1 if self._pairs else 8
        best, best_length = 0, 0
        for at in [*places[-24:], self._at]:
            if at >= len(text):
                continue
            length = 0
            while length < 32 and length < len(said) and at > length and text[at - 1 - length] == said[-1 - length]:
                length += 1
            # The text it runs along already is the better guess, also after few tokens.
            if length + (bonus if at == self._at and length else 0) >= best_length + (bonus if best == self._at and best_length else 0):
                best, best_length = at, length
        if not best_length:
            return [], 0
        self._at = best
        return self._up_to_gap(best, most), best_length

    def _up_to_gap(self, at: int, most: int) -> list[int]:
        """Pictures are numbers below zero too, and no answer has any."""
        found = self._text[at : at + most]
        return found[: next((n for n, token in enumerate(found) if token < 0), most)]


# --- What is worth it --------------------------------------------------------------------------


class Costs:
    """How long a step takes, by the number of tokens in it.

    One token is bound by how fast the weights come from memory. Up to eight share that and cost
    little more. Then the chip has to compute, and takes them eight by eight. The shape of that is
    another one for each kind of model and Mac, so it is measured once, when nobody waits. Until then
    it is that of a dense model of 30 billion weights in 4 bits on an M4 Max.

    How fast the Mac is just now is learned from every step, whatever was in it. So a hot chip, or
    somebody else who works with it, does not look like guesses that cost too much.
    """

    # What is measured. Any other number of tokens costs as much as the next larger one.
    SIZES = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32)

    # Up to so many tokens, and how much longer than for one.
    _USUAL = ((1, 1.0), (2, 1.05), (3, 1.14), (4, 1.23), (8, 1.5), (16, 2.6), (24, 4.5), (32, 4.6))
    # What it takes besides when the helper makes the guesses.
    _HELPER = 0.25

    # The mixture reads different experts for each token. Long guesses cost much more.
    VERIFY = (1, 2, 4, 8)
    _MIXTURE = ((1, 1.0), (2, 1.31), (4, 1.78), (8, 2.8), (12, 4.0), (16, 5.0), (24, 7.7), (32, 10.0))

    def __init__(self, *, mixture: bool = False) -> None:
        self.mixture = mixture
        usual = self._MIXTURE if mixture else self._USUAL
        self.one = 0.0091 if mixture else 0.05
        self._steps = 0
        self._share = dict(usual)
        self._helped = {size: share + (0.5 if mixture else self._HELPER) for size, share in usual}
        self.measured: Sequence[Sequence[float]] = ()

    def take(self, measured: Sequence[Sequence[float]]) -> None:
        """For each size the seconds of a step, and those of the helper's guesses for it."""
        if measured:
            self.measured, self.one = measured, measured[0][1]
            if self.mixture:
                for size, alone, helped in measured:
                    if size in self.VERIFY:
                        self._share[int(size)] = alone / self.one
                        self._helped[int(size)] = (alone + helped) / self.one
                return
            self._share = {int(size): alone / self.one for size, alone, _ in measured}
            self._helped = {int(size): (alone + helped) / self.one for size, alone, helped in measured}

    def of(self, rows: int, helped: bool = False) -> float:
        return self.one * (self._helped if helped else self._share)[self._size(rows)]

    def _size(self, rows: int) -> int:
        for size in self._share:
            if rows <= size:
                return size
        return max(self._share)

    def learn(self, rows: int, seconds: float, helped: bool = False) -> None:
        self._steps += 1
        # The first ones are believed. Later a single one says little: something else may have run.
        off = seconds / self.of(rows, helped)
        off = off if self._steps < 4 and not self.mixture else min(2.0, max(0.5, off))
        self.one *= off ** max(0.15, 1 / self._steps)
        if rows > 1:
            shares, size = self._helped if helped else self._share, self._size(rows)
            shares[size] = min(8.0, max(1.0, shares[size] * off**0.03))


class Luck:
    """How likely guesses are right just now.

    That chance is not known. So there are several, with how much speaks for each. Every guess moves
    that, and what was long ago counts less and less, because a text changes: now the model explains
    something, now it writes code.
    """

    _CHANCES = (0.02, 0.08, 0.18, 0.3, 0.42, 0.54, 0.65, 0.74, 0.81, 0.87, 0.915, 0.95, 0.975, 0.99)
    _FORGET = 0.04

    def __init__(self, usual: float) -> None:
        self._usual = _whole([math.exp(-0.35 * (_odds(chance) - _odds(usual)) ** 2) for chance in self._CHANCES])
        self._now = self._usual

    def alive(self, signs: Sequence[float]) -> Iterator[float]:
        """How likely the first guess is right, the first two, and so on. A sign says for each how many
        times better than usual it looks."""
        left = self._now
        for sign in signs:
            left = [weight * _with(chance, sign) for weight, chance in zip(left, self._CHANCES, strict=True)]
            yield sum(left)

    def learn(self, signs: Sequence[float], right: int) -> None:
        now = self._now
        for number, sign in enumerate(signs[: right + 1]):
            chances = [_with(chance, sign) for chance in self._CHANCES]
            now = [w * (c if number < right else 1 - c) for w, c in zip(now, chances, strict=True)]
        self._now = _whole([
            (1 - self._FORGET) * weight + self._FORGET * usual
            for weight, usual in zip(_whole(now), self._usual, strict=True)
        ])


def _odds(chance: float) -> float:
    return math.log(chance / (1 - chance))


def _with(chance: float, sign: float) -> float:
    return chance * sign / (1 - chance + chance * sign)


def _whole(weights: list[float]) -> list[float]:
    total = sum(weights)
    return [weight / total for weight in weights]


@dataclass(frozen=True)
class Plan:
    """What to guess in the next step. No tokens but a count: the helper is to say them."""

    source: str = ""
    tokens: tuple[int, ...] = ()
    count: int = 0
    # How good each guess looked, for those whose luck is learned.
    signs: tuple[float, ...] = ()


NOTHING = Plan()


class Guesser:
    """Decides before every step whether to guess, from where, and how many tokens."""

    # The longest pause of the helper, in steps, where it does not pay.
    _PAUSE = 32

    def __init__(self, lookup: Lookup, costs: Costs, helper_most: int = 0, *, on: bool = True) -> None:
        self.lookup, self.costs, self._on = lookup, costs, on
        self._helper_most = helper_most
        self._luck = {"helper": Luck(0.85), "text": Luck(0.85)}
        # Steps without the helper that are still to come, how many it will be the next time, and
        # whether it has been tried since.
        # For the mixture, even a short unsuccessful probe costs more than two singles.
        self._first_pause = 8 if costs.mixture else 2
        self._rest, self._pause, self._tried = 0, self._first_pause, False

    def plan(self, room: int, sure: Sequence[int] = ()) -> Plan:
        """`room` is how many tokens may still be written after the next one, and `sure` are those
        that have to come next in any case."""
        if self.costs.mixture:
            if sure or not self._on or min(room, self._helper_most) < 3:
                return self._copy(room, sure)
            # A second group of four rows rarely pays for the extra guesses.
            helper, speed = self._helper(3)
            text = self._copy(room, sure, speed if helper.count else 0.0)
            return text if text.count else helper
        if sure:
            return self._after(tuple(sure[:MOST]), room)
        if not self._on or room <= 0:
            return NOTHING
        # A little more than without guesses, or it is not worth the trouble.
        best, best_speed = self._helper(room) if self._helper_most else (NOTHING, 1.03 / self.costs.of(1))
        found, length = self.lookup.guess(min(MOST, room))
        if found:
            signs = (_agreeing(length),) * len(found)
            count, speed = self._most_worth("text", signs)
            if speed > best_speed:
                best = Plan("text", tuple(found[:count]), count, signs[:count])
        return best

    def _helper(self, room: int) -> tuple[Plan, float]:
        minimum = (1.10 if self.costs.mixture else 1.03) / self.costs.of(1)
        signs = (1.0,) * min(self._helper_most, room)
        count, speed = self._most_worth("helper", signs)
        if speed > minimum:
            return Plan("helper", (), count, signs[:count]), speed
        if self._resting():
            self._rest -= 1
            return NOTHING, minimum
        return Plan("helper", (), min(3, len(signs)), signs[:3]), minimum

    def _copy(self, room: int, sure: Sequence[int], alternative: float = 0.0) -> Plan:
        """Only a few widths need compiling. A short match buys one guess, a longer one buys more."""
        if room <= 0:
            return NOTHING
        found, length = self.lookup.guess(min(7, room)) if self._on else ([], 0)
        fixed = list(sure[:room])
        if found[: len(fixed)] != fixed:
            found = fixed
        if not found or length < 2 and not fixed:
            return NOTHING
        # Approximate continuation rates from the replay. Count fixed bytes at their usual spelling.
        chance = 0.5 if length == 2 else 0.7 if length < 6 else 0.8 if length < 10 else 0.94
        count, speed = 0, 0.0 if fixed else max(alternative, 1.03 / self.costs.of(1))
        for rows in Costs.VERIFY[1:]:
            if rows > len(found) + 1:
                break
            prefix = min(len(fixed), rows - 1)
            expected = prefix + (1 - chance ** (rows - prefix)) / (1 - chance)
            rate = expected / self.costs.of(rows)
            if rate > speed:
                count, speed = rows - 1, rate
        return Plan("sure" if fixed else "text", tuple(found[:count]), count) if count else NOTHING

    def _resting(self) -> bool:
        """The helper does not pay just now. It is tried again after a pause, because the text may have
        changed, and each time that this was for nothing the pause is longer."""
        if self._tried:
            self._rest, self._pause, self._tried = self._pause, min(2 * self._pause, self._PAUSE), False
        return self._rest > 0

    def _after(self, sure: tuple[int, ...], room: int) -> Plan:
        """These, and more where the text went on like that before."""
        found = tuple(self.lookup.guess(min(MOST, room))[0]) if self._on else ()
        if found[: len(sure)] != sure:
            return Plan("sure", sure, len(sure))
        count = max(len(sure), self._most_worth("text", (_agreeing(32),) * len(found))[0])
        return Plan("sure", found[:count], count)

    def _most_worth(self, source: str, signs: Sequence[float]) -> tuple[int, float]:
        best, best_speed, hope = 0, 0.0, 1.0
        for count, alive in enumerate(self._luck[source].alive(signs), 1):
            hope += alive
            if self.costs.mixture and count != 3:
                continue
            speed = hope / self.costs.of(count + 1, source == "helper")
            if speed > best_speed:
                best, best_speed = count, speed
        return best, best_speed

    def learn(self, plan: Plan, right: int, seconds: float) -> None:
        if plan.signs:
            self._luck[plan.source].learn(plan.signs, right)
        if plan.source == "helper":
            self._tried = True
            if right > 1:
                self._pause = self._first_pause
        self.costs.learn(plan.count + 1, seconds, helped=plan.source == "helper")


def _agreeing(length: int) -> float:
    """What it says for a copy that so many tokens before it agree. After three, half of them are right,
    and after twelve nine of ten."""
    return min(3.0, 0.2 * 1.3 ** (length - 3))
