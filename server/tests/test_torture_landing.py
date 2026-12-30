"""Seeded histories in real repositories: agents work in their copies, their work goes into main in every
way that people and the helper know, main moves meanwhile, and some merges forget something.

The ledger knows each line that was ever written by a mark that no other line has, and what took it out
of main again. It asks neither Git nor the engine. After each step main has to be what the ledger says,
and in the end the engine has to name exactly the lines that were lost.

`HYPERGRAVITY_SEED` repeats one history, `HYPERGRAVITY_TORTURE` goes on for so many minutes.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import random
import re
import secrets
import stat
import string
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from office import BUILT, own_surroundings  # noqa: F401
from test_proof_matrix import lost_count_problem

from hypergravity_server import git_merge, git_work
from hypergravity_server.engine import Engine
from hypergravity_server.git_run import GitProblem, ask, do, run

_TEXT, _PROGRAM, _LINK = 0o100644, 0o100755, 0o120000
# A folder on Windows does not show Git which files are programs or links, so there nobody changes that by hand.
_AS_PROGRAM, _AS_LINK = (_TEXT, _TEXT) if sys.platform == "win32" else (_PROGRAM, _LINK)
_MARK = re.compile(r"q[a-z]{10}q")
_ZONES = 6
_ODD = ["-dash", ":(glob)*", "quote'\"", "tab\tline\n二", "[*]", " space ", "ä.txt", "new.py", "lib/new.py", "Run"]
if sys.platform == "win32":  # These are the odd names that a file can have there.
    _ODD = ["-dash", "(glob)", "quote'", "tab line 二", "[x]", " space", "ä.txt", "new.py", "lib/new.py", "Run"]
_WORDS = ["total", "items", "price", "user", "cache", "limit", "route", "page", "token", "index", "state", "result"]
_NOISE = ["", "", "}", "    return", "else:", "    pass", "import os"]
_VAGUE = ["wip", "Update", "More work", "Prepare the release of next week", "Faster pages", "Remove what is not used"]


@dataclass(frozen=True)
class File:
    mode: int
    data: bytes

    @property
    def id(self) -> str:
        return hashlib.sha1(b"blob %d\0" % len(self.data) + self.data).hexdigest()


# What can be changed by itself: ("zone", file, number) has lines, ("name", file) a path, ("mode", file) a mode,
# and ("file", path) a `File` or `None`.
Unit = tuple[Any, ...]
Files = dict[Unit, Any]


def shown(files: Files) -> dict[str, File]:
    found = {unit[1]: value for unit, value in files.items() if unit[0] == "file" and value is not None}
    for unit, path in files.items():
        if unit[0] == "name":
            lines: list[str] = []
            for number in range(_ZONES):
                lines += [f"{unit[1]} {number} {word}" for word in ("begins here", "goes on", "ends there")]
                lines += files["zone", unit[1], number]
            found[path] = File(files["mode", unit[1]], ("\n".join(lines) + "\n").encode())
    return found


def marks(files: Files) -> set[str]:
    return {mark for file in shown(files).values() for mark in _MARK.findall(file.data.decode("latin-1"))}


def path_of(files: Files, unit: Unit) -> str:
    return unit[1] if unit[0] == "file" else files["name", unit[1]]


def found_in(folder: Path, files: Files, unit: Unit) -> Any:
    """What stands in that place of a folder now."""
    place = folder / path_of(files, unit)
    if unit[0] == "file":
        return File(files[unit].mode, place.read_bytes())
    lines = place.read_text().split("\n")
    last = lines.index(f"{unit[1]} {unit[2] + 1} begins here") if unit[2] + 1 < _ZONES else -1
    return tuple(lines[lines.index(f"{unit[1]} {unit[2]} ends there") + 1 : last])


def is_joined(base: Any, theirs: Any, mine: Any, found: Any) -> bool:
    """Both changes together: every line that one has written, none that one has removed, in the order that both know."""

    def lines(value: Any) -> list[str]:
        text = value.data.decode("latin-1").splitlines() if isinstance(value, File) else value or ()
        return [line for line in text if _MARK.search(line)]

    old, one, other, new = lines(base), lines(theirs), lines(mine), lines(found)
    wanted = {line for line in {*one, *other} if line not in old or (line in one and line in other)}
    # One has moved it and the other has removed it. Git leaves it at its new place, and nobody's work is lost by that.
    moved = {
        line for side, removed in ((one, other), (other, one)) if [x for x in side if x in old] != [x for x in old if x in side]
        for line in side if line in old and line not in removed
    }
    if not wanted <= set(new) <= wanted | moved:
        return False
    return len(set(new)) < len(new) or all([x for x in new if x in side] == [x for x in side if x in new] for side in (one, other))


@dataclass(eq=False)
class Piece:
    folder: Path
    # What it began with or took in since, what it has now, and what it changed all in all.
    base: Files
    files: Files
    at: str
    start: str
    before: Files = field(default_factory=dict)
    # The lines it wrote, and those of others that it threw away without knowing them.
    marks: set[str] = field(default_factory=set)
    forgot: set[str] = field(default_factory=set)
    # The files that main had changed as well when it took main in. What both made the same is the work of both.
    shared: set[str] = field(default_factory=set)
    # What it threw away of others when it took main in, whether it knew them or not.
    dropped: set[Unit] = field(default_factory=set)
    has_merged: bool = False
    # The commit that brought it in as a whole, with main before and after that.
    landing: tuple[str, Files, Files] | None = None
    is_merge: bool = False
    # What a merge left out of it, with what main has there instead, and whether anything can be missing at all.
    left_out: dict[Unit, Any] = field(default_factory=dict)
    may_lack: bool = False

    @property
    def changed(self) -> list[Unit]:
        return [unit for unit, value in self.files.items() if value != self.base.get(unit)]

    def note(self, base: Files) -> None:
        for unit in self.changed:
            self.before.setdefault(unit, base.get(unit))


class Story:
    def __init__(self, root: Path, seed: int, engine: Engine | None, tally: Counter[str]) -> None:
        self.rng, self.seed, self.engine, self.tally = random.Random(seed), seed, engine, tally
        self.repo = root / f"r{seed:x}"
        self.pieces: list[Piece] = []
        self.landed: list[Piece] = []
        self.fate: dict[str, str] = {}
        self.told: list[str] = []
        self.problems: list[str] = []
        self.main: Files = {}
        self.tip = ""

    def wrong(self, what: str) -> None:
        self.problems.append(f"HYPERGRAVITY_SEED={self.seed}: {what}\n  after " + "\n  after ".join(self.told[-14:]))

    # What is written

    def line(self) -> str:
        first, second = self.rng.sample(_WORDS, 2)
        mark = "q" + "".join(self.rng.choices(string.ascii_lowercase, k=10)) + "q"
        form = self.rng.choice(
            ["{a} = {b}({m})", "return {a}({m}, {b})", "if {a} > {m}:", "{a}.{b}('{m}')", "# {a} {m} {b}", "{m}"]
        )
        return "    " * self.rng.randint(0, 2) + form.format(a=first, b=second, m=mark)

    def edited(self, lines: Iterable[str]) -> tuple[str, ...]:
        new = list(lines)
        for _ in range(self.rng.randint(1, 4)):
            at = self.rng.randint(0, len(new))
            match self.rng.choice(["add"] * 6 + ["replace", "replace", "remove", "remove", "noise", "noise", "swap", "indent"]):
                case "replace" if new:
                    new[at % len(new)] = self.line()
                case "remove" if new:
                    del new[at % len(new)]
                case "noise":
                    new.insert(at, self.rng.choice(_NOISE))
                case "swap" if 0 < at < len(new):
                    new[at - 1], new[at] = new[at], new[at - 1]
                case "indent" if new:
                    line = new[at % len(new)]
                    new[at % len(new)] = line[4:] if line.startswith("    ") else line and "    " + line
                case _:
                    new.insert(at, self.line())
        return tuple(new)

    def change(self, files: Files) -> Files:
        """Some changes as an agent or a person makes them."""
        new, rng = dict(files), self.rng
        shared = [unit[1] for unit in files if unit[0] == "name"]
        for _ in range(rng.randint(1, 4)):
            known = [unit for unit, value in new.items() if unit[0] == "file" and value is not None and unit[1] != ".gitignore"]
            match rng.choice(["zone"] * 5 + ["new", "new", "text", "delete", "mode", "name"]):
                case "zone":
                    unit = ("zone", rng.choice(shared), rng.randrange(_ZONES))
                    new[unit] = self.edited(new[unit])
                case "new":
                    path = f"{rng.choice('xyz')}/{rng.choice(_ODD)}"
                    lines = "\n".join(self.line() for _ in range(rng.randint(1, 5)))
                    if new.get(("file", path)) is None:
                        new["file", path] = rng.choice([
                            File(_TEXT, lines.encode() + b"\n"), File(_TEXT, lines.encode()), File(_AS_PROGRAM, lines.encode() + b"\n"),
                            File(_AS_LINK, self.line().strip().encode()), File(_TEXT, lines.encode() + bytes(300)), File(_TEXT, b""),
                        ])  # fmt: skip
                case "text" if known:
                    unit = rng.choice(known)
                    old = new[unit]
                    if old.mode != _LINK and b"\0" not in old.data:
                        lines = "\n".join(self.edited(old.data.decode().splitlines()))
                        new[unit] = File(old.mode, lines.encode() + b"\n" * bool(lines))
                case "delete" if known:
                    new[rng.choice(known)] = None
                case "mode":
                    unit = ("mode", rng.choice(shared))
                    new[unit] = _TEXT if new[unit] == _PROGRAM else _AS_PROGRAM
                case "name" if rng.random() < 0.5:
                    name = rng.choice(shared)
                    new["name", name] = f"{rng.choice(['src', 'lib', 'x'])}/{name}-{rng.randrange(1000)}.py"
        return new

    def write(self, folder: Path, old: Files, new: Files) -> None:
        before, after = shown(old), shown(new)
        for path in before.keys() - after.keys():
            (folder / path).unlink()
        for path, file in after.items():
            if before.get(path) == file:
                continue
            place = folder / path
            place.parent.mkdir(parents=True, exist_ok=True)
            if place.is_symlink() or place.exists():
                place.unlink()
            if file.mode == _LINK:
                place.symlink_to(file.data.decode())
            else:
                place.write_bytes(file.data)
                place.chmod(stat.S_IMODE(file.mode))

    async def rewrite(self, folder: Path, files: Files) -> None:
        """Whatever a merge has left there, now it is this."""
        for path in filter(None, (await do(folder, "ls-files", "-z")).split("\0")):
            (folder / path).unlink(missing_ok=True)
        for path in shown(files):
            (folder / path).unlink(missing_ok=True)
        self.write(folder, {}, files)

    async def tree_of(self, folder: Path, ref: str) -> dict[str, tuple[str, str]] | None:
        code, out, _ = await run(["git", "ls-tree", "-r", "-z", ref], folder)
        if code != 0:
            return None
        there: dict[str, tuple[str, str]] = {}
        for row in out.split("\0"):
            if row:
                told, path = row.split("\t", 1)
                mode, _, oid = told.split()
                there[path] = (mode, oid)
        return there

    async def difference(self, folder: Path, ref: str, files: Files, base: Files | None = None) -> str | None:
        there = await self.tree_of(folder, ref)
        wanted = shown(files)
        expected = {path: (f"{file.mode:o}", file.id) for path, file in wanted.items()}
        if there == expected:
            return None
        if there is None:
            return f"could not read tree of {ref}"
        parents = (await ask(folder, "rev-list", "--parents", "-n", "1", ref) or "").split()
        bases = (await ask(folder, "merge-base", "--all", *parents[1:]) or "").splitlines() if len(parents) > 2 else []
        head = await ask(folder, "log", "-1", "--format=%h (%p) %s", ref) or ref
        base_trees = [(commit, await self.tree_of(folder, commit) or {}) for commit in bases]
        parent_trees = [(commit, await self.tree_of(folder, commit) or {}) for commit in parents[1:]] if len(parents) > 2 else []
        before = shown(base) if base is not None else {}
        lines = [f"at {head}, bases={[commit[:8] for commit in bases]}"]
        if status := await ask(folder, "status", "--porcelain", "--untracked-files=all"):
            lines.append(f"  status: {status!r}")
        if history := await ask(folder, "log", "--format=%h (%p) %s", "-n", "12", ref):
            lines.append("  log:\n    " + "\n    ".join(history.splitlines()))

        async def show_blob(entry: tuple[str, str] | None) -> str:
            if entry is None:
                return "<missing>"
            _, data, _ = await run(["git", "cat-file", "blob", entry[1]], folder)
            return f"{entry[0]} {data!r}"

        def show_file(file: File | None) -> str:
            if file is None:
                return "<missing>"
            return f"{file.mode:o} {file.data.decode('utf-8', 'replace')!r}"

        changed = [path for path in sorted(there.keys() | expected.keys()) if there.get(path) != expected.get(path)]
        if there.keys() != expected.keys():
            # Include merge-base paths so renames show where each file came from.
            base_paths = {path for _, tree in base_trees for path in tree} | before.keys()
            changed = sorted(set(changed) | (base_paths - (there.keys() & expected.keys())))
        for path in changed:
            lines.append(f"  {path!r}:")
            lines.append(f"    git:      {await show_blob(there.get(path))}")
            lines.append(f"    expected: {show_file(wanted.get(path))}")
            for commit, tree in base_trees:
                lines.append(f"    base({commit[:8]}): {await show_blob(tree.get(path))}")
            for index, (commit, tree) in enumerate(parent_trees, start=1):
                lines.append(f"    parent{index}({commit[:8]}): {await show_blob(tree.get(path))}")
            if not base_trees and path in before:
                lines.append(f"    before:   {show_file(before[path])}")
        return "\n".join(lines)

    # What happens to main

    async def begin(self) -> None:
        self.repo.mkdir(parents=True)
        await do(self.repo, "init", "-q")
        for name in ("cart", "auth", "web"):
            self.main |= {("name", name): f"src/{name}.py", ("mode", name): _TEXT}
            self.main |= {("zone", name, n): tuple(self.line() for _ in range(self.rng.randint(0, 4))) for n in range(_ZONES)}
        self.main["file", ".gitignore"] = File(_TEXT, b"node_modules/\n*.env\n")
        self.main["file", "mine.txt"] = File(_TEXT, b"by hand\n")
        self.main["file", "src/stays.txt"] = File(_TEXT, b"so that the folder stays\n")
        self.write(self.repo, {}, self.main)
        await do(self.repo, "add", "-A")
        await do(self.repo, "commit", "-qm", "First")
        self.tip = await do(self.repo, "rev-parse", "HEAD")

    async def is_now(self, files: Files, by: str, what: str, forgot: set[str] = frozenset()) -> None:  # type: ignore[assignment]
        """Main has got new content. The marks that are gone were taken out by this, or fell out of it."""
        before, now = marks(self.main), marks(files)
        for mark in before - now:
            self.fate[mark] = "forgotten" if mark in forgot else by
        for mark in now:
            self.fate.pop(mark, None)
        # Once main has the exact change, a later edit back to the original
        # value is no longer an omission by the merge that first left it out.
        for piece in self.landed:
            for unit in list(piece.left_out):
                if files.get(unit) == piece.files[unit]:
                    del piece.left_out[unit]
        old_main = self.main
        self.main, self.tip = files, await do(self.repo, "rev-parse", "main")
        self.told.append(f"{what} ({self.tip[:8]})")
        if diff := await self.difference(self.repo, "main", files, old_main):
            self.wrong(f"main is not what was written\n{diff}")
        if status := await ask(self.repo, "status", "--porcelain", "--untracked-files=all"):
            self.wrong(f"the folder of main is not clean: {status}")

    async def person_commits(self) -> None:
        message = self.rng.choice(_VAGUE)
        if self.rng.random() < 0.25:
            new = {unit: self.formatted(value) if unit[0] == "zone" else value for unit, value in self.main.items()}
            message = "Format"
        else:
            new = self.change(self.main)
        if shown(new) == shown(self.main):
            return
        self.write(self.repo, self.main, new)
        await do(self.repo, "add", "-A")
        await do(self.repo, "commit", "-qm", message)
        await self.is_now(new, "changed", f"a person: {message}")

    @staticmethod
    def formatted(lines: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(line.replace(" = ", "=").replace("'", '"') for line in lines if line.strip())

    def disputed(self, piece: Piece) -> list[Unit]:
        """Changed on both sides since, and not to the same."""
        return [
            unit for unit in piece.changed
            if self.main.get(unit) != piece.base.get(unit) and self.main.get(unit) != piece.files[unit]
        ]  # fmt: skip

    def joined(self, piece: Piece, how: Callable[[], str]) -> tuple[Files, set[str]]:
        """Both sides together, and the marks of main that fell out."""
        new = self.main | {unit: piece.files[unit] for unit in piece.changed}
        forgot: set[str] = set()
        for unit in self.disputed(piece):
            base, theirs, mine = piece.base.get(unit), self.main.get(unit), piece.files[unit]
            choice = how()
            if choice == "both" and unit[0] == "zone":
                new[unit] = (
                    *(line for line in theirs if line not in base or line in mine), *(line for line in mine if line not in base)
                )  # fmt: skip
            elif (
                choice == "both" and unit[0] == "file" and theirs and mine
                and theirs.mode == mine.mode == _TEXT and b"\0" not in theirs.data and b"\0" not in mine.data
            ):
                new[unit] = File(_TEXT, theirs.data.rstrip(b"\n") + b"\n" + mine.data)
            elif choice != "mine":
                new[unit] = theirs
        # Whoever takes one side does not know what the other has written.
        forgot = marks(self.main) - marks(new) - (marks(piece.base) - marks(piece.files))
        return new, forgot

    # The ways into main

    async def new_piece(self) -> None:
        number = len(self.pieces) + len(self.landed)
        folder = Path(await git_work.make_copy(str(self.repo), f"{number:02x}{self.seed % 0xFFFF:04x}"))
        self.pieces.append(Piece(folder, self.main, self.main, self.tip, self.tip))

    async def work(self, piece: Piece) -> None:
        new = self.change(piece.files)
        if shown(new) == shown(piece.files):
            return
        piece.marks |= marks(new) - marks(piece.files)
        self.write(piece.folder, piece.files, new)
        piece.files = new
        piece.note(piece.base)
        await git_work.commit(str(piece.folder), f"Work of {piece.folder.name}")

    def directory_clashes(self, piece: Piece) -> set[str]:
        # Git can suggest moving a new file when the other side moved the
        # last file out of its folder. The two edits concern different units.
        paths: set[str] = set()
        for moved, added in ((self.main, piece.files), (piece.files, self.main)):
            for unit, old in piece.base.items():
                if unit[0] != "name" or old == moved[unit]:
                    continue
                source, target = Path(old).parent, Path(moved[unit]).parent
                if any(source in Path(path).parents for path in shown(moved)):
                    continue
                for path in shown(added).keys() - shown(piece.base).keys():
                    if source in Path(path).parents:
                        paths.update((path, (target / Path(path).relative_to(source)).as_posix()))
        return paths

    async def take_main_in(self, piece: Piece) -> None:
        disputed = self.disputed(piece)
        old, mine, theirs = shown(piece.base), shown(piece.files), shown(self.main)
        piece.shared |= {path for path in old.keys() | mine.keys() if old.get(path) not in (mine.get(path), theirs.get(path))}
        try:
            await git_merge.take_in(str(piece.folder), "main")
            new, forgot = self.joined(piece, lambda: "both")
            for unit in disputed:
                sides = piece.base.get(unit), self.main.get(unit), piece.files[unit]
                # Git joins two changes in the same place when a line between them is as before.
                new[unit] = found_in(piece.folder, new, unit) if unit[0] in ("zone", "file") and new[unit] else None
                if not is_joined(*sides, new[unit]):
                    self.wrong(f"Git joined what both have changed, and it is not both: {unit} {sides} {new[unit]}")
        except git_merge.Clash as clash:
            if not disputed and not (clash.files and set(clash.files) <= self.directory_clashes(piece)):
                self.wrong(f"a clash without a reason: {clash.files}")
            await git_merge.begin_merge(str(piece.folder), "main")
            new, forgot = self.joined(piece, lambda: self.rng.choice(["both", "both", "mine", "theirs"]))
            await self.rewrite(piece.folder, new)
            if not await git_merge.conclude_merge(str(piece.folder)):
                self.wrong("a merge without marks stays open")
        piece.has_merged = True
        piece.forgot |= forgot
        piece.dropped |= {unit for unit in disputed if new[unit] != self.main.get(unit)}
        self.told.append(f"{piece.folder.name} takes main in{', forgets ' + str(len(forgot)) if forgot else ''}")
        prev_base = piece.base
        piece.files, piece.base, piece.at = new, self.main, self.tip
        # What it had changed and gave up here, such as a second new name for one file. Its own commits did it all the same.
        now = shown(new)
        piece.shared |= {path for path in old.keys() | mine.keys() if old.get(path) != mine.get(path) and now.get(path) == theirs.get(path)}
        piece.note(piece.base)
        if diff := await self.difference(piece.folder, "HEAD", new, prev_base):
            self.wrong(f"{piece.folder.name} is not what was written after it took main in\n{diff}")

    async def by_helper(self, piece: Piece) -> None:
        """With everything that can get in the way of it."""
        if piece.at != self.tip:
            await self.take_main_in(piece)
        new, before = piece.files, self.main
        checked = await do(piece.folder, "rev-parse", "HEAD")
        await self.meets_open_files(piece, checked)
        # What the person has not committed stays as it is.
        hand = self.repo / "mine.txt"
        is_open, is_staged = self.rng.random() < 0.4, self.rng.random() < 0.3
        if is_open and ("file", "mine.txt") not in piece.changed and self.main["file", "mine.txt"] is not None:
            hand.write_text("open\n")
            if is_staged:
                await do(self.repo, "add", "mine.txt")
        else:
            is_open = False
        for turn in range(6):
            way = asyncio.ensure_future(git_merge.put_into(str(piece.folder), "main", self.tip, checked))
            # The last one is let through, or main would rightly stay as it was.
            if turn < 5 and self.rng.random() < 0.3:
                await asyncio.sleep(self.rng.uniform(0, 0.12))
                way.cancel()
            try:
                await way
            except asyncio.CancelledError:
                self.tally["stopped"] += 1
            if await do(self.repo, "rev-parse", "main") != self.tip:
                break
        if is_open:
            status = await ask(self.repo, "status", "--porcelain")
            if hand.read_text() != "open\n" or status != ("M  mine.txt" if is_staged else "M mine.txt"):
                self.wrong(f"an open change of the person did not survive: {status}")
            await do(self.repo, "checkout", "HEAD", "--", "mine.txt")
        await self.is_now(new, "changed", f"the helper merges {piece.folder.name}", piece.forgot)
        self.has_landed(piece, before, is_merge=True)

    async def forward(self, piece: Piece) -> None:
        """The branch takes main in, and then main is simply put where the branch is."""
        if piece.at != self.tip:
            await self.take_main_in(piece)
        before = self.main
        await do(self.repo, "merge", "-q", "--ff-only", await self.branch(piece))
        await self.is_now(piece.files, "changed", f"main goes to where {piece.folder.name} is", piece.forgot)
        self.has_landed(piece, before)
        piece.landing = None

    async def meets_open_files(self, piece: Piece, checked: str) -> None:
        """A file of the person in the place of one that would be written."""
        there, new = shown(self.main), shown(piece.files)
        paths = [path for path in new if new[path] != there.get(path) and new[path].mode != _LINK]
        if not paths or self.rng.random() > 0.2:
            return
        path = self.rng.choice(paths)
        place = self.repo / path
        if path not in there and (place.exists() or any(up in there for up in map(str, Path(path).parents))):
            return
        place.parent.mkdir(parents=True, exist_ok=True)
        if place.is_symlink():
            place.unlink()  # Through the link, the text would land in the file that it points to.
        place.write_text("Nobody may touch this.\n")
        try:
            await git_merge.put_into(str(piece.folder), "main", self.tip, checked)
            self.wrong(f"{path} was written over")
        except git_merge.InTheWay as problem:
            if problem.files != [path]:
                self.wrong(f"{path} is in the way, and it says {problem.files}")
        if place.read_text() != "Nobody may touch this.\n":
            self.wrong(f"{path} was changed although it is in the way")
        self.tally["in the way"] += 1
        if path in there:
            await do(self.repo, "--literal-pathspecs", "checkout", "HEAD", "--", path)
        else:
            place.unlink()

    async def by_hand(self, piece: Piece) -> None:
        """A merge that a person or an agent makes on main, and that may forget something."""
        before = self.main
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", await self.branch(piece)], self.repo)
        new, forgot = self.joined(piece, lambda: self.rng.choice(["both", "both", "mine", "theirs"]))
        if self.rng.random() < 0.6:
            newer = [unit for unit in new if self.main.get(unit) != piece.base.get(unit) and unit not in piece.changed]
            for unit in self.rng.sample(piece.changed, self.rng.randint(0, min(2, len(piece.changed)))):
                new[unit] = self.main.get(unit)
            for unit in self.rng.sample(newer, self.rng.randint(0, min(2, len(newer)))):
                new[unit] = piece.base.get(unit)
            forgot |= marks(self.main) - marks(new) - (marks(piece.base) - marks(piece.files))
        await self.rewrite(self.repo, new)
        await do(self.repo, "add", "-A")
        await do(self.repo, "commit", "-qm", f"Merge {piece.folder.name}")
        await self.is_now(new, "changed", f"a merge by hand of {piece.folder.name}", forgot | piece.forgot)
        self.has_landed(piece, before, is_merge=True)

    async def as_one_commit(self, piece: Piece) -> None:
        """Without a merge: squashed, or its commits picked one by one."""
        if self.disputed(piece) or piece.forgot:
            return await self.by_hand(piece)
        before, branch, new = self.main, await self.branch(piece), self.joined(piece, lambda: "both")[0]
        if shown(new) == shown(self.main):
            return await self.by_hand(piece)
        is_one = piece.has_merged or self.rng.random() < 0.5
        if is_one:
            await do(self.repo, "merge", "-q", "--squash", branch)
            await do(self.repo, "commit", "-qm", f"All of {piece.folder.name}")
        else:
            code, _, _ = await run(["git", "cherry-pick", f"{piece.at}..{branch}"], self.repo)
            if code != 0:
                await do(self.repo, "cherry-pick", "--abort")
                return await self.by_hand(piece)
        await self.is_now(new, "changed", f"{piece.folder.name} without a merge")
        self.has_landed(piece, before)
        if not is_one:
            piece.landing = None

    async def branch(self, piece: Piece) -> str:
        return await do(piece.folder, "symbolic-ref", "--short", "HEAD")

    def has_landed(self, piece: Piece, before: Files, *, is_merge: bool = False) -> None:
        """What it wrote and what is not in main now never got there."""
        now = marks(self.main)
        piece.marks &= marks(piece.files)
        for mark in piece.marks - now:
            self.fate[mark] = "forgotten"
        piece.landing, piece.is_merge = (self.tip, before, self.main), is_merge
        left = [unit for unit in piece.changed if self.main.get(unit) != piece.files[unit]]
        piece.may_lack = bool(left)
        piece.left_out = {unit: before.get(unit) for unit in left if self.main.get(unit) == before.get(unit) == piece.base.get(unit)}
        for other in self.landed:
            for unit in other.before:
                has_seen = piece.base.get(unit) == before.get(unit) and unit not in piece.dropped
                other.may_lack |= self.main.get(unit) != before.get(unit) and not has_seen
        self.pieces.remove(piece)
        self.landed.append(piece)
        self.tally["landed"] += 1

    async def take_back(self) -> None:
        """The revert of a merge or of all of it in one commit, as long as nothing was changed there since."""
        choices = [piece for piece in self.landed if piece.landing]
        if not choices:
            return
        piece = self.rng.choice(choices)
        assert piece.landing
        commit, before, after = piece.landing
        units = [unit for unit in after if after[unit] != before.get(unit)]
        if not units or any(self.main.get(unit) != after[unit] for unit in units):
            return
        # Revert exactly the recorded units. Git would otherwise suggest moving
        # later additions along with a directory whose sole file moved back.
        await do(self.repo, "-c", "merge.directoryRenames=false", "revert", "--no-edit", *(["-m", "1"] if piece.is_merge else []), commit)
        await self.is_now(
            self.main | {unit: before.get(unit) for unit in units}, "taken back", f"the landing of {piece.folder.name} is reverted"
        )
        self.tally["reverted"] += 1
        # Two copies can independently make the same change, such as chmod +x.
        # Reverting the first takes that change away from both.
        for other in self.landed:
            other.may_lack |= any(unit in other.before and other.files.get(unit) == after[unit] for unit in units)
        piece.landing, piece.may_lack = None, True

    # What the engine says about it

    async def prove(self, piece: Piece) -> None:
        if self.engine is None:
            return
        facts = await self.engine.ask("facts", limit=300, path=str(piece.folder), target="main", **{"from": piece.start})
        state = facts["landed"]["state"]
        # Its own files, and none of those that it only took in from others.
        old, new = shown(piece.base), shown(piece.files)
        own = {path for path in old.keys() | new.keys() if old.get(path) != new.get(path)}
        files = {file["path"] for file in facts["files"]} | {file["old_path"] for file in facts["files"] if file.get("old_path")}
        if not own <= files <= own | piece.shared:
            self.wrong(f"{piece.folder.name} changed {sorted(own)}, and it says {sorted(files)}")
        gone = {mark for mark in piece.marks if self.fate.get(mark) in ("forgotten", "taken back")}
        # Also what has no line of its own: a blank one, a mode, a name, something deleted that is still there.
        left = {path_of(piece.files, unit) for unit, old in piece.left_out.items() if self.main.get(unit) == old}
        self.tally[f"{'lost' if gone or left else 'maybe lost' if piece.may_lack else 'in main'}, said {state}"] += 1
        if state != "lost" and not gone and not left:
            return
        name = piece.folder.name
        if state in ("open", "unclear") and not piece.is_merge and not any(self.fate.get(mark) == "taken back" for mark in gone):
            # Without a merge nobody knows that it was meant to be there, but it does not say that it is.
            return
        detail = await self.engine.ask("piece", path=str(self.repo), piece=f"worktree:{piece.folder}", target="main", limit=300)
        detail_from = await self.engine.ask(
            "piece", path=str(self.repo), piece=f"worktree:{piece.folder}", target="main", limit=300, **{"from": piece.start}
        )
        if problem := lost_count_problem(facts, detail_from):
            self.wrong(f"{piece.folder.name}: {problem}")
        files = shown(piece.files)
        named: set[str] = set()
        for lost in detail["lost"]:
            if lost["lines"]:
                text = "\n".join(lost["lines"])
            elif lost.get("kind") not in ("mode", "rename") and lost["path"] in files:
                text = files[lost["path"]].data.decode("latin-1")
            else:
                text = ""
            if not lost["is_back"]:
                named |= set(_MARK.findall(text)) & piece.marks
        said = [(lost["path"], lost["lines"], (lost.get("lost_in") or {}).get("title")) for lost in detail["lost"]]
        if missed := gone - named:
            self.tally["missed"] += 1
            self.wrong(f"{name}: {len(missed)} lost lines are not named, it says {state} {said}: {sorted(missed)}")
        elif missed := left - {lost["path"] for lost in detail["lost"]}:
            self.tally["missed"] += 1
            self.wrong(f"{name}: something is not in {sorted(missed)}, it says {state} {said}")
        if invented := named - gone:
            self.tally["false alarms"] += 1
            self.wrong(f"{name}: a false alarm about {[(mark, self.fate.get(mark)) for mark in sorted(invented)]}, it says {state} {said}")
        elif state == "lost" and not gone and not piece.may_lack:
            self.tally["false alarms"] += 1
            self.wrong(f"{name}: a false alarm, it says {said}")

    async def clear_away(self, piece: Piece) -> None:
        private = self.rng.random() < 0.5
        for path, is_there in (("node_modules/a/index.js", True), ("keys.env", private)):
            if is_there:
                (piece.folder / path).parent.mkdir(parents=True, exist_ok=True)
                (piece.folder / path).write_text(piece.folder.name)
        branch, tip = await self.branch(piece), await do(piece.folder, "rev-parse", "HEAD")
        removed = await git_work.remove_copy(str(piece.folder), has_landed=True)
        in_trash = Path(os.environ["HYPERGRAVITY_TRASH"]) / piece.folder.name / "keys.env"
        if removed != git_work.Removed(only_there="keys.env" if private else None, in_trash=private) or in_trash.exists() != private or piece.folder.exists():
            self.wrong(f"{piece.folder.name} was not cleared away as it should: {removed}")
        if await ask(self.repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") is None:
            if await ask(self.repo, "merge-base", "--is-ancestor", tip, "main") is None:
                self.wrong(f"{branch} is gone, and main does not have its commits")

    async def tell(self) -> None:
        await self.begin()
        for _ in range(self.rng.randint(8, 16)):
            match self.rng.choice(
                ["new", "new", "work", "work", "work", "helper", "helper", "hand", "hand", "commit", "forward", "person", "revert"]
            ):
                case "new" if len(self.pieces) < 4:
                    await self.new_piece()
                    await self.work(self.pieces[-1])
                case "work" if self.pieces:
                    await self.work(self.rng.choice(self.pieces))
                case "helper" | "hand" | "commit" | "forward" as way if ready := [piece for piece in self.pieces if piece.changed]:
                    piece = self.rng.choice(ready)
                    ways = {"helper": self.by_helper, "hand": self.by_hand, "commit": self.as_one_commit, "forward": self.forward}
                    await ways[way](piece)
                    await self.prove(piece)
                case "person":
                    await self.person_commits()
                case "revert":
                    await self.take_back()
            if self.problems:
                return
        for piece in self.landed:
            await self.prove(piece)
            await self.clear_away(piece)


async def test_histories(tmp_path: Path) -> None:
    given = os.environ.get("HYPERGRAVITY_SEED")
    minutes = float(os.environ.get("HYPERGRAVITY_TORTURE", "0"))
    seed, end = int(given or secrets.randbits(48)), time.monotonic() + 60 * minutes
    seeds = iter([seed] if given else range(seed, seed + (10**9 if minutes else 4)))
    engine = Engine() if BUILT else None
    tally: Counter[str] = Counter()
    problems: list[str] = []

    async def some() -> None:
        for number in seeds:
            with TemporaryDirectory(dir=tmp_path) as root:
                story = Story(Path(root).resolve(), number, engine, tally)
                try:
                    await story.tell()
                except (GitProblem, OSError) as exc:
                    story.wrong(f"{type(exc).__name__}: {exc}")
                problems.extend(story.problems)
            tally["histories"] += 1
            if len(problems) >= 20 or (minutes and time.monotonic() >= end):
                break

    try:
        await asyncio.gather(*(some() for _ in range(4)))
    finally:
        if engine:
            await engine.close()
    print("\n".join(f"{count:>7} {what}" for what, count in sorted(tally.items())))
    assert not problems, "\n\n".join(problems)


async def test_ten_branches_same_three_files_arrive_while_main_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten branches edit the same three files while main moves; all marked lines arrive intact."""
    if BUILT is None:
        pytest.skip("The engine is not built: swift build --package-path engine")
    from hypergravity_server.agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
    from hypergravity_server.db import Database
    from hypergravity_server.lmstudio import LMStudioClient
    from hypergravity_server.models import ChatMessage
    from hypergravity_server.projects import Projects
    from hypergravity_server.work_keeper import WorkKeeper

    repo = tmp_path / "ten-repo"
    repo.mkdir()
    await do(repo, "init", "-q", "-b", "main")
    await do(repo, "config", "user.name", "Test")
    await do(repo, "config", "user.email", "test@localhost")
    await do(repo, "config", "commit.gpgsign", "false")
    shared_files = ("src/cart.py", "src/auth.py", "src/web.py")
    for rel in shared_files:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"zone {i} header\nzone {i} body\nzone {i} footer\n" for i in range(12)))
    await do(repo, "add", "-A")
    await do(repo, "commit", "-qm", "Initial three files")

    db = Database(tmp_path / "home" / "ten.db")
    await db.init()
    lm = LMStudioClient(base_url="http://127.0.0.1:9")
    agent = AgentRunner(
        db=db,
        lmstudio=lm,
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    projects = Projects(db)
    await projects.start()
    engine = Engine()
    keeper = WorkKeeper(agent, engine, projects)
    await keeper.start()

    def replace_zone(path: Path, zone: int, line: str) -> None:
        lines = path.read_text().splitlines()
        idx = lines.index(f"zone {zone} body")
        lines[idx] = line
        path.write_text("\n".join(lines) + "\n")

    def keep_both_markers(text: str) -> str:
        # Resolve zdiff3 conflict blocks by preserving every non-base marked line from both sides.
        out: list[str] = []
        state = "normal"
        ours: list[str] = []
        base: list[str] = []
        theirs: list[str] = []
        for line in text.splitlines():
            if line.startswith("<<<<<<< "):
                state, ours, base, theirs = "ours", [], [], []
            elif line.startswith("||||||| ") and state == "ours":
                state = "base"
            elif line.startswith("======= ") or (line == "=======" and state in ("ours", "base")):
                state = "theirs"
            elif line.startswith(">>>>>>> ") and state == "theirs":
                base_set = set(base)
                seen: set[str] = set()
                for kept in [*ours, *theirs]:
                    if kept not in base_set and kept not in seen:
                        seen.add(kept)
                        out.append(kept)
                state = "normal"
            elif state == "ours":
                ours.append(line)
            elif state == "base":
                base.append(line)
            elif state == "theirs":
                theirs.append(line)
            else:
                out.append(line)
        return "\n".join(out) + "\n"

    resolved_rounds = 0

    rounds_by_session: dict[str, int] = {}
    seen_goals: dict[str, list[list[str]]] = {}

    async def mock_fix(session: Any, goals: Any = None) -> None:
        nonlocal resolved_rounds
        resolved_rounds += 1
        rounds_by_session[session.id] = rounds_by_session.get(session.id, 0) + 1
        goal_list = list(goals or ())
        assert goal_list, f"Missing clash goals for {session.id}"
        assert any(f"Goal of “{session.title}”:" in goal for goal in goal_list), goal_list
        seen_goals.setdefault(session.id, []).append(goal_list)
        folder = Path(session.workspace_path)
        await git_merge.begin_merge(str(folder), "main")
        for rel in shared_files:
            path = folder / rel
            raw = path.read_text()
            if "<<<<<<< " in raw:
                path.write_text(keep_both_markers(raw))
        assert await git_merge.conclude_merge(str(folder)) is True

    monkeypatch.setattr(keeper.clashes, "fix", mock_fix)

    # Ten branches edit all three files: pairs (0,1), (2,3), (5,6), (8,9) clash on shared zones,
    # branch 4 clashes with main's initial zone-2 move, and branch 7 hits two mid-batch moves on zone 4.
    zone_for = (0, 0, 1, 1, 2, 3, 3, 4, 5, 5)
    expected_marks: set[str] = set()
    specs: list[dict[str, str]] = []
    sessions = []
    try:
        for idx in range(10):
            sid = f"br{idx:02d}{idx:02d}"
            folder = Path(await git_work.make_copy(str(repo), sid))
            session = await db.create_session(
                session_id=sid,
                title=f"Branch {idx}",
                workspace_path=str(folder),
                copy_of=str(repo),
                agent_id="claude",
                agent_mode="agent",
                model_id="default",
            )
            await keeper.created(session)
            await db.add_message(
                ChatMessage(
                    id=f"m-{sid}",
                    session_id=sid,
                    role="user",
                    content=f"Update branch {idx} on shared zones",
                    created_at="2026-12-26T00:00:00Z",
                )
            )
            await db.begin_run(sid, "2026-12-26T00:00:00Z")
            await db.end_run(sid, "completed")
            zone = zone_for[idx]
            for f_idx, rel in enumerate(shared_files):
                mark = f"qbr{chr(ord('a') + idx)}f{chr(ord('a') + f_idx)}aaaaaq"
                expected_marks.add(mark)
                replace_zone(folder / rel, zone, f"# {mark}")
            await git_work.commit(str(folder), f"Branch {idx}")
            facts = await keeper.look(sid)
            assert facts is not None and facts.tip and facts.tree
            specs.append({"id": sid, "tip": facts.tip, "tree": facts.tree})
            sessions.append(session)

        # Move main on zone 4 once the batch starts, and again before branch 7 re-enters after round 1.
        main_moved = False
        move2_done = False
        real_put = git_merge.put_into
        real_go = keeper.lander._go

        async def move_main_once(root: str, branch: str, tip: str, checked: str, **kwargs: Any) -> str:
            nonlocal main_moved
            res = await real_put(root, branch, tip, checked, **kwargs)
            if not main_moved:
                main_moved = True
                mark = "qmidmoveaaaq"
                expected_marks.add(mark)
                replace_zone(repo / shared_files[0], 4, f"# {mark}")
                await do(repo, "add", shared_files[0])
                await do(repo, "commit", "-qm", "Main moves mid-batch on zone 4")
            return res

        async def go_with_move2(project: str, entry: Any, message: str) -> None:
            nonlocal move2_done
            if (
                entry.session_id == "br0707"
                and rounds_by_session.get("br0707") == 1
                and not move2_done
            ):
                move2_done = True
                async with keeper.lander._turn_lock(str(repo)):
                    cart = repo / shared_files[0]
                    lines = cart.read_text().splitlines()
                    idx_m1 = lines.index("# qmidmoveaaaq")
                    lines.insert(idx_m1, "# qmidmovetwoq")
                    cart.write_text("\n".join(lines) + "\n")
                    expected_marks.add("qmidmovetwoq")
                    await do(repo, "add", shared_files[0])
                    await do(repo, "commit", "-qm", "Main moves again on zone 4")
            await real_go(project, entry, message)

        monkeypatch.setattr(git_merge, "put_into", move_main_once)
        monkeypatch.setattr(keeper.lander, "_go", go_with_move2)
        # The sessions must be eligible at confirmation. Move main before any entry gets its turn.
        async with keeper.lander._turn_lock(str(repo)):
            started = await keeper.lander.start_batch(str(repo), "main", specs, auto_resolve=True)
            # Move main on zone 2 across all three files so branch 4 conflicts with main right away.
            for f_idx, rel in enumerate(shared_files):
                mark = f"qmain{chr(ord('a') + f_idx)}bbbbbq"
                expected_marks.add(mark)
                replace_zone(repo / rel, 2, f"# {mark}")
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Main moves on zone 2")

        # Git starts many hundred times, which takes several times as long on Windows.
        end = time.monotonic() + (600 if sys.platform == "win32" else 120)
        while time.monotonic() < end:
            row = await db.get_merge_batch(started["batch_id"])
            if row is not None and row["state"] != "running":
                break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("Ten-branch batch did not finish in time")
        assert row is not None and row["state"] == "done", row
        assert resolved_rounds > 0
        assert rounds_by_session.get("br0404", 0) >= 1
        assert rounds_by_session.get("br0707") == 2
        assert any(
            "Goal of “Branch 0”:" in goal and "Update branch 0 on shared zones" in goal
            for goal_list in seen_goals.get("br0101", [])
            for goal in goal_list
        ), seen_goals.get("br0101")
        present: set[str] = set()
        for rel in shared_files:
            present.update(_MARK.findall((repo / rel).read_text()))
        missing = expected_marks - present
        assert not missing, f"Lost lines in main: {sorted(missing)}"
    finally:
        await agent.shutdown()
        await keeper.close()
        await lm.close()


async def test_new_file_in_a_moved_directory(tmp_path: Path) -> None:
    story = Story(tmp_path, 1, None, Counter())
    await story.begin()
    original = story.main
    story.main = original | {("name", "web"): "lib/web.py"}
    story.write(story.repo, original, story.main)
    await do(story.repo, "add", "-A")
    await do(story.repo, "commit", "-qm", "Move web")
    story.tip = await do(story.repo, "rev-parse", "HEAD")
    await story.new_piece()
    piece = story.pieces[0]
    piece.files = piece.base | {("name", "auth"): "lib/auth.py"}
    story.write(piece.folder, piece.base, piece.files)
    await git_work.commit(str(piece.folder), "Move auth")
    await do(story.repo, "revert", "--no-edit", "HEAD")
    story.main = original
    story.tip = await do(story.repo, "rev-parse", "HEAD")
    # The original name blocks the suggested move. Git reports both names
    # in a message but leaves no unmerged entries in the index. Some versions, as 2.41, leave the original name there.
    root = str(piece.folder)
    for _ in range(2):
        found = {file.path for file in await git_merge.begin_merge(root, "main")}
        unmerged = {line.partition("\t")[2] for line in (await do(piece.folder, "ls-files", "--unmerged")).splitlines()}
        assert found == (unmerged or {"src/auth.py", "lib/auth.py"}) and "src/auth.py" in found
        assert await git_merge.is_merging(root)
    await git_merge.give_up_merge(root)
    await story.take_main_in(piece)
    assert not story.problems
    assert (piece.folder / "lib/auth.py").exists() and (piece.folder / "src/web.py").exists()


async def test_revert_keeps_later_files_and_counts_a_shared_mode(tmp_path: Path) -> None:
    story = Story(tmp_path, 2, None, Counter())
    await story.begin()
    before = story.main
    mode = ("mode", "auth")
    after = before | {mode: _PROGRAM, ("name", "web"): "lib/web.py"}
    story.write(story.repo, before, after)
    await do(story.repo, "add", "-A")
    await do(story.repo, "commit", "-qm", "Move web and make auth executable")
    first = Piece(story.repo, before, after, story.tip, story.tip)
    first.landing = (await do(story.repo, "rev-parse", "HEAD"), before, after)
    second = Piece(story.repo, before, before | {mode: _PROGRAM}, story.tip, story.tip)
    second.note(before)
    story.landed = [first, second]
    story.main = after | {("file", "lib/new"): File(_TEXT, b"keep")}
    story.write(story.repo, after, story.main)
    await do(story.repo, "add", "-A")
    await do(story.repo, "commit", "-qm", "Add new")
    await story.take_back()
    assert not story.problems
    assert (story.repo / "lib/new").read_bytes() == b"keep"
    assert second.may_lack


@pytest.mark.skipif(sys.platform == "win32", reason="A folder on Windows does not show Git which files are programs")
async def test_repaired_mode_is_no_longer_left_out(tmp_path: Path) -> None:
    story = Story(tmp_path, 3, None, Counter())
    await story.begin()
    unit = ("mode", "cart")
    before = story.main
    wanted = before | {unit: _PROGRAM}
    piece = Piece(story.repo, before, wanted, story.tip, story.tip)
    story.pieces.append(piece)
    story.has_landed(piece, before, is_merge=True)
    assert piece.left_out == {unit: _TEXT}
    for files in (wanted, before):
        story.write(story.repo, story.main, files)
        await do(story.repo, "commit", "-qam", "Change permissions")
        await story.is_now(files, "changed", "a person changes permissions")
    assert not story.problems
    assert not piece.left_out


def test_both_keeps_a_binary_file_whole(tmp_path: Path) -> None:
    story = Story(tmp_path, 3, None, Counter())
    unit = ("file", "icon")
    story.main = {unit: File(_TEXT, b"qabcdefghijq\0")}
    piece = Piece(tmp_path, {}, {unit: File(_TEXT, b"other\n")}, "", "")
    # Appending text would destroy the binary even though its mark survives.
    assert story.joined(piece, lambda: "both") == (story.main, set())
