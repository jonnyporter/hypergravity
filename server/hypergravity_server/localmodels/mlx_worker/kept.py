"""What was read already, in this conversation and in others, and where to go on from.

Reading is the slow part of an agent's work, so nothing is read twice. Each answer is asked for
with the whole conversation again, and here it turns out how much of it the model still knows.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .drafts import Lookup
from .prompt import Piece, fit, shared


@dataclass
class Talk:
    """One conversation. The state is `state.State`, or something like it in tests."""

    name: str
    state: Any
    pieces: list[Piece] = field(default_factory=list)
    marks: list[Any] = field(default_factory=list)
    # Where the answer to the person's last question began. Some templates leave out old thoughts
    # when the next question comes, and then everything after this place reads differently.
    turn: int = 0
    # Where guesses come from, and how many of the tokens are in there already.
    lookup: Lookup = field(default_factory=Lookup)
    looked: int = 0
    # Files that are in there too, without their line numbers.
    files: set[int] = field(default_factory=set)

    @property
    def tokens(self) -> list[int]:
        return [token for piece in self.pieces for token in piece.tokens]

    @property
    def bytes(self) -> int:
        return self.state.bytes + sum(mark.bytes for mark in self.marks)

    def reach(self, same: int, *, as_copy: bool = False) -> tuple[int, Any]:
        """The furthest place up to `same` that it can go back to, and the mark for it if it needs one.

        `as_copy` is for another conversation, which can only begin at a mark.
        """
        whole = min(same, self.state.length)
        if as_copy and not self.state.needs_marks:
            return whole, self.state.mark()
        if not as_copy and self.state.can_go_back_to(whole):
            return whole, None
        best, by = 0, None
        for mark in self.marks:
            at = min(mark.length, same)
            if mark.length - mark.back <= at and at > best:
                best, by = at, mark
        return best, by

    def go_back(self, at: int, mark: Any) -> None:
        if mark is not None:
            self.state.return_to(mark)
        self.state.go_back_to(at)
        self.marks = [m for m in self.marks if m.length <= at or m is mark]

    def remember(self, most: int) -> None:
        """Marks this place. Of too many marks the one goes that lies closest behind another."""
        if not self.state.needs_marks or any(m.length == self.state.length for m in self.marks):
            return
        self.marks.append(self.state.mark())
        while len(self.marks) > max(3, most):
            spare = [n for n in range(1, len(self.marks) - 1) if self.marks[n].length != self.turn]
            del self.marks[min(spare, key=lambda n: self.marks[n].length - self.marks[n - 1].length)]


class Kept:
    """All conversations that are in memory now."""

    def __init__(self, fresh: Callable[[], Any], encode: Callable[[str], list[int]]) -> None:
        self._fresh, self._encode = fresh, encode
        self.talks: dict[str, Talk] = {}

    def sizes(self) -> dict[str, int]:
        return {name: talk.bytes for name, talk in self.talks.items()}

    def open(
        self, name: str, text: str, cuts: Iterable[int] = (),
        find: Callable[[Piece, int], Piece | None] = lambda piece, at: None,
        spare: Iterable[str] = (), room: float | None = None,
    ) -> Talk:
        """The conversation with this name, back at the last place that agrees with this text.

        At least the last token is still to be read. For `find` see `fit`. Nobody needs the `spare`
        ones any more. They go when all others take more than `room`, the first one first. What this
        conversation begins with doesn't get lost with them: it goes on as this conversation.
        """
        best: tuple[int, Any, Talk | None, list[Piece]] = (0, None, None, [])
        own = self.talks.pop(name, None)
        going = self._too_many(spare, room)
        for talk in [own, *self.talks.values()]:
            if talk is None or not talk.pieces or talk is not own and not _alike(talk, text):
                continue
            pieces = fit(talk.pieces, text, self._encode, cuts, find)
            tokens = [token for piece in pieces for token in piece.tokens]
            same = min(shared(talk.tokens, tokens), len(tokens) - 1)
            at, mark = talk.reach(same, as_copy=talk is not own and talk.name not in going)
            if at > best[0]:
                best = (at, mark, talk, pieces)
            if talk is own and at == same:
                break
        at, mark, source, pieces = best
        for gone in going:
            del self.talks[gone]
        if source is None:
            talk, pieces = Talk(name, self._fresh()), fit([], text, self._encode, cuts)
        elif source is own:
            talk = own
            talk.go_back(at, mark)
        elif source.name in going:
            talk = Talk(name, source.state, marks=source.marks)
            talk.go_back(at, mark)
        else:
            talk = Talk(name, source.state.branch(mark, at), marks=[m for m in source.marks if m.length <= at])
        talk.pieces = pieces
        self.talks[name] = talk
        return talk

    def _too_many(self, spare: Iterable[str], room: float | None) -> list[str]:
        """Which of these have to go, until what is left takes no more than `room`."""
        going: list[str] = []
        taken = sum(self.sizes().values())
        for name in spare:
            if room is None or taken <= room:
                break
            if name in self.talks:
                taken -= self.talks[name].bytes
                going.append(name)
        return going


def _alike(talk: Talk, text: str) -> bool:
    """Whether they begin the same way at all."""
    beginning = "".join(piece.text for piece in talk.pieces[:2])[:400]
    return text.startswith(beginning)


def places(start: int, end: int, wanted: Iterable[int], every: int) -> list[int]:
    """Where to stop while reading from `start` to `end`: at these places, and once in a while."""
    stops = sorted({at for at in wanted if start < at < end})
    result: list[int] = []
    at = start
    for stop in [*stops, end]:
        while stop - at > every + every // 2:
            at += every
            result.append(at)
        result.append(stop)
        at = stop
    return result
