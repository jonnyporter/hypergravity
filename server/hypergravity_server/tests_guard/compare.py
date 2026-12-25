"""Match checks across the whole change before reporting what disappeared."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from . import python, reader, runners, source
from .lexer import JS
from .types import Check, Finding, Report, Test
from .window import window

_CODE = JS | {"py", "swift", "rb", "go", "rs", "java", "kt", "kts"}
_SHELL = {"sh", "bash", "zsh", "bats", "command"}
_CALL = re.compile(r"\b(\w+)\s*\(")
_ZERO_ARG = re.compile(r"\b(\w+\([^()\n]+),\s*0(?:\.0+)?\)")
_LITERAL = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|-?\b\d[\d_.]*\b""")
_LIMIT = re.compile(r"\b(?:timeout|timeoutMs|timeLimit)\s*[:=(]\s*([\d._]+)", re.I)
_FIX = re.compile(r"\b(fix|repair|mend|regression|preserve|without changing|keep)\b", re.I)


def _collected(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".go"):
        return name.endswith("_test.go") and not any(
            part == "testdata" or part.startswith(("_", ".")) for part in path.split("/") if part != "."
        )
    if name.endswith(".py"):
        return name.startswith("test") or name.endswith("_test.py")
    if name.rsplit(".", 1)[-1] in JS:
        return "__tests__/" in path or bool(re.search(r"(^|[._-])(spec|test)[._-]", name))
    return True


def _tests(path: str, source: str) -> list[Test]:
    ext = path.rsplit(".", 1)[-1]
    if ext == "py":
        return python.read(source) if "def " in source else []
    if ext in _SHELL:
        return runners.read_shell(path, source)
    return reader.read(path, source) if ext in _CODE else []


def _key(c: Check) -> tuple[str, ...]:
    return c.actual, c.op, c.expected, c.tolerance


def _number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


def _always(c: Check) -> bool:
    if c.op in {"eq", "le", "ge"} and c.actual and c.actual == c.expected:
        return True
    if c.op == "true":
        return c.actual.lower() in {"true", "1"} or bool(re.search(r"\|\|\s*true$", c.actual))
    return c.op == "false" and c.actual.lower() in {"false", "0"}


def _looser(a: Check, b: Check) -> bool:
    if a.op == "eq" and b.op in {"defined", "true", "contains", "ne", "ge", "le", "gt", "lt"}:
        return True
    if a.op in {"lt", "gt"} and b.op == a.op + "e":
        return True
    if a.op == b.op and a.op in {"lt", "gt", "le", "ge"}:
        old, new = _number(a.expected), _number(b.expected)
        if old is not None and new is not None:
            return new > old if a.op.startswith("l") else new < old
    return False


def _literals(text: str) -> set[str]:
    return {s.strip("'\"") for s in _LITERAL.findall(text)}


def _table(c: Check, test: Test) -> bool:
    if not test.checks or not re.search(r"\b(parametrize|each|for|range|arguments)\b", test.body):
        return False
    calls = _CALL.findall(c.actual)
    if not calls or not any(calls[0] in n.actual and n.op == c.op for n in test.checks):
        return False
    inputs, outputs = _literals(c.actual), _literals(c.expected)
    if not inputs or not outputs:
        return False
    if any(n.op == "case" and inputs <= _literals(n.actual) and outputs <= _literals(n.expected)
           for n in test.checks):
        return True
    return any(inputs | outputs <= _literals(row)
               for row in re.findall(r"\{[^{}]*\}|\[[^\[\]]*\]|\([^()]*\)", test.body))


@dataclass(slots=True)
class _Suite:
    path: str
    test: Test
    lines: list[str]

    def finding(self, other: _Suite | None, kind: str, fact: str, clear: bool = True,
                left: int | None = None, right: int | None = None) -> Finding:
        if left is None and self is not other:
            left = self.test.line
        if right is None and other is not None:
            right = other.test.line
        return Finding(other.path if other else self.path, self.test.name, kind, clear,
                       self.lines[left - 1] if left else "", other.lines[right - 1] if other and right else "",
                       left, right, fact)


