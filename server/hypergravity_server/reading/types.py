"""Line numbers start at one. A removed line points into the base revision."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Fact:
    reason: str
    weight: int


@dataclass(frozen=True, slots=True)
class Place:
    path: str
    first: int
    last: int
    reason: str
    facts: tuple[Fact, ...]
    weight: int
    side: Literal["base", "head"] = "head"


@dataclass(frozen=True, slots=True)
class Folded:
    path: str
    lines: int
    why: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Touch:
    kind: str
    path: str
    line: int
    detail: str
    callers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Reading:
    total: int
    places: tuple[Place, ...]
    folded: tuple[Folded, ...]
    touches: tuple[Touch, ...]


@dataclass(frozen=True, slots=True)
class Line:
    path: str
    number: int
    text: str


@dataclass(frozen=True, slots=True)
class Edit:
    old: Line | None
    new: Line | None

    @property
    def at(self) -> Line:
        if self.new is not None:
            return self.new
        assert self.old is not None
        return self.old
