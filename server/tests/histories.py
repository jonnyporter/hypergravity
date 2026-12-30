"""Random histories with real Git, in which each line secretly carries why it is there.

Sessions work in folders of their own and a person works in between, by hand and with Git. Nothing that is
under test ever sees a `Row`. To look at many: `python tests/histories.py <first seed> <how many>`.
"""

from __future__ import annotations

import multiprocessing
import os
import random
import re
import signal
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import traceback
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from functools import cache, partial
from pathlib import Path
from unittest.mock import patch

from hypergravity_server.origins import Origin, Origins
from hypergravity_server.origins.history import Reader, head_of
from hypergravity_server.origins.patience import at_most


class Notes(Origins):
    """Reads what is new in Git right here. Starting a program for it takes longer than these small histories do."""

    # Where each folder is, for as long as many lines are asked for and nothing moves.
    heads: dict[str, str] | None = None

    def _read_up_to(self, project: str, patience: float | None) -> str:
        head = (self.heads or {}).get(project) or head_of(project)
        if self.heads is not None:
            self.heads[project] = head
        with self._lock:
            if head and head not in self._journal.trees():
                Reader(self._journal, project, self._indexed(), {}).read()
                self._pages.clear()
        return head


@dataclass(frozen=True, slots=True)
class Row:
    text: str
    # What can be said to be the reason for it. More than one only where nobody could tell them apart.
    why: frozenset[str]
    # A new reason gives it a new number. The second one counts the parts of a line that was split.
    id: tuple[int, int]
    # Everything that was ever done to it, and how.
    past: frozenset[str] = frozenset()
    tags: frozenset[str] = frozenset()

    def after(self, text: str, tag: str, label: str) -> Row:
        return replace(self, text=text, tags=self.tags | {tag}, past=self.past | {label})


type Rows = tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class File:
    id: int
    rows: Rows

    @property
    def text(self) -> str:
        return "".join(row.text + "\n" for row in self.rows)


type Tree = dict[str, File]


# What people write


@cache
def paragraphs() -> list[list[str]]:
    """Parts of real programs. Many of them have the same short lines."""
    folder = Path(sysconfig.get_path("stdlib"))
    found = []
    names = "argparse bdb calendar cmd codecs configparser csv dis fileinput fractions ftplib gettext gzip heapq imaplib inspect" \
        " mailbox nntplib numbers optparse pdb pickle plistlib poplib pprint profile queue sched selectors shelve shlex smtplib" \
        " statistics tabnanny tarfile textwrap timeit trace turtle uuid wave zipapp"  # fmt: skip
    for number, name in enumerate(names.split()):
        path = folder / f"{name}.py"
        if not path.exists():
            continue
        text = path.read_text(errors="replace").expandtabs(4)
        for part in re.split(r"\n\s*\n", text):
            lines = [line.rstrip() for line in part.split("\n") if line.strip()]
            if lines and len(lines) < 40 and max(map(len, lines)) < 110:
                found.append(_with_braces(lines) if number % 2 else lines)
    return found


def _indent(text: str) -> int:
    return len(text) - len(text.lstrip())


def _with_braces(lines: list[str]) -> list[str]:
    found: list[str] = []
    open_at: list[int] = []
    for line in lines:
        while open_at and _indent(line) <= open_at[-1]:
            found.append(" " * open_at.pop() + "}")
        if line.endswith(":") and re.match(r"\s*(if|for|while|def|class|with|try|else|elif|except|finally)\b", line):
            open_at.append(_indent(line))
            line = line[:-1] + " {"
        found.append(line)
    return found + [" " * at + "}" for at in reversed(open_at)]


# What a formatter does

_GROUP = re.compile(r"^(\s*)([^\s#'\"].*?[\w\]])\((.+)\)([:;,]?| \{)$")


def wrap(text: str) -> list[str] | None:
    """One line into several, one for each argument."""
    found = _GROUP.match(text)
    if not found or "'" in text or '"' in text or "#" in text:
        return None
    parts, depth, last = [], 0, 0
    for at, sign in enumerate(found[3]):
        depth += (sign in "([{") - (sign in ")]}")
        if depth < 0:
            return None
        if sign == "," and not depth:
            parts.append(found[3][last : at + 1].strip())
            last = at + 1
    parts.append(found[3][last:].strip())
    if depth or len(parts) < 2 or not parts[-1] or " for " in parts[-1]:
        return None
    space = found[1]
    return [f"{space}{found[2]}(", *(f"{space}    {part}" for part in parts[:-1]), f"{space}    {parts[-1]},", f"{space}){found[4]}"]


def unwrap(texts: list[str]) -> int:
    """How many lines a formatter would make one of."""
    if not texts or not texts[0].endswith("(") or "#" in texts[0]:
        return 0
    base = _indent(texts[0])
    for count, line in enumerate(texts[1:30], 1):
        if re.match(r"\s*\)[:;,]?( \{)?$", line) and _indent(line) == base:
            return count + 1 if count > 1 else 0
        if _indent(line) <= base or not line.strip() or "#" in line:
            return 0
    return 0