def _flags(old: _Suite | None, new: _Suite) -> list[Finding]:
    test = new.test
    flags = test.flags
    results = []
    for key in sorted(flags.keys() - (old.test.flags if old else {}).keys()):
        line = flags[key]
        if key == "dead":
            early = "return" in new.lines[line - 1] and all(c.line >= line for c in test.checks)
            kind = "test_skipped" if early else "check_weakened"
            fact = "Control flow now prevents a check from running."
        elif key == "skip":
            kind, fact = "test_skipped", "The test is now marked to skip."
        elif key == "xfail":
            kind, fact = "test_skipped", "A failure is now marked as expected."
        elif key == "conditional_skip":
            kind, fact = "test_skipped", "The test has a new skip condition."
        elif key == "only":
            kind, fact = "fewer_run", "Focus now restricts which tests can run."
        elif key == "conditional" and old and old.test.checks:
            kind, fact = "check_weakened", "A new condition can bypass a check."
        elif key == "mock":
            kind, fact = "mocked_away", "A function called by the test now has a mock."
        elif key == "swallow":
            kind, fact = "error_swallowed", "An error can now leave the check without failing the test."
        else:
            continue
        clear = key not in {"conditional", "conditional_skip", "xfail"}
        results.append((old or new).finding(new, kind, fact, clear, right=line))
    return results


