"""Usage is a fraction of a plan. All times are Unix seconds."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Protocol

HOUR = 3600
WEEK = 7 * 24 * HOUR
PERIOD = {"5 hours": 5 * HOUR, "Week": WEEK}

type Confidence = Literal["low", "medium", "high"]


class Usage(Protocol):
    """Also accepts the catalog's AgentUsage without importing the drivers."""

    name: str
    used: float
    resets_at: float | None


@dataclass
class Limit:
    name: str
    used: float
    resets_at: float | None = None


@dataclass(frozen=True)
class Forecast:
    name: str
    left: float
    resets_at: float | None
    runs_out_at: float | None
    left_at_reset: float | None
    confidence: Confidence


@dataclass(frozen=True)
class Outlook:
    windows: tuple[Forecast, ...]
    limiting: Forecast | None
    confidence: Confidence

    @property
    def runs_out_at(self) -> float | None:
        return self.limiting.runs_out_at if self.limiting else None

    @property
    def lasts_until(self) -> float | None:
        """Until the first refill or exhaustion, whichever comes first."""
        return min((t for w in self.windows for t in (w.runs_out_at, w.resets_at)
                    if t is not None), default=None)

    @property
    def left_at_reset(self) -> float | None:
        return self.limiting.left_at_reset if self.limiting else None


def outlook(windows: tuple[Forecast, ...], local: bool) -> Outlook:
    empty = [w for w in windows if w.runs_out_at is not None]
    if empty:
        limiting = min(empty, key=lambda w: w.runs_out_at or 0)
    else:
        limiting = min(windows, default=None, key=lambda w: (
            w.left_at_reset if w.left_at_reset is not None else w.left
        ))
    levels = ("low", "medium", "high")
    confidence = min((w.confidence for w in windows), key=levels.index,
                     default="high" if local else "low")
    return Outlook(windows, limiting, confidence)


@dataclass
class Meter:
    """Keep one stretch of readings. Outside use counts towards the rate too."""

    at: float
    used: float
    reset: float | None
    first_at: float
    first_used: float
    readings: int = 1
    uncertain: bool = False
    pending: float = 0.0

    @classmethod
    def read(cls, old: Meter | None, limit: Usage, at: float) -> Meter | None:
        reset = limit.resets_at
        if not math.isfinite(at) or not 0 <= limit.used <= 1:
            return old
        if reset is not None and (not math.isfinite(reset) or reset <= at):
            return old
        if old is None:
            return cls(at, limit.used, reset, at, limit.used)
        if at < old.at:
            return old
        if reset is None and old.reset is not None and old.reset > at:
            reset = old.reset
        moved = old.reset != reset
        crossed = old.reset is not None and old.reset <= at
        # A one point wobble is common. A new deadline alone need not mean a refill.
        drop = old.used - limit.used
        if crossed or drop > 0.05 or (moved and drop > 0.01):
            return cls(at, limit.used, reset, at, limit.used)
        if moved:
            used = max(old.used, limit.used)
            return cls(at, used, reset, at, used, uncertain=True)
        if at > old.at:
            old.readings += 1
            old.pending = 0.0
        old.at, old.used = at, max(old.used, limit.used)
        return old

    def forecast(self, name: str, now: float) -> Forecast:
        period = PERIOD.get(name)
        reset = self.reset
        if reset is not None and reset <= now:
            # Permit a retry, but don't claim to have seen the next window.
            following = reset + period if period and reset + period > now else None
            return Forecast(name, 1.0, following, None, None, "low")

        span = self.at - self.first_at
        age = max(0.0, now - self.at)
        rate = None
        if span >= 15 * 60:
            rate = (self.used - self.first_used) / span
        elif period and reset and (elapsed := period - (reset - self.at)) >= 15 * 60:
            rate = self.used / elapsed

        confidence: Confidence = "low"
        if reset and rate is not None and self.readings >= 2 and age <= HOUR and not self.pending:
            confidence = "medium"
            if (self.readings >= 4 and period and span >= period / 4
                    and age <= 15 * 60 and not self.uncertain):
                confidence = "high"

        # Stale projections can warn about exhaustion but cannot prove a hard stop.
        left = max(0.0, 1.0 - self.used - self.pending)
        remaining = None
        empty = now if not left else None
        if reset is not None and rate is not None:
            remaining = max(0.0, left - rate * (reset - self.at))
            if remaining == 0 and rate:
                empty = max(now, self.at + left / rate)
        return Forecast(name, left, reset, empty, remaining, confidence)
