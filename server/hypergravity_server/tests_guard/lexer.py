"""A token index. Comments are left out and quoted text stays in one piece."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterator

JS = frozenset({"js", "jsx", "mjs", "cjs", "ts", "tsx", "mts", "cts"})
_NESTED = frozenset({"swift", "rs", "kt", "kts"})  # Their comments may hold comments.
_BRACES = r"(?:[^{}]|\{[^{}]*\})*"
_PARENS = r"(?:[^()]|\((?:[^()]|\([^()]*\))*\))*"


def _pattern(language: str) -> re.Pattern[str]:
    """Words and marks without a group. What needs a second look is in the group."""
    text = r'"(?:\\.|[^"\\\n])*"'
    quote = r"'(?:\\.|[^'\\\n])*'"
    special = [r"\n", r"//[^\n]*", r"/\*", '"""', r"`(?:\\[\s\S]|\$\{" + _BRACES + r"\}|[^`\\])*`"]
    if language == "swift":
        text = r'"(?:\\\(' + _PARENS + r'\)|\\.|[^"\\\n])*"'
        special.append(r'#+"(?:"")?')
    elif language == "rs":
        quote = r"'(?:\\[^\n][^'\n]*|[^'\\\n])'"
        special.append(r'\bb?r#*"')
    elif language in {"kt", "kts"}:
        text = r'"(?:\$\{' + _BRACES + r'\}|\\.|[^"\\\n])*"'
        special[-1] = r"`[^`\n]*`"
    elif language == "rb":
        text = r'"(?:#\{' + _BRACES + r'\}|\\[\s\S]|[^"\\])*"'
        special = [r"\n", r"\#[^\n]*", "/"]
    elif language in JS:
        special.append("/")
    return re.compile(rf"(?P<x>{'|'.join(special)})|[\w$]+|{text}|{quote}|===?|!==?|<=|>=|=>|:=|::|&&|\|\||\S")


_PATTERNS: dict[str, re.Pattern[str]] = {}
_COMMENT = re.compile(r"/\*|\*/")
_REGEX = re.compile(r"/(?![/*])(?:\\.|\[(?:\\.|[^\\\]\n])*\]|[^\\/\n\[])+/[a-z]*")
_OPEN = {"(": ")", "[": "]", "{": "}"}
_CLOSE = {")", "]", "}"}


def _comment_end(source: str, start: int, nested: bool) -> int:
    depth = 0
    for mark in _COMMENT.finditer(source, start):
        depth += 1 if mark[0] == "/*" and (nested or not depth) else -1 if mark[0] == "*/" else 0
        if not depth:
            return mark.end()
    return len(source)


class Tokens:
    def __init__(self, source: str, language: str) -> None:
        self.language = language
        self.source = source
        self.words: list[str] = []
        self.starts: list[int] = []
        self.lines: list[int] = []
        self.pair: dict[int, int] = {}
        self._comments: list[tuple[int, int]] = []
        words, starts, lines = self.words, self.starts, self.lines
        pattern = _PATTERNS.setdefault(language, _pattern(language)) if language not in _PATTERNS else _PATTERNS[language]
        offset, line = 0, 1
        while offset < len(source):
            for match in pattern.finditer(source, offset):
                if match.lastgroup is None:
                    words.append(match[0])
                    starts.append(match.start())
                    lines.append(line)
                    continue
                word, start = match[0], match.start()
                if word == "\n":
                    line += 1
                    continue
                end = self._special(word, start, match.end())
                if end > 0:
                    words.append(source[start:end])
                    starts.append(start)
                    lines.append(line)
                else:
                    end = -end
                    self._comments.append((start, end))
                line += source.count("\n", start, end)
                if end != match.end():
                    offset = end
                    break
            else:
                break
        self._pairs(language == "rb")

    def _special(self, word: str, start: int, stop: int) -> int:
        """Where it ends. Less than zero for a comment."""
        source = self.source
        if word[:2] == "//" or word[0] == "#" and self.language == "rb":
            return -stop
        if word == "/*":
            return -_comment_end(source, start, self.language in _NESTED)
        if word == '"""':
            end = source.find(word, stop)
            return end + 3 if end >= 0 else len(source)
        if word == "/":
            if not self.words or self.words[-1] in {"=", "(", "[", ",", ":", "return", "=>", "{", "&&", "||", "!"}:
                if regex := _REGEX.match(source, start):
                    return regex.end()
        elif word[-1] == '"':  # Raw text ends with as many number signs as it starts with.
            close = word[word.index('"'):] + "#" * word.count("#")
            end = source.find(close, stop)
            return end + len(close) if end >= 0 else len(source)
        return stop

    def _pairs(self, ruby: bool) -> None:
        stack: list[int] = []
        words, pair = self.words, self.pair
        for i, word in enumerate(words):
            if word in _OPEN or ruby and self._opens(i):
                stack.append(i)
            elif (word in _CLOSE or ruby and word == "end") and stack and word == _OPEN.get(words[stack[-1]], "end"):
                left = stack.pop()
                pair[left] = i
                pair[i] = left

    def _opens(self, i: int) -> bool:
        word = self.words[i]
        if word in {"def", "class", "module", "begin", "case", "do"}:
            return True
        return word in {"if", "unless", "for", "while", "until"} and (
            not i or self.words[i - 1] == ";" or self.lines[i - 1] < self.lines[i])

    def line(self, i: int) -> int:
        return self.lines[i] if i < len(self.lines) else self.lines[-1] if self.lines else 1

    def at(self, i: int) -> str:
        return self.words[i] if 0 <= i < len(self.words) else ""

    def end_of_line(self, first: int, stop: int) -> int:
        lines, words = self.lines, self.words
        for i in self.top(first, stop):
            if words[i] == ";" or i > first and lines[i] != lines[i - 1]:
                return i
        return stop

    def text(self, first: int, stop: int) -> str:
        if first >= stop:
            return ""
        start, end = self.starts[first], self.starts[stop - 1] + len(self.words[stop - 1])
        text = self.source[start:end]
        for a, b in self._comments[bisect_left(self._comments, (start, 0)):]:
            if a >= end:
                break
            text = text[:a - start] + re.sub(r"[^\n]", " ", text[a - start:b - start]) + text[b - start:]
        return text

    def top(self, first: int, stop: int) -> Iterator[int]:
        """Skip over the insides of balanced brackets."""
        pair = self.pair
        while first < stop:
            yield first
            right = pair.get(first, first)
            first = (right if right > first else first) + 1

    def args(self, first: int, stop: int) -> list[tuple[int, int]]:
        args = []
        for i in self.top(first, stop):
            if self.words[i] == ",":
                args.append((first, i))
                first = i + 1
        if first < stop:
            args.append((first, stop))
        return args
