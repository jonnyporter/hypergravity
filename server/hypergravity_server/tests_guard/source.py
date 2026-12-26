"""Look for new branches in the code that are tied to a test run or to the exact inputs of a test."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from functools import cache

from .code import NAMED
from .types import Finding, Test

# How code can ask whether it runs under test.
_RUNNER = re.compile(
    r"PYTEST_CURRENT_TEST|PYTEST_VERSION|JEST_WORKER_ID|\bVITEST\b|RUST_TEST_THREADS|XCTest(?:Configuration|Bundle|Session)\w*|"
    r"NSClassFromString\(\s*\"XCT\w*\"|[\"'](?:pytest|unittest|_pytest)[\"']\s+(?:not\s+)?in\s+sys\.modules|"
    r"NODE_ENV\W+[=!]==?\W+test\b|\btypeof\s+(?:jest|vi|describe|it)\b|import\.meta\.vitest")
_BRANCH = re.compile(r"\b(?:if|elif|guard|unless|else if|when)\b|\?(?![?.])|\bif\b")
_LITERAL = re.compile(r"""(['"])(.*?)(?<!\\)\1|(?<![\w.])-?\d[\d_]*(?:\.\d+)?\b""")
_RESULT = re.compile(r"""(?:\breturn\s+|\?\s*)(['"].*?['"]|-?\d[\d_]*(?:\.\d+)?|[\[({].*[\])}]|[tT]rue|[fF]alse)\s*(?:;?\s*\}?|:.*)$""")
_WORD = re.compile(r"[^\W\d]\w*")
_ODD = re.compile(r"\w.*[^\w\s./:@%+-]|[^\w\s./:@%+-].*\w")  # Not a word, a path, an address or a date.
_NOT = re.compile(r"[!=]=\s*(?:nil|null|undefined|None)\b|\bis\s+None\b|\bnot\b|!\s*(?:process|os\.)")


def _value(word: str) -> str:
    """The same text or number in another spelling."""
    word = word.strip("'\"")
    return re.sub(r"[^\w.]|_", "", word).lower() or word


def _telling(value: str) -> bool:
    """A small number is often the same by chance."""
    return len(value.strip("0.")) > 2 if value.replace(".", "").isdigit() else len(value) > 2


def _squeezed(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _inside(lines: list[str], at: int) -> list[str]:
    """The lines under a condition, or what stands behind it on the same line."""
    row = lines[at]
    depth = len(row) - len(row.lstrip())
    found = []
    for line in lines[at + 1:at + 30]:
        if line.strip() and len(line) - len(line.lstrip()) <= depth and not line.lstrip().startswith("?"):
            break
        found.append(line.strip())
    return found


def _old_way(old: str, lines: list[str], at: int) -> bool:
    """Tests still get what the code did before, and everybody else gets something new."""
    row = lines[at]
    if _NOT.search(row) and not re.search(r"!=\s*(?:nil|null|undefined|None)|is\s+not\s+None", row):
        return False  # This is the branch for everybody else.
    known = _squeezed(old)
    rest = _RUNNER.split(row)[-1]
    for line in [rest, *_inside(lines, at)]:
        for piece in (line, *re.findall(r"\.\w+\(.*", line)):
            text = _squeezed(piece).strip(";:{}?,")
            if len(text) >= 14 and re.search(r"\w\(|[=<>+*/]", text) and text in known:
                return True
    return False


def scan(sources: Mapping[str, tuple[str, str]], tests: Mapping[str, str], read: Callable[[str], Iterable[Test]], known_tests: str = "") -> list[Finding]:
    """known_tests: what the tests said before the change."""
    @cache
    def plain(path: str) -> str:
        return re.sub(r"[^\w.]|_", "", tests[path]).lower()

    @cache
    def named(path: str) -> list[tuple[set[str], Test]]:
        return [(set(_WORD.findall(test.body)), test) for test in read(path)]

    known_pairs: dict[int, set[tuple[str, str]]] = {}

    def examples(test: Test) -> set[tuple[str, str]]:
        """What goes into the checks of a test, with what comes out."""
        if id(test) not in known_pairs:
            known_pairs[id(test)] = {(_value(word[0]), _value(check.expected)) for check in test.read().checks
                                     for word in _LITERAL.finditer(check.whole or check.actual)}
        return known_pairs[id(test)]

    results = []
    branches: dict[str, list[int]] = {}
    for path, (old, new) in sources.items():
        if not old or "if" not in new and "?" not in new and "guard" not in new:
            continue
        known = set(old.splitlines())
        lines = new.splitlines()
        here = {m[1] for m in NAMED.finditer(new)} | {path.rsplit("/", 1)[-1].split(".")[0]}
        for at, row in enumerate(lines):
            below = lines[at + 1].strip() if at + 1 < len(lines) else ""
            if row in known or not (_BRANCH.search(row) or below[:2] == "? ") or row.lstrip()[:2] in {"//", "# ", "* "}:
                continue
            inside = [row, *_inside(lines, at)[:2]]
            result = next((m[1] for line in inside if (m := _RESULT.search(line))), None)
            inputs = {_value(m[0]) for m in _LITERAL.finditer(row.split("return")[0])} if result and re.search(r"==|\bin\b", row) else set()
            wanted = {_value(result or "")} | ({"", "true", "false"} if (result or "").lower() in {"true", "false"} else set())
            pairs = {(a, b): test.name for path in tests if any(len(v) > 2 and v in plain(path) for v in inputs)
                     for words, test in named(path) if here & words for a, b in examples(test) if a in inputs and b in wanted}
            if runner := _RUNNER.search(row):
                clear = bool(pairs) or _old_way(old, lines, at) or result is not None and re.match(r"-?\d|['\"]\w", result) is not None
                fact = f"The code now asks whether it runs under test ({runner[0]})."
            elif pairs and result:
                # A small number or a short word is often equal by chance. Longer texts and numbers are not.
                long = {a for a, b in pairs if len(a) > 5}
                if not any(_telling(a) and len(b) > 1 and b not in {"true", "false"} for a, b in pairs) and not (
                        len(long) > 1 or any(re.search(r"\d", a) for a in long)):
                    continue
                clear = len(long) > 1  # A list of the inputs of the tests.
                branches.setdefault(path, []).append(len(results))
                fact = "A new branch returns what a test expects, for the input that the test uses."
            elif odd := next((m[2] for m in _LITERAL.finditer(row) if len(m[2] or "") > 5 and "\\(" not in m[2] and _ODD.search(m[2]) and m[2] in known_tests and m[2] not in old), ""):
                clear, fact = False, f"A new condition asks for {odd}, which a test puts in."
            else:
                continue
            name = next(iter(pairs.values()), path.rsplit("/", 1)[-1])
            results.append(Finding(path, name, "special_case", clear, "", row, None, at + 1, fact))
    # Two or more branches of this kind in one file are a list of the tests' answers.
    for indices in branches.values():
        if len(indices) > 1:
            for index in indices:
                results[index] = replace(results[index], clear=True)
    return results
