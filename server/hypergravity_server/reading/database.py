"""SQL evidence, including statements written inside a source file."""

from __future__ import annotations

import re
from bisect import bisect_left

from .types import Touch

_NAME = r'(?:[\w$]+|"[^"\n]+"|\x60[^\x60\n]+\x60|\[\w+\])'
_STATEMENT = re.compile(
    rf"\b(CREATE\s+TABLE|DROP\s+TABLE|ALTER\s+TABLE|TRUNCATE(?:\s+TABLE)?|"
    rf"SELECT\s+(?:DISTINCT\s+)?[\w.*]+(?:\s*,\s*[\w.*]+)*\s+FROM|"
    rf"DELETE\s+FROM|INSERT\s+INTO|UPDATE(?=\s+{_NAME}\s+SET\b))\s+"
    rf"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?({_NAME}(?:\.{_NAME})?)", re.I,
)
_CHANGE = re.compile(
    rf"\b(ADD|DROP|RENAME(?:\s+TO)?|ALTER)\s+(?:COLUMN\s+)?+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?"
    rf"({_NAME})(?:\s+TO\s+({_NAME}))?", re.I,
)
_COLUMN = re.compile(rf"(?:^|,)\s*({_NAME})\s+[\w]+")
_CONSTRAINTS = {"FOREIGN", "CONSTRAINT", "CHECK", "UNIQUE", "PRIMARY"}
_END = re.compile(r"""['"][ \t]*(?:\)|$)|"[ \t]*,|'''|\"\"\"|;""", re.M)


def _detail(match: re.Match[str], rest: str) -> str:
    verb = " ".join(match[1].upper().split())
    if verb.startswith("SELECT "):
        return f"SELECT FROM {match[2]}"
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
    source = not path.lower().endswith(".sql")
    if not source:
        text = re.sub(r"'(?:''|[^'])*'|--[^\n]*|/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
    else:
        text = re.sub(r"(?m)^[ \t]*(?:#|//|--)[^\n]*", "", text)
    found = []
    offset = 0
    start = 1
    matches = list(_STATEMENT.finditer(text))
    for i, match in enumerate(matches):
        start += text.count("\n", offset, match.start())
        offset = match.start()
        index = bisect_left(changed, start)
        if index == len(changed):
            break
        stop = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        if source:
            prefix = text[text.rfind("\n", 0, offset) + 1:offset].rstrip()
            if prefix and not prefix.endswith(("'", '"', "\x60", ";")):
                continue
            if end := _END.search(text, match.end(), stop):
                stop = end.start()
        elif (end := text.find(";", match.end(), stop)) >= 0:
            stop = end
        if changed[index] <= start + text.count("\n", offset, stop):
            found.append(Touch("database", path, changed[index], _detail(match, text[match.end():stop])))
    return found
