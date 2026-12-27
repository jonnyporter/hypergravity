"""Who should do a piece of work, so that the person's subscriptions last for the hard part of it.

1. Whoever the person chose does it.
2. Hard work goes to the best subscription that is not used up.
3. All other work goes there too, as long as at least as much of the subscription is left as of its week. When it is
   behind by more than a tenth, that work goes to the next one, or to the model on this Mac, until it is even again.
   What the Mac could not do goes to a subscription after all.
4. When nobody is there who should do it, it waits until the first subscription starts over.

This is advice with the facts behind it. It blocks nothing and learns nothing about the person or the work.

    pacer = Pacer(file)
    pacer.saw("codex", limits, at)               each time an agent says how much is used
    pacer.said_no("codex", until, at)            a limit was reached in the middle of the work
    pacer.advise(piece, plans, local, now)       who, who else, and the facts for one sentence
    pacer.outlook("codex", now)                  how much is left, and whether it lasts

Times are seconds since 1970. When several pieces waited for a new start, the newest goes first: the oldest is needed
least by then, and in the simulation this did more than any other rule for who does what.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

__all__ = ["Advice", "Outlook", "Pacer", "Piece"]

_VERSION = 1
_HOUR = 3600
_FIVE_HOURS = 5 * _HOUR
_WEEK = 7 * 24 * _HOUR
_MONTH = 30 * 24 * _HOUR
# A subscription may be behind by so much before other work goes elsewhere. Readings are rounded and come late.
_SLACK = 0.1
# So much of the week has to be over before its pace says anything.
_EARLY = 1 / 7


@dataclass(frozen=True, slots=True)
class Piece:
    # Small models fail at most of what is hard: a change across many files, a fault that nobody understands.
    is_hard: bool
    # Whom the person chose for it.
    choice: str | None = None
    # Who has tried it and failed.
    tried: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Outlook:
    """What is known of a subscription. All parts go from 0 to 1."""

    # What is left of the week, and when it starts over. `None` when that was not said.
    left: float
    resets_at: float | None
    # The part of the week that is still to come.
    to_come: float
    # It can't be used before then, whatever is left of the week.
    used_up_until: float | None
    # When it is used up if it goes on like this week so far. `None` when it would last, and on the first day, which
    # says nothing about the others. That it lasts is no promise: a busy day at the end is enough.
    runs_out_at: float | None
    # When it was read. It can have been used outside of this app since then.
    seen_at: float


USED_UP: Final = "used up"


@dataclass(frozen=True, slots=True)
class Advice:
    # `None`: nobody who should do it is there before `until`. The others can still try.
    worker: str | None
    # Who else can do it, the best one first.
    others: tuple[str, ...]
    # "chosen"   The person chose.
    # "plenty"   Enough is left for everything.
    # "hard"     Hard work goes to the best one that is there.
    # "saving"   `plan` is behind, so somebody else does this. It is even again at `until` when nothing else uses it.
    # "failed"   `plan` is behind, but the Mac could not do it.
    # "used up"  `plan` would have done it and is used up until `until`.
    # "nothing"  There is nobody else to do it.
    # "unknown"  `plan` has not said yet how much is left.
    because: Literal["chosen", "plenty", "hard", "saving", "failed", "used up", "nothing", "unknown"]
    # The subscription that the reason is about, and what is known of it.
    plan: str | None = None
    outlook: Outlook | None = None
    until: float | None = None


class Pacer:
    def __init__(self, file: Path | None = None) -> None:
        """The file is small, holds only percentages and times, and can be deleted at any time."""
        self._file = file
        # For each subscription: when it was read, its limits by name, and whether it saves for hard work.
        self._plans: dict[str, dict[str, Any]] = {}
        if file and file.exists():
            try:
                saved = json.loads(file.read_text())
                self._plans = saved["plans"] if saved["version"] == _VERSION else {}
            except (ValueError, KeyError, TypeError):
                pass  # The next reading says it all again.

    def saw(self, plan: str, limits: Iterable[Mapping[str, Any]], at: float) -> None:
        """What an agent says about its limits: `name`, `used` from 0 to 1, `resets_at`. It counts from `at` on, and
        one that is older than what is known already says nothing new."""
        known = self._plan(plan)
        if at < known["at"]:
            return
        known["saves"] = self._saves_flag(known, at)
        known["at"] = at
        had_long = _has_long(known)
        for limit in limits:
            name = limit["name"]
            used, ends = float(limit.get("used") or 0), limit.get("resets_at")
            old = known["limits"].get(name)
            if old and used < old["used"] - 0.02:  # It started over since then.
                known["no"] = None
                old_long = old is not None and _is_long(name, old["span"])
                other_long = any(
                    _is_long(other_name, other["span"]) and other_name != name
                    for other_name, other in known["limits"].items()
                )
                if name == "Week" or not _has_long(known) or (old_long and not other_long):
                    known["saves"] = False
            # Infer 5-hour windows, monthly limits in the same slot, and default weekly limits.
            if name == "5 hours":
                span = _FIVE_HOURS
            elif (old and old["span"] == _MONTH) or (ends and ends - at > _WEEK + _HOUR):
                span = _MONTH
            elif ends and ends - at > 6 * _HOUR:
                span = _WEEK
            elif (old and old["span"] == _FIVE_HOURS) or (
                name != "Week"
                and not (old and old["span"] == _WEEK)
                and ends
                and 0 < ends - at <= 6 * _HOUR
            ):
                span = _FIVE_HOURS
            else:
                span = _WEEK
            known["limits"][name] = {"used": used, "ends": ends, "span": span}
        if not had_long and _has_long(known):
            known["saves"] = False
        known["saves"] = self._saves_flag(known, at)
        self._save()

    def said_no(self, plan: str, until: float | None, at: float) -> None:
        """It stopped because a limit was reached. When it did not say until when, it is asked again as soon as one of
        them starts over. To ask too early costs a minute, and to wait for the wrong one can cost days."""
        known = self._plan(plan)
        ends = [limit["ends"] for limit in known["limits"].values() if limit["ends"] and limit["ends"] > at]
        known["no"] = until or min(ends, default=at + _HOUR)
        self._save()

    def forget(self, plan: str | None = None) -> None:
        if plan is not None:
            if self._plans.pop(plan, None) is not None:
                if self._plans:
                    self._save()
                elif self._file:
                    self._file.unlink(missing_ok=True)
            return
        self._plans = {}
        if self._file:
            self._file.unlink(missing_ok=True)

    def readings(self, plan: str, now: float | None = None) -> list[dict[str, Any]]:
        """Last saved limits for `plan`, as `name`, `used`, and `resets_at` dicts.

        When `now` is given, expired windows are omitted so they agree with `outlook()`.
        """
        known = self._plans.get(plan)
        if not known:
            return []
        return [
            {"name": name, "used": limit["used"], "resets_at": limit["ends"]}
            for name, limit in known["limits"].items()
            if now is None or not limit["ends"] or limit["ends"] > now
        ]

    def seen_at(self, plan: str) -> float | None:
        known = self._plans.get(plan)
        return known["at"] or None if known else None

    def outlook(self, plan: str, now: float) -> Outlook | None:
        """Nothing when it was never read."""
        known = self._plans.get(plan)
        if not known:
            return None
        _, left, ends, to_come, _ = _pick_window(known, now)
        full = [limit["ends"] for limit in known["limits"].values() if limit["used"] >= 1 and limit["ends"] and limit["ends"] > now]
        if known["no"] and known["no"] > now:
            full.append(known["no"])
        out = None
        if ends and left < to_come < 1 - _EARLY:
            out = now + left / (1 - left) * (1 - to_come) / to_come * (ends - now)
        return Outlook(left, ends, to_come, max(full, default=None), out, known["at"])

    def advise(self, piece: Piece, plans: Sequence[str], local: Sequence[str], now: float) -> Advice:
        """`plans` are the subscriptions that can be used, `local` the models on this Mac, the best one first in both."""
        looks = {plan: self.outlook(plan, now) for plan in plans}
        back = {plan: look.used_up_until for plan, look in looks.items() if look and look.used_up_until}
        there = [plan for plan in plans if plan not in back]
        plenty = [plan for plan in there if not self._saves(self._plans.get(plan), now)]
        mac = [model for model in local if model not in piece.tried]
        if piece.choice:
            order = [piece.choice, *there, *mac]
        elif piece.is_hard:
            order = [*there, *mac] if there or not back else [None, *mac]
        else:
            order = [*plenty, *mac, *there]
        worker, *others = dict.fromkeys(order or [None])

        def because(why: Any, plan: str | None, until: float | None = None) -> Advice:
            return Advice(worker, tuple(name for name in others if name), why, plan, looks.get(plan or ""), until)

        if piece.choice:
            return because("chosen", worker, back.get(piece.choice))
        if back and (not there or plans[0] in back and worker != plans[0]):
            plan = plans[0] if there else min(back, key=lambda plan: back[plan])
            return because(USED_UP, plan, back[plan])
        if not there:
            return because("nothing", None)
        plan = there[0]
        if piece.is_hard or plan in plenty:
            return because("unknown" if not looks[plan] else "hard" if piece.is_hard else "plenty", plan)
        if worker != plan:
            _, left, ends, _, span = _pick_window(self._plans[plan], now)
            assert ends is not None
            return because("saving", plan, ends - left * span)
        return because("failed" if any(model in piece.tried for model in local) else "nothing", plan)

    # Inside

    def _plan(self, plan: str) -> dict[str, Any]:
        return self._plans.setdefault(plan, {"at": 0.0, "limits": {}, "no": None, "saves": False})

    @staticmethod
    def _saves_flag(known: dict[str, Any] | None, now: float) -> bool:
        """Hysteresis state for long windows when present, or for short windows alone."""
        if not known:
            return False
        has_long = _has_long(known)
        threshold = 0.0 if known["saves"] else -_SLACK
        for name, limit in known["limits"].items():
            if has_long and not _is_long(name, limit["span"]):
                continue
            left, ends, to_come = _window(limit, now)
            if ends is not None and left - to_come < threshold:
                return True
        return False

    @staticmethod
    def _saves(known: dict[str, Any] | None, now: float) -> bool:
        """It begins when a window is behind by more than the slack, and ends when even again."""
        if not known:
            return False
        has_long = _has_long(known)
        for name, limit in known["limits"].items():
            left, ends, to_come = _window(limit, now)
            if ends is not None and left - to_come < _threshold(known, name, limit["span"], has_long):
                return True
        return False

    def _save(self) -> None:
        if not self._file:
            return
        self._file.parent.mkdir(parents=True, exist_ok=True)
        new = self._file.with_suffix(".new")
        new.write_text(json.dumps({"version": _VERSION, "plans": self._plans}, indent=1))
        os.replace(new, self._file)


def _is_long(name: str, span: int) -> bool:
    return name == "Week" or span != _FIVE_HOURS


def _has_long(known: dict[str, Any]) -> bool:
    return any(_is_long(name, limit["span"]) for name, limit in known["limits"].items())


def _threshold(known: dict[str, Any], name: str, span: int, has_long: bool) -> float:
    # Reserve the persisted hysteresis flag for long windows so a 5-hour spike never removes
    # Week's slack after the 5-hour window resets.
    if _is_long(name, span) or not has_long:
        return 0.0 if known["saves"] else -_SLACK
    return -_SLACK


def _window(limit: Mapping[str, Any], now: float) -> tuple[float, float | None, float]:
    """What is left of one limit window, when it starts over, and the part still to come."""
    ends, used, span = limit["ends"], limit["used"], limit["span"]
    if not ends:
        return 1 - min(1.0, used), None, 0.0 if used else 1.0
    if ends <= now:
        used, ends = 0.0, ends + span * (1 + (now - ends) // span)
    return max(0.0, 1 - used), ends, (ends - now) / span


def _pick_window(known: dict[str, Any], now: float) -> tuple[str | None, float, float | None, float, int]:
    """Selects the window governing pacing: the saving window that recovers last, else Week, else
    the tightest window with a reset."""
    windows = [
        (name, *_window(limit, now), limit["span"])
        for name, limit in known["limits"].items()
    ]
    if not windows:
        return None, 1.0, None, 1.0, _WEEK
    has_long = _has_long(known)
    behind = [
        w for w in windows
        if w[2] is not None and w[1] - w[3] < _threshold(known, w[0], w[4], has_long)
    ]
    if behind:
        return max(behind, key=lambda w: ((w[2] or 0.0) - w[1] * w[4], w[4]))
    week = next((w for w in windows if w[0] == "Week"), None)
    if week is not None:
        return week
    with_end = [w for w in windows if w[2] is not None]
    if with_end:
        return min(with_end, key=lambda w: (w[1] - w[3], w[4]))
    return min(windows, key=lambda w: w[1])
