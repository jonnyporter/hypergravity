"""A token index. Comments become spaces and quoted text stays in one piece."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterator

_WORD = re.compile(
    r"[\w$]+|===?|!==?|<=|>=|=>|:=|::|&&|\|\||//|/\*|[^\s]"
)
_COMMENT = re.compile(r"/\*|\*/")
_QUOTED = {
    mark: re.compile(r"(?:\\[\s\S]|[^\\" + mark + r"])*" + mark)
    for mark in "'\"`"
}
_RAW = re.compile(r'(?:br|r)?(#+)("""|")')
_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\\\]\n])*\]|[^\\/\n\[])+/[a-z]*")
_OPEN = {"(": ")", "[": "]", "{": "}"}
JS = {"js", "jsx", "mjs", "cjs", "ts", "tsx", "mts", "cts"}


def _block_end(source: str, start: int, nested: bool) -> int:
    depth = 1
    for mark in _COMMENT.finditer(source, start + 2):
        if mark[0] == "*/":
            depth -= 1
            if not depth:
                return mark.end()
        elif nested:
            depth += 1
    return len(source)


class Tokens:
    def __init__(self, source: str, language: str) -> None:
        self.language = language
        self.words: list[str] = []
        self.starts: list[int] = []
        self.pair: dict[int, int] = {}
        self.breaks = [m.start() for m in re.finditer("\n", source)]
        stack: list[int] = []
        parts: list[str] = []
        ruby = language == "rb"
        copied = offset = 0
        while match := _WORD.search(source, offset):
            start, offset = match.span()
            word = match[0]
            if (word == "#" if ruby else word in {"//", "/*"}):
                if word == "/*":
                    offset = _block_end(source, start, language in {"swift", "rs", "kt"})
                else:
                    offset = source.find("\n", start)
                    if offset < 0:
                        offset = len(source)
                parts.extend((source[copied:start], re.sub(r"[^\n]", " ", source[start:offset])))
                copied = offset
                continue

            if word in {"r", "br", "#"} and language in {"rs", "swift"} and (
                raw := _RAW.match(source, start)
            ):
                end = raw[2] + raw[1]
                close = source.find(end, raw.end())
                offset = close + len(end) if close >= 0 else len(source)
            elif word == '"' and source.startswith('"""', start):
                close = source.find('"""', start + 3)
                offset = close + 3 if close >= 0 else len(source)
            elif word in _QUOTED:
                if word == "'" and language == "rs" and not source.startswith("'", offset + 1):
                    pass  # A lifetime, for example 'static.
                elif quoted := _QUOTED[word].match(source, offset):
                    offset = quoted.end()
            elif word == "/" and (language in JS or ruby) and (
                not self.words or self.words[-1] in {"=", "(", "[", ",", ":", "return", "=>"}
            ):
                if regex := _REGEX.match(source, start):
                    offset = regex.end()
            word = source[start:offset]
            i = len(self.words)
            if word in _OPEN or ruby and self._ruby_opener(word, start):
                stack.append(i)
            elif stack and word == _OPEN.get(self.words[stack[-1]], "end"):
                left = stack.pop()
                self.pair[left] = i
                self.pair[i] = left
            self.words.append(word)
            self.starts.append(start)
        self.source = "".join(parts) + source[copied:]

    def _ruby_opener(self, word: str, start: int) -> bool:
        if word in {"def", "class", "module", "begin", "case", "do"}:
            return True
        if word in {"if", "unless", "for", "while", "until"}:
            return not self.words or self.words[-1] == ";" or self.line(-1) < self._line(start)
        return False

    def _line(self, offset: int) -> int:
        return bisect_left(self.breaks, offset) + 1

    def line(self, i: int) -> int:
        return self._line(self.starts[i])

    def at(self, i: int) -> str:
        return self.words[i] if 0 <= i < len(self.words) else ""

    def end_of_line(self, first: int, stop: int) -> int:
        for i in self.top(first, stop):
            if self.words[i] == ";" or (i > first and self.line(i) != self.line(i - 1)):
                return i
        return stop

    def text(self, first: int, stop: int) -> str:
        if first >= stop:
            return ""
        return self.source[self.starts[first]:self.starts[stop - 1] + len(self.words[stop - 1])]

    def top(self, first: int, stop: int) -> Iterator[int]:
        """Skip over the insides of balanced brackets."""
        while first < stop:
            yield first
            first = max(first, self.pair.get(first, first)) + 1

    def args(self, first: int, stop: int) -> list[tuple[int, int]]:
        args = []
        for i in self.top(first, stop):
            if self.words[i] == ",":
                args.append((first, i))
                first = i + 1
        if first < stop:
            args.append((first, stop))
        return args
