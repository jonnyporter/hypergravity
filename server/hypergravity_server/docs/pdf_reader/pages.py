"""The text of one page, in the order it was written.

A page says where to draw which glyphs, and nothing about words or lines. What stands on one line and close together
belongs together. A gap is a space, and everything else begins a new line.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import Any

from .fonts import Font, font_of
from .objects import END, Document, Reader, Stream, Word, text_of

_Matrix = tuple[float, float, float, float, float, float]
_SAME: _Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_DEEPEST_FORM = 12
_MOST_STEPS = 5_000_000
# In parts of the size of the letters.
_GAP, _COLUMN, _LINE = 0.17, 1.6, 0.45
_BLANKS = re.compile(r"[ \t\u00a0]+")
_PICTURE_ENDS = re.compile(rb"[\0\t\n\f\r ]EI(?=[\0\t\n\f\r ]|$)")


def _times(first: _Matrix, then: _Matrix) -> _Matrix:
    a, b, c, d, e, f = first
    p, q, r, s, t, u = then
    return (a * p + b * r, a * q + b * s, c * p + d * r, c * q + d * s, e * p + f * r + t, e * q + f * s + u)


@dataclass
class _State:
    """What `q` puts away and `Q` brings back."""

    place: _Matrix = _SAME
    font: Font = field(default_factory=Font)
    size: float = 1.0
    letters: float = 0.0
    words: float = 0.0
    wide: float = 1.0
    leading: float = 0.0
    rise: float = 0.0


class _Lines:
    """Puts the pieces together."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self._ended: tuple[float, float, float, float, float] | None = None

    def add(self, text: str, start: tuple[float, float], end: tuple[float, float], size: float, way: tuple[float, float]) -> None:
        if not text:
            return
        along = start[0] * way[0] + start[1] * way[1]
        across = start[1] * way[0] - start[0] * way[1]
        before = self._ended
        if before is not None:
            last_along, last_across, last_size, turned_x, turned_y = before
            most = max(size, last_size, 0.01)
            gap = (along - last_along) / most
            is_one_line = abs(across - last_across) < _LINE * most and turned_x * way[0] + turned_y * way[1] > 0.99
            if not is_one_line or gap < -1.0:
                self._break()
            elif gap > _COLUMN:
                self.parts.append("\t")
            elif gap > _GAP:
                self.parts.append(" ")
        self.parts.append(text)
        self._ended = (end[0] * way[0] + end[1] * way[1], across, size, *way)

    def _break(self) -> None:
        if self.parts and self.parts[-1] != "\n":
            self.parts.append("\n")

    def text(self) -> str:
        lines = [_BLANKS.sub(lambda gap: "\t" if "\t" in gap[0] else " ", line).strip() for line in "".join(self.parts).split("\n")]
        return "\n".join(line for line in lines if line)


