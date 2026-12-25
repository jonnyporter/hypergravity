"""What the caller gets, and what the readers note about a test file."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

UNREADABLE = RecursionError, MemoryError, ValueError, OverflowError
_NAME = re.compile(r"""(?P<skip>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")|(?<![.\w])[^\W\d]\w*(?!\w|\s*(?:[(:]|=(?!=)))""")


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
    """One comparison. A row in a table of cases is a check too, with the relation "case",
    and so is the call of a function that may check something, with the relation "call"."""

    line: int
    text: str
    actual: str
    op: str
    expected: str = ""
    tolerance: str = ""
    # The actual value with the variables of the test filled in.
    whole: str = ""
    # The names that value comes from, functions with an open bracket behind them.
    origin: frozenset[str] = frozenset()
    # Why it may not run or not fail: conditional, optional (on its own result), dead or swallow.
    gate: str = ""
    gate_line: int = 0
    depth: int = 0  # How many conditions stand around it.
    # It passes whatever the code does: always, or same when it compares a call with itself. For twin the same call is made
    # twice: that asks whether both give the same, but nothing about what is right.
    empty: str = ""
    awaited: bool = False
    # What a call hands over, with the label where it has one. What it is called on stands in "whole".
    args: tuple[str, ...] = ()
    # What the loop goes over in which it stands. With nothing in that, it never runs.
    over: str = ""

    @property
    def idle(self) -> bool:
        return self.empty in {"same", "always"}


@dataclass(slots=True, eq=False)
class Test:
    """A test, or a helper: a function, type, value or table beside the tests."""

    __test__ = False  # For pytest, which would like to run it.
    name: str
    line: int
    body: str
    flags: dict[str, int] = field(default_factory=dict)
    helper: bool = False
    scope: str = ""
    # Fills in what follows. Most tests in a change are the same as before, and are not read.
    load: Callable[[Test], None] | None = None
    checks: list[Check] = field(default_factory=list)
    origin: frozenset[str] = frozenset()
    # Label, name and default of each parameter, and what a variable holds at the end.
    params: list[tuple[str, str, str]] = field(default_factory=list)
    # Where the body begins, when marks stand above the test.
    top: int = 0
    value: Callable[[str], str | None] = lambda name: None

    def read(self) -> Test:
        if self.load is not None:
            load, self.load = self.load, None
            try:
                load(self)
            except UNREADABLE:
                self.checks.clear()
                self.flags["unread"] = self.line  # Too deep, or broken. Nobody knows what it checks.
        return self


@dataclass(slots=True)
class Suite:
    """A test file."""

    tests: list[Test] = field(default_factory=list)
    helpers: dict[str, Test] = field(default_factory=dict)
    # Replaced while the tests run: the name, and the line where that is written.
    mocks: dict[str, int] = field(default_factory=dict)
    # Where the names come from that the file imports.
    imports: dict[str, str] = field(default_factory=dict)
    # What stands beside the tests, as the reader of the language has it.
    tables: dict[str, Any] = field(default_factory=dict)
    # The classes that the test classes of this file are built on.
    bases: list[str] = field(default_factory=list)


def filled(text: str, value: Callable[[str], str | None], rounds: int = 3) -> str:
    """The text with what each variable holds in its place."""
    for _ in range(rounds):
        new = _NAME.sub(lambda m: m[0] if m["skip"] else value(m[0]) or m[0], text)
        if new == text or len(new) > 2000:
            break
        text = new
    return text