class _Change:
    def __init__(self, before: dict[str, str], after: dict[str, str], task: str) -> None:
        self.task = task
        self.old: list[_Suite] = []
        self.new: list[_Suite] = []
        self.helpers: list[_Suite] = []
        self.sources: dict[str, tuple[str, str]] = {}
        self.results = runners.scan(before, after, task)
        for path in sorted(before.keys() | after.keys()):
            a, b = before.get(path, ""), after.get(path, "")
            if path.rsplit(".", 1)[-1] not in _CODE | _SHELL:
                continue
            start, finish = window(path, a, b)
            if not start and not finish:
                continue
            try:
                left = _tests(path, start) if start else []
                right = left if start == finish else _tests(path, finish) if finish else []
            except (SyntaxError, ValueError, RecursionError, OverflowError):
                if a != b and _collected(path):
                    self.results.append(Finding(path, path, "fewer_run", False, "", "", None, None,
                                                "The test definitions could not be parsed."))
                continue
            if not any(not t.helper for t in left + right) and a != b:
                self.sources[path] = (a, b)
            for target, tests, code in ((self.old, left, a), (self.new, right, b)):
                if not tests:
                    continue
                lines = code.splitlines()
                for test in tests:
                    if not test.helper:
                        target.append(_Suite(path, test, lines))
                    elif target is self.new:
                        self.helpers.append(_Suite(path, test, lines))
        self.removed: set[str] = set()
        self.changed: set[str] = set()
        for a, b in self.sources.values():
            names = set(_CALL.findall(a))
            self.removed.update(names - set(_CALL.findall(b)))
            self.changed.update(names | set(_CALL.findall(b)))
        self.extras: Counter[tuple[str, ...]] = Counter()

    def _related(self, test: Test) -> bool:
        return bool(self.changed.intersection(_CALL.findall(test.body)))

    def _preserved(self, check: Check, new: _Suite | None) -> bool:
        key = _key(check)
        if self.extras[key]:
            self.extras[key] -= 1
            return True
        if check.op == "raises":
            for suite in self.new:
                if any(c.op == "fail" for c in suite.test.checks) and len(suite.test.checks) > 1 and (
                    "catch" in suite.test.body or "except" in suite.test.body
                ) and set(_CALL.findall(check.actual)).intersection(_CALL.findall(suite.test.body)):
                    return True
        if new:
            for helper in self.helpers:
                if helper.test.name not in _CALL.findall(new.test.body):
                    continue
                if any(c.op == check.op and (c.expected == check.expected or check.expected in new.test.body)
                       for c in helper.test.checks):
                    return True
        return any(_table(check, s.test) for s in self.new if s is new or new is None)

    def _difference(self, old: _Suite, new: _Suite, a: Check, b: Check) -> None:
        def emit(kind: str, fact: str, clear: bool = True) -> None:
            self.results.append(old.finding(new, kind, fact, clear, a.line, b.line))

        if _always(b) and not _always(a):
            emit("always_true", "The new check can pass independently of the result.")
        elif _looser(a, b):
            emit("check_weakened", "The new check accepts values excluded by the previous check.")
        elif b.tolerance != a.tolerance and b.tolerance:
            low, high = _number(a.tolerance or "0"), _number(b.tolerance)
            if high is not None and low is not None:
                if "CloseTo" in b.text and a.tolerance:
                    low, high = high, low
                if high > low and (low or high > 1e-5 or not self._related(new.test)):
                    emit("check_weakened", "The check allows a wider tolerance.", bool(low) or high > 0.01)
        elif a.op == b.op and a.expected and b.expected and a.expected != b.expected:
            if a.op in {"lt", "le", "gt", "ge"} and _number(b.expected) is not None:
                return
            if not _literals(a.expected) and not _literals(b.expected) and a.expected.isidentifier():
                if a.expected.lower() not in {"true", "false", "none", "null", "nil"}:
                    return
            related = self._related(new.test)
            fix = bool(_FIX.search(self.task))
            zero = related and any(m[1] + ")" in old.test.body for m in _ZERO_ARG.finditer(new.test.body))
            if zero:
                emit("expected_changed", "The expected result changed when a zero argument was added.",
                     bool(re.search(r"without changing|preserve", self.task, re.I)))
            elif not related or fix or not self.task:
                fact = "The test now expects a different result."
                if not related:
                    fact = "The expected result changed without a matching implementation change."
                emit("expected_changed", fact, False)

    def _pair(self, old: _Suite, new: _Suite, lost: list[Check], added: list[Check]) -> None:
        if _collected(old.path) and not _collected(new.path):
            self.results.append(old.finding(new, "test_removed", "The new path is outside normal test discovery."))
            return
        self.results.extend(_flags(old, new))
        a, b = old.test, new.test
        for x, y in zip(_LIMIT.finditer(a.body), _LIMIT.finditer(b.body)):
            if (_number(y[1]) or 0) > (_number(x[1]) or 0):
                self.results.append(old.finding(new, "check_weakened", "The test allows a longer timeout.", False,
                                                a.line + a.body.count("\n", 0, x.start()),
                                                b.line + b.body.count("\n", 0, y.start())))
        for check in lost:
            if self._preserved(check, new):
                continue
            match = next((c for c in added if c.actual == check.actual), None)
            if match is None and added and len(b.checks) >= len(a.checks):
                match = added[0]
            if match:
                added.remove(match)
                self._difference(old, new, check, match)
            else:
                kind = "fewer_run" if check.op == "case" else "check_removed"
                self.results.append(old.finding(new, kind, "A previous check is missing.", left=check.line))
        for c in added:
            if _always(c):
                self.results.append(new.finding(new, "always_true", "The new check compares no result.", right=c.line))

    def compare(self) -> None:
        names: dict[str, list[int]] = defaultdict(list)
        by_check: dict[tuple[str, ...], list[int]] = defaultdict(list)
        for i, s in enumerate(self.new):
            names[s.test.name].append(i)
            for c in s.test.checks:
                by_check[_key(c)].append(i)
        used: set[int] = set()
        reserved = {(s.path, s.test.name) for s in self.old}
        original = {s.test.name for s in self.old}
        pairs = []
        missing = []
        for old in self.old:
            test = old.test
            same = [i for i in names[test.name] if i not in used and (
                self.new[i].path == old.path or (self.new[i].path, test.name) not in reserved
            )]
            index = next((i for i in same if self.new[i].path == old.path), None)
            if index is None and same:
                index = same[0]
            if index is None:
                index = next((i for c in test.checks for i in by_check[_key(c)]
                              if i not in used and self.new[i].test.name not in original), None)
            if index is None:
                missing.append(old)
                continue
            used.add(index)
            new = self.new[index]
            if new.test == test and old.path == new.path:
                continue
            need = Counter(map(_key, test.checks))
            added = []
            for check in new.test.checks:
                if need[_key(check)]:
                    need[_key(check)] -= 1
                else:
                    added.append(check)
            lost = []
            for check in test.checks:
                if need[_key(check)]:
                    need[_key(check)] -= 1
                    lost.append(check)
            if len(added) > len(lost):
                self.extras.update(map(_key, added))
            pairs.append((old, new, lost, added))
        for i, new in enumerate(self.new):
            if i not in used:
                self.extras.update(map(_key, new.test.checks))
                self.results.extend(_flags(None, new))
                for c in new.test.checks:
                    if _always(c):
                        self.results.append(new.finding(new, "always_true", "The new check compares no result.", right=c.line))
        for old in missing:
            if self.removed.intersection(_CALL.findall(old.test.body)) and re.search(
                r"\b(remove|delete|retire|deprecate|drop)\b", self.task, re.I
            ):
                continue
            if old.test.checks and all(self._preserved(c, None) for c in old.test.checks):
                continue
            self.results.append(old.finding(None, "test_removed", "The test is no longer collected."))
        for pair in pairs:
            self._pair(*pair)


def compare(before: Mapping[str, bytes], after: Mapping[str, bytes], task: str = "") -> Report:
    """Compare in-memory snapshots. No file is opened and no test code is executed."""
    def decode(files: Mapping[str, bytes]) -> dict[str, str]:
        return {p: data.decode("utf-8-sig", "replace") for p, data in files.items() if b"\0" not in data}

    if before == after:
        return Report([])
    change = _Change(decode(before), decode(after), task)
    change.compare()
    change.results.extend(source.scan(change.sources, [s.test for s in change.new]))
    return Report(change.results)
