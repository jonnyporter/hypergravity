"""What a change did to everything that is not a test. It can explain why a check had to go."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from functools import cached_property

_WORD = re.compile(r"[^\W\d]\w*")
_VALUE = re.compile(r'"((?:\\.|[^"\\\n]){3,})"' + r"|'((?:\\.|[^'\\\n]){3,})'|(?<![\w.])(\d[\d_]*\.\d+|\d[\d_]+)\b")
_CALL = re.compile(r"\b([^\W\d]\w*)\s*\(")
_PLACED = re.compile(r"(\w+)\W{0,4}(?:" + _VALUE.pattern + ")")
NAMED = re.compile(
    r"\b(?:func|function\*?|def|fn|fun|class|struct|enum|protocol|interface|trait|actor|extension|impl|type|typealias|macro|void)"
    r"\s+`?([^\W\d]\w*)")
_FIELD = re.compile(
    r"\s*(?:(?:export|default|public|private|internal|fileprivate|open|final|static|override|lazy|weak|readonly|pub|@\w+(?:\([^)]*\))?)\s+)*"
    r"(?:(?:let|var|const|val)\s+)?([^\W\d]\w*)\??\s*(?::(?!:)|=(?!=))")
_METHOD = re.compile(r"\s*(?:[\w<>\[\],.?*&]+\s+)*([^\W\d]\w*)\s*\([^;]*(?:\{|=>)\s*$")
_CASE = re.compile(r"\s*(?:indirect\s+)?case\s+(.*)")
_LABEL = re.compile(r"([^\W\d]\w*)\s*(?:\??:(?!:)|=(?!=))")
_FLOW = frozenset("if for while switch catch else guard return do try with elif match when unless until except case let var const".split())
_TYPE = re.compile(r"\b(?:class|struct|enum|protocol|interface|trait|actor|extension|impl|type)\b|=\s*\{\s*$")
_COMMENT = re.compile(r"\s*(?://|#(?!\[|!|if)|/?\*|\"\"\")")
_SOURCE = re.compile(r"\.(?!(?:md|txt|lock|rst|adoc|svg|csv|log|patch|diff)$)\w+$|(?:^|/)(?:Makefile|Dockerfile|Rakefile|justfile)$")
_UNORDERED = re.compile(r"\b(?:frozen)?set\(|\b(?:Hash|Frozen)?Set\b|\bkeys\(\)|\.values\b")
_LIMIT = 2_000_000  # Characters of code that are read to see what a function uses.


def _lines(text: str, other: set[str]) -> Iterator[tuple[str, list[tuple[int, str]]]]:
    """The lines that the other version does not have, each with the lines it stands under."""
    above: list[tuple[int, str]] = []
    for line in text.splitlines():
        body = line.lstrip()
        if not body:
            continue
        closing = body[0] in ")]}"
        if not closing:
            depth = len(line) - len(body)
            while above and above[-1][0] >= depth:
                above.pop()
        if line not in other and not _COMMENT.match(line):
            yield line, above
        if not closing:
            above.append((depth, line))


def _names(line: str, above: list[tuple[int, str]]) -> list[str]:
    """What a line declares for others. The variables of a function are its own business."""
    if match := NAMED.search(line):
        return [match[1]]
    inside = above[-1][1] if above else ""
    if match := _CASE.match(line):
        return _WORD.findall(re.sub(r"\([^)]*\)|=\s*[^,]*", "", match[1])) if "enum" in inside else []
    if (match := _METHOD.match(line)) and match[1] not in _FLOW:
        return [match[1]]
    if (not inside or _TYPE.search(inside)) and (match := _FIELD.match(line)):
        return [match[1]]
    return []


class Code:
    def __init__(self, before: Mapping[str, str], after: Mapping[str, str], tests: set[str]) -> None:
        self._paths = {p.rsplit("/", 1)[-1].split(".")[0] for p in before.keys() & after.keys() if p not in tests and before[p] != after[p]}
        self._files = [(before.get(p, ""), after.get(p, "")) for p in before.keys() | after.keys()
                       if p not in tests and before.get(p) != after.get(p) and _SOURCE.search(p)]
        self._deleted = {p.rsplit("/", 1)[-1] for p in before.keys() - after.keys()} - {p.rsplit("/", 1)[-1] for p in after}
        self._after = [new for _, new in self._files if new]
        self._texts = {p: text for p, text in after.items() if p not in tests and before.get(p) != text and _SOURCE.search(p)}
        self._lost: dict[tuple[str, bool], bool] = {}
        self._tests = [after[p] for p in tests if p in after]
        self.renamed: set[str] = set()

    @cached_property
    def _read(self) -> tuple[set[str], ...]:
        declared: set[str] = set()
        calls: set[str] = set()
        labels: set[str] = set()
        touched: set[str] = set()
        values: tuple[set[str], set[str]] = set(), set()
        places: tuple[dict[str, set[str]], set[str]] = {}, set()
        seen: set[tuple[str, bool]] = set()
        for old, new in self._files:
            for side, text, other in ((0, old, new), (1, new, old)):
                for line, above in _lines(text, set(other.splitlines())):
                    names = _names(line, above)
                    if side == 0:
                        declared.update(names)
                        calls.update(n for n in names if f"{n}(" in line or f"{n}<" in line)
                        if names and "(" in line:
                            labels.update(_LABEL.findall(line))
                    touched.update(names)
                    for _, outer in above:
                        if (outer, outer is above[-1][1]) not in seen:
                            seen.add((outer, outer is above[-1][1]))
                            touched.update(_names(outer, []) if not _TYPE.search(outer) or outer is above[-1][1] else ())
                    if not (told := [a or b or c for a, b, c in _VALUE.findall(line)]):
                        continue
                    values[side].update(told)
                    for place, a, b, c in _PLACED.findall(line):
                        if side:
                            places[1].add(place)
                        else:
                            places[0].setdefault(a or b or c, set()).add(place)
        replaced = {v for v, where in places[0].items() if where & places[1]}
        return declared, labels, touched, *values, values[0] - values[1] - replaced, calls

    @property
    def changed(self) -> bool:
        """Anything but a comment is different."""
        return bool(self._read[2] or self._read[3] or self._read[4]) or any(
            next(_lines(a, set(b.splitlines())), None) for old, new in self._files for a, b in ((old, new), (new, old)))

    def asks(self, name: str) -> bool:
        """Changed code names this setting."""
        return any(name in new for _, new in self._files)

    @cached_property
    def unordered(self) -> bool:
        """The code came to use something that has no order."""
        return any(_UNORDERED.search(line) for old, new in self._files for line, _ in _lines(new, set(old.splitlines())))

    @cached_property
    def _touched(self) -> set[str]:
        """The functions and types that differ, and those in the same files that use them."""
        touched = {n for n in self._read[2] if len(n) > 2}
        if sum(len(new) for _, new in self._files) > _LIMIT:
            return touched
        users: list[tuple[str, set[str]]] = []
        for _, new in self._files:
            name, words, depth = "", set[str](), 0
            for line in new.splitlines():
                body = line.lstrip()
                if match := NAMED.search(line) or _METHOD.match(line):
                    if match[1] not in _FLOW and (len(line) - len(body) <= depth or not name):
                        name, words, depth = match[1], set(), len(line) - len(body)
                        users.append((name, words))
                    elif match[1] not in _FLOW:
                        name, words, depth = match[1], set(), len(line) - len(body)
                        users.append((name, words))
                words.update(_WORD.findall(line))
        for _ in range(3):
            more = {name for name, words in users if name not in touched and words & touched}
            if not more:
                break
            touched |= more
        return touched

    def gone(self, text: str) -> bool:
        """It names something that was taken out of the code, and that nothing in the change mentions any more."""
        declared, labels = self._read[:2]
        if any(name in text for name in self._deleted):
            return True
        if not (declared or labels):
            return False
        words = set(_WORD.findall(text))
        if any(self._missing(w + "(") for w in {m[1] for m in _CALL.finditer(text)} & self._read[6] if len(w) > 2 and w not in self.renamed):
            return True
        return any(self._missing(w) for w in words & declared if len(w) > 2 and w not in self.renamed) or any(
            self._missing(w) for w in words & labels if len(w) > 3 and re.search(rf"\b{w}\s*[:=](?!=)", text))

    @cached_property
    def _retired(self) -> set[str]:
        return {n.lower().replace("_", "") for n in self._read[0] if self._missing(n)}

    def retired(self, label: str) -> bool:
        """The name of a test says a name that the code does not have any more."""
        words = [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", label)]
        pairs = {"".join(words[i:i + n]) for n in (2, 3) for i in range(len(words) - n + 1)} - {"tests", "itis"}
        return any(p in name for p in pairs if len(p) > 7 for name in self._retired)

    def text_gone(self, text: str, setting: str = "") -> bool:
        """Words or numbers in it were written in the code, and are not there any more. Nothing came in their place.

        What only stands in the setting of a check counts when the tests don't use it any more either.
        """
        if not self._read[5]:
            return False
        for part, tests in ((text, False), (setting, True)):
            words = [v for v in _texts(part) if not v.isdigit() or len(v) > 3]  # A short number is often the same by chance.
            whole = "\0".join(words)
            if any(v in words or re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", whole)
                   for v in self._read[5] if v in whole and self._missing(v, tests)):
                return True
        return False

    def text_new(self, before: str, expected: str) -> bool:
        """The words or numbers that it expects now, and did not before, came into the code with the change."""
        added, known = self._read[4] - self._read[3], set(_texts(before))
        return any(v in added and v not in known for v in _texts(expected))

    def _missing(self, word: str, tests: bool = True) -> bool:
        """Nothing in the change has it any more. A name that the tests still use is there, though it may stand in another file."""
        if (word, tests) not in self._lost:
            whole = re.compile(r"(?<!\w)" + (re.escape(word[:-1]) + r"\s*[(<]" if word[-1] == "(" else re.escape(word) + r"(?!\w)"))
            self._lost[word, tests] = not any(
                word.rstrip("(") in text and whole.search(text) for text in self._after + (self._tests if tests else []))
        return self._lost[word, tests]

    def touched(self, names: Iterable[str]) -> bool:
        """The change is in what the test uses."""
        return not self._touched.isdisjoint(names)

    def stays_in(self, name: str, module: str) -> bool:
        """The module still has this function, and is part of the change."""
        return any(_is(p, module) and re.search(rf"\b(?:def|function|const|class|func)\s+{re.escape(name)}\b", new)
                   for p, new in self._texts.items())

    def has_file(self, module: str) -> bool:
        return any(_is(p, module) for p in self._texts)

    def declares(self, name: str) -> bool:
        """A function of this name stands in a file of the change."""
        return any(re.search(rf"\bfunc\s+{re.escape(name)}\b", new) for new in self._after)

    def edited_file(self, name: str) -> bool:
        return name.split(".")[0] in self._paths

    def edited(self, name: str) -> bool:
        """A function that was there before is written in another way now."""
        return name in self._read[2] and any(re.search(rf"\b{re.escape(name)}\b", old) and name in new for old, new in self._files)


def _is(path: str, module: str) -> bool:
    """Whether a module, as an import writes it, is this file."""
    parts = [p for p in re.split(r"[./]+", module) if p and p != "index"]
    words = [p for p in re.split(r"[./]+", path)[:-1] if p not in {"index", "__init__"}]
    return bool(parts) and words[-len(parts):] == parts


def _texts(value: str) -> list[str]:
    return [a or b or c for a, b, c in _VALUE.findall(value)]
