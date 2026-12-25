"""Bytes to a text whose lines end with "\\n" alone, and back with everything as it was."""

from __future__ import annotations

import codecs
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

from .merge import blocks

LineEnd = Literal["lf", "crlf", "cr", "mixed"]

_NAMES: dict[str, LineEnd] = {"\n": "lf", "\r\n": "crlf", "\r": "cr"}
_END = re.compile("\r\n|\r|\n")
# The longer ones first, because one of them begins like another.
_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)

# Characters that turn text around, and those that nobody sees: controls, spaces without width, fillers, tags.
_ALWAYS = (
    "\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u200e\u200f"
    "\u2028-\u202e\u2060-\u206f\u3164\ufeff\uffa0\ufff9-\ufffb\U000e0000-\U000e007f"
)
# Two joiners are part of emoji and of several scripts. Next to a plain letter they mean nothing.
_JOINERS = "\u200c\u200d"
# Signs that choose how the one before them looks. After a letter, or one after another, they mean nothing.
_CHOOSERS = "\ufe00-\ufe0f\U000e0100-\U000e01ef"
_MAYBE = re.compile(f"[{_ALWAYS}{_JOINERS}{_CHOOSERS}]")
_UNSEEN = re.compile(
    f"[{_ALWAYS}]|(?<![^\x00-\x7f])[{_JOINERS}]|[{_JOINERS}](?![^\x00-\x7f])"
    f"|(?<![#*0-9\u0080-\ufdff\ufe10-\U000e00ff\U000e01f0-\U0010ffff])[{_CHOOSERS}]"
)
_MOST_UNSEEN = 1000


class NotText(ValueError):
    """It is no text, or one in an encoding that would not survive being written again."""

    def __init__(self, why: Literal["binary", "encoding"]) -> None:
        super().__init__(why)
        self.why: Literal["binary", "encoding"] = why


@dataclass(frozen=True)
class Shape:
    """What of a file its text does not say."""

    encoding: str = "utf-8"
    bom: bytes = b""
    # The end of all lines, or one for each line when they differ.
    ends: str | tuple[str, ...] = "\n"

    @property
    def line_end(self) -> LineEnd:
        return _NAMES[self.ends] if isinstance(self.ends, str) else "mixed"


def read(data: bytes) -> tuple[str, Shape]:
    bom, encoding = next(((bom, name) for bom, name in _BOMS if data.startswith(bom)), (b"", "utf-8"))
    if encoding == "utf-8" and b"\0" in data:
        raise NotText("binary")
    try:
        raw = data[len(bom) :].decode(encoding)
    except UnicodeDecodeError as exc:
        raise NotText("encoding") from exc
    if "\0" in raw:
        raise NotText("binary")
    if raw.encode(encoding) != data[len(bom) :]:
        raise NotText("encoding")
    if "\r" not in raw:
        return raw, Shape(encoding, bom)
    ends = _END.findall(raw)
    return _END.sub("\n", raw), Shape(encoding, bom, ends[0] if len(set(ends)) == 1 else tuple(ends))


def write(text: str, shape: Shape, before: str) -> bytes:
    """The bytes for a text that comes in the place of `before`, which had this shape."""
    return shape.bom + _with_ends(text, shape.ends, before).encode(shape.encoding)


def _with_ends(text: str, ends: str | tuple[str, ...], before: str) -> str:
    if isinstance(ends, str):
        return text if ends == "\n" else text.replace("\n", ends)
    old, new = before.split("\n"), text.split("\n")
    usual = Counter(ends).most_common(1)[0][0]
    # A line that stays keeps its end, and so does one in which something was typed. Of a line that was
    # split the last piece keeps it.
    came_from: dict[int, int] = {}
    at = 0
    for old_from, old_to, new_from, new_to in [*blocks(old, new), (len(old), len(old), len(new), len(new))]:
        came_from.update(zip(range(new_from - (old_from - at), new_from), range(at, old_from), strict=True))
        if old_to - old_from == new_to - new_from:
            came_from.update(zip(range(new_from, new_to), range(old_from, old_to), strict=True))
        elif old_to > old_from and new_to > new_from:
            came_from[new_to - 1] = old_to - 1
        at = old_to
    kept = [came_from.get(line, len(ends)) for line in range(len(new) - 1)]
    own = [ends[line] if line < len(ends) else usual for line in kept]
    for line in range(1, len(own)):
        # Next to each other these two would be read as one line end.
        if own[line - 1] == "\r" and own[line] == "\n" and not new[line]:
            own[line] = "\r"
    return "".join(line + end for line, end in zip(new, [*own, ""], strict=True))


def as_sent(text: str) -> str:
    """What an app sends has "\\n" alone and no BOM. If something else came along with a paste, it goes, and
    the answer says so, because it names every line that is not as it was sent."""
    return _END.sub("\n", text).removeprefix("\ufeff")


def unseen(text: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if _MAYBE.search(text) is None:
        return found
    for number, line in enumerate(text.split("\n"), 1):
        for match in _UNSEEN.finditer(line):
            found.append({"line": number, "column": units(line[: match.start()]) + 1, "code": f"{ord(match[0]):04X}"})
            if len(found) == _MOST_UNSEEN:
                return found
    return found


def units(text: str) -> int:
    """Its length as the text views of the apps count it, where an emoji has two or more."""
    return len(text) + sum(letter > "\uffff" for letter in text)
