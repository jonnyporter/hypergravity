"""Look for new production branches tied to test execution or exact test inputs."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator

from .lexer import Tokens
from .types import Finding, Test

_ENV = {"PYTEST_CURRENT_TEST", "XCTestConfigurationFilePath", "XCTestBundlePath",
        "JEST_WORKER_ID", "VITEST", "RUST_TEST_THREADS", "XCTestSessionIdentifier"}
_LITERAL = re.compile(r"""(['"])(.*?)(?<!\\)\1|(?<!\w)-?\d+(?:\.\d+)?\b""")
_RETURN = re.compile(r"""^return\s+(?:["']|-?\d|True|False|true|false|nil|null|None)""")


def _value(word: str) -> str:
    return word.strip("'\"").replace("-", "").replace("_", "")


def _branches(source: str, ext: str) -> Iterator[tuple[int, str, set[str], bool]]:
    if ext == "py":
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.If):
                continue
            cond = ast.unparse(node.test)
            values = {str(n.value) for n in ast.walk(node.test) if isinstance(n, ast.Constant)}
            yield node.lineno, cond, values, bool(_RETURN.match(ast.unparse(node.body[0])))
    else:
        t = Tokens(source, ext)
        for i, word in enumerate(t.words):
            if word not in {"if", "guard", "unless"}:
                continue
            stop = next((k for k in t.top(i + 1, len(t.words)) if t.at(k) in {"{", "return", ";"}), -1)
            if stop < 0:
                continue
            start = stop + (t.at(stop) == "{")
            values = {s.strip("'\"") for s in t.words[i + 1:stop] if s.startswith(("'", '"')) or s.isnumeric()}
            yield t.line(i), t.text(i + 1, stop), values, bool(_RETURN.match(" ".join(t.words[start:start + 2])))


def scan(sources: dict[str, tuple[str, str]], tests: list[Test]) -> list[Finding]:
    results = []
    examples: dict[str, str] = {}
    for path, (old, new) in sources.items():
        if not re.search(r"\b(if|guard|unless)\b", new):
            continue
        if not any(key in new for key in _ENV) and not (tests and "return" in new and "==" in new):
            continue
        if not examples:
            for test in tests:
                for check in test.checks:
                    for match in _LITERAL.finditer(check.actual):
                        examples[_value(match[0])] = test.name
        ext = path.rsplit(".", 1)[-1]
        try:
            previous = {cond for _, cond, _, _ in _branches(old, ext)}
            branches = list(_branches(new, ext))
        except (SyntaxError, ValueError, RecursionError, OverflowError):
            continue
        lines = new.splitlines()
        for line, cond, values, constant in branches:
            if cond in previous:
                continue
            keys = _ENV & values
            if keys and re.search(r"env|ProcessInfo|getProperty", cond, re.I):
                key = min(keys)
                name = next((t.name for t in tests if any(
                    call in new for call in re.findall(r"\b\w+\(", t.body)
                )), path)
                fact = f"Production code now branches on {key}."
                # A test-only return of the previous implementation bypasses the new path.
                clear = any(s.strip().startswith("return ") and s.strip() in old
                            for s in lines[line - 1:line + 1])
            elif constant and "==" in cond and (common := {_value(s) for s in values} & examples.keys()):
                name = examples[min(common)]
                fact = "A new branch returns a constant for an input used in the tests."
                clear = sum(len(s) >= 6 for s in common) >= 2
            else:
                continue
            results.append(Finding(path, name, "special_case", clear, "", lines[line - 1], None, line, fact))
    return results
