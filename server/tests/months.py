"""A month in the life of somebody who works with agents, to try an adviser on.

What really happens is drawn before the month starts and is the same for every adviser. An adviser only sees what the
app would see: percentages that are read now and then, late and rounded, and that a limit was reached. The size of a
piece is guessed from the request and is wrong for every fourth one.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from random import Random
from typing import Any, Protocol

from hypergravity_server.pacing import Advice, Piece

MINUTE, HOUR, DAY, WEEK = 60, 3600, 86400, 7 * 86400
MONTH = 28 * DAY
SIZES = ("small", "medium", "large")


@dataclass(frozen=True, slots=True)
class Guess(Piece):
    size: str = "small"


class Adviser(Protocol):
    def saw(self, plan: str, limits: Sequence[Mapping[str, Any]], at: float) -> None: ...

    def said_no(self, plan: str, until: float | None, at: float) -> None: ...

    def advise(self, piece: Piece, plans: Sequence[str], local: Sequence[str], now: float) -> Advice: ...


# Who there is


@dataclass(frozen=True)
class Worker:
    name: str
    # How many pieces of each size it does well at the first try.
    good: tuple[float, float, float]
    # Minutes for one unit of work. A small piece is about one unit, a medium one 4 and a large one 12.
    pace: float
    # Units in five hours and in a week. `None` for a model on the Mac.
    plan: tuple[float, float] | None = None
    # When the week starts over, counted from Monday 0:00.
    turn: float = 0


@dataclass(frozen=True)
class Life:
    name: str
    workers: tuple[Worker, ...]
    # Pieces for each day of the week, from Monday on, and the hours in which they come.
    days: tuple[float, ...]
    hours: tuple[float, float]
    sizes: tuple[float, float, float]
    waits: float = 0.7
    # Units a week that are used outside of the app, in how many sittings.
    outside: tuple[float, int] = (0, 0)
    # How much more there is to do in each week.
    weeks: tuple[float, ...] = (1, 1, 1, 1)
    # How often the person doesn't follow the advice.
    stubborn: float = 0.06


def strong(name: str, five: float, week: float, turn: float = 0, good: tuple[float, float, float] = (0.98, 0.93, 0.85)) -> Worker:
    return Worker(name, good, 1.5, (five, week), turn)


def mac(*good: float, pace: float = 5) -> Worker:
    return Worker("mac", (good or (0.9, 0.6, 0.2)), pace)  # type: ignore[arg-type]


LIVES = (
    # Everything at once uses the plan up on Thursday.
    Life("office", (strong("a", 50, 200), mac()), (14, 14, 14, 14, 14, 0, 0), (9, 18), (0.6, 0.28, 0.12)),
    # Much of the work is on Sunday night, just before the week starts over.
    Life("sunday night", (strong("a", 50, 185, 9 * HOUR), mac()), (6, 6, 8, 8, 4, 6, 24), (18, 26), (0.55, 0.3, 0.15)),
    # Quiet weeks, and one with a deadline.
    Life("deadline", (strong("a", 60, 200, 2.6 * DAY), mac()), (9, 9, 9, 9, 9, 2, 0), (10, 19), (0.55, 0.28, 0.17), weeks=(0.6, 0.7, 3, 1)),
    # The same plan is used in a terminal and on the phone.
    Life("terminal", (strong("a", 60, 260, 1.4 * DAY), mac()), (12, 12, 12, 12, 12, 3, 3), (9, 20), (0.55, 0.3, 0.15), outside=(80, 6)),
    Life("two plans", (strong("a", 60, 190), strong("b", 30, 100, 3.4 * DAY, (0.96, 0.88, 0.72)), mac()), (18, 18, 18, 18, 18, 4, 4),
         (8, 20), (0.5, 0.3, 0.2)),
    # A few large pieces fill five hours, and the model on the Mac is small and slow.
    Life("small plan", (strong("a", 22, 95, 5 * DAY), mac(0.8, 0.4, 0.08, pace=8)), (7, 7, 7, 7, 7, 5, 5), (15, 23), (0.6, 0.25, 0.15)),
    Life("no model", (strong("a", 45, 170, 0.5 * DAY),), (11, 11, 11, 11, 11, 0, 0), (9, 17), (0.55, 0.3, 0.15), waits=0.5),
    # More than is ever needed. Every bit of saving only makes things worse.
    Life("large plan", (strong("a", 200, 1500), mac()), (15, 15, 15, 15, 15, 5, 5), (8, 20), (0.5, 0.3, 0.2)),
)  # fmt: skip


def somebody(seed: int) -> Life:
    """A person nobody has thought of."""
    rng = Random(f"somebody {seed}")
    days = tuple(rng.choice([0, 0.3, 1, 1, 1.5, 3]) * (0.4 if day > 4 else 1) for day in range(7))
    mean = rng.uniform(4, 22)
    days = tuple(mean * 7 * day / (sum(days) or 1) for day in days)
    small, large = rng.uniform(0.35, 0.75), rng.uniform(0.05, 0.25)
    units = sum(days) * (small + 4 * (1 - small - large) + 12 * large)
    workers = []
    for name in "ab"[: rng.choice([1, 1, 2])]:
        week = units * rng.choice([0.5, 0.7, 0.7, 1, 1.4, 4]) * rng.uniform(0.8, 1.25)
        good = rng.uniform(0.8, 1)
        workers.append(strong(name, week * rng.uniform(0.15, 0.4), week, rng.uniform(0, WEEK), (0.98 * good**0.2, 0.94 * good, 0.86 * good**1.5)))
    if rng.random() < 0.85:
        good = rng.uniform(0, 1)
        workers.append(mac(0.75 + 0.2 * good, 0.3 + 0.5 * good, 0.05 + 0.4 * good, pace=rng.uniform(3, 9)))
    begin = rng.uniform(6, 20)
    return Life(f"somebody {seed}", tuple(workers), days, (begin, begin + rng.uniform(4, 11)), (small, 1 - small - large, large),
                rng.uniform(0.3, 0.95), (units * rng.choice([0, 0, 0.2, 0.5]), rng.randint(2, 12)),
                tuple(rng.choice([0.5, 1, 1, 2]) for _ in range(4)), rng.choice([0, 0.05, 0.2]))  # fmt: skip


# What happens


@dataclass(frozen=True)
class Task:
    size: str
    # Somebody sits there and waits for it now. Otherwise it can also be done tonight.
    is_urgent: bool
    at: float
    units: float
    worth: float
    # Until when it is of use if nobody waits for it.
    until: float
    # How many tries each worker needs.
    tries: dict[str, int]
    is_stubborn: bool


@dataclass(frozen=True)
class Quirks:
    """What the company behind a plan does without asking."""

    # Everything starts over at once.
    gift: float | None
    # The week starts over at another time from then on.
    moved: tuple[float, float] | None


@dataclass(frozen=True)
class Month:
    life: Life
    tasks: tuple[Task, ...]
    outside: dict[str, tuple[tuple[float, float], ...]]
    quirks: dict[str, Quirks]
    seed: int


UNITS = {"small": 1.0, "medium": 4.0, "large": 12.0}
WORTH = {"small": 1.0, "medium": 3.0, "large": 10.0}
# What it costs a person to look at something that is not good and to ask again.
AGAIN = 0.25
# What a minute costs of somebody who waits. After half an hour they do something else.
WAIT = 0.02
PATIENCE = 30
# What comes late is worth less, and after so many days nobody needs it any more.
LATE = 7 * DAY


def month(life: Life, seed: int) -> Month:
    rng = Random(f"{life.name} {seed}")
    tasks = []
    for day in range(MONTH // DAY):
        mean = life.days[day % 7] * life.weeks[day // 7]
        for _ in range(max(0, round(rng.gauss(mean, mean**0.5)))):
            at = day * DAY + rng.uniform(*life.hours) * HOUR
            size = rng.choices(SIZES, life.sizes)[0]
            units = UNITS[size] * math.exp(rng.gauss(0, 0.45))
            guess = size if rng.random() < 0.75 else SIZES[min(2, max(0, SIZES.index(size) + rng.choice([-1, 1])))]
            kind = rng.choice(["fix", "feature", "test"])
            hard = rng.random()
            tries = {}
            for worker in life.workers:
                chance = worker.good[SIZES.index(size)] - (0.1 if kind == "feature" else 0)
                is_good = hard + rng.gauss(0, 0.05) < chance
                tries[worker.name] = 1 if is_good else 2 if rng.random() < chance else 9
            tasks.append(Task(guess, rng.random() < life.waits, at, units, WORTH[size], at + rng.uniform(8, 40) * HOUR, tries, rng.random() < life.stubborn))
    outside, quirks = {}, {}
    for worker in life.workers:
        if not worker.plan:
            continue
        uses = []
        amount, sittings = life.outside
        for week in range(4):
            for _ in range(sittings):
                begin = week * WEEK + rng.randrange(7) * DAY + rng.uniform(*life.hours) * HOUR
                uses += [(begin + i * 10 * MINUTE, amount / sittings / 6 * rng.uniform(0.3, 1.7)) for i in range(6)]
        outside[worker.name] = tuple(sorted(uses))
        quirks[worker.name] = Quirks(rng.uniform(2, 26) * DAY if rng.random() < 0.3 else None,
                                     (rng.uniform(3, 20) * DAY, rng.uniform(-12, 12) * HOUR) if rng.random() < 0.3 else None)  # fmt: skip
    return Month(life, tuple(sorted(tasks, key=lambda task: task.at)), outside, quirks, seed)


class Plan:
    """What the company counts."""

    def __init__(self, worker: Worker, outside: tuple[tuple[float, float], ...], quirks: Quirks) -> None:
        assert worker.plan
        self.most = {"5 hours": worker.plan[0], "Week": worker.plan[1]}
        self.used = {"5 hours": 0.0, "Week": 0.0}
        self.resets: dict[str, float | None] = {"5 hours": None, "Week": worker.turn or WEEK}
        self._outside = list(outside)
        self._quirks = quirks
        self.lost = 0.0
        self.given = 0.0

    def _over(self, name: str, at: float) -> None:
        if name == "Week":
            self.lost += max(0.0, self.most[name] - self.used[name])
            self.given += self.most[name]
        self.used[name] = 0
        self.resets[name] = at + WEEK if name == "Week" else None

    def until(self, now: float) -> None:
        """Everything that happened up to now, in order."""
        while True:
            events: list[tuple[float, str]] = [(at, name) for name, at in self.resets.items() if at is not None]
            if self._outside:
                events.append((self._outside[0][0], "outside"))
            if self._quirks.gift is not None:
                events.append((self._quirks.gift, "gift"))
            if self._quirks.moved:
                events.append((self._quirks.moved[0], "moved"))
            at, what = min(events)
            if at > now:
                return
            if what == "outside":
                self.spend(at, self._outside.pop(0)[1])
            elif what == "gift":
                self._quirks = replace(self._quirks, gift=None)
                for name in self.used:
                    self._over(name, at)
            elif what == "moved" and self._quirks.moved:
                week = self.resets["Week"] or at
                self.resets["Week"] = max(at + HOUR, week + self._quirks.moved[1])
                self._quirks = replace(self._quirks, moved=None)
            else:
                self._over(what, at)

    def left(self) -> float:
        return max(0.0, min(self.most[name] - self.used[name] for name in self.most))

    def back(self) -> float | None:
        """When it can be used again."""
        return max((at for name, at in self.resets.items() if at and self.used[name] >= self.most[name]), default=None)

    def spend(self, at: float, units: float) -> None:
        # Five hours begin with the first use.
        if self.resets["5 hours"] is None:
            self.resets["5 hours"] = at + 5 * HOUR
        for name in self.used:
            self.used[name] = min(self.most[name], self.used[name] + units)

    def reading(self, behind: float) -> list[dict[str, Any]]:
        """Whole percents, and sometimes the last piece is not counted yet."""
        return [{"name": name, "used": round(max(0.0, used - behind) / self.most[name], 2), "resets_at": self.resets[name]}
                for name, used in self.used.items()]  # fmt: skip


@dataclass
class Score:
    value: float = 0
    # The worth of hard work, and how much of it a strong agent did.
    hard: float = 0
    hard_by_strong: float = 0
    # Days on which something hard came and nobody strong was left.
    empty_days: set[int] = field(default_factory=set)
    waited: float = 0
    # Advice for the same sort of piece that went from one to another and back within five hours.
    flips: int = 0
    lost: float = 0
    given: float = 0


def play(month: Month, adviser: Adviser) -> Score:
    life = month.life
    workers = {worker.name: worker for worker in life.workers}
    plans = {name: Plan(worker, month.outside[name], month.quirks[name]) for name, worker in workers.items() if worker.plan}
    local = [name for name in workers if name not in plans]
    rng = Random(month.seed)
    score = Score()
    late: list[tuple[float, str, list[dict[str, Any]], float]] = []
    told: dict[str, list[tuple[float, str | None]]] = defaultdict(list)
    # The model on the Mac does one piece after the other.
    free = 0.0
    # When, a number that keeps the order, the task, who tried it, the units still to do, how often it was put off.
    # Of those that wait for the same time, the newest goes first.
    todo: list[tuple[float, int, Task, tuple[str, ...], float, int]] = []

    def do_later(*entry: Any) -> None:
        todo.append(entry)  # type: ignore[arg-type]
        todo.sort(key=lambda entry: (-entry[0], entry[1]))

    def look(name: str, now: float, chance: float) -> None:
        if rng.random() > chance:
            return
        reading = plans[name].reading(rng.uniform(0, 2) if rng.random() < 0.2 else 0)
        if rng.random() < 0.15:
            late.append((now + rng.uniform(0.2, 2) * HOUR, name, reading, now))
        else:
            adviser.saw(name, reading, now)

    for number, task in enumerate(month.tasks):
        todo.append((task.at, number, task, (), task.units, 0))
    todo.reverse()
    while todo:
        now, number, task, tried, units, delays = todo.pop()
        if now > MONTH + 2 * DAY or now > task.until + LATE:
            continue
        for plan in plans.values():
            plan.until(now)
        for entry in [entry for entry in late if entry[0] <= now]:
            late.remove(entry)
            adviser.saw(entry[1], entry[2], entry[3])
        for name in plans:
            look(name, now, 0.35)
        best = max(plans, key=lambda name: workers[name].good[2], default=None)
        choice = best if task.is_stubborn and best and not tried and plans[best].left() > 0 else None
        advice = adviser.advise(Guess(task.size == "large", choice, tried, task.size), list(plans), local, now)
        if choice is None and not tried:
            before = told[task.size]
            before.append((now, advice.worker))
            if len(before) > 2 and before[-3][1] == before[-1][1] != before[-2][1] and now - before[-3][0] < 5 * HOUR:
                score.flips += 1
        if task.worth == WORTH["large"] and not tried and not delays:
            score.hard += task.worth
            if plans and all(plan.left() < min(task.units, 0.5 * min(plan.most.values())) for plan in plans.values()):
                score.empty_days.add(int(now // DAY))
        # What is used up says no, then it is the turn of the next one. Nobody asks a model on the Mac again for
        # something that it could not do.
        order = [choice] if choice else [name for name in (advice.worker, *advice.others) if name] if advice.worker else []
        able = [name for name in order if (plans[name].left() > 0 if name in plans else name not in tried)]
        if not able:
            resets = [at for plan in plans.values() for name, at in plan.resets.items() if at and plan.used[name] >= plan.most[name]]
            again = advice.until if advice.worker is None and advice.until else min(resets, default=now + HOUR)
            again = max(again, now + 10 * MINUTE)
            if task.is_urgent and not delays:
                score.waited += min(PATIENCE, (again - now) / MINUTE)
            if delays < 60:
                do_later(again, number, task, tried, units, delays + 1)
            continue
        name = able[0]
        worker, plan = workers[name], plans.get(name)
        done = units if plan is None else min(units, plan.left())
        end = (now if plan else max(now, free)) + done * worker.pace * MINUTE
        if plan:
            look(name, now, 0.6)
            plan.spend(now, done)
        else:
            free = end
        if task.is_urgent and not delays:
            score.waited += min(PATIENCE, (end - now) / MINUTE)
        if done < units:
            # Half of what was done is of use to whoever goes on.
            # Most of the time the message says until when.
            adviser.said_no(name, plan.back() if plan and rng.random() < 0.8 else None, now)
            do_later(end, number, task, tried, units - done / 2, delays)
            continue
        if plan:
            look(name, end, 0.8)
        if tried.count(name) + 1 >= task.tries[name]:
            in_time = 1.0 if end <= task.until else max(0.0, 1 - (end - task.until) / LATE)
            score.value += task.worth * in_time - AGAIN * task.worth * len(tried)
            if task.worth == WORTH["large"] and plan:
                score.hard_by_strong += task.worth
        elif len(tried) < 2:
            do_later(end, number, task, (*tried, name), units, delays)
        else:
            score.value -= AGAIN * task.worth * 3
    for plan in plans.values():
        plan.until(MONTH)
        score.lost += plan.lost
        score.given += plan.given
    score.value -= WAIT * score.waited
    return score


# How people do it without any advice


class Habit:
    """`first`: the best one until it is used up. `turn`: each in turn. `sizes`: only small pieces for the Mac."""

    def __init__(self, how: str) -> None:
        self.how, self.count = how, 0

    def saw(self, plan: str, limits: Sequence[Mapping[str, Any]], at: float) -> None: ...

    def said_no(self, plan: str, until: float | None, at: float) -> None: ...

    def advise(self, piece: Piece, plans: Sequence[str], local: Sequence[str], now: float) -> Advice:
        names = [*plans, *local]
        if self.how == "turn":
            self.count += 1
            names = names[self.count % len(names) :] + names[: self.count % len(names)]
        elif self.how == "sizes" and isinstance(piece, Guess) and piece.size == "small" and not piece.tried:
            names = [*local, *plans]
        if piece.tried:
            names = [name for name in names if name in plans or name not in piece.tried]
            names.sort(key=lambda name: (name in local, piece.tried.count(name)))
        return Advice(names[0] if names else None, tuple(names[1:]), "nothing")


HABITS: dict[str, Callable[[], Adviser]] = {how: lambda how=how: Habit(how) for how in ("first", "turn", "sizes")}  # type: ignore[misc]
