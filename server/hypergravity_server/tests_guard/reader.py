"""Read named tests without interpreting or running a project's code."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from .assertions import Values, bind, checks, origin
from .lexer import JS, Tokens
from .types import Check, Suite, Test

_FUNCTION = {"go": "func", "swift": "func", "rs": "fn", "java": "void", "kt": "fun", "kts": "fun"}
_TYPES = {"class", "struct", "enum", "actor", "extension", "object", "impl"}
_SUITES = {"describe", "suite", "context", "xdescribe", "fdescribe"}
_TESTS = {"test", "it", "specify", "xtest", "xit", "fit", "ftest", "example", "scenario"}
_LOUD = {"throw", "raise", "fail", "XCTFail", "record", "Fatal", "Fatalf", "Error", "Errorf", "panic", "fatalError", "reject"}
# What runs inside these can fail without failing the test.
_QUIET = {"withKnownIssue", "XCTExpectFailure", "Task", "async", "detached", "setTimeout", "setImmediate"}
_HEAD = {"Test", "Suite", "each", "available", "MainActor"}
# These take only some of the cases.
_PART = {"slice", "filter", "prefix", "suffix", "dropFirst", "dropLast"}


@dataclass
class _Block:
    name: str
    start: int
    first: int
    stop: int
    flags: dict[str, int] = field(default_factory=dict)
    helper: bool = False
    suite: bool = False

    def params(self, t: Tokens) -> list[tuple[str, str, str]]:
        """The label, the name and the default of each parameter."""
        left = next((i for i in range(self.start, self.first) if t.words[i] == "(" and i in t.pair and (
            t.at(i - 1) not in _HEAD and not (t.at(i - 2) in {"@", "#"} or t.at(i - 2) == "."))), -1)
        found = []
        for a, b in t.args(left + 1, t.pair.get(left, left)):
            names = [w for w in t.words[a:next((i for i in t.top(a, b) if t.words[i] in {":", "="}), b)] if w.isidentifier()]
            if t.language == "java":
                names = names[-1:]
            elif t.language == "go":
                names = names[:1]
            if names:
                given = next((i + 1 for i in t.top(a, b) if t.words[i] == "="), b)
                found.append((names[0], names[-1], t.text(given, b)))
        return found


def _header(t: Tokens, i: int) -> int:
    """Walk back over attributes and modifiers, including their argument lists."""
    start = i
    near = t.lines[i]
    while i:
        i -= 1
        if t.words[i] in {")", "]"} and i in t.pair:
            i = t.pair[i]
            near = min(near, t.lines[i])
        elif t.words[i] in {";", "{", "}", "=", "import"}:
            break
        elif t.lines[i] < near - 1:
            break
        elif t.words[i] in {"@", "#", "private", "fileprivate", "static"}:
            start = i
            near = t.lines[i]
    return start


def _functions(t: Tokens) -> Iterator[_Block]:
    lang = t.language
    keywords = _TYPES | {_FUNCTION[lang]}
    types: list[tuple[int, bool]] = []  # Where each type ends, and whether XCTest looks into it.
    for i, word in enumerate(t.words):
        made = word == "init" and lang == "swift" and t.at(i + 1) in {"(", "?", "<"}
        if word not in keywords and not made or t.at(i - 1) == ".":
            continue
        suite = word in _TYPES
        name = t.at(i + 1).strip("`") if not made else word
        if not made and (not name or not (name[0].isalpha() or name[0] == "_") or not suite and t.at(i + 2) not in {"(", "<"}):
            continue
        start = _header(t, i)
        header = t.words[start:i]
        left = next((j for j in t.top(i + 2 - made, len(t.words)) if t.words[j] in {"{", "}", ";", "="}), -1)
        if lang in {"kt", "kts"} and t.at(left) == "=":
            stop = t.end_of_line(left + 1, len(t.words))
        elif t.at(left) == "{" and left in t.pair:
            stop = t.pair[left]
        else:
            continue
        while types and types[-1][0] <= i:
            types.pop()
        if suite:
            # A type with a placeholder is never made, and what is private in an extension is not found.
            types.append((stop, not {"private", "fileprivate"} & set(header) if word == "extension" else t.at(i + 2) != "<" and any(
                w not in {":", "Sendable", "{"} for w in t.words[i + 2:left])))
        if lang == "go":
            test = bool(re.match(r"Test(?![a-z])", name))
        elif lang == "rs":
            test = any(w in {"test", "rstest"} and header[k - 1] in {"[", "::"} for k, w in enumerate(header))
        elif lang == "swift":
            test = "Test" in header or name.startswith("test") and t.at(i + 3) == ")" and (
                not types or types[-1][1]) and not {"private", "fileprivate", "static"} & set(header) and "->" not in t.text(i + 3, left)
        else:
            test = bool({"Test", "ParameterizedTest", "RepeatedTest", "TestFactory"} & set(header))
            test |= name.startswith("test") and "TestCase" in t.words
        block = _Block(name, start, left + 1, stop, helper=not test, suite=suite)
        for n in range(start, i):
            if t.words[n] in {"Ignore", "ignore", "Disabled", "disabled"}:
                conditional = t.at(n + 2) == "if" and t.at(n + 4) != "true"
                block.flags["conditional_skip" if conditional else "skip"] = t.line(n)
            elif t.words[n:n + 3] == ["enabled", "(", "if"]:
                block.flags["skip" if t.at(n + 4) == "false" else "conditional_skip"] = t.line(n)
        yield block


def _methods(t: Tokens, left: int) -> Iterator[_Block]:
    stop = t.pair[left]
    for i in t.top(left + 1, stop):
        if t.at(i + 1) == "(" and i + 1 in t.pair and t.words[i].isidentifier():
            body = next((j for j in t.top(t.pair[i + 1] + 1, stop) if t.words[j] in {"{", ";", "="}), -1)
            if t.at(body) == "{" and body in t.pair:
                yield _Block(t.words[i], i, body + 1, t.pair[body], helper=True)


def _scripts(t: Tokens) -> Iterator[_Block]:
    ruby = t.language == "rb"
    for i, word in enumerate(t.words):
        if word == "def" and ruby and i in t.pair:
            name = t.at(i + 1)
            yield _Block(name, i, i + 2, t.pair[i], helper=not name.startswith("test"))
            continue
        if word in {"function", "class"} and t.at(i + 1).isidentifier():
            left = next((j for j in t.top(i + 2, len(t.words)) if t.words[j] == "{"), -1)
            if left in t.pair:
                yield _Block(t.words[i + 1], i, left + 1, t.pair[left], helper=True, suite=word == "class")
                if word == "class":
                    yield from _methods(t, left)
            continue
        if word in {"beforeEach", "beforeAll"} and t.at(i + 1) == "(" and i + 1 in t.pair:
            yield _Block(word, i, i + 2, t.pair[i + 1], helper=True)
            continue
        if word == "extend" and t.at(i - 2) == "expect" and t.at(i + 2) == "{" and i + 2 in t.pair:
            for a, b in t.args(i + 3, t.pair[i + 2]):
                a += t.at(a) == "async"
                yield _Block(t.at(a).lower(), a, a + 1, b, {"matcher": t.line(a)}, helper=True)
            continue
        if word not in _TESTS and word not in _SUITES:
            continue
        if t.at(i - 1) == "." and (t.at(i - 2) != "test" or word != "describe"):
            continue
        j = i + 1
        mods: set[str] = set()
        while t.at(j) == ".":
            mods.add(t.at(j + 1))
            j += 2
            if t.at(j - 1) == "each" and t.at(j) == "<":  # The types of the rows.
                j = next((k + 1 for k in range(j, j + 60) if t.at(k) == ">" and t.at(k + 1) == "("), j)
            if t.at(j - 1) in {"each", "skipIf", "runIf", "for", ">"} and j in t.pair:
                if t.at(j - 1) in {"skipIf", "runIf"}:
                    known = {("skipIf", "true"): "skip", ("runIf", "false"): "skip", ("skipIf", "false"): "", ("runIf", "true"): ""}
                    mods.add(known.get((t.at(j - 1), t.at(j + 1)), "conditional_skip"))
                j = t.pair[j] + 1
            elif t.at(j - 1) == "each" and t.at(j)[:1] == "`":
                j += 1
        suite = word in _SUITES or "describe" in mods
        if ruby:
            first = j + (t.at(j) == "(")
            left = next((k for k in range(first + 1, t.end_of_line(first, len(t.words)))
                         if t.at(k) in {"do", "{"}), -1)
            if left not in t.pair:
                continue
            name, body, stop = t.at(first), left + 1, t.pair[left]
        elif t.at(j) == "(" and j in t.pair:
            args = t.args(j + 1, t.pair[j])
            if not args or not t.at(j + 1).startswith(("'", '"', "`")):
                continue
            name = t.at(j + 1)
            if len(args) < 2 and "todo" not in mods:
                continue
            body, stop = j + 2, t.pair[j]
            for a, b in args[1:]:
                if t.at(a) == "{":
                    options = [k for k in t.top(a + 1, b - 1) if t.at(k + 1) == ":"]
                    mods.update(t.at(k) for k in options if t.at(k + 2) not in {"false", "0", "undefined"})
                elif t.at(b - 1) == "}" and b - 1 in t.pair:
                    body, stop = t.pair[b - 1] + 1, b - 1
                    break
        else:
            continue
        block = _Block(name.strip("'\"`"), i, body, stop, suite=suite)
        if suite and not ruby and t.at(args[-1][0]) == "async":
            block.flags["async"] = t.line(i)
        if word.startswith("x") or mods & {"skip", "todo", "fixme"}:
            block.flags["skip"] = t.line(i)
        if mods & {"fails", "failing", "fail"}:
            block.flags["xfail"] = t.line(i)
        if word in {"fit", "ftest", "fdescribe"} or "only" in mods:
            block.flags["only"] = t.line(i)
        for mod in mods & {"conditional_skip", "retry"}:
            block.flags[mod] = t.line(i)
        yield block


def _rows(t: Tokens, i: int) -> Iterator[Check]:
    """The rows of a literal table: what goes in, and what has to come out."""
    if i not in t.pair or t.words[i] != "[" and (t.words[i] != "{" or t.language not in JS | {"go"}):
        return
    for a, b in t.args(i + 1, t.pair[i]):
        row = t.text(a, b)
        if t.at(a) in {"[", "(", "{"} and t.pair.get(a) == b - 1:
            fields = t.args(a + 1, b - 1)
            if len(fields) >= 2:
                yield Check(t.line(a), row, t.text(a + 1, fields[-2][1]), "case", t.text(*fields[-1]))
                continue
        yield Check(t.line(a), row, row, "case")


def _cases(t: Tokens, block: _Block, test: Test, values: Values) -> Iterator[Check]:
    """The table of a parameterized test, or of a loop inside of it."""
    for i in range(block.start, block.stop):
        word = t.words[i]
        if i < block.first and word == "each" and t.at(i + 1)[:1] == "`":  # A table that is written out, one row in a line.
            for n, row in enumerate(t.at(i + 1).strip("`").splitlines()):
                if "$" in row:
                    inputs, _, output = row.strip().rpartition("|")
                    yield Check(t.line(i + 1) + n, row.strip(), inputs, "case", output.strip())
            continue
        typed = i < block.first and word == "each" and t.at(i + 1) == "<"
        if typed:
            i = next((k for k in range(i, i + 60) if t.at(k) == ">" and t.at(k + 1) == "("), i)
        if i < block.first and (typed or word in {"each", "for", "arguments"}) and t.at(i + 1) in {"(", ":"}:
            at = i + 2
        elif i >= block.first and word in {"in", "of", "range"}:
            at = i + 1
        else:
            continue
        if t.at(at + 1) == "." and t.at(at + 2) in _PART:
            test.flags["part"] = t.line(at)
        elif t.at(at) in values and t.at(at + 1) != ".":
            at = values[t.words[at]][0]
            while t.at(at) in {"[", "]"} and t.at(t.pair.get(at, at) + 1) in {"struct", "string", "int"}:
                at = t.pair.get(at, at) + 1  # Go writes the type of the rows first.
            if t.at(at) == "struct":
                at = t.pair.get(at + 1, at) + 1
        found = list(_rows(t, at))
        if not found and t.at(at) == "[" and t.at(at + 1) == "]" and i < block.first:
            test.flags["dead"] = t.line(at)
        yield from found


def _gates(t: Tokens, block: _Block, found: list[tuple[int, Check]]) -> None:
    """Note on each check what can keep it from running or from failing."""
    at = [i for i, _ in found]

    def gate(first: int, stop: int, kind: str, line: int, words: frozenset[str] = frozenset()) -> None:
        for i, check in found:
            if first <= i < stop and check.op != "fail":
                check.depth += kind == "conditional"
                own = kind == "conditional" and words & {check.actual, *(n.rstrip("(") for n in check.origin)}
                if not check.gate or kind in {"dead", "swallow"}:
                    check.gate, check.gate_line = "optional" if own else kind, line

    ends = [block.stop]
    loops: list[tuple[int, int]] = []
    for i in range(block.first, block.stop):
        w = t.words[i]
        while ends[-1] <= i and len(ends) > 1:
            ends.pop()
        if w in {"{", "do", "begin", "if"} and i in t.pair:
            ends.append(t.pair[i])
        if w in {"if", "for", "while", "unless", "guard"} and i not in at:
            left = next((n for n in t.top(i + 1, block.stop) if t.words[n] in {"{", "return", "then"} or n in at), block.stop)
            if t.language == "rb":
                left = t.end_of_line(i + 1, block.stop)
            condition = t.words[i + 1:left]
            stop = t.pair[left] if left in t.pair else t.pair.get(i, block.stop) if t.language == "rb" else t.end_of_line(left, block.stop)
            if condition[:1] == ["("] and condition[-1:] == [")"]:
                condition = condition[1:-1]
            names = frozenset(condition)
            if w == "for":
                loops.append((left, stop))
                over = next((k + 1 for k in range(i + 1, left) if t.words[k] in {"in", "of", "range"}), left)
                over += t.at(over) == "await"
                end = left - (t.at(left - 1) == ")" and t.pair.get(left - 1, over) < over)
                for n, check in found:
                    if left <= n < stop and over < end and not check.over:
                        check.over = t.text(over, end)
                if condition[-2:] == ["[", "]"]:
                    gate(left, stop, "dead", t.line(i))
                continue
            truth = {"false": False, "0": False, "true": True, "1": True}.get(" ".join(condition))
            asked = "".join(condition)
            if any(n < i and check.actual == asked and (check.op == "true" or check.expected == "true") for n, check in found):
                continue  # A check just made sure of it.
            kind = "" if truth else "dead" if truth is False else "conditional"
            leaves = "return" in t.words[left:stop + (t.at(left) == "return")] and not _LOUD & set(t.words[left:stop])
            if w == "guard":
                if leaves:
                    gate(stop, ends[-1], "conditional", t.line(i), names)
                continue
            end = block.stop if leaves and not _within_closure(t, i, block.first) else ends[-1]
            if kind:
                gate(left, stop, kind, t.line(i), names)
            if t.at(stop + 1) == "else":
                gate(stop + 2, t.pair.get(stop + 2, stop), "conditional", t.line(i), names)
            if leaves and end == block.stop:  # Out of a loop, it leaves out all that comes after, too.
                for first, last in loops:
                    if first < i < last:
                        for n, check in found:
                            check.depth += first < n < last
            if leaves and truth is not False and not any(left <= n < stop for n in at):
                gate(stop, end, "conditional" if kind else "dead", t.line(i), names)
        elif w == "return" and (t.at(i + 1) in {";", "}"} or t.line(i + 1) > t.line(i)):
            if ends[-1] == block.stop or t.at(i - 1) in {"{", ";", "}"} and any(i < n < ends[-1] for n in at):
                if t.at(i - 1) != ")" and not _within_closure(t, i, block.first):
                    gate(i, ends[-1], "dead", t.line(i))
        elif w in {"catch", "rescue"}:
            if t.at(i - 1) != "." and (span := _swallowed(t, i, ends[-1], at)):
                gate(*span, "swallow", t.line(i))
            elif t.language != "rb" and not {"assertions", "hasAssertions"} & set(t.words[block.first:block.stop]):
                # Checks for the failure, but nothing that asks for one.
                left = next((k for k in range(i, block.stop) if t.words[k] == "{" and k in t.pair), -1)
                start = t.pair.get(i - 1, block.first) if t.at(i - 1) == "}" else i
                if left > 0 and not _LOUD & set(t.words[start:i]):
                    gate(left, t.pair[left], "caught", t.line(i))
                    if any(left < n < t.pair[left] for n in at) and not _LOUD & set(t.words[left:t.pair[left]]) and not any(
                            start <= n < i and check.op == "fail" for n, check in found):
                        gate(start, i, "swallow", t.line(i))
        elif w == "then" and t.at(i - 1) == "." and i + 1 in t.pair:
            # A promise that nobody waits for: the test is over before its checks run.
            first = next((k + 1 for k in range(i, block.first, -1) if t.words[k] in {";", "{", "}"} or t.lines[k] < t.lines[i]), block.first)
            if t.at(first) not in {"return", "await"} and "=" not in t.words[first:i] and t.at(first - 1) != "=>":
                gate(i + 1, t.pair[i + 1], "swallow", t.line(i))
        elif w in {"any", "race", "allSettled"} and t.at(i - 1) == "." and t.at(i - 2) == "Promise" and i + 1 in t.pair:
            gate(i + 1, t.pair[i + 1], "swallow", t.line(i))  # One that works is enough.
        elif w == "switch":
            left = next((k for k in t.top(i + 1, block.stop) if t.words[k] == "{" and k in t.pair), -1)
            rest = next((k for k in t.top(left + 1, t.pair[left]) if t.words[k] == "default" or t.words[k:k + 2] == ["case", "_"]), -1) if left > 0 else -1
            if rest > 0 and not (_LOUD | {"fail", "XCTFail", "record"}) & set(t.words[rest:t.pair[left]]) and any(left < n < rest for n in at) and not any(
                    rest <= n < t.pair[left] for n in at):
                gate(left, rest, "conditional", t.line(rest))
        elif w in _QUIET and i + 1 < block.stop:
            left = i + 1
            if t.at(left) == "(" and left in t.pair:
                if w.startswith("set"):
                    gate(left, t.pair[left], "swallow", t.line(i))
                left = t.pair[left] + 1
            if t.at(left) == "{" and left in t.pair and t.at(t.pair[left] + 1) != ".":
                gate(left, t.pair[left], "swallow", t.line(i))


def _within_closure(t: Tokens, i: int, first: int) -> bool:
    """A return in a function inside the test ends only that function."""
    left = next((k for k in range(i, first, -1) if t.words[k] == "{" and t.pair.get(k, -1) > i), -1)
    return left > 0 and t.at(left - 1) in {"=>", ")"} and t.at(t.pair.get(left - 1, 0) - 1) not in {"if", "for", "while"}


def _swallowed(t: Tokens, i: int, stop: int, at: list[int]) -> tuple[int, int] | None:
    if t.words[i] == "rescue":
        # RSpec and Minitest assertion failures escape a bare rescue.
        caught = set(t.words[i + 1:t.end_of_line(i, stop)])
        if not caught & {"Exception", "Assertion", "ExpectationNotMetError", "MultipleExpectationsNotMetError"}:
            return None
        first, left, end = t.pair.get(stop, -1), i, stop
    else:
        first, left = t.pair.get(i - 1, i), i + 1
        if t.at(left) == "(":
            left = t.pair.get(left, left) + 1
            if t.language in {"java", "kt", "kts"} and not {"Throwable", "AssertionError", "Error"} & set(t.words[i:left]):
                return None
        while t.at(left) not in {"{", ""} and t.language == "swift":
            left += 1
        end = t.pair.get(left, stop)
        # In Swift a failed check goes on. Only what throws before it can hide it.
        if t.language == "swift" and "try" not in t.words[first:i]:
            return None
    if any(left < k < end for k in at) or _LOUD & set(t.words[left:end]):
        return None
    return first + 1, i


def _flags(t: Tokens, block: _Block, test: Test, last: int) -> None:
    depth = 0
    for i in range(block.first, block.stop):
        w = t.words[i]
        depth += (w in {"{", "do", "if", "begin"} and i in t.pair) - (w in {"}", "end"} and i in t.pair)
        if w == "#":  # What is compiled only in some places is not left out everywhere.
            depth += (t.at(i + 1) == "if") - (t.at(i + 1) == "endif")
        elif w == "assertForOverFulfill" and t.at(i + 2) == "false":
            test.flags["overfulfill"] = t.line(i)
        if w in {"Skip", "Skipf", "SkipNow", "XCTSkip", "XCTSkipIf", "XCTSkipUnless", "skip", "pending", "fixme"}:
            if t.at(i - 1) == "." and t.at(i - 2) not in {"t", "test", "b", "ctx", "this", "it"}:
                continue
            if t.language == "rb" or t.at(i + 1) == "(":
                loose = depth > 0 or t.at(i + 1) in {"unless", "if"} or w.startswith("XCTSkip") and w != "XCTSkip"
                loose |= t.at(i - 2) == "test" and t.at(i + 2) not in {")", "true"} and not t.at(i + 2).startswith(("'", '"'))
                test.flags.setdefault("conditional_skip" if loose else "skip", t.line(i))
        elif w == "return" and not depth and i < last and t.line(i + 1) > t.line(i):
            test.flags.setdefault("dead", t.line(i))


def _imports(t: Tokens, suite: Suite) -> None:
    """Where names come from, and which of them are replaced."""
    modules: dict[str, set[str]] = {}
    for i, w in enumerate(t.words):
        if w == "from" and t.at(i + 1)[:1] in {"'", '"'}:
            left = next((k for k in range(i, max(-1, i - 80), -1) if t.words[k] == "import"), i)
            module = t.at(i + 1).strip("'\"")
            modules[module] = {x for x in t.words[left + 1:i] if x.isidentifier()}
            suite.imports.update(dict.fromkeys(modules[module], module))
        elif w not in {"spyOn", "mock", "doMock", "mocked"} or i + 1 not in t.pair:
            continue
        end = t.pair.get(i + 1, i)
        if w == "spyOn" and t.at(end + 2).startswith("mock"):
            suite.mocks[t.at(end - 1).strip("'\"")] = t.line(i)
        elif w == "mocked" and t.at(end + 2).startswith("mock"):
            suite.mocks[t.at(end - 1)] = t.line(i)
        elif w in {"mock", "doMock"} and t.at(i - 2) in {"vi", "jest"}:
            args = t.args(i + 2, end)
            names = modules.get(t.at(i + 2).strip("'\""), set())
            suite.mocks["module/" + t.at(i + 2).strip("'\"")] = t.line(i)
            if len(args) > 1:
                names = names & set(t.words[args[1][0]:args[1][1]])
            suite.mocks.update(dict.fromkeys(names, t.line(i)))


def _switched_off(t: Tokens) -> Iterator[tuple[int, int, str, int]]:
    """Swift code between #if and #endif, where the condition is of the project's own making."""
    stack: list[tuple[int, str, int]] = []
    for i, w in enumerate(t.words):
        if w != "#" or t.at(i + 1) not in {"if", "endif", "else", "elseif"}:
            continue
        if t.at(i + 1) == "if":
            condition = t.words[i + 2:t.end_of_line(i + 2, len(t.words))]
            kind = "skip" if condition[:1] in (["false"], ["0"]) else "conditional_skip"
            if {"os", "canImport", "compiler", "swift", "DEBUG", "targetEnvironment", "arch", "available"} & set(condition):
                kind = "conditional_skip" if "Linux" in condition or "Windows" in condition else ""
            if condition[:2] == ["!", "DEBUG"]:
                kind = "skip"  # Tests run in a debug build.
            stack.append((i, kind, t.line(i)))
        elif stack:
            start, kind, line = stack.pop()
            if kind:
                yield start, i, kind, line
            if t.at(i + 1) != "endif":
                stack.append((i, "", t.line(i)))


