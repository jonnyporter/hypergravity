"""Read named tests without interpreting or running a project's code."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from .assertions import checks
from .lexer import JS, Tokens
from .types import Check, Test

_FUNCTION = {"go": "func", "swift": "func", "rs": "fn", "java": "void", "kt": "fun", "kts": "fun"}
_SUITES = {"describe", "suite", "context", "xdescribe", "fdescribe"}
_TESTS = {"test", "it", "specify", "xtest", "xit", "fit", "ftest", "example", "scenario"}


@dataclass
class _Block:
    name: str
    start: int
    first: int
    stop: int
    flags: dict[str, int] = field(default_factory=dict)
    helper: bool = False
    suite: bool = False


def _header(t: Tokens, i: int) -> int:
    """Walk back over attributes and modifiers, including their argument lists."""
    start = i
    while i:
        i -= 1
        if t.words[i] in {")", "]"} and i in t.pair:
            i = t.pair[i]
        elif t.words[i] in {";", "{", "}", "=", "import"}:
            break
        elif t.words[i] in {"@", "#"}:
            start = i
    return start


def _functions(t: Tokens) -> Iterator[_Block]:
    lang = t.language
    for i, word in enumerate(t.words):
        if word not in {_FUNCTION[lang], "class", "struct"}:
            continue
        suite = word in {"class", "struct"}
        name = t.at(i + 1).strip("`")
        if not name or (not suite and t.at(i + 2) != "("):
            continue
        start = _header(t, i)
        header = t.words[start:i]
        left = next((j for j in t.top(i + 2, len(t.words)) if t.words[j] in {"{", "}", ";", "="}), -1)
        if lang in {"kt", "kts"} and t.at(left) == "=":
            stop = t.end_of_line(left + 1, len(t.words))
        elif t.at(left) == "{" and left in t.pair:
            stop = t.pair[left]
        else:
            continue
        if lang == "go":
            test = bool(re.match(r"Test(?![a-z])", name))
        elif lang == "rs":
            test = any(w in {"test", "rstest"} and header[k - 1] in {"[", "::"} for k, w in enumerate(header))
        elif lang == "swift":
            test = "Test" in header or name.startswith("test")
        else:
            test = bool({"Test", "ParameterizedTest", "RepeatedTest", "TestFactory"} & set(header))
            test |= name.startswith("test") and "TestCase" in t.words
        block = _Block(name, start, left + 1, stop, helper=not test, suite=suite)
        for n in range(start, i):
            if t.at(n) in {"Ignore", "ignore", "Disabled", "disabled"}:
                if t.at(n + 2) == "if" and t.at(n + 4) != "true":
                    continue
                block.flags["skip"] = t.line(n)
            if t.words[n:n + 5] == ["enabled", "(", "if", ":", "false"]:
                block.flags["skip"] = t.line(n)
        if not suite or block.flags:
            yield block


def _scripts(t: Tokens) -> Iterator[_Block]:
    ruby = t.language == "rb"
    for i, word in enumerate(t.words):
        if word == "def" and ruby and i in t.pair:
            name = t.at(i + 1)
            yield _Block(name, i, i + 2, t.pair[i], helper=not name.startswith("test"))
            continue
        if word == "function" and t.at(i + 2) == "(" and i + 2 in t.pair:
            left = t.pair[i + 2] + 1
            if left in t.pair and t.at(left) == "{":
                yield _Block(t.words[i + 1], i, left + 1, t.pair[left], helper=True)
            continue
        if word not in _TESTS and word not in _SUITES:
            continue
        if t.at(i - 1) == "." and t.at(i - 2) != "test":
            continue
        if word == "describe" and t.at(i - 1) == ".":
            continue
        j = i + 1
        mods: set[str] = set()
        while t.at(j) == ".":
            mods.add(t.at(j + 1))
            j += 2
            if t.at(j - 1) in {"each", "skipIf", "runIf"} and j in t.pair:
                if (t.at(j - 1), t.at(j + 1)) in {("skipIf", "true"), ("runIf", "false")}:
                    mods.add("skip")
                j = t.pair[j] + 1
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
                    mods.update(t.at(k) for k in t.top(a + 1, b - 1)
                                if t.at(k + 1) == ":" and (t.at(k + 2) == "true"
                                or t.at(k + 2).startswith(("'", '"'))))
                elif t.at(b - 1) == "}" and b - 1 in t.pair:
                    body, stop = t.pair[b - 1] + 1, b - 1
                    break
        else:
            continue
        block = _Block(name.strip("'\"`"), i, body, stop, suite=suite)
        if word.startswith("x") or mods & {"skip", "todo", "fixme"}:
            block.flags["skip"] = t.line(i)
        if word.startswith("f") or "only" in mods:
            block.flags["only"] = t.line(i)
        yield block


def _cases(t: Tokens, block: _Block) -> Iterator[Check]:
    """Keep individual rows when a suite passes a literal table to a test."""
    for i in range(block.start, block.first):
        if t.at(i) not in {"each", "arguments"} or t.at(i + 1) not in {"(", ":"}:
            continue
        left = i + 2
        if t.at(left) != "[" or left not in t.pair:
            continue
        if t.pair[left] == left + 1:
            block.flags["dead"] = t.line(left)
        for a, b in t.args(left + 1, t.pair[left]):
            row = t.text(a, b)
            if t.at(a) in {"[", "("} and t.pair.get(a) == b - 1:
                fields = t.args(a + 1, b - 1)
                if len(fields) >= 2:
                    yield Check(t.line(a), row, t.text(a + 1, fields[-2][1]), "case", t.text(*fields[-1]))
                    continue
            yield Check(t.line(a), row, row, "case")


def _guard(t: Tokens, i: int, stop: int, assertions: dict[int, Check]) -> str:
    if t.language == "rb":
        if not any(i < k < t.pair.get(i, i) for k in assertions):
            return ""
        cond = t.words[i + 1:t.end_of_line(i + 1, stop)]
    else:
        left = next((n for n in t.top(i + 1, stop) if t.words[n] == "{" or n in assertions), stop)
        end = t.pair[left] if left in t.pair else t.end_of_line(left, stop)
        if not any(left <= k < end for k in assertions):
            return ""
        cond = t.words[i + 1:left]
    if cond[:1] == ["("] and cond[-1:] == [")"]:
        cond = cond[1:-1]
    if t.at(i) == "for":
        return "dead" if cond[-2:] == ["[", "]"] else ""
    if cond in (["false"], ["0"], ["!", "true"]):
        return "dead"
    if cond in (["true"], ["1"], ["!", "false"]):
        return ""
    return "conditional"


def _swallows(t: Tokens, i: int, stop: int, assertions: dict[int, Check]) -> bool:
    if t.words[i] == "rescue":
        # RSpec and Minitest assertion failures escape a bare rescue.
        caught = set(t.words[i + 1:t.end_of_line(i, stop)])
        if not caught & {"Exception", "Assertion", "ExpectationNotMetError", "MultipleExpectationsNotMetError"}:
            return False
        first = t.pair.get(stop, -1)
    else:
        first = t.pair.get(i - 1, i)
    if not any(first < k < i for k in assertions):
        return False
    left = i + 1
    if t.at(left) == "(":
        left = t.pair.get(left, left) + 1
        if t.language in {"java", "kt", "kts"} and not (
            {"Throwable", "AssertionError", "Error"} & set(t.words[i:left])
        ):
            return False
    end = t.pair.get(left, stop)
    return not any(left < k < end for k in assertions) and not (
        {"throw", "raise", "fail", "XCTFail"} & set(t.words[left:end])
    )


def _flags(t: Tokens, block: _Block, assertions: dict[int, Check]) -> None:
    last = max(assertions, default=-1)
    scopes = []
    for i in range(block.first, block.stop):
        w = t.words[i]
        if scopes and scopes[-1] == i:
            scopes.pop()
        if w in {"{", "do", "if", "begin"} and i in t.pair:
            scopes.append(t.pair[i])
        flag = ""
        if w in {"Skip", "Skipf", "SkipNow", "XCTSkip", "skip", "pending", "fixme"}:
            if t.language == "rb" or t.at(i + 1) == "(":
                if t.at(i - 2) != "test" or t.at(i + 2) in {")", "true"}:
                    flag = "conditional_skip" if scopes or t.at(i + 1) in {"unless", "if"} else "skip"
        elif w == "return" and i < last:
            if t.at(i + 1) in {";", "}"} or t.line(i + 1) > t.line(i):
                if not scopes or any(i < k < scopes[-1] for k in assertions):
                    flag = "conditional" if t.at(i - 1) == ")" else "dead"
                elif "if" in t.words[block.first:i]:
                    flag = "conditional"
        elif w in {"if", "for", "while"} and i < last and i not in assertions:
            flag = _guard(t, i, block.stop, assertions)
        elif w in {"catch", "rescue"} and _swallows(t, i, scopes[-1] if scopes else block.stop, assertions):
            flag = "swallow"
        elif w == "spyOn" and i + 1 in t.pair:
            end = t.pair[i + 1]
            if t.at(end + 2).startswith("mock"):
                target = t.at(end - 1).strip("'\"")
                if any(re.search(rf"\b{re.escape(target)}\s*\(", c.actual) for c in assertions.values()):
                    flag = "mock"
        if flag:
            block.flags.setdefault(flag, t.line(i))


def read(path: str, source: str) -> list[Test]:
    language = path.rsplit(".", 1)[-1].lower()
    if language not in _FUNCTION and language not in JS and language != "rb":
        return []
    t = Tokens(source, language)
    suites: list[_Block] = []
    tests = []
    for block in _functions(t) if language in _FUNCTION else _scripts(t):
        if block.suite:
            if block.flags:
                suites.append(block)
            continue
        assertions = checks(t, block.first, block.stop)
        if block.helper and not assertions:
            continue
        for suite in suites:
            if suite.first <= block.start < suite.stop:
                block.flags.update(suite.flags)
        _flags(t, block, assertions)
        end = block.stop + (t.at(block.stop) in {"}", ")", "end"})
        if language in JS and t.at(end) == ")":
            end += 1
        observed = [*_cases(t, block), *assertions.values()]
        tests.append(Test(block.name, t.line(block.start), t.text(block.start, end),
                          observed, block.flags, block.helper))
    return tests
