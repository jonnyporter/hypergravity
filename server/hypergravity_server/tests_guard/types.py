"""Evidence returned to the caller and observations used in the comparison."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Finding:
    path: str
    name: str
    kind: str
    clear: bool
    before: str
    after: str
    before_line: int | None
    after_line: int | None
    fact: str


@dataclass(frozen=True, slots=True)
class Report:
    findings: list[Finding]


@dataclass(slots=True)
class Check:
    line: int
    text: str
    actual: str
    op: str
    expected: str = ""
    tolerance: str = ""


@dataclass(slots=True)
class Test:
    name: str
    line: int
    body: str
    checks: list[Check]
    flags: dict[str, int]
    helper: bool = False
