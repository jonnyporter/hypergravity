"""SQL evidence, including statements written inside a source file."""

from __future__ import annotations

import re
from bisect import bisect_left

from .types import Touch

_NAME = r'(?:[\w$]+|"[^"\n]+"|\x60[^\x60\n]+\x60|\[\w+\])'
_STATEMENT = re.compile(
    rf"\b(CREATE\s+TABLE|DROP\s+TABLE|ALTER\s+TABLE|TRUNCATE(?:\s+TABLE)?|"
    rf"DELETE\s+FROM|INSERT\s+INTO|UPDATE(?=\s+{_NAME}\s+SET\b))\s+"
    rf"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?({_NAME}(?:\.{_NAME})?)", re.I,
)
_CHANGE = re.compile(
    rf"\b(ADD|DROP|RENAME|ALTER)\s+(?:COLUMN\s+)?(?:IF\s+(?:NOT\s+)?EXISTS\s+)?"
    rf"({_NAME})(?:\s+TO\s+({_NAME}))?", re.I,
)
_COLUMN = re.compile(rf"(?:^|,)\s*({_NAME})\s+[\w]+")
_CONSTRAINTS = {"FOREIGN", "CONSTRAINT", "CHECK", "UNIQUE", "PRIMARY"}


def _detail(match: re.Match[str], rest: str) -> str:
    verb = " ".join(match[1].upper().split())
    detail = f"{verb} {match[2]}"
    destructive = verb.startswith(("DROP", "TRUNCATE", "DELETE"))
    if verb == "CREATE TABLE":
        body = rest.partition("(")[2]
        columns = [c for c in _COLUMN.findall(body) if c.upper() not in _CONSTRAINTS]
        if columns:
            detail += f" ({', '.join(columns)})"
    elif verb == "ALTER TABLE":
        for action, column, to in _CHANGE.findall(rest):
            detail += f" {action.upper()} {column}"
            if to:
                detail += f" TO {to}"
            destructive |= action.upper() == "DROP"
    if destructive:
        detail += " can permanently remove data"
    return detail


def database(path: str, lines: tuple[str, ...], changed: list[int]) -> list[Touch]:
    """Report a statement once, at the first edited line in it."""
    text = "\n".join(lines)
    if path.endswith(".sql"):
        text = re.sub(r"'(?:''|[^'])*'|--[^\n]*|/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
    else:
        text = re.sub(r"(?m)^[ \t]*(?:#|//|--)[^\n]*", "", text)
    found = []
    offset = 0
    start = 1
    for match in _STATEMENT.finditer(text):
        start += text.count("\n", offset, match.start())
        offset = match.start()
        index = bisect_left(changed, start)
        if index == len(changed):
            break
        stop = text.find(";", match.end())
        if stop < 0:
            stop = len(text)
        if not path.endswith(".sql"):
            quote = re.search(r"""['"]\s*[,)]|'''|\"\"\"""", text[match.end():stop])
            if quote:
                stop = match.end() + quote.start()
        if changed[index] <= start + text.count("\n", offset, stop):
            found.append(Touch("database", path, changed[index], _detail(match, text[match.end():stop])))
    return found