class _Page:
    def __init__(self, whole: Document) -> None:
        self.whole, self.lines, self.steps = whole, _Lines(), 0
        self._fonts: dict[int, Font] = {}

    def draw(self, data: bytes, resources: Any, place: _Matrix, deep: int = 0) -> None:
        whole, reader = self.whole, Reader(data)
        state, kept = _State(place=place), []
        text = line = _SAME
        given: list[Any] = []
        # What is written in a mark that says what it means instead, such as a word that was divided.
        marks: list[str | None] = []

        def number(at: int) -> float:
            one = given[at] if -len(given) <= at < len(given) else 0
            return float(one) if isinstance(one, int | float) else 0.0

        def matrix() -> _Matrix:
            return (number(-6), number(-5), number(-4), number(-3), number(-2), number(-1))

        def next_line(x: float, y: float) -> _Matrix:
            return _times((1.0, 0.0, 0.0, 1.0, x, y), line)

        def show(piece: Any) -> None:
            nonlocal text
            if isinstance(piece, bytes):
                text = self._show(piece, state, text, any(mark is not None for mark in marks))

        while (one := reader.value()) is not END:
            if type(one) is not Word:
                if len(given) < 256:
                    given.append(one)
                continue
            self.steps += 1
            if self.steps > _MOST_STEPS:
                return
            match bytes(one):
                case b"q":
                    if len(kept) < 512:
                        kept.append(replace(state))
                case b"Q":
                    if kept:
                        state = kept.pop()
                case b"cm":
                    state.place = _times(matrix(), state.place)
                case b"BT":
                    text = line = _SAME
                case b"Tf":
                    state.size = number(-1)
                    if len(given) > 1 and isinstance(given[-2], str):
                        state.font = self._font(whole.get(whole.get(resources, "Font"), given[-2]))
                case b"Tc":
                    state.letters = number(-1)
                case b"Tw":
                    state.words = number(-1)
                case b"Tz":
                    state.wide = number(-1) / 100
                case b"TL":
                    state.leading = number(-1)
                case b"Ts":
                    state.rise = number(-1)
                case b"Tm":
                    text = line = matrix()
                case b"Td" | b"TD":
                    if one == b"TD":
                        state.leading = -number(-1)
                    text = line = next_line(number(-2), number(-1))
                case b"T*":
                    text = line = next_line(0.0, -state.leading)
                case b"Tj" | b"'" | b'"':
                    if one == b'"':
                        state.words, state.letters = number(-3), number(-2)
                    if one != b"Tj":
                        text = line = next_line(0.0, -state.leading)
                    show(given[-1] if given else None)
                case b"TJ":
                    for piece in given[-1] if given and isinstance(given[-1], list) else []:
                        if isinstance(piece, int | float):
                            text = _times((1.0, 0.0, 0.0, 1.0, -piece / 1000 * state.size * state.wide, 0.0), text)
                        else:
                            show(piece)
                case b"BDC" | b"BMC":
                    about = given[-1] if given and one == b"BDC" else None
                    about = whole.get(whole.get(resources, "Properties"), about) if isinstance(about, str) else about
                    means = whole.get(about, "ActualText")
                    marks.append(text_of(means) if isinstance(means, bytes) else None)
                    if isinstance(means, bytes):
                        self._place(marks[-1] or "", state, text, text)
                case b"EMC":
                    if marks:
                        marks.pop()
                case b"Do":
                    if given and isinstance(given[-1], str) and deep < _DEEPEST_FORM:
                        self._form(whole.get(whole.get(resources, "XObject"), given[-1]), resources, state.place, deep)
                case b"ID":
                    # A small picture, which can have any bytes.
                    ends = _PICTURE_ENDS.search(data, reader.at)
                    reader.at = ends.end() if ends else len(data)
            given.clear()

    def _font(self, about: Any) -> Font:
        key = id(about)
        if key not in self._fonts:
            self._fonts[key] = font_of(self.whole, about)
        return self._fonts[key]

    def _form(self, form: Any, resources: Any, place: _Matrix, deep: int) -> None:
        if not isinstance(form, Stream) or self.whole.get(form, "Subtype") != "Form":
            return
        own = self.whole.get(form, "Matrix")
        if isinstance(own, list) and len(own) == 6 and all(isinstance(one, int | float) for one in own):
            place = _times(tuple(float(one) for one in own), place)  # type: ignore[arg-type]
        self.draw(form.data(), self.whole.get(form, "Resources") or resources, place, deep + 1)

    def _show(self, piece: bytes, state: _State, text: _Matrix, is_meant_otherwise: bool) -> _Matrix:
        letters, start, width = [], text, 0.0
        for letter, wide, is_space in state.font.read(piece):
            step = wide * state.font.scale * state.size + state.letters + (state.words if is_space else 0.0)
            # Letters that stand far apart are words that have no space between them.
            if letters and state.letters > 0.6 * abs(state.size):
                letters.append(" ")
            letters.append(letter)
            width += step * state.wide
        end = _times((1.0, 0.0, 0.0, 1.0, width, 0.0), text)
        if not is_meant_otherwise:
            self._place("".join(letters), state, start, end)
        return end

    def _place(self, letters: str, state: _State, start: _Matrix, end: _Matrix) -> None:
        first, last = _times(start, state.place), _times(end, state.place)
        long = math.hypot(first[0], first[1])
        way = (first[0] / long, first[1] / long) if long else (1.0, 0.0)
        size = abs(state.size) * (math.hypot(first[2], first[3]) or long or 1.0)
        shown = "".join(one if one >= " " or one in "\t\n" else "" for one in letters)
        self.lines.add(shown.replace("\n", " "), (first[4], first[5]), (last[4], last[5]), size, way)


def text_on(whole: Document, page: dict[str, Any]) -> str:
    parts = whole.look(page.get("Contents"))
    streams = [whole.look(one) for one in parts] if isinstance(parts, list) else [parts]
    data = b"\n".join(stream.data() for stream in streams if isinstance(stream, Stream))
    drawn = _Page(whole)
    drawn.draw(data, whole.get(page, "Resources"), _SAME)
    return drawn.lines.text()
