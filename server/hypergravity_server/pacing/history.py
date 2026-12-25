"""What each worker has spent and which changes have lasted on main."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from .limits import Usage


@dataclass(frozen=True)
class Piece:
    id: str
    project: str
    kind: str
    size: Literal["small", "medium", "large"]
    files: tuple[str, ...] = ()
    waiting: bool = False
    choice: str | None = None
    can_race: bool = False

    @property
    def units(self) -> int:
        # Even a small request can be a change across many files.
        size = {"small": 1, "medium": 2, "large": 3}[self.size]
        return max(size, 3 if len(self.files) >= 8 else 2 if len(self.files) >= 4 else 1)


@dataclass(frozen=True)
class Reading:
    at: float
    limits: Sequence[Usage]


@dataclass(frozen=True)
class Result:
    """Name the worker whose result was judged. Omit cancelled runners."""

    worker: str
    reached_main: bool
    rounds: int = 1
    checks: bool | None = None
    undone: bool = False
    given_up: bool = False

    @property
    def credit(self) -> float:
        if not self.reached_main or self.undone or self.given_up:
            return 0.0
        if self.checks is False:
            return 0.5
        return 1.0 - min(0.4, 0.1 * max(0, self.rounds - 1))


@dataclass(frozen=True)
class Outcome:
    project: str
    kind: str
    units: int
    credit: float
    chosen: bool


@dataclass(frozen=True)
class Estimate:
    quality: float
    examples: int
    seconds: float
    preferred: bool


@dataclass
class History:
    outcomes: dict[str, Outcome] = field(default_factory=dict)
    costs: dict[str, float] = field(default_factory=dict)
    seconds: float = 0

    def cost(self, name: str) -> float:
        return self.costs.get(name, 0.01 if name == "Week" else 0.05)

    def used(self, units: int, before: Reading | None, after: Reading | None, seconds: float) -> None:
        if math.isfinite(seconds) and seconds > 0:
            duration = seconds / units
            self.seconds = (3 * self.seconds + duration) / 4 if self.seconds else duration
        if before is None or after is None or after.at <= before.at:
            return
        start = {w.name: w for w in before.limits}
        for end in after.limits:
            first = start.get(end.name)
            if not first or end.resets_at != first.resets_at:
                continue
            if end.resets_at is not None and end.resets_at <= after.at:
                continue
            if not 0 <= first.used <= end.used <= 1:
                continue
            # Include rounded zeros. Limit how much a concurrent terminal can teach us.
            old = self.cost(end.name)
            sample = min((end.used - first.used) / units, max(0.02, old * 3))
            self.costs[end.name] = max(0.001, (old * 4 + sample) / 5)

    def ended(self, piece: Piece, result: Result) -> None:
        self.outcomes[piece.id] = Outcome(piece.project, piece.kind, piece.units, result.credit,
                                          piece.choice == result.worker)
        if len(self.outcomes) > 128:
            del self.outcomes[next(iter(self.outcomes))]

    def estimate(self, piece: Piece, local: bool) -> Estimate:
        units = piece.units
        prior = (0.9, 0.65, 0.35)[units - 1] if local else 0.93
        # Four prior results. Trust work in this project twice as much as other projects.
        credit, weight = prior * 4, 4.0
        examples = 0
        preferred = False
        for outcome in self.outcomes.values():
            if outcome.kind != piece.kind or outcome.units != units:
                continue
            here = outcome.project == piece.project
            amount = 1.0 if here else 0.5
            credit += amount * outcome.credit
            weight += amount
            examples += 1
            preferred |= here and outcome.chosen
        return Estimate(credit / weight, examples, self.seconds * units, preferred)
