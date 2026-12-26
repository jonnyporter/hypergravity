"""Join two independent insertions at a single boundary, or leave the file alone."""

from __future__ import annotations

import ast
import json
import re
import sys
import unicodedata
from dataclasses import dataclass

LIMIT = 220_000
_TEST = re.compile(r"(?:test_\w+|\w+_test|tests)\.py")
_UNSAFE = re.compile(r"(?mi)^(?:<<<<<<<|>>>>>>>|=======)|@generated|do not edit|coding[:=]|[\x00-\x08\x0b-\x1f\u0085\u2028\u2029\ufeff]")


@dataclass(frozen=True)
class Solution:
    text: str
    first: int
    ours: int
    theirs: int


def knows(path: str) -> bool:
    name = path.split("/")[-1]
    return name == ".gitignore" or bool(_TEST.fullmatch(name))


def _tests(lines: list[str], start: int, count: int, original: list[str]) -> set[str]:
    """Removing the added top-level tests must give exactly the old syntax tree."""
    tree = ast.parse("\n".join(lines))
    kept, names = [], set()
    for node in tree.body:
        if not start < node.lineno <= start + count:
            kept.append(ast.dump(node))
            continue
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not re.fullmatch(r"test_\w*", node.name):
            return set()
        if node.name in names or node.decorator_list or node.args.defaults or any(node.args.kw_defaults):
            return set()
        annotations = [node.returns, *(arg.annotation for arg in ast.walk(node.args) if isinstance(arg, ast.arg))]
        if any(value and not isinstance(value, (ast.Name, ast.Constant)) for value in annotations):
            return set()
        if not node.end_lineno or node.end_lineno > start + count:
            return set()
        for part in ast.walk(node):
            if isinstance(part, (ast.Global, ast.Nonlocal, ast.NamedExpr)):
                return set()
            if isinstance(part, (ast.Attribute, ast.Subscript)) and not isinstance(part.ctx, ast.Load):
                return set()
        names.add(node.name)
    return names if kept == original else set()


def _words(source: str) -> set[str]:
    # Python compares identifiers after NFKC normalization.
    return set(re.findall(r"\w+", unicodedata.normalize("NFKC", source)))


def solve(path: str, base: str, ours: str, theirs: str) -> Solution | None:
    if not knows(path) or max(map(len, (base, ours, theirs))) > LIMIT:
        return None
    newline = "\r\n" if "\r\n" in ours else "\n"
    if newline == "\r\n" and any("\n" in s.replace(newline, "") for s in (base, ours, theirs)):
        return None
    versions = [s.replace(newline, "\n") for s in (base, ours, theirs)]
    if any(_UNSAFE.search(s) or s.count("\n") > 6000 or len(s.encode()) > LIMIT for s in versions):
        return None
    old, a, b = [s.splitlines() for s in versions]
    left, right = len(a) - len(old), len(b) - len(old)
    if min(left, right) <= 0:
        return None
    start = next((i for i, line in enumerate(old) if line != a[i] or line != b[i]), len(old))
    # Leading blanks can belong to either the old test or the new one.
    while start and not old[start - 1].strip() and a[start - 1 + left] == old[start - 1] == b[start - 1 + right]:
        start -= 1
    if a[start + left:] != old[start:] or b[start + right:] != old[start:]:
        return None
    one, two = a[start:start + left], b[start:start + right]
    if not all(any(line.strip() for line in side) for side in (one, two)):
        return None
    joined = a[:start] + one + two + a[start + left:]
    end = ours.endswith("\n") if theirs.endswith("\n") == base.endswith("\n") else theirs.endswith("\n")
    text = newline.join(joined) + (newline if end else "")
    if len(text.encode()) > LIMIT:
        return None
    if path.split("/")[-1] == ".gitignore":
        if any("!" in line or line != line.strip() or line.endswith("\\") for line in joined):
            return None
        if any(not any(line and not line.startswith("#") for line in side) for side in (one, two)):
            return None
        if set(filter(bool, one)) & set(filter(bool, two)):
            return None
    else:
        if any(len(line) > 2000 for line in joined) or re.search(r"\b(globals|locals|vars|dir|exec|eval|__dict__)\b", text):
            return None
        try:
            original = [ast.dump(node) for node in ast.parse(versions[0]).body]
            mine, other = _tests(a, start, left, original), _tests(b, start, right, original)
            if not mine or not other or mine & other:
                return None
            if mine & _words(versions[2]) or other & _words(versions[1]):
                return None
            if _tests(joined, start, left + right, original) != mine | other:
                return None
            compile(text, "<joined>", "exec", dont_inherit=True)
        except (SyntaxError, ValueError, RecursionError, OverflowError):
            return None
    return Solution(text, start + 1, left, right)


if __name__ == "__main__":
    # Parse untrusted syntax in a disposable process. The caller bounds its lifetime.
    result = solve(*json.load(sys.stdin))
    json.dump(vars(result) if result else None, sys.stdout)
