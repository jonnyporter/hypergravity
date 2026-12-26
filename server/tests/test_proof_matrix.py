"""Every kind of change, in every way into main and out of it again. The engine has to say of each whether it is
in main, and has to name the file that is not."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from office import needs_engine, own_surroundings  # noqa: F401

from hypergravity_server.engine import Engine
from hypergravity_server.git_run import GitProblem, do, run

pytestmark = needs_engine

_TEXT = [f"line {number} of the text" for number in range(1, 31)]
_CODE = ["def total(items):", "    amount = 0", "    for item in items:", "        amount += item", "    return amount", ""]


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def _start(root: Path) -> None:
    for name in ("text", "gone", "old-name", "readme", "thing", "becomes-link", "folder/inner", "folder/other"):
        _write(root / f"{name}.txt", [f"{name}: {line}" for line in _TEXT])
    (root / "thing.txt").rename(root / "thing")
    _write(root / "code.py", [*_CODE, *[line.replace("total", "count") for line in _CODE], "timeout = 30", "pair = (1)", "name = 'plum'", "stop()"])
    _write(root / "blank.txt", ["one", "two", "three", "", "four", "five", "}", "six"])
    for name, mode in (("run.sh", 0o644), ("tool.sh", 0o755)):
        _write(root / name, ["echo hello"])
        (root / name).chmod(mode)
    (root / "there").symlink_to("text.txt")
    (root / "becomes-file").symlink_to("text.txt")
    (root / "data.bin").write_bytes(bytes(range(256)))
    (root / "old.bin").write_bytes(bytes(range(255, -1, -1)))
    (root / "empty").write_bytes(b"")
    (root / "latin.txt").write_bytes("Käse\nBrot\nWürze\nSalz\n".encode("latin-1"))
    _write(root / "big.txt", [f"{number:07} " + "x" * 40 for number in range(46_000)])
    _write(root / "other.txt", ["other"])


def _lines(name: str, change: Callable[[list[str]], list[str]]) -> Callable[[Path], None]:
    def work(root: Path) -> None:
        _write(root / name, change((root / name).read_text().splitlines()))

    return work


def _put(name: str, data: bytes | str | None, mode: int | None = None) -> Callable[[Path], None]:
    """Bytes are a file, a text is where a link leads, and `None` is nothing."""

    def work(root: Path) -> None:
        path = root / name
        path.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.symlink_to(data)
        elif data is not None:
            path.write_bytes(data)
            path.chmod(mode or 0o644)

    return work


def _all(*steps: Callable[[Path], None]) -> Callable[[Path], None]:
    def work(root: Path) -> None:
        for step in steps:
            step(root)

    return work


def _instead(old: str, new: str) -> Callable[[list[str]], list[str]]:
    return lambda lines: [new if line == old else line for line in lines]


def _renames(old: str, new: str) -> Callable[[Path], None]:
    return lambda root: (root / old).rename(root / new) and None


def _renames_only_the_letters(old: str, new: str) -> Callable[[Path], None]:
    """A Mac takes both names for the same file, so Git has to be told."""
    return lambda root: subprocess.run(["git", "mv", old, new], cwd=root, check=True) and None


@dataclass
class Kind:
    path: str
    work: Callable[[Path], None]
    # What somebody does with it later who has seen it.
    later: Callable[[Path], None]
    # Only blank lines and brackets. A revert of them alone is not worth a word, and without a merge that names the work
    # nobody can say whose they were.
    is_silent: bool = False


_AGAIN = _lines("text.txt", lambda lines: [line.replace("new", "newer").replace("something else", "yet another thing") for line in lines] + ["more"])
KINDS = {
    "added lines": Kind("text.txt", _lines("text.txt", lambda a: [*a[:10], "a new line", "and a new second one", *a[10:]]), _AGAIN),
    "a changed line": Kind("text.txt", _lines("text.txt", lambda a: [*a[:10], "text: says something else", *a[11:]]), _AGAIN),
    "deleted lines": Kind("text.txt", _lines("text.txt", lambda a: [*a[:10], *a[13:]]), _lines("text.txt", lambda a: [*a[:12], *a[14:]])),
    "moved lines": Kind("text.txt", _lines("text.txt", lambda a: [*a[:5], *a[9:25], *a[5:9], *a[25:]]), _AGAIN),
    "swapped lines": Kind("code.py", _lines("code.py", lambda a: [*a[:3], a[4], a[3], *a[5:]]), _lines("code.py", lambda a: [*a, "more()"])),
    "a line that stands elsewhere too": Kind(
        "code.py", _lines("code.py", lambda a: [*a[:3], "    return amount", *a[3:]]), _lines("code.py", lambda a: [*a[:3], *a[4:]])
    ),
    "a block that stands elsewhere too": Kind(
        "text.txt", _lines("text.txt", lambda a: [*a[:20], *a[4:8], *a[20:]]), _lines("text.txt", lambda a: [*a[:20], *a[24:]])
    ),
    "one of two equal lines deleted": Kind(
        "code.py", _lines("code.py", lambda a: [*a[:4], *a[5:]]), _lines("code.py", lambda a: [*a, "more()"])
    ),
    "a number": Kind("code.py", _lines("code.py", _instead("timeout = 30", "timeout = 60")), _lines("code.py", _instead("timeout = 60", "timeout = 90"))),
    "indentation": Kind(
        "code.py", _lines("code.py", lambda a: [*a[:4], "        return amount", *a[5:]]), _lines("code.py", lambda a: [*a[:4], "  return amount", *a[5:]])
    ),
    "a comma": Kind("code.py", _lines("code.py", _instead("pair = (1)", "pair = (1,)")), _lines("code.py", _instead("pair = (1,)", "pair = (1, 2)"))),
    "a semicolon": Kind("code.py", _lines("code.py", _instead("stop()", "stop();")), _lines("code.py", _instead("stop();", "stop(1);"))),
    "quotes": Kind("code.py", _lines("code.py", _instead("name = 'plum'", 'name = "plum"')), _lines("code.py", _instead('name = "plum"', 'name = "pear"'))),
    "a blank line": Kind("blank.txt", _lines("blank.txt", lambda a: [*a[:2], "", *a[2:]]), _lines("blank.txt", lambda a: [*a, "more"]), True),
    "a blank line less": Kind("blank.txt", _lines("blank.txt", lambda a: [*a[:3], *a[4:]]), _lines("blank.txt", lambda a: [*a, "more"]), True),
    "a bracket": Kind("blank.txt", _lines("blank.txt", lambda a: [*a[:2], "}", *a[2:]]), _lines("blank.txt", lambda a: [*a, "more"]), True),
    "a new file": Kind("sub/new.txt", _put("sub/new.txt", b"one\ntwo\n\nthree\n"), _put("sub/new.txt", b"one\n2\n\nthree\n")),
    "a new empty file": Kind("sub/empty", _put("sub/empty", b""), _put("sub/empty", b"not empty\n")),
    "a deleted file": Kind("gone.txt", _put("gone.txt", None), _put("gone.txt", b"something new under the old name\n")),
    "a deleted empty file": Kind("empty", _put("empty", None), _put("empty", b"something new under the old name\n")),
    "another name": Kind("new-name.txt", _renames("old-name.txt", "new-name.txt"), _renames("new-name.txt", "newest-name.txt")),
    "another name and a line": Kind(
        "new-name.txt", _all(_renames("old-name.txt", "new-name.txt"), _lines("new-name.txt", lambda a: [*a[:10], "a new line", *a[10:]])),
        _lines("new-name.txt", _instead("a new line", "a newer line")),
    ),
    "a name in capitals": Kind("README.txt", _renames_only_the_letters("readme.txt", "README.txt"), _lines("README.txt", lambda a: [*a, "more"])),
    "permission to run": Kind("run.sh", lambda root: (root / "run.sh").chmod(0o755), lambda root: (root / "run.sh").chmod(0o644)),
    "no permission to run": Kind("tool.sh", lambda root: (root / "tool.sh").chmod(0o644), lambda root: (root / "tool.sh").chmod(0o755)),
    "a new link": Kind("sub/link", _put("sub/link", "../text.txt"), _put("sub/link", "../code.py")),
    "a link that leads elsewhere": Kind("there", _put("there", "code.py"), _put("there", "blank.txt")),
    "a deleted link": Kind("there", _put("there", None), _put("there", "blank.txt")),
    "a link that becomes a file": Kind("becomes-file", _put("becomes-file", b"now a file\nwith two lines\n"), _put("becomes-file", b"now a file\n")),
    "a file that becomes a link": Kind("becomes-link.txt", _put("becomes-link.txt", "text.txt"), _put("becomes-link.txt", "code.py")),
    "a file that becomes a folder": Kind("thing/inner.txt", _all(_put("thing", None), _put("thing/inner.txt", b"inside\n")), _put("thing/inner.txt", b"inside it\n")),
    "a new binary file": Kind("sub/new.bin", _put("sub/new.bin", bytes(300)), _put("sub/new.bin", bytes(400))),
    "a changed binary file": Kind("data.bin", _put("data.bin", bytes(300)), _put("data.bin", bytes(400))),
    "a deleted binary file": Kind("old.bin", _put("old.bin", None), _put("old.bin", bytes(400))),
    "text that is not UTF-8": Kind(
        "latin.txt", _put("latin.txt", "Käse\nBrötchen\nWürze\nSalz\n".encode("latin-1")), _put("latin.txt", "Käse\nBröselä\nWürze\nSalz\n".encode("latin-1"))
    ),
    "a line in a very large file": Kind(
        "big.txt", _lines("big.txt", lambda a: [*a[:20_000], "a new line", *a[20_000:]]), _lines("big.txt", _instead("a new line", "a newer line"))
    ),
}  # fmt: skip


async def _merge(repo: Path) -> None:
    await do(repo, "merge", "-q", "--no-ff", "-m", "Merge work", "work")


async def _files_of(repo: Path, tree: str, *others: tuple[str, str]) -> None:
    """The folder and what is about to be committed are as in that commit, except for some files."""
    await do(repo, "read-tree", "--reset", "-u", tree)
    for commit, path in others:
        await do(repo, "checkout", commit, "--", path)


async def _by_hand(repo: Path, kind: Kind) -> None:
    kind.later(repo)
    await do(repo, "add", "-A")
    await do(repo, "commit", "-qm", "Make it better")


async def _left_out(repo: Path, kind: Kind) -> None:
    await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
    await _files_of(repo, "HEAD", ("work", "other.txt"))
    await do(repo, "commit", "-qm", "Merge work")


async def _overrun(repo: Path, kind: Kind) -> None:
    """Somebody merges a branch from before that, and takes its side for files that it has not even changed."""
    await run(["git", "merge", "-q", "--no-ff", "--no-commit", "side"], repo)
    await _files_of(repo, "start", ("work", "other.txt"), ("HEAD", "meanwhile.txt"), ("side", "side.txt"))
    await do(repo, "commit", "-qm", "Merge side")


async def _squash(repo: Path, kind: Kind) -> None:
    await do(repo, "merge", "-q", "--squash", "work")
    await do(repo, "commit", "-qm", "All of it (#3)")


async def _pick(repo: Path, kind: Kind) -> None:
    await do(repo, "cherry-pick", "start..work")


async def _revert(repo: Path, *how: str) -> None:
    await do(repo, "revert", "--no-edit", *how, "HEAD")


Way = Callable[[Path, Kind], Awaitable[None]]


def _then(*steps: Way) -> Way:
    async def all_of(repo: Path, kind: Kind) -> None:
        for step in steps:
            await step(repo, kind)

    return all_of


async def _nothing(repo: Path, kind: Kind) -> None:
    pass


async def _rebase(repo: Path, kind: Kind) -> None:
    await _put_on_top(repo, kind)
    await do(repo, "merge", "-q", "--ff-only", "work")


async def _turned_around(repo: Path, kind: Kind) -> None:
    """The branch takes main in, and main then moves to where the branch is."""
    await _take_in(repo, kind)
    await do(repo, "merge", "-q", "--ff-only", "work")


async def _take_in(repo: Path, kind: Kind) -> None:
    await do(repo.parent / "copy", "merge", "-q", "--no-edit", "main")


async def _put_on_top(repo: Path, kind: Kind) -> None:
    await do(repo.parent / "copy", "rebase", "-q", "main")


async def _put_there(repo: Path, kind: Kind) -> None:
    await do(repo.parent / "copy", "reset", "-q", "--hard", "main")


async def _merge_and_go_on(repo: Path, kind: Kind) -> None:
    await _merge(repo)
    _write(repo / "more.txt", ["more"])
    await do(repo, "add", "-A")
    await do(repo, "commit", "-qm", "wip")


WAYS: dict[str, tuple[str, Way]] = {
    "not merged": ("open", _nothing),
    "main taken in": ("open", _take_in),
    "merged": ("arrived", _merge_and_go_on),
    "squashed": ("arrived", _squash),
    "picked": ("arrived", _pick),
    "rebased": ("arrived", _rebase),
    "turned around": ("arrived", _turned_around),
    "merged and changed later": ("arrived", _then(lambda repo, _: _merge(repo), _by_hand)),
    "squashed and changed later": ("arrived", _then(_squash, _by_hand)),
    "taken back twice": ("arrived", _then(lambda repo, _: _merge(repo), lambda repo, _: _revert(repo, "-m", "1"), lambda repo, _: _revert(repo))),
    "merged without anything": ("lost", lambda repo, _: do(repo, "merge", "-q", "-s", "ours", "-m", "Merge work", "work")),  # type: ignore[dict-item]
    "left out of a merge": ("lost", _left_out),
    "left out, and others went on": ("lost", _then(_left_out, _merge_and_go_on)),
    "left out, and main taken in": ("lost", _then(_left_out, _take_in)),
    "overrun by another merge": ("lost", _then(lambda repo, _: _merge(repo), _overrun)),
    "taken back": ("lost", _then(lambda repo, _: _merge(repo), lambda repo, _: _revert(repo, "-m", "1"))),
    "squashed and taken back": ("lost", _then(_squash, lambda repo, _: _revert(repo))),
    # Nothing between the two shows the work any more.
    "squashed, and main taken in": ("arrived", _then(_squash, _take_in)),
    "squashed, and put on top of main": ("arrived", _then(_squash, _put_on_top)),
    "squashed, main taken in, and overrun": ("lost", _then(_squash, _take_in, _overrun)),
    "squashed, put where main is, and overrun": ("lost", _then(_squash, _put_there, _overrun)),
}


async def _tell(folder: Path, kind: Kind, way: Way, engine: Engine) -> tuple[str, list[str]]:
    repo, copy = folder / "repo", folder / "copy"
    repo.mkdir(parents=True)
    await do(repo, "init", "-q")
    _start(repo)
    await do(repo, "add", "-A")
    await do(repo, "commit", "-qm", "Start")
    await do(repo, "tag", "start")
    await do(repo, "worktree", "add", "-q", "-b", "side", "../side")
    await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
    kind.work(copy)
    await do(copy, "add", "-A")
    await do(copy, "commit", "-qm", "The work")
    _write(copy / "other.txt", ["other", "work that arrives", "in every merge but one"])
    await do(copy, "commit", "-qam", "Something else")
    for place, name in ((folder / "side", "side.txt"), (repo, "meanwhile.txt")):
        _write(place / name, [f"of {name}"])
        await do(place, "add", "-A")
        await do(place, "commit", "-qm", f"Add {name}")
    start = await do(repo, "rev-parse", "start")
    if way is _merge_and_go_on:
        await _merge_and_go_on(repo, kind)
    else:
        await way(repo, kind)
    facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
    detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
    return facts["landed"]["state"], sorted({lost["path"] for lost in detail["lost"]})


@pytest.mark.parametrize("way", WAYS)
async def test_every_kind_of_change(way: str, tmp_path: Path) -> None:
    expected, how = WAYS[way]
    engine, turns, wrong = Engine(), asyncio.Semaphore(6), []
    chosen = os.environ.get("HYPERGRAVITY_KIND")

    async def one(number: int, name: str) -> None:
        async with turns:
            kind = KINDS[name]
            try:
                state, lost = await _tell(tmp_path.resolve() / str(number), kind, how, engine)
            except GitProblem as exc:
                state, lost = f"Git says {exc}", []
            wanted = "arrived" if kind.is_silent and way.startswith("squashed, ") else expected
            if state != wanted:
                wrong.append(f"{name}: {state} {lost}")
            elif wanted == "lost" and kind.path not in lost and not (kind.is_silent and "taken back" in way):
                wrong.append(f"{name}: lost, and {kind.path} is not among {lost}")

    try:
        await asyncio.gather(*(one(number, name) for number, name in enumerate(KINDS) if chosen in (None, name)))
    finally:
        await engine.close()
    assert not wrong, f"{way} should be {expected}:\n" + "\n".join(sorted(wrong))
