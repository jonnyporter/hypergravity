"""Protect a chance to do hard work in every window, including the week."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .history import Estimate, History, Piece
from .limits import PERIOD, Forecast, Outlook

type Reason = Literal["choice", "reserve", "expiring", "fit", "wait", "unavailable", "race"]


@dataclass(frozen=True)
class Advice:
    worker: str | None
    why: Reason
    others: tuple[str, ...]
    wait_until: float | None = None
    race_with: str | None = None
    account: str | None = None
    limit: Forecast | None = None
    examples: int = 0


@dataclass
class Candidate:
    worker: str
    local: bool
    estimate: Estimate
    hold: Forecast | None = None
    expiring: Forecast | None = None
    empty: Forecast | None = None
    retry: float = 0

    def rank(self, waiting: bool) -> tuple[bool, bool, float, float]:
        fit = self.estimate
        score = fit.quality + (0.05 if fit.preferred else 0)
        if waiting and fit.seconds:
            score -= min(0.05, fit.seconds / 3600)
        return self.empty is None, self.hold is None, score, -self.retry


def candidate(worker: str, local: bool, history: History, forecast: Outlook,
              piece: Piece, now: float) -> Candidate:
    option = Candidate(worker, local, history.estimate(piece, local))
    units = piece.units
    for window in forecast.windows:
        if not window.left:
            retry = window.resets_at or now + 300
            if retry > option.retry:
                option.empty, option.retry = window, retry
            continue
        cost = history.cost(window.name)
        after = window.left - units * cost
        # Keep enough for one large request from a person. Small work must
        # also leave the share of the plan belonging to the time still ahead.
        reserve = 0.0 if units == 3 and piece.waiting else 3 * cost
        period = PERIOD.get(window.name)
        if period and window.resets_at:
            time_left = (window.resets_at - now) / period
            if time_left <= 0.15:
                option.expiring = window
            if units < 3:
                reserve = max(reserve, time_left / units)
        if after < reserve:
            option.hold = window
    return option


def _race(first: Candidate, others: list[Candidate], piece: Piece) -> str | None:
    if not piece.can_race or not piece.waiting or piece.units < 3:
        return None
    best = first.estimate
    if best.examples < 3 or not best.seconds or best.quality >= 0.85:
        return None
    for other in others:
        second = other.estimate
        if (other.local and second.examples >= 3 and second.quality >= 0.6
                and 0 < second.seconds <= best.seconds):
            return other.worker
    return None


def choose(options: list[Candidate], piece: Piece) -> Advice:
    if not options:
        return Advice(None, "unavailable", ())
    options.sort(key=lambda c: c.rank(piece.waiting), reverse=True)
    names = tuple(c.worker for c in options)
    if piece.choice:
        if piece.choice not in names:
            raise ValueError("The chosen worker is not in the roster")
        return Advice(piece.choice, "choice", tuple(n for n in names if n != piece.choice))

    if all(c.empty for c in options):
        first = min(options, key=lambda c: c.retry)
        return Advice(None, "wait", names, first.retry, account=first.worker, limit=first.empty)

    # With no free alternative, use the best remaining account now.
    if not any(c.local for c in options) and all(c.hold or c.empty for c in options):
        for option in options:
            option.hold = None
        options.sort(key=lambda c: c.rank(piece.waiting), reverse=True)

    first, *rest = options
    race = _race(first, rest, piece)
    others = tuple(c.worker for c in rest if c.worker != race)
    facts = first.estimate.examples
    if race:
        return Advice(first.worker, "race", others, race_with=race, examples=facts)
    if first.local:
        for paid in rest:
            if paid.empty or paid.hold:
                return Advice(first.worker, "reserve", others, account=paid.worker,
                              limit=paid.empty or paid.hold, examples=facts)
    if first.expiring and piece.units < 3:
        return Advice(first.worker, "expiring", others, account=first.worker,
                      limit=first.expiring, examples=facts)
    return Advice(first.worker, "fit", others, examples=facts)
