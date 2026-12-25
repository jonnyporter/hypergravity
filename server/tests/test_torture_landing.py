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
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from office import BUILT, own_surroundings  # noqa: F401

from hypergravity_server import git_merge, git_work
from hypergravity_server.engine import Engine
from hypergravity_server.git_run import GitProblem, ask, do, run

_TEXT, _PROGRAM, _LINK = 0o100644, 0o100755, 0o120000
_MARK = re.compile(r"q[a-z]{10}q")
_ZONES = 6
_ODD = ["-dash", ":(glob)*", "quote'\"", "tab\tline\n二", "[*]", " space ", "ä.txt", "new.py", "lib/new.py", "Run"]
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


def paths_of(files: Files, unit: Unit) -> str:
    return unit[1] if unit[0] == "file" else files["name", unit[1]]


@dataclass(eq=False)
class Piece:
    folder: Path
    # What it began with or took in since, what it has now, and what it changed all in all.
    base: Files
    files: Files
    at: str
    before: Files = field(default_factory=dict)
    # The lines it wrote, and those of others that it threw away without knowing them.
    marks: set[str] = field(default_factory=set)
    forgot: set[str] = field(default_factory=set)
    has_merged: bool = False
    merge: tuple[str, Files, Files] | None = None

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
            match self.rng.choice(["add", "add", "add", "replace", "remove", "noise"]):
                case "replace" if new:
                    new[at % len(new)] = self.line()
                case "remove" if new:
                    del new[at % len(new)]
                case "noise":
                    new.insert(at, self.rng.choice(_NOISE))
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
                            File(_TEXT, lines.encode() + b"\n"), File(_TEXT, lines.encode()), File(_PROGRAM, lines.encode() + b"\n"),
                            File(_LINK, self.line().strip().encode()), File(_TEXT, lines.encode() + bytes(300)), File(_TEXT, b""),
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
                    new[unit] = _TEXT if new[unit] == _PROGRAM else _PROGRAM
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

    async def is_exact(self, folder: Path, ref: str, files: Files) -> bool:
        code, out, _ = await run(["git", "ls-tree", "-r", "-z", ref], folder)
        there = {path: tuple(told.split()[::2]) for told, path in (row.split("\t", 1) for row in out.split("\0") if row)}
        return code == 0 and there == {path: (f"{file.mode:o}", file.id) for path, file in shown(files).items()}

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
        self.main, self.tip = files, await do(self.repo, "rev-parse", "main")
        self.told.append(f"{what} ({self.tip[:8]})")
        if not await self.is_exact(self.repo, "main", files):
            self.wrong("main is not what was written")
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
            elif choice == "both" and theirs and mine and {theirs.mode, mine.mode} == {_TEXT} if unit[0] == "file" else False:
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
        self.pieces.append(Piece(folder, self.main, self.main, self.tip))

    async def work(self, piece: Piece) -> None:
        new = self.change(piece.files)
        if shown(new) == shown(piece.files):
            return
        piece.marks |= marks(new) - marks(piece.files)
        self.write(piece.folder, piece.files, new)
        piece.files = new
        piece.note(piece.base)
        await git_work.commit(str(piece.folder), f"Work of {piece.folder.name}")

    async def take_main_in(self, piece: Piece) -> None:
        disputed = self.disputed(piece)
        try:
            await git_merge.take_in(str(piece.folder), "main")
            if disputed:
                self.wrong(f"Git joined what both have changed: {disputed}")
            new, forgot = self.joined(piece, lambda: "both")
        except git_merge.Clash as clash:
            if not disputed:
                self.wrong(f"a clash without a reason: {clash.files}")
            await git_merge.begin_merge(str(piece.folder), "main")
            new, forgot = self.joined(piece, lambda: self.rng.choice(["both", "both", "mine", "theirs"]))
            await self.rewrite(piece.folder, new)
            if not await git_merge.conclude_merge(str(piece.folder)):
                self.wrong("a merge without marks stays open")
        piece.has_merged = True
        piece.forgot |= forgot
        self.told.append(f"{piece.folder.name} takes main in{', forgets ' + str(len(forgot)) if forgot else ''}")
        piece.files, piece.base, piece.at = new, self.main, self.tip
        piece.note(piece.base)
        if not await self.is_exact(piece.folder, "HEAD", new):
            self.wrong(f"{piece.folder.name} is not what was written after it took main in")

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
        for _ in range(6):
            way = asyncio.ensure_future(git_merge.put_into(str(piece.folder), "main", self.tip, checked))
            if self.rng.random() < 0.3:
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
        self.has_landed(piece, before)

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
        self.has_landed(piece, before)

    async def as_one_commit(self, piece: Piece) -> None:
        """Without a merge: squashed, or its commits picked one by one."""
        if self.disputed(piece) or piece.forgot:
            return await self.by_hand(piece)
        branch, new = await self.branch(piece), self.joined(piece, lambda: "both")[0]
        if shown(new) == shown(self.main):
            return await self.by_hand(piece)
        if piece.has_merged or self.rng.random() < 0.5:
            await do(self.repo, "merge", "-q", "--squash", branch)
            await do(self.repo, "commit", "-qm", f"All of {piece.folder.name}")
        else:
            code, _, _ = await run(["git", "cherry-pick", f"{piece.at}..{branch}"], self.repo)
            if code != 0:
                await do(self.repo, "cherry-pick", "--abort")
                return await self.by_hand(piece)
        await self.is_now(new, "changed", f"{piece.folder.name} without a merge")
        self.has_landed(piece, None)

    async def branch(self, piece: Piece) -> str:
        return await do(piece.folder, "symbolic-ref", "--short", "HEAD")

    def has_landed(self, piece: Piece, before: Files | None) -> None:
        """What it wrote and what is not in main now never got there."""
        now = marks(self.main)
        piece.marks &= marks(piece.files)
        for mark in piece.marks - now:
            self.fate[mark] = "forgotten"
        piece.merge = (self.tip, before, self.main) if before is not None else None
        self.pieces.remove(piece)
        self.landed.append(piece)
        self.tally["landed"] += 1

    async def take_back(self) -> None:
        """The revert of a merge, as long as nothing was changed there since."""
        choices = [piece for piece in self.landed if piece.merge]
        if not choices:
            return
        piece = self.rng.choice(choices)
        assert piece.merge
        merge, before, after = piece.merge
        units = [unit for unit in after if after[unit] != before.get(unit)]
        if not units or any(self.main.get(unit) != after[unit] for unit in units):
            return
        await do(self.repo, "revert", "--no-edit", "-m", "1", merge)
        await self.is_now(self.main | {unit: before.get(unit) for unit in units}, "taken back", f"the merge of {piece.folder.name} is reverted")
        self.tally["reverted"] += 1
        piece.merge = None

    # What the engine says about it

    async def prove(self, piece: Piece) -> None:
        if self.engine is None:
            return
        facts = await self.engine.ask("facts", path=str(piece.folder), target="main", limit=300)
        state = facts["landed"]["state"]
        gone = {mark for mark in piece.marks if self.fate.get(mark) in ("forgotten", "taken back")}
        self.tally[f"{'lost' if gone else 'in main'}, said {state}"] += 1
        if state != "lost" and not gone:
            return
        name = piece.folder.name
        if state != "lost" and piece.merge is None and state in ("open", "unclear") and not any(self.fate.get(mark) == "taken back" for mark in gone):
            # Without a merge nobody knows that it was meant to be there, but it does not say that it is.
            return
        detail = await self.engine.ask("piece", path=str(self.repo), piece=f"worktree:{piece.folder}", target="main", limit=300)
        files = shown(piece.files)
        named: set[str] = set()
        for lost in detail["lost"]:
            text = "\n".join(lost["lines"]) if lost["lines"] else files[lost["path"]].data.decode("latin-1") if lost["path"] in files else ""
            if not lost["is_back"]:
                named |= set(_MARK.findall(text)) & piece.marks
        said = [(lost["path"], lost["lines"], (lost.get("lost_in") or {}).get("title")) for lost in detail["lost"]]
        if missed := gone - named:
            self.tally["missed"] += 1
            self.wrong(f"{name}: {len(missed)} lost lines are not named, it says {state} {said}: {sorted(missed)}")
        if invented := named - gone:
            self.tally["false alarms"] += 1
            self.wrong(f"{name}: a false alarm about {[(mark, self.fate.get(mark)) for mark in sorted(invented)]}, it says {state} {said}")
        elif state == "lost" and not gone and not self.has_silent_loss(piece):
            self.tally["false alarms"] += 1
            self.wrong(f"{name}: a false alarm, it says {said}")

    def has_silent_loss(self, piece: Piece) -> bool:
        """Something without a mark is as it was before: a blank line, a mode, a name, or a line that it had deleted."""
        return any(self.main.get(unit) != piece.files.get(unit) for unit in piece.before)

    async def clear_away(self, piece: Piece) -> None:
        private = self.rng.random() < 0.5
        for path, is_there in (("node_modules/a/index.js", True), ("keys.env", private)):
            if is_there:
                (piece.folder / path).parent.mkdir(parents=True, exist_ok=True)
                (piece.folder / path).write_text(piece.folder.name)
        branch, tip = await self.branch(piece), await do(piece.folder, "rev-parse", "HEAD")
        removed = await git_work.remove_copy(str(piece.folder), has_landed=True)
        in_trash = Path(os.environ["HYPERGRAVITY_TRASH"]) / piece.folder.name / "keys.env"
        if removed != git_work.Removed(only_there="keys.env" if private else None) or in_trash.exists() != private or piece.folder.exists():
            self.wrong(f"{piece.folder.name} was not cleared away as it should: {removed}")
        if await ask(self.repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") is None:
            if await ask(self.repo, "merge-base", "--is-ancestor", tip, "main") is None:
                self.wrong(f"{branch} is gone, and main does not have its commits")

    async def tell(self) -> None:
        await self.begin()
        for _ in range(self.rng.randint(8, 16)):
            match self.rng.choice(["new", "new", "work", "work", "work", "helper", "helper", "hand", "commit", "person", "revert"]):
                case "new" if len(self.pieces) < 4:
                    await self.new_piece()
                    await self.work(self.pieces[-1])
                case "work" if self.pieces:
                    await self.work(self.rng.choice(self.pieces))
                case "helper" | "hand" | "commit" as way if ready := [piece for piece in self.pieces if piece.changed]:
                    piece = self.rng.choice(ready)
                    await {"helper": self.by_helper, "hand": self.by_hand, "commit": self.as_one_commit}[way](piece)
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