def read(path: str, source: str) -> Suite:
    language = path.rsplit(".", 1)[-1].lower()
    result = Suite()
    if language not in _FUNCTION and language not in JS and language != "rb":
        return result
    t = Tokens(source, language)
    blocks = list(_functions(t) if language in _FUNCTION else _scripts(t))
    suites = [b for b in blocks if b.suite]
    off = list(_switched_off(t)) if "#if" in source else []
    if language in JS:
        _imports(t, result)
    outer: Values = {}

    def value(name: str, i: int, first: int, stop: int) -> None:
        """A value beside the tests, such as a table of cases or the thing that all tests ask."""
        def fill(test: Test) -> None:
            test.checks.extend(_rows(t, first))
            test.origin = origin(t, first, stop, {k: v for k, v in outer.items() if k != name})

        arrow = next((k for k in t.top(first, stop) if t.words[k] == "=>"), -1)
        if arrow < 0:
            result.helpers[name] = Test(name, t.line(i), t.text(i, stop), {}, True, load=fill)
            return
        block = _Block(name, first, arrow + 1 + (t.at(arrow + 1) == "{"), stop, helper=True)
        result.helpers[name] = Test(name, t.line(i), t.text(i, stop), {"function": t.line(i)}, True, load=lambda test: load(block, test))

    inside = sorted((b.first, b.stop) for b in blocks if not b.suite)
    at = 0
    for i, word in enumerate(t.words):
        if word != "=":
            continue
        while at < len(inside) and inside[at][1] <= i:
            at += 1
        if i and not (at < len(inside) and inside[at][0] <= i) and t.at(i - 1) not in {"(", ","}:
            names = bind(t, i, len(t.words), outer)
            if "typealias" in names or t.at(i - 2) == "type":
                line = t.line(i)
                result.helpers[t.at(i - 1)] = Test(t.at(i - 1), line, t.text(i - 2, t.end_of_line(i, len(t.words))), {"function": line}, True)
            elif len(names) < 4:
                for name in names:
                    value(name, i, *outer[name])

    def load(block: _Block, test: Test) -> None:
        values = dict(outer)
        found = checks(t, block.first, block.stop, values)
        _gates(t, block, found)
        _flags(t, block, test, max((i for i, c in found if c.op != "call"), default=-1))
        test.checks.extend([*_cases(t, block, test, values), *(c for _, c in found)])
        test.value = lambda name: t.text(*values[name]) if name in values else None
        if block.helper:
            test.params = block.params(t)
            starts = [i + 1 for i in range(block.first, block.stop) if t.words[i] == "return"] or [block.first]
            for first in starts:
                stop = t.end_of_line(first, block.stop) if len(starts) > 1 or first != block.first else block.stop
                test.origin |= origin(t, first, stop, values)

    for block in blocks:
        scope = []
        for suite in suites:
            if suite is not block and suite.first <= block.start < suite.stop:
                scope.append(suite.name)
                block.flags.update(suite.flags)
        line = t.line(block.start)
        if block.suite:
            result.helpers.setdefault(block.name, Test(block.name, line, t.text(block.start, block.first), {"function": line}, True))
            continue
        for start, stop, kind, number in off:
            if start <= block.start < stop:
                block.flags[kind] = number
        end = block.stop + (t.at(block.stop) in {"}", ")", "end"})
        if language in JS and t.at(end) == ")":
            end += 1
        test = Test(block.name, line, t.text(block.start, end), block.flags, block.helper, ".".join(scope),
                    lambda test, block=block: load(block, test))  # type: ignore[misc]
        if block.helper:
            test.flags["function"] = line
            result.helpers[block.name] = test
        else:
            result.tests.append(test)
    return result