class World:
    """One repository, some sessions and a person."""

    def __init__(self, folder: Path, seed: int, sizes: tuple[int, int] = (30, 120)) -> None:
        self.random = random.Random(seed)
        self.folder = folder
        self.main = folder / "main"
        self.main.mkdir(parents=True)
        self.clock = 1_700_000_000.0
        self.numbers = 0
        self.workers: dict[str, str] = {}
        # In which commits a reason came into a history.
        self.carried: dict[str, set[str]] = defaultdict(set)
        self.trees: dict[str, Tree] = {}
        self.parents: dict[str, str] = {}
        self.now: dict[Path, Tree] = {self.main: {}}
        self.heads: dict[Path, str] = {}
        self.landings: dict[Path, list[str]] = defaultdict(list)
        self.reverts: list[tuple[str, str]] = []
        self.log: list[str] = []
        self.unused: list[list[str]] = []
        self.database = folder / "origins.sqlite"
        self._patch = patch("time.time", lambda: self.clock)
        self._patch.start()
        self.notes = Notes(self.database)
        self.git(self.main, "init", "-q", "-b", "main")
        for _ in range(self.random.randint(1, 3)):
            label = self.label("h")
            for _ in range(self.random.randint(1, 3)):
                rows: Rows = ()
                while len(rows) < self.random.randint(*sizes):
                    rows += (*self.block(label), self.row("", label))
                self.put(self.main, {**self.now[self.main], self.name(): File(self.number(), rows)})
            self.commit(self.main, "Import")

    def close(self) -> None:
        self.notes.close()
        self._patch.stop()

    # Small things

    def number(self) -> int:
        self.numbers += 1
        return self.numbers

    def label(self, kind: str) -> str:
        return f"{kind}{self.number()}"

    def name(self) -> str:
        folder = self.random.choice(["", "core/", "app/", "app/views/"])
        return f"{folder}{self.random.choice(['store', 'parser', 'window', 'client', 'report'])}{self.number()}.txt"

    def row(self, text: str, label: str) -> Row:
        return Row(text, frozenset([label]), (self.number(), 0), frozenset([label]))

    def block(self, label: str, space: int = 0) -> Rows:
        """Nothing twice, because then nobody could say whether it is a copy."""
        if not self.unused:
            self.unused = self.random.sample(paragraphs(), len(paragraphs()))
        lines = self.unused.pop()
        by = space - min(map(_indent, lines))
        return tuple(self.row(" " * (_indent(line) + by) + line.lstrip(), label) for line in lines)

    def git(self, folder: Path, *args: str, may_fail: bool = False) -> str | None:
        self.clock += 7
        date = f"{int(self.clock)} +0100"
        done = subprocess.run(
            ["git", "-c", "user.name=Robin", "-c", "user.email=r@example.org", "-c", "commit.gpgsign=false", "-c", "gc.auto=0",
             "-c", "core.hooksPath=/dev/null", "-c", "core.fsync=none", "-c", "advice.detachedHead=false", *args],
            cwd=folder, capture_output=True, stdin=subprocess.DEVNULL,
            env={"PATH": os.environ["PATH"], "HOME": str(self.folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_EDITOR": "true",
                 "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date, "LC_ALL": "C"},
        )  # fmt: skip
        if done.returncode:
            assert may_fail, (args, done.stdout, done.stderr)
            return None
        return done.stdout.decode(errors="surrogateescape").rstrip("\n")

    def put(self, folder: Path, tree: Tree) -> list[tuple[str, str | None, str | None]]:
        """Writes what is different, and says what that was."""
        old = self.now[folder]
        told = []
        for path in sorted({*old, *tree}):
            before = old[path].text if path in old else None
            after = tree[path].text if path in tree else None
            if before == after:
                continue
            place = folder / path
            if after is None:
                place.unlink()
            else:
                place.parent.mkdir(parents=True, exist_ok=True)
                place.write_text(after, newline="\n")  # What the notes are told, also on Windows.
            told.append((path, before, after))
        self.now[folder] = tree
        return told

    # What is done to files. Each gives the new tree, or nothing when it doesn't fit.

    def pick(self, tree: Tree, least: int = 1) -> str | None:
        fits = [path for path in sorted(tree) if len(tree[path].rows) >= least]
        return self.random.choice(fits) if fits else None

    def part(self, rows: Rows, most: int = 16) -> tuple[int, int] | None:
        """A group of lines without an empty one before or after it. Mostly a whole one."""
        starts = [i for i, row in enumerate(rows) if row.text.strip()]
        if not starts:
            return None
        i = j = self.random.choice(starts)
        if self.random.random() < 0.75:
            while i and rows[i - 1].text.strip() and j - i < most:
                i -= 1
            while j + 1 < len(rows) and rows[j + 1].text.strip() and j - i < most:
                j += 1
        else:
            j = min(len(rows) - 1, i + self.random.randint(0, 6))
            while not rows[j].text.strip():
                j -= 1
        return i, j + 1

    def gap(self, rows: Rows) -> int:
        """Where something can come in. Mostly between two groups."""
        natural = [i for i, row in enumerate(rows) if not row.text.strip()]
        if natural and self.random.random() < 0.8:
            return self.random.choice(natural)
        return self.random.randint(0, len(rows))

    def place(self, rows: Rows, at: int, new: Rows) -> Rows:
        """Puts lines there, with an empty line next to them where groups are apart."""
        apart = at == len(rows) or not rows[at].text.strip()
        label = next(iter(new[0].past - new[0].why), next(iter(new[0].why)))
        return (*rows[:at], *((self.row("", label),) if apart and at else ()), *new, *rows[at:])

    def shifted(self, rows: Rows, by: int, tag: str, label: str) -> Rows:
        by = max(by, -min((_indent(row.text) for row in rows if row.text), default=0))
        if not by:
            return rows
        return tuple(row.after(" " * (_indent(row.text) + by) + row.text.lstrip(), tag, label) if row.text else row for row in rows)

    def write(self, tree: Tree, label: str) -> Tree | None:
        new = self.block(label, self.random.choice([0, 0, 4, 8]))
        for _ in range(self.random.choice([0, 0, 1, 2])):
            new = (*new, self.row("", label), *self.block(label, _indent(new[0].text)))
        if not tree or self.random.random() < 0.15:
            return {**tree, self.name(): File(self.number(), new)}
        path = self.pick(tree)
        assert path
        file = tree[path]
        return {**tree, path: replace(file, rows=self.place(file.rows, self.gap(file.rows), new))}

    def change(self, tree: Tree, label: str) -> Tree | None:
        """A few lines say something else."""
        path = self.pick(tree, 3)
        if not path:
            return None
        rows = list(tree[path].rows)
        start = self.random.randrange(len(rows))
        for i in range(start, min(len(rows), start + self.random.randint(1, 4))):
            text = self.other_text(rows[i].text)
            if text and text != rows[i].text:
                rows[i] = Row(text, frozenset([label]), (self.number(), 0), rows[i].past | {label}, frozenset(["edited"]))
        return {**tree, path: replace(tree[path], rows=tuple(rows))}

    def other_text(self, text: str) -> str | None:
        words = [found for found in re.finditer(r"[A-Za-z_]\w{2,}|\d+", text)]
        if not words:
            return None
        found = self.random.choice(words)
        kind = self.random.random()
        if kind < 0.1:
            return f"{' ' * _indent(text)}{self.random.choice(self.random.choice(paragraphs())).lstrip()}  # {self.number()}"
        if kind < 0.3 and text.endswith(")"):
            return text[:-1] + f", {self.random.choice(['strict', 'timeout', 'depth'])}={self.number()})"
        # Never something that was there before, because then nobody could see that it was changed.
        new = str(1000 + self.number()) if found[0].isdigit() else f"{self.random.choice(['limit', 'source', 'total', 'names'])}{self.number()}"
        return text[: found.start()] + new + text[found.end() :]

    def remove(self, tree: Tree, label: str) -> Tree | None:
        path = self.pick(tree, 25)
        part = self.part(tree[path].rows, 10) if path else None
        if not path or not part:
            return None
        rows = tree[path].rows
        return {**tree, path: replace(tree[path], rows=rows[: part[0]] + rows[part[1] :])}

    def move(self, tree: Tree, label: str) -> Tree | None:
        """Inside of a file or to another one, and often deeper or less deep than before."""
        path = self.pick(tree, 12)
        part = self.part(tree[path].rows) if path else None
        if not path or not part:
            return None
        rows, others = tree[path].rows, [other for other in sorted(tree) if other != path]
        block, rest = rows[part[0] : part[1]], rows[: part[0]] + rows[part[1] :]
        is_inside = not others or self.random.random() < 0.5
        tag = "moved" if is_inside else "moved to another file"
        block = tuple(row.after(row.text, tag, label) for row in block)
        block = self.shifted(block, self.random.choice([0, 0, 0, 4, -4]), tag, label)
        if is_inside:
            return {**tree, path: replace(tree[path], rows=self.place(rest, self.gap(rest), block))}
        if self.random.random() < 0.3:
            return {**tree, path: replace(tree[path], rows=rest), self.name(): File(self.number(), block)}
        to = self.random.choice(others)
        target = tree[to].rows
        return {**tree, path: replace(tree[path], rows=rest), to: replace(tree[to], rows=self.place(target, self.gap(target), block))}

    def copy(self, tree: Tree, label: str) -> Tree | None:
        path = self.pick(tree, 8)
        part = self.part(tree[path].rows) if path else None
        to = self.pick(tree)
        if not path or not part or not to:
            return None
        block = tuple(Row(row.text, row.why | {label}, (self.number(), 0), row.past | {label}, frozenset(["copied"]))
                      for row in tree[path].rows[slice(*part)])  # fmt: skip
        rows = tree[to].rows
        return {**tree, to: replace(tree[to], rows=self.place(rows, self.gap(rows), block))}

    def deepen(self, tree: Tree, label: str) -> Tree | None:
        """Puts a condition around a group."""
        path = self.pick(tree, 8)
        part = self.part(tree[path].rows) if path else None
        if not path or not part:
            return None
        rows = tree[path].rows
        block = rows[slice(*part)]
        space = " " * min(_indent(row.text) for row in block if row.text)
        head, tail = self.random.choice([("if is_ready:", None), ("if (isReady) {", "}"), ("with lock:", None), ("do {", "}")])
        inner = self.shifted(block, 4, "indented", label)
        new = (self.row(space + head, label), *inner, *((self.row(space + tail, label),) if tail else ()))
        return {**tree, path: replace(tree[path], rows=(*rows[: part[0]], *new, *rows[part[1] :]))}

    def format(self, tree: Tree, label: str) -> Tree | None:
        """A formatter over everything."""
        style = self.random.choice(["wide", "narrow", "quotes", "two", "four"])
        return {path: replace(file, rows=self.formatted(file.rows, style, label)) for path, file in tree.items()}

    def formatted(self, rows: Rows, style: str, label: str) -> Rows:
        found: list[Row] = []
        i = 0
        while i < len(rows):
            row = rows[i]
            text = row.text
            if style == "narrow" and len(text) > 45 and (parts := wrap(text)):
                found += self.split(row, parts, label)
            elif style == "wide" and (count := unwrap([row.text for row in rows[i : i + 30]])):
                found.append(self.joined(rows[i : i + count], label))
                i += count - 1
            elif style == "quotes" and "'" in text and '"' not in text and "\\" not in text:
                found.append(row.after(text.replace("'", '"'), "formatted", label))
            elif style in ("two", "four") and (space := _indent(text)):
                by = space // 2 if style == "two" else space * 2
                can = by <= 40 and (style == "four" or not space % 4)
                found.append(row.after(" " * by + text.lstrip(), "formatted", label) if can else row)
            else:
                found.append(row)
            i += 1
        return tuple(found)

    def split(self, row: Row, parts: list[str], label: str) -> list[Row]:
        return [replace(row.after(text, "split", label), id=(row.id[0], n)) for n, text in enumerate(parts)]

    def joined(self, rows: Rows, label: str) -> Row:
        inner = " ".join(row.text.strip() for row in rows[1:-1]).removesuffix(",")
        return Row(rows[0].text + inner + rows[-1].text.lstrip(), frozenset().union(*(row.why for row in rows)), rows[0].id,
                   frozenset([label]).union(*(row.past for row in rows)), frozenset(["joined"]).union(*(row.tags for row in rows)))  # fmt: skip

    def rewrap(self, tree: Tree, label: str) -> Tree | None:
        """One line into several, or several into one, by hand."""
        path = self.pick(tree)
        if not path:
            return None
        rows = tree[path].rows
        fits = [i for i, row in enumerate(rows) if wrap(row.text) or unwrap([row.text for row in rows[i : i + 30]])]
        if not fits:
            return None
        i = self.random.choice(fits)
        if parts := wrap(rows[i].text):
            new, count = self.split(rows[i], parts, label), 1
        else:
            count = unwrap([row.text for row in rows[i : i + 30]])
            new = [self.joined(rows[i : i + count], label)]
        return {**tree, path: replace(tree[path], rows=(*rows[:i], *new, *rows[i + count :]))}

    def rename(self, tree: Tree, label: str) -> Tree | None:
        """Another name for something that is defined there, in one file or in all of them."""
        path = self.pick(tree, 10)
        if not path:
            return None
        names = Counter(name for row in tree[path].rows for name in set(re.findall(r"[A-Za-z_]\w{2,}", row.text)))
        defined = {name for row in tree[path].rows for some in re.findall(r"^\s*(?:(?:def|class) (\w+)|for (\w+) in |(\w+) = )", row.text)
                   for name in some}  # fmt: skip
        fits = sorted(name for name, count in names.items() if 2 <= count <= 25 and name in defined and name not in _KEYWORDS)
        if not fits:
            return None
        old, new = self.random.choice(fits), f"{self.random.choice(['entry', 'amount', 'folder', 'reader'])}_{self.number()}"
        where = [path] if self.random.random() < 0.6 else sorted(tree)
        pattern = re.compile(rf"\b{old}\b")
        return {**tree, **{path: replace(tree[path], rows=tuple(
            row.after(pattern.sub(new, row.text), "renamed", label) if pattern.search(row.text) else row
            for row in tree[path].rows)) for path in where}}  # fmt: skip

    def rename_file(self, tree: Tree, label: str) -> Tree | None:
        path = self.pick(tree, 5)
        if not path:
            return None
        file = tree[path]
        rows = tuple(row.after(row.text, "in a renamed file", label) for row in file.rows)
        return {**{other: known for other, known in tree.items() if other != path}, self.name(): replace(file, rows=rows)}

    _OFTEN = ("write", "write", "write", "change", "change", "change", "move", "move", "remove", "copy", "deepen", "rewrap", "rename",
              "rename_file", "format")  # fmt: skip

    def changed(self, folder: Path, label: str, how: Iterable[str] = _OFTEN) -> bool:
        """Does one of these things in the folder, and tells the notes when a session did it."""
        name = self.random.choice(list(how))
        change: Callable[[Tree, str], Tree | None] = getattr(self, name)
        tree = change(self.now[folder], label)
        self.clock += self.random.randint(5, 4000)
        if tree is None:
            return False
        self.log.append(f"{label} {name} in {folder.name}")
        self.tell(folder, label, self.put(folder, tree))
        return True

    def tell(self, folder: Path, label: str, told: list[tuple[str, str | None, str | None]]) -> None:
        if label[0] == "r":
            step = f"step {self.number()}"
            for path, before, after in told:
                self.notes.wrote(folder.name, f"Request {label}", step, self.workers[label], path, before, after)

    # Git

    def commit(self, folder: Path, subject: str, *, parents: tuple[str, ...] | None = None) -> str:
        """Everything in the folder. Says which commit it is."""
        subject = f"{subject} {self.number()}"
        self.git(folder, "add", "-A")
        self.git(folder, "commit", "-q", "--allow-empty", "-m", subject)
        return self.note(folder, subject, parents)

    def note(self, folder: Path, subject: str, parents: tuple[str, ...] | None = None) -> str:
        """Remembers what is in a commit that was just made."""
        before = parents if parents is not None else (self.heads[folder],) if folder in self.heads else ()
        oid = self.git(folder, "rev-parse", "HEAD") or ""
        known = {row.id[0] for parent in before for file in self.trees[parent].values() for row in file.rows}
        for file in self.now[folder].values():
            for row in file.rows:
                if row.id[0] not in known:
                    for label in row.why:
                        self.carried[label].add(subject)
        self.trees[oid] = self.now[folder]
        if before:
            self.parents[oid] = before[0]
        self.heads[folder] = oid
        self.log.append(f"{oid[:8]} {subject} in {folder.name}")
        return oid

    def settle(self, folder: Path, tree: Tree) -> None:
        """Git did something to the folder. Where it did not do what was meant, a person puts it right."""
        there = {os.path.relpath(os.path.join(root, name), folder) for root, dirs, names in os.walk(folder)
                 for name in names if ".git" not in root.split(os.sep) and name != ".git"}  # fmt: skip
        for path in there - set(tree):
            (folder / path).unlink()
        for path, file in tree.items():
            place = folder / path
            if not place.exists() or place.read_text(errors="replace") != file.text:
                place.parent.mkdir(parents=True, exist_ok=True)
                place.write_text(file.text, newline="\n")
        self.now[folder] = tree

    def is_clean(self, folder: Path) -> bool:
        head = self.heads.get(folder)
        return head is not None and self.trees[head] is self.now[folder]


_KEYWORDS = frozenset("self None True False return class import from else elif except finally while break continue lambda yield with"
                      " assert raise pass global nonlocal async await".split())  # fmt: skip


# What a merge has to give


def merged(base: Tree, ours: Tree, theirs: Tree, settle: Callable[[Rows, Rows], Rows] | None) -> Tree | None:
    """By the hidden numbers of files and lines. `settle` is asked when both sides changed the same lines."""
    sides = [{file.id: (path, file) for path, file in tree.items()} for tree in (base, ours, theirs)]
    found: Tree = {}
    for id in dict.fromkeys(id for side in (sides[1], sides[2], sides[0]) for id in side):
        was, our, their = (side.get(id) for side in sides)
        if was is None:
            path, file = our or their or ("", File(0, ()))
        elif our is None or their is None:
            left = our or their
            if left is None or left[1] == was[1]:
                continue
            if settle is None:
                return None
            path, file = left
        else:
            path = our[0] if our[0] != was[0] else their[0]
            rows = _merged_rows(was[1].rows, our[1].rows, their[1].rows, settle)
            if rows is None:
                return None
            file = File(id, rows)
        while path in found:
            path = f"{path}.other"
        found[path] = file
    return found


def _merged_rows(base: Rows, ours: Rows, theirs: Rows, settle: Callable[[Rows, Rows], Rows] | None) -> Rows | None:
    if ours == base or theirs == base or ours == theirs:
        return theirs if ours == base else ours
    keys = [[(row.id, row.text) for row in rows] for rows in (base, ours, theirs)]
    same = [{a + d: b + d for a, b, size in SequenceMatcher(None, keys[0], side, False).get_matching_blocks() for d in range(size)}
            for side in keys[1:]]  # fmt: skip
    found: list[Row] = []
    i = o = t = 0
    for at in [*sorted(same[0].keys() & same[1].keys()), len(base)]:
        end = (same[0].get(at, len(ours)), same[1].get(at, len(theirs)))
        was, our, their = keys[0][i:at], ours[o : end[0]], theirs[t : end[1]]
        ours_changed, theirs_changed = keys[1][o : end[0]] != was, keys[2][t : end[1]] != was
        if ours_changed and theirs_changed and keys[1][o : end[0]] != keys[2][t : end[1]]:
            if settle is None:
                return None
            found += settle(our, their)
        else:
            found += their if theirs_changed else our
        found += ours[end[0] : end[0] + 1]
        i, o, t = at + 1, end[0] + 1, end[1] + 1
    return tuple(found)


def tagged(tree: Tree, known: Iterable[Tree], tag: str) -> Tree:
    """Marks the lines that come new into a history."""
    there = {(row.id, row.text) for old in known for file in old.values() for row in file.rows}
    return {path: replace(file, rows=tuple(row if (row.id, row.text) in there else replace(row, tags=row.tags | {tag}) for row in file.rows))
            for path, file in tree.items()}  # fmt: skip


# A whole history


class History(World):
    def __init__(self, folder: Path, seed: int, length: int = 40, **options: tuple[int, int]) -> None:
        super().__init__(folder, seed, **options)
        self.sessions = [self.open(n) for n in range(self.random.randint(1, 4))]
        for _ in range(length):
            self.random.choice([self.work, self.work, self.work, self.work, self.by_hand, self.land, self.land, self.revert, self.pick_one,
                                self.start_again])()  # fmt: skip

    def open(self, n: int) -> Path:
        folder = self.folder / f"session{n}"
        self.git(self.main, "worktree", "add", "-q", "-b", folder.name, str(folder), "HEAD")
        self.heads[folder] = self.heads[self.main]
        self.now[folder] = self.trees[self.heads[self.main]]
        return folder

    def start_again(self) -> None:
        """The app is closed and opened, or it looks at what is new in Git."""
        if self.random.random() < 0.5:
            self.notes.close()
            self.notes = Notes(self.database)
        else:
            self.notes.prepare(self.random.choice([self.main, *self.sessions]))

    def work(self) -> None:
        """A session does what it was asked for. Sometimes somebody changes things in its folder in between."""
        folder = self.random.choice(self.sessions)
        label = self.label("r")
        self.workers[label] = f"{folder.name} {self.random.choice('AAAB')}"
        for _ in range(self.random.randint(1, 4)):
            before = self.now[folder]
            if self.changed(folder, label) and self.random.random() < 0.07:
                self.undo(folder, before, label)
            if self.random.random() < 0.12:
                self.changed(folder, self.label("h"), ("write", "change", "change", "remove"))

    def undo(self, folder: Path, before: Tree, label: str) -> None:
        there = {(row.id, row.text) for file in self.now[folder].values() for row in file.rows}
        tree = {path: replace(file, rows=tuple(
            row if (row.id, row.text) in there else replace(row, why=row.why | {label}, past=row.past | {label}, tags=row.tags | {"undone"})
            for row in file.rows)) for path, file in before.items()}  # fmt: skip
        self.tell(folder, label, self.put(folder, tree))

    def by_hand(self) -> None:
        """The person works in the main folder."""
        for _ in range(self.random.randint(1, 3)):
            self.changed(self.main, self.label("h"))
        self.commit(self.main, "Work of my own")

    def settle_clash(self, label: str) -> Callable[[Rows, Rows], Rows]:
        def settle(ours: Rows, theirs: Rows) -> Rows:
            kind = self.random.random()
            if kind < 0.3 or not ours or not theirs:
                return ours or theirs
            if kind < 0.6:
                return theirs
            if kind < 0.8:
                return (*ours, *(row for row in theirs if row.id not in {row.id for row in ours}))
            i = self.random.randrange(len(ours))
            text = self.other_text(ours[i].text) or ours[i].text + "resolved()"
            new = Row(text, frozenset([label]), (self.number(), 0), ours[i].past.union(*(row.past for row in theirs)) | {label},
                      frozenset(["settled by hand"]))  # fmt: skip
            return (*ours[:i], new, *ours[i + 1 :])

        return settle

    def base(self, a: str, b: str) -> str:
        return (self.git(self.main, "merge-base", a, b) or "").split("\n")[0]

    def land(self) -> None:
        """The work of a session goes into main in one of the ways there are."""
        folder = self.random.choice(self.sessions)
        if self.random.random() < 0.15:
            self.changed(folder, self.label("h"), ("change",))
        if self.random.random() < 0.15:
            self.changed(folder, self.label("h"), ("format",))
        if self.now[folder] != self.trees[self.heads[folder]]:
            commit = self.commit(folder, "Work of a session")
            self.notes.landed(folder.name, commit, {"passed": 3})
            self.landings[folder].append(commit)
        if self.random.random() < 0.25:
            return
        ours, theirs = self.heads[self.main], self.heads[folder]
        if self.base(ours, theirs) == theirs:
            self.take_in(folder)
            return
        how = self.random.choice([self.join, self.join, self.join, self.squash, self.squash, self.rebase, self.rebase])
        how(folder)

    def take_in(self, folder: Path) -> bool:
        """What is new in main comes into the folder of a session. Clashes are settled there."""
        ours, theirs = self.heads[folder], self.heads[self.main]
        base = self.base(ours, theirs)
        if base == theirs:
            return True
        if base == ours:
            self.git(folder, "merge", "-q", "--ff-only", "main")
            self.heads[folder], self.now[folder] = theirs, self.trees[theirs]
            return True
        is_agent = self.random.random() < 0.5
        label = self.label("r" if is_agent else "h")
        self.workers[label] = f"{folder.name} C"
        tree = merged(self.trees[base], self.trees[ours], self.trees[theirs], self.settle_clash(label))
        assert tree is not None
        is_clear = self.git(folder, "merge", "-q", "--no-commit", "--no-ff", "main", may_fail=True) is not None
        before = {path: (folder / path).read_text(errors="replace") if (folder / path).exists() else None for path in tree}
        self.settle(folder, tagged(tree, [self.trees[ours]], "merged" if is_clear else "clash"))
        if is_agent:
            self.tell(folder, label, [(path, before[path], file.text) for path, file in tree.items() if before[path] != file.text])
        commit = self.commit(folder, "Take in main", parents=(ours, theirs))
        if is_agent:
            self.notes.landed(folder.name, commit, None)
        return True

    def join(self, folder: Path) -> None:
        self.take_in(folder)
        if self.random.random() < 0.5:
            self.git(self.main, "merge", "-q", "--ff-only", folder.name)
            self.heads[self.main], self.now[self.main] = self.heads[folder], self.trees[self.heads[folder]]
        else:
            ours, theirs = self.heads[self.main], self.heads[folder]
            subject = f"Merge a session {self.number()}"
            self.git(self.main, "merge", "-q", "--no-ff", "-m", subject, folder.name)
            self.now[self.main] = tagged(self.trees[theirs], [self.trees[ours]], "merged")
            self.note(self.main, subject, (ours, theirs))
        self.landings[folder].clear()

    def squash(self, folder: Path) -> None:
        """All commits of a session become one. The app may not hear of it."""
        ours, theirs = self.heads[self.main], self.heads[folder]
        tree = merged(self.trees[self.base(ours, theirs)], self.trees[ours], self.trees[theirs], None)
        done = tree is not None and self.git(self.main, "merge", "-q", "--squash", folder.name, may_fail=True) is not None
        if tree is None or not done:
            self.git(self.main, "reset", "-q", "--hard")
            self.join(folder)
            return
        self.settle(self.main, tagged(tree, [self.trees[ours]], "squashed"))
        commit = self.commit(self.main, "Squash")
        if self.random.random() < 0.6:
            for old in self.landings[folder]:
                self.notes.followed(old, commit)
        else:
            self.log.append("  untold")
        self.reset(folder)

    def reset(self, folder: Path) -> None:
        self.git(folder, "reset", "-q", "--hard", "main")
        self.heads[folder], self.now[folder] = self.heads[self.main], self.trees[self.heads[self.main]]
        self.landings[folder].clear()

    def rebase(self, folder: Path) -> None:
        ours, theirs = self.heads[self.main], self.heads[folder]
        base = self.base(ours, theirs)
        listed = (self.git(folder, "rev-list", "--reverse", "--parents", f"{base}..{theirs}") or "").split("\n")
        trees = [self.trees[ours]]
        old = [line.split()[0] for line in listed if line]
        for line in listed:
            commit, *parents = line.split() or [""]
            tree = merged(self.trees[parents[0]], trees[-1], self.trees[commit], None) if len(parents) == 1 else None
            if tree is None or {path: file.text for path, file in tree.items()} == {path: file.text for path, file in trees[-1].items()}:
                self.join(folder)
                return
            trees.append(tagged(tree, [trees[-1]], "rebased"))
        subjects = [self.git(folder, "log", "-1", "--format=%s", commit) or "" for commit in old]
        done = self.git(folder, "rebase", "-q", "main", may_fail=True) is not None
        new = (self.git(folder, "rev-list", "--reverse", "main..HEAD") or "").split() if done else []
        text = {path: file.text for path, file in trees[-1].items()}
        if not done or len(new) != len(old) or any((folder / path).read_text(errors="replace") != text[path] for path in text if (folder / path).exists()) or any(not (folder / path).exists() for path in text):  # fmt: skip
            if not done:
                self.git(folder, "rebase", "--abort", may_fail=True)
            self.git(folder, "reset", "-q", "--hard", theirs)
            self.join(folder)
            return
        self.git(self.main, "merge", "-q", "--ff-only", folder.name)
        is_told = self.random.random() < 0.5
        self.log.append(f"rebase of {folder.name}{'' if is_told else ', untold'}")
        for was, commit, tree, subject in zip(old, new, trees[1:], subjects):
            self.now[self.main] = tree
            before = self.heads[self.main]
            self.note(self.main, subject, (before,))
            self.trees[commit] = tree
            self.parents[commit] = before
            self.heads[self.main] = commit
            if is_told:
                self.notes.followed(was, commit)
        self.reset(folder)

    def pick_one(self) -> None:
        """Only one commit of a session comes to main."""
        folder = self.random.choice(self.sessions)
        if not self.landings[folder]:
            return
        commit = self.random.choice(self.landings[folder])
        ours = self.heads[self.main]
        if self.git(self.main, "merge-base", "--is-ancestor", commit, "main", may_fail=True) is not None or commit not in self.parents:
            return
        tree = merged(self.trees[self.parents[commit]], self.trees[ours], self.trees[commit], None)
        how = ["-x"] if self.random.random() < 0.5 else []
        self.apply(tree, commit, ["cherry-pick", *how, commit], "picked", self.git(self.main, "log", "-1", "--format=%s", commit) or "")

    def apply(self, tree: Tree | None, commit: str, command: list[str], tag: str, subject: str) -> str | None:
        ours = self.heads[self.main]
        texts = {path: file.text for path, file in tree.items()} if tree else None
        if tree is None or texts == {path: file.text for path, file in self.trees[ours].items()}:
            return None
        if self.git(self.main, *command, may_fail=True) is None:
            self.git(self.main, command[0], "--abort", may_fail=True)
            self.git(self.main, "reset", "-q", "--hard", ours)
            return None
        self.settle(self.main, tagged(tree, [self.trees[ours]], tag))
        if self.git(self.main, "status", "--porcelain"):
            self.git(self.main, "add", "-A")
            self.git(self.main, "commit", "-q", "--amend", "--no-edit")
        self.log.append(f"{command[0]} {commit[:8]}")
        return self.note(self.main, subject)

    def revert(self) -> None:
        """Takes back a commit of the last ones, or takes back that one again."""
        ours = self.heads[self.main]
        again = [(new, old) for new, old in self.reverts if self.random.random() < 0.5]
        recent = (self.git(self.main, "rev-list", "--first-parent", "-12", "main") or "").split()
        fits = [commit for commit in recent if commit in self.parents and self.parents[commit] in self.trees]
        if not fits:
            return
        commit = again[-1][0] if again else self.random.choice(fits)
        if commit not in self.parents:
            return
        is_merge = len((self.git(self.main, "rev-list", "--parents", "-1", commit) or "").split()) > 2
        tree = merged(self.trees[commit], self.trees[ours], self.trees[self.parents[commit]], None)
        subject = self.git(self.main, "log", "-1", "--format=%s", commit)
        tag = "came back after a second revert" if again else "came back after a revert"
        new = self.apply(tree, commit, ["revert", "--no-edit", *(["-m", "1"] if is_merge else []), commit], tag, f'Revert "{subject}"')
        self.reverts = [entry for entry in self.reverts if entry[0] != commit]
        if new and not again:
            self.reverts.append((new, commit))


# What is said about it


@dataclass
class Score:
    counts: Counter[str] = field(default_factory=Counter)
    by_tag: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    faults: list[str] = field(default_factory=list)

    def add(self, other: Score) -> None:
        self.counts += other.counts
        for tag, counts in other.by_tag.items():
            self.by_tag[tag] += counts
        self.faults += other.faults


def judged(world: World, origin: Origin, why: frozenset[str]) -> str:
    """`right`, `vague` when it is only the commit that brought it, or what is wrong."""
    subject = (origin.message or "").split("\n")[0]
    if origin.kind == "step":
        label = subject.removeprefix("Request ")
        if label not in why:
            return "wrong"
        return "right" if origin.worker == world.workers[label] else "wrong worker"
    if origin.kind == "hand":
        return "right" if any(label[0] == "h" for label in why) else "wrong"
    commits = {label: world.carried[label] for label in why}
    if any(subject in found for label, found in commits.items() if label[0] == "h"):
        return "right"
    return "vague" if any(subject in found for found in commits.values()) else "wrong"


def answered(world: World, found: list[Origin], row: Row) -> str:
    verdict = judged(world, found[0], row.why)
    if verdict == "wrong" and len(found) > 1 and judged(world, found[0], row.past) == judged(world, found[1], row.why) == "right":
        # Whoever only renamed or formatted it comes first, and then the reason.
        return "vague"
    return verdict


def ask(world: World, folder: Path, seed: int, paths: Iterable[str] | None = None) -> Score:
    """Asks for each line of a folder, and looks whether the answer is true."""
    score = Score()
    tree = world.now[folder]
    inside = set((world.git(folder, "rev-list", "HEAD") or "").split())
    world.notes.heads = {}
    for path in sorted(tree if paths is None else paths):
        rows = tree[path].rows
        text = tree[path].text
        for n, row in enumerate(rows):
            if not row.text.strip():
                continue
            found = world.notes.why(folder, path, n + 1, text)
            if not found:
                verdict = "unknown"
            elif found[0].confidence == "around":
                near = {answered(world, found, other) for other in rows[max(0, n - 9) : n + 10]}
                verdict = "around" if near & {"right", "vague"} else "wrong around"
            else:
                verdict = answered(world, found, row)
                if any(origin.commit and origin.commit not in inside for origin in found):
                    verdict = "wrong commit"
                for origin in found[1:]:
                    past = "wrong earlier" if judged(world, origin, row.past).startswith("wrong") else "right earlier"
                    score.counts[past] += 1
                    if past[0] == "w":
                        score.faults.append(f"{seed} {folder.name}/{path}:{n + 1} {past} {row} {origin}")
            score.counts[verdict] += 1
            for tag in row.tags or {"only written"}:
                score.by_tag[tag][verdict] += 1
            if verdict.startswith("wrong"):
                score.faults.append(f"{seed} {folder.name}/{path}:{n + 1} {verdict} {row}\n    {found}")
    world.notes.heads = None
    return score


def check_versions(world: History) -> None:
    """Every file has to be known as the one that Git has. A difference that Git keeps quiet about ends in a wrong reason later."""
    for folder in (world.main, *world.sessions):
        world.notes.prepare(folder)
        reader = world.notes._reader(folder)
        known = {path: reader._loaded(page).oid for path, page in reader.stored(head_of(folder)).items()}
        rows = (world.git(folder, "ls-tree", "-r", "HEAD") or "").split("\n")
        assert known == {row.split("\t")[1]: row.split("\t")[0].split(" ")[2] for row in rows if row}


def run(seed: int, length: int = 40) -> tuple[Score, Score]:
    """One history: what is said when Git was read bit by bit, and what is said when it is read all at once."""
    with tempfile.TemporaryDirectory(prefix="origins-") as name:
        history = History(Path(name).resolve(), seed, length)
        try:
            score = ask(history, history.main, seed)
            for folder in history.sessions:
                clean = history.trees[history.heads[folder]]
                score.add(ask(history, folder, seed, [path for path, file in history.now[folder].items() if clean.get(path) != file]))
            check_versions(history)
            history.notes.close()
            history.notes = Notes(history.database)
            history.notes._journal.db.execute("DELETE FROM trees")
            return score, ask(history, history.main, seed)
        finally:
            history.close()


def told(score: Score) -> str:
    verdicts = ["right", "vague", "around", "unknown", "wrong", "wrong worker", "wrong commit", "wrong around"]
    rows = [("all lines", score.counts), *sorted(score.by_tag.items(), key=lambda item: -item[1].total())]
    found = [f"{'':34}{'lines':>8}" + "".join(f"{verdict:>14}" for verdict in verdicts)]
    for name, counts in rows:
        total = sum(counts[verdict] for verdict in verdicts) or 1
        found.append(f"{name:34}{total:8}" + "".join(f"{100 * counts[verdict] / total:13.2f}%" for verdict in verdicts))
    earlier = score.counts["right earlier"], score.counts["wrong earlier"]
    return "\n".join([*found, f"earlier reasons: {sum(earlier)}, wrong {100 * earlier[1] / (sum(earlier) or 1):.2f}%"])


def tried(seed: int, length: int) -> tuple[int, tuple[Score, Score] | str]:
    try:
        with limited(_SECONDS):
            return seed, run(seed, length)
    except Exception:
        return seed, traceback.format_exc(limit=-6)


@contextmanager
def limited(seconds: float) -> Iterator[None]:
    """Stops what takes more time of the processor than this, also a loop that never ends."""

    if not hasattr(signal, "SIGPROF"):
        with at_most(3 * seconds):  # The seconds are those of a fast Mac.
            yield
        return

    def stop(*_: object) -> None:
        raise TimeoutError(f"more than {seconds} seconds")

    before = signal.signal(signal.SIGPROF, stop)
    signal.setitimer(signal.ITIMER_PROF, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
        signal.signal(signal.SIGPROF, before)


# One history takes half a second. A whole run stops after a minute, and its processes with it, whatever happens.
_SECONDS = 8
_WHOLE_RUN = 300 if sys.platform == "win32" else 55  # Windows takes many times as long to start a git.


def _end_after(seconds: int) -> None:
    if hasattr(signal, "alarm"):
        signal.alarm(seconds)
        return
    end = threading.Timer(seconds, os._exit, (1,))
    end.daemon = True
    end.start()


def many(first: int, count: int, length: int = 40) -> tuple[Score, Score, list[str]]:
    """Read bit by bit, read at once, and what went wrong with a whole history."""
    bits, whole, broken = Score(), Score(), []
    until = time.monotonic() + _WHOLE_RUN
    with multiprocessing.get_context("spawn").Pool(4, _end_after, (_WHOLE_RUN + 5,)) as pool:
        results = pool.imap_unordered(partial(tried, length=length), range(first, first + count))
        for done in range(count):
            try:
                seed, result = results.next(max(0.1, until - time.monotonic()))
            except multiprocessing.TimeoutError:
                return bits, whole, [*broken, f"only {done} of {count} histories in {_WHOLE_RUN} seconds"]
            if isinstance(result, str):
                broken.append(f"{seed} broke\n{result}")
                continue
            for total, part in zip((bits, whole), result):
                total.add(part)
    return bits, whole, broken


if __name__ == "__main__":
    first, count, *length = map(int, sys.argv[1:])
    bits, whole, broken = many(first, count, *length)
    print("\n".join(broken))
    print(f"Read bit by bit\n{told(bits)}\n\nRead at once\n{told(whole)}")
    seeds = Counter(fault.split(" ")[0] for fault in bits.faults + whole.faults if " wrong earlier " not in fault[:200])
    print("Most faults in", seeds.most_common(25))
