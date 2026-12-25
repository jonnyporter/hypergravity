"""Limit a local assertion edit in a large suite to the enclosing test."""

import re

_START = {
    "py": re.compile(r"^(?:async )?def test\w*\("),
    "swift": re.compile(r"^\s*(?:@Test\b|func test\w*\()"),
}
_ASSERT = re.compile(r"\s+(?:assert\s|self\.assert\w+\(|#expect\(|XCTAssert\w*\()")


def window(path: str, a: str, b: str) -> tuple[str, str]:
    ext = path.rsplit(".", 1)[-1]
    if ext not in _START or not a or not b or a == b:
        return a, b
    old, new = sorted((a, b), key=len)
    if new.startswith(old) and old.endswith("\n"):
        marker = "#" if ext == "py" else "//"
        if all(not s.strip() or s.lstrip().startswith(marker) for s in new[len(old):].splitlines()):
            return "", ""
    if len(old) < 4096:
        return a, b
    left, right = a.splitlines(keepends=True), b.splitlines(keepends=True)
    n = min(len(left), len(right))
    first = 0
    while first < n and left[first] == right[first]:
        first += 1
    tail = 0
    while tail < n - first and left[-tail - 1] == right[-tail - 1]:
        tail += 1
    edits = left[first:len(left) - tail] + right[first:len(right) - tail]
    if not all(_ASSERT.match(s) for s in edits):
        return a, b
    start = _START[ext].match
    begin = next((i for i in range(first - 1, -1, -1) if start(left[i])), None)
    if begin is None:
        return a, b
    stop = re.compile(r"^(?:@|class |(?:async )?def )").match if ext == "py" else start
    end = next((i for i in range(tail, 0, -1) if stop(left[-i])), 0)
    # A purported boundary inside a multiline string or comment is unsafe.
    prefix = "".join(left[:begin])
    if prefix.count('"""') % 2 or prefix.count("'''") % 2 or prefix.count("/*") != prefix.count("*/"):
        return a, b
    if any(delimiter in s for s in edits for delimiter in ('"""', "'''", "/*", "*/")):
        return a, b
    padding = "\n" * begin
    return padding + "".join(left[begin:len(left) - end]), padding + "".join(right[begin:len(right) - end])
