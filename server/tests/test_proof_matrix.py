"""Every kind of change, in every way into main and out of it again. The engine has to say of each whether it is
in main, and has to name the file that is not."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from office import git, needs_engine, own_surroundings  # noqa: F401
from test_proof_cases import make_history

from hypergravity_server.engine import Engine, EngineProblem
from hypergravity_server.git_run import GitProblem, do, run

pytestmark = needs_engine

_TEXT = [f"line {number} of the text" for number in range(1, 31)]
_CODE = ["def total(items):", "    amount = 0", "    for item in items:", "        amount += item", "    return amount", ""]


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def _mode(path: Path, mode: int) -> None:
    path.chmod(mode)
    if sys.platform == "win32":  # Files have no such right there, and Git only keeps it in its index.
        git(path.parent, "update-index", "--add", f"--chmod={'+x' if mode & 0o100 else '-x'}", path.name)


def _start(root: Path) -> None:
    for name in ("text", "gone", "old-name", "readme", "thing", "becomes-link", "folder/inner", "folder/other"):
        _write(root / f"{name}.txt", [f"{name}: {line}" for line in _TEXT])
    (root / "thing.txt").rename(root / "thing")
    _write(root / "code.py", [*_CODE, *[line.replace("total", "count") for line in _CODE], "timeout = 30", "pair = (1)", "name = 'plum'", "stop()"])
    _write(root / "blank.txt", ["one", "two", "three", "", "four", "five", "}", "six"])
    for name, mode in (("run.sh", 0o644), ("tool.sh", 0o755)):
        _write(root / name, ["echo hello"])
        _mode(root / name, mode)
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
            _mode(path, mode or 0o644)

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
    "permission to run": Kind("run.sh", lambda root: _mode(root / "run.sh", 0o755), lambda root: _mode(root / "run.sh", 0o644)),
    "no permission to run": Kind("tool.sh", lambda root: _mode(root / "tool.sh", 0o644), lambda root: _mode(root / "tool.sh", 0o755)),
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


def _move_key(text: str) -> tuple[str, str]:
    canonical = "".join(ch for ch in text if ch not in " \t\n\x0b\x0c\r,;").replace("'", '"').replace("`", '"')
    if not any(ch.isalnum() or ch == "_" or ord(ch) >= 0x80 for ch in canonical):
        return ("silent", text)
    return ("sig", "".join(ch for ch in text if ch not in " \t\n\x0b\x0c\r"))


def lost_count_problem(facts: dict[str, Any], detail: dict[str, Any]) -> str | None:
    landed = facts["landed"]
    lost_items = detail["lost"]
    counts = [len(item["lines"]) + (item.get("more_lines") or 0) for item in lost_items]
    total = sum(max(1, count) for count in counts)
    if landed["missing"] != total:
        return f"missing {landed['missing']} disagrees with detail count {total}: {lost_items}"
    lost_added = sum(count for item, count in zip(lost_items, counts, strict=True) if not item["is_back"] and count > 0)
    lost_removed = sum(count for item, count in zip(lost_items, counts, strict=True) if item["is_back"] and count > 0)
    whole_lost = sum(1 for count in counts if count == 0)
    if lost_added > landed["lines"]:
        return f"lost {lost_added} added lines of {landed['lines']}"
    if lost_removed > facts["removed"]:
        return f"lost {lost_removed} deleted lines of {facts['removed']}"
    if not lost_removed and not whole_lost and landed["missing"] > landed["lines"]:
        return f"lost {landed['missing']} of {landed['lines']} lines"

    by_path: dict[str, dict[str, Any]] = {}
    by_old_path: dict[str, dict[str, Any]] = {}
    for entry in facts["files"]:
        by_path[entry["path"]] = entry
        if old := entry.get("old_path"):
            by_old_path[old] = entry

    whole_seen: set[tuple[str, str]] = set()
    added_by_file: dict[str, int] = {}
    removed_by_file: dict[str, int] = {}
    added_keys_by_file: dict[str, dict[tuple[str, str], int]] = {}
    removed_keys_by_file: dict[str, dict[tuple[str, str], int]] = {}
    for item, count in zip(lost_items, counts, strict=True):
        if count <= 0:
            pair = (item["path"], item["kind"])
            if pair in whole_seen:
                return f"duplicate whole-file loss for {pair}"
            whole_seen.add(pair)
            continue
        target = by_path.get(item["path"]) or by_old_path.get(item["path"])
        key = target["path"] if target else item["path"]
        bucket = removed_by_file if item["is_back"] else added_by_file
        bucket[key] = bucket.get(key, 0) + count
        key_bucket = (removed_keys_by_file if item["is_back"] else added_keys_by_file).setdefault(key, {})
        for line in item["lines"]:
            mk = _move_key(line)
            key_bucket[mk] = key_bucket.get(mk, 0) + 1

    for path in sorted(added_by_file.keys() | removed_by_file.keys()):
        entry = by_path.get(path) or by_old_path.get(path)
        if entry is None:
            return f"lost lines in {path}, which is not in facts files"
        file_added = entry.get("added") or 0
        file_removed = entry.get("removed") or 0
        added_total = added_by_file.get(path, 0)
        removed_total = removed_by_file.get(path, 0)
        if added_total > file_added:
            return f"{path}: lost {added_total} added lines of {file_added}"
        if removed_total > file_removed:
            return f"{path}: lost {removed_total} deleted lines of {file_removed}"
        added_keys = added_keys_by_file.get(path, {})
        removed_keys = removed_keys_by_file.get(path, {})
        shared_count = sum(min(added_keys[mk], removed_keys[mk]) for mk in added_keys.keys() & removed_keys.keys())
        if added_total + removed_total > file_added + file_removed - shared_count:
            return f"{path}: lost {added_total} added and {removed_total} deleted lines (shared {shared_count}) of +{file_added}/-{file_removed}"
    return None


async def _assert_lost_counts(
    engine: Engine, repo: Path, copy: Path, facts: dict[str, Any], start: str | None = None
) -> dict[str, Any]:
    extra = {"from": start} if start is not None else {}
    detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **extra)
    problem = lost_count_problem(facts, detail)
    assert problem is None, problem
    return detail


async def _tell(folder: Path, kind: Kind, way: Way, engine: Engine) -> tuple[str, list[str], str | None]:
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
    return facts["landed"]["state"], sorted({lost["path"] for lost in detail["lost"]}), lost_count_problem(facts, detail)


@pytest.mark.parametrize("way", WAYS)
async def test_every_kind_of_change(way: str, tmp_path: Path) -> None:
    # Skips here where links need rights, and not in the middle of what runs side by side.
    (tmp_path / "may link").symlink_to("text.txt")
    expected, how = WAYS[way]
    engine, turns, wrong = Engine(), asyncio.Semaphore(6), []
    chosen = os.environ.get("HYPERGRAVITY_KIND")

    async def one(number: int, name: str) -> None:
        async with turns:
            kind = KINDS[name]
            try:
                state, lost, count_problem = await _tell(tmp_path.resolve() / str(number), kind, how, engine)
            except GitProblem as exc:
                state, lost, count_problem = f"Git says {exc}", [], None
            wanted = "arrived" if kind.is_silent and way.startswith("squashed, ") else expected
            if state != wanted:
                wrong.append(f"{name}: {state} {lost}")
            elif wanted == "lost" and kind.path not in lost and not (kind.is_silent and "taken back" in way):
                wrong.append(f"{name}: lost, and {kind.path} is not among {lost}")
            if count_problem:
                wrong.append(f"{name}: {count_problem}")

    try:
        await asyncio.gather(*(one(number, name) for number, name in enumerate(KINDS) if chosen in (None, name)))
    finally:
        await engine.close()
    assert not wrong, f"{way} should be {expected}:\n" + "\n".join(sorted(wrong))


async def test_renames_across_stretches_keep_only_first_and_last_name(tmp_path: Path) -> None:
    """Renames across merged and squashed stretches keep old_path, drop middle names, preserve new files, and cancel add-rename-delete."""
    engine = Engine()
    try:
        # Rename followed by an edit across merged stretches.
        one = tmp_path.resolve() / "once"
        repo, copy = one / "repo", one / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/cart.py", [f"line {n}" for n in range(1, 20)])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        (copy / "lib").mkdir()
        (copy / "src/cart.py").rename(copy / "lib/cart-1.py")
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Rename")
        _write(repo / "meanwhile.txt", ["main 1"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main 1")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge rename", "work")
        _write(copy / "lib/cart-1.py", [f"line {n}" for n in range(1, 20)] + ["added = 1"])
        await do(copy, "commit", "-qam", "Edit")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge edit", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert [(f["path"], f.get("old_path"), f["kind"]) for f in facts["files"]] == [("lib/cart-1.py", "src/cart.py", "renamed")]

        # Rename squashed onto main, then main taken in and file edited.
        squashed = tmp_path.resolve() / "squashed"
        repo, copy = squashed / "repo", squashed / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/cart.py", [f"line {n}" for n in range(1, 20)])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        (copy / "lib").mkdir()
        (copy / "src/cart.py").rename(copy / "lib/cart-1.py")
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Rename")
        _write(repo / "meanwhile.txt", ["main 1"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main 1")
        await do(repo, "merge", "-q", "--squash", "work")
        await do(repo, "commit", "-qm", "Squash rename")
        await do(copy, "merge", "-q", "--no-edit", "main")
        _write(copy / "lib/cart-1.py", [f"line {n}" for n in range(1, 20)] + ["added = 1"])
        await do(copy, "commit", "-qam", "Edit after squash")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge edit", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert [(f["path"], f.get("old_path"), f["kind"]) for f in facts["files"]] == [("lib/cart-1.py", "src/cart.py", "renamed")]

        # Double rename across stretches, including open files and a shared-folder files filter on the old name.
        two = tmp_path.resolve() / "twice"
        repo, copy = two / "repo", two / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/cart.py", [f"line {n}" for n in range(1, 20)])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        (copy / "lib").mkdir()
        (copy / "src/cart.py").rename(copy / "lib/cart-1.py")
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "First rename")
        _write(repo / "meanwhile.txt", ["main 1"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main 1")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge first", "work")
        (copy / "x").mkdir()
        (copy / "lib/cart-1.py").rename(copy / "x/cart-2.py")
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Second rename")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge second", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        assert [(f["path"], f.get("old_path"), f["kind"]) for f in facts["files"]] == [("x/cart-2.py", "src/cart.py", "renamed")]
        filtered = await engine.ask("facts", limit=300, path=str(copy), target="main", files=["src/cart.py"], **{"from": start})
        assert [(f["path"], f.get("old_path"), f["kind"]) for f in filtered["files"]] == [("x/cart-2.py", "src/cart.py", "renamed")]
        assert filtered["landed"]["state"] == "arrived"
        _write(copy / "notes.txt", ["uncommitted note"])
        with_open = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        assert [(f["path"], f.get("old_path"), f["kind"]) for f in with_open["files"]] == [
            ("notes.txt", None, "added"),
            ("x/cart-2.py", "src/cart.py", "renamed"),
        ]
        tip = await do(copy, "rev-parse", "HEAD")
        by_tip = await engine.ask("facts", limit=300, path=str(copy), target="main", tip=tip, **{"from": start})
        assert [(f["path"], f.get("old_path"), f["kind"]) for f in by_tip["files"]] == [("x/cart-2.py", "src/cart.py", "renamed")]

        # Rename A -> B in stretch 1, then rename B -> C and create a brand-new B in stretch 2.
        vacated = tmp_path.resolve() / "vacated"
        repo, copy = vacated / "repo", vacated / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/a.py", [f"line {n}" for n in range(1, 20)])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        (copy / "src/a.py").rename(copy / "src/b.py")
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Rename a to b")
        _write(repo / "meanwhile.txt", ["main 1"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main 1")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge first", "work")
        (copy / "src/b.py").rename(copy / "src/c.py")
        _write(copy / "src/b.py", ["brand new file"])
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Rename b to c and add new b")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge second", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert [(f["path"], f.get("old_path"), f["kind"]) for f in facts["files"]] == [
            ("src/b.py", None, "added"),
            ("src/c.py", "src/a.py", "renamed"),
        ]

        # Add a.py, rename to b.py, then delete b.py across three stretches cancels cleanly in both facts and piece.
        cancelled = tmp_path.resolve() / "cancelled"
        repo, copy = cancelled / "repo", cancelled / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "base.txt", ["start"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "a.py", [f"temp {n}" for n in range(1, 15)])
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Add a")
        _write(repo / "m1.txt", ["main 1"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main 1")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge 1", "work")
        (copy / "a.py").rename(copy / "b.py")
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Rename a to b")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge 2", "work")
        (copy / "b.py").unlink()
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Delete b")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge 3", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["files"] == [] and facts["landed"]["state"] == "nothing" and facts["landed"]["lines"] == 0
        assert detail["files"] == 0 and detail["state"] == "nothing"
    finally:
        await engine.close()


async def test_merge_by_hand_reordering_indented_line_is_no_false_alarm(tmp_path: Path) -> None:
    """A hand merge keeping a novel indented line after a top-level line from main arrives, while real losses stay lost."""
    engine = Engine()
    try:
        # Novel indented line kept verbatim below main's top-level line: facts, piece, and project all agree.
        root = tmp_path.resolve() / "kept"
        repo, copy = root / "repo", root / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/cart.py", ["header", "    existing_line()", "footer"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/cart.py", ["header", "    branch_work_line()", "    existing_line()", "footer"])
        await do(copy, "commit", "-qam", "Branch work")
        _write(repo / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "footer"])
        await do(repo, "commit", "-qam", "Main work")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "    branch_work_line()", "footer"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        picture = await engine.ask("project", limit=300, path=str(repo), target="main")
        work_pieces = [p for p in picture["pieces"] if p.get("branch") == "work"]
        assert facts["landed"]["state"] == "arrived"
        assert len(work_pieces) == 1 and work_pieces[0]["stage"] == "landed" and work_pieces[0]["lost_files"] == 0

        # Independent identical line in another function dropped by merge -s ours must stay lost.
        ours = tmp_path.resolve() / "ours"
        repo, copy = ours / "repo", ours / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", ["def admin_login(user):", "    return True", "", "def guest_login(user):", "    return False"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/auth.py", ["def admin_login(user):", "    require_mfa_token(user)", "    return True", "", "def guest_login(user):", "    return False"])
        await do(copy, "commit", "-qam", "Require MFA for admin")
        _write(repo / "src/auth.py", ["def admin_login(user):", "    return True", "", "def guest_login(user):", "    require_mfa_token(user)", "    return False"])
        await do(repo, "commit", "-qam", "Require MFA for guest")
        await do(repo, "merge", "-q", "-s", "ours", "-m", "Merge work", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert any("require_mfa_token(user)" in "\n".join(lost["lines"]) for lost in detail["lost"])

        # Punctuation change in the merge is never cleared to arrived.
        punct = tmp_path.resolve() / "punct"
        repo, copy = punct / "repo", punct / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/cart.py", ["header", "    existing_line()", "footer"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/cart.py", ["header", "    total_pair = (1, 2)", "    existing_line()", "footer"])
        await do(copy, "commit", "-qam", "Add pair")
        _write(repo / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "footer"])
        await do(repo, "commit", "-qam", "Main work")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "    total_pair = (12)", "footer"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge with broken punctuation")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] != "arrived"

        # Moved line kept in hand merge, then overwritten by a later ordinary commit restoring the pre-work copy.
        overwrite = tmp_path.resolve() / "overwrite"
        repo, copy = overwrite / "repo", overwrite / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/cart.py", ["header", "    existing_line()", "footer"])
        _write(repo / "other.txt", ["one"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/cart.py", ["header", "    branch_work_line()", "    existing_line()", "footer"])
        await do(copy, "commit", "-qam", "Branch work")
        _write(repo / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "footer"])
        await do(repo, "commit", "-qam", "Main work")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "    branch_work_line()", "footer"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge work")
        _write(repo / "src/cart.py", ["header", "    existing_line()", "footer"])
        _write(repo / "other.txt", ["two"])
        await do(repo, "commit", "-qam", "Update files")
        overwrite_oid = await do(repo, "rev-parse", "HEAD")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] == "lost"
        assert facts["landed"]["lost_in"]["commit"] == overwrite_oid
    finally:
        await engine.close()


async def test_merge_by_hand_left_out_changes_are_named(tmp_path: Path) -> None:
    """A hand merge leaving out a deleted import, blank-line change, multiple silent hunks, or squashed-then-overrun work names them."""
    engine = Engine()
    try:
        for name, before_auth, work_auth in [
            ("import", ["start", "import os", "end"], ["start", "end"]),
            ("blank_swap", ["start", "", "only_line()", "end"], ["start", "only_line()", "", "end"]),
            ("dup_blank", ["start", "", "end"], ["start", "", "", "end"]),
        ]:
            root = tmp_path.resolve() / name
            repo, copy = root / "repo", root / "copy"
            repo.mkdir(parents=True)
            await do(repo, "init", "-q")
            _write(repo / "src/auth.py", before_auth)
            _write(repo / "src/cart.py", ["start", "end"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Start")
            start = await do(repo, "rev-parse", "HEAD")
            await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
            _write(copy / "src/auth.py", work_auth)
            _write(copy / "src/cart.py", ["start", "added_cart_line()", "end"])
            await do(copy, "commit", "-qam", "Work")
            _write(repo / "meanwhile.txt", ["main"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Main")
            await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
            _write(repo / "src/auth.py", before_auth)
            _write(repo / "src/cart.py", ["start", "end"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Merge work")
            facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
            detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
            assert lost_count_problem(facts, detail) is None, name
            assert facts["landed"]["state"] == "lost", name
            assert sorted({lost["path"] for lost in detail["lost"]}) == ["src/auth.py", "src/cart.py"], name

        # Two separate silent blank-line hunks in the same file are both reported.
        two_silent = tmp_path.resolve() / "two_silent"
        repo, copy = two_silent / "repo", two_silent / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        base_lines = [f"line_{n}()" for n in range(1, 50)]
        base_lines[35] = ""
        _write(repo / "src/auth.py", base_lines)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        work_lines = base_lines[:3] + ["added_top_line()", ""] + base_lines[3:35] + ["", ""] + base_lines[36:]
        _write(copy / "src/auth.py", work_lines)
        await do(copy, "commit", "-qam", "Two hunks")
        _write(repo / "meanwhile.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/auth.py", base_lines)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert len([lost for lost in detail["lost"] if lost["path"] == "src/auth.py"]) == 2

        # Squashed deleted import and mode change, branch takes main in, then overrun by an ignorant merge.
        overrun = tmp_path.resolve() / "squashed_overrun"
        repo, copy = overrun / "repo", overrun / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", ["start", "import os", "end"])
        _write(repo / "run.sh", ["echo hi"])
        _mode(repo / "run.sh", 0o644)
        _write(repo / "other.txt", ["other"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "side", "../side")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/auth.py", ["start", "end"])
        _mode(copy / "run.sh", 0o755)
        _write(copy / "other.txt", ["other", "work arrived"])
        await do(copy, "commit", "-qam", "Work")
        _write(overrun / "side/side.txt", ["side"])
        await do(overrun / "side", "add", "-A")
        await do(overrun / "side", "commit", "-qm", "Side")
        await do(repo, "merge", "-q", "--squash", "work")
        await do(repo, "commit", "-qm", "Squash work")
        await do(copy, "merge", "-q", "--no-edit", "main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "side"], repo)
        _write(repo / "src/auth.py", ["start", "import os", "end"])
        _mode(repo / "run.sh", 0o644)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge side")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert sorted({lost["path"] for lost in detail["lost"]}) == ["run.sh", "src/auth.py"]
    finally:
        await engine.close()


async def test_merge_by_hand_left_out_mode_after_main_rename_is_named(tmp_path: Path) -> None:
    """A mode change left out by a hand merge is reported as kind 'mode' in facts, piece, and project even when main renamed the file."""
    engine = Engine()
    try:
        root = tmp_path.resolve()
        repo, copy = root / "repo", root / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", [f"auth line {n}" for n in range(1, 15)])
        _mode(repo / "src/auth.py", 0o644)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/auth.py", [f"auth line {n}" for n in range(1, 15)] + ["branch_auth_line()"])
        _mode(copy / "src/auth.py", 0o755)
        await do(copy, "commit", "-qam", "Auth text and mode")
        (repo / "lib").mkdir()
        (repo / "src/auth.py").rename(repo / "lib/auth-moved.py")
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Rename auth on main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "lib/auth-moved.py", [f"auth line {n}" for n in range(1, 15)] + ["branch_auth_line()"])
        _mode(repo / "lib/auth-moved.py", 0o644)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        picture = await engine.ask("project", limit=300, path=str(repo), target="main")
        work_pieces = [p for p in picture["pieces"] if p.get("branch") == "work"]
        assert facts["landed"]["state"] == "lost"
        assert [(lost["path"], lost["kind"], lost["lines"]) for lost in detail["lost"]] == [("src/auth.py", "mode", [])]
        assert len(work_pieces) == 1 and work_pieces[0]["stage"] == "lost" and work_pieces[0]["lost_files"] == 1
    finally:
        await engine.close()


async def test_left_out_losses_respect_repairs_own_undos_reordered_short_lines_and_lockfiles(tmp_path: Path) -> None:
    """Repaired merges, later stretches undoing earlier ones, reordered short lines, and lockfiles do not raise false lost alarms."""
    engine = Engine()
    try:
        # Repaired merge followed by an intentional change stays arrived.
        repaired = tmp_path.resolve() / "repaired"
        repo, copy = repaired / "repo", repaired / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/a.py", ["top", "x = 1", "bottom"])
        _write(repo / "run.sh", ["echo hi"])
        _mode(repo / "run.sh", 0o644)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/a.py", ["top", "x = 2", "bottom"])
        _mode(copy / "run.sh", 0o755)
        await do(copy, "commit", "-qam", "Work")
        _write(repo / "m.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/a.py", ["top", "x = 1", "bottom"])
        _mode(repo / "run.sh", 0o644)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge work")
        _write(repo / "src/a.py", ["top", "x = 2", "bottom"])
        _mode(repo / "run.sh", 0o755)
        await do(repo, "commit", "-qam", "Restore work")
        _write(repo / "src/a.py", ["top", "x = 1", "bottom"])
        _mode(repo / "run.sh", 0o644)
        await do(repo, "commit", "-qam", "Remove x = 2 and execute bit")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        assert facts["landed"]["state"] == "arrived"

        # Earlier stretch undone by a later stretch of the same branch stays arrived.
        own_undo = tmp_path.resolve() / "own_undo"
        repo, copy = own_undo / "repo", own_undo / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/a.py", ["top", "x = 1", "mid", "bottom"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/a.py", ["top", "x = 2", "mid", "bottom"])
        await do(copy, "commit", "-qam", "Stretch 1")
        _write(repo / "m.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/a.py", ["top", "x = 1", "mid", "bottom"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge 1")
        _write(copy / "src/a.py", ["top", "x = 1", "mid", "y = 3", "bottom"])
        await do(copy, "commit", "-qam", "Stretch 2")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/a.py", ["top", "x = 1", "mid", "y = 3", "bottom"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge 2")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        assert facts["landed"]["state"] == "arrived"

        # Hand merge reorders short lines verbatim: stays arrived.
        short = tmp_path.resolve() / "short"
        repo, copy = short / "repo", short / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/a.py", ["def f():", "    a = 1", "    b = 2", "    return a + b"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/a.py", ["def f():", "    a = 1", "    c = 3", "    e = 5", "    b = 2", "    return a + b"])
        await do(copy, "commit", "-qam", "Add short lines")
        _write(repo / "m.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/a.py", ["def f():", "    a = 1", "    b = 2", "    c = 3", "    e = 5", "    return a + b"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge reordered short lines")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        assert facts["landed"]["state"] == "arrived"

        # Lockfile hunk left out by a merge stays unclear, never lost.
        lock = tmp_path.resolve() / "lock"
        repo, copy = lock / "repo", lock / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "package-lock.json", ["{", '  "lockfileVersion": 3,', '  "name": "app"', "}"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "package-lock.json", ["{", '  "lockfileVersion": 3,', '  "name": "app",', '  "version": "1.0.0"', "}"])
        await do(copy, "commit", "-qam", "Update lockfile")
        _write(repo / "m.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "package-lock.json", ["{", '  "lockfileVersion": 3,', '  "name": "app"', "}"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge leaving lockfile out")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        assert facts["landed"]["state"] == "unclear"
    finally:
        await engine.close()


async def test_rename_conflict_merge_keeps_changed_zero_and_follows_earlier_renames(tmp_path: Path) -> None:
    """A renamed file whose line is dropped in a later merge reports lost with changed == 0 even after an earlier rename on route."""
    engine = Engine()
    try:
        root = tmp_path.resolve()
        repo, copy = root / "repo", root / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        base_auth = [f"auth_line_{n} = {n}" for n in range(1, 20)]
        _write(repo / "src/auth.py", base_auth)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "side", "../side")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")

        work_auth = list(base_auth)
        work_auth[9] = "work_auth_line_10 = 100"
        (copy / "lib").mkdir()
        (copy / "src/auth.py").unlink()
        _write(copy / "lib/auth.py", work_auth)
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Rename and edit auth")

        side_auth = list(base_auth)
        side_auth[9] = "side_auth_line_10 = 200"
        _write(root / "side/src/auth.py", side_auth)
        await do(root / "side", "commit", "-qam", "Side edits auth")

        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge work", "work")
        (repo / "x").mkdir()
        (repo / "lib/auth.py").rename(repo / "x/auth.py")
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Move auth to x")

        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "side"], repo)
        if (repo / "src/auth.py").exists():
            (repo / "src/auth.py").unlink()
        _write(repo / "x/auth.py", side_auth)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge side keeping side line")

        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert facts["landed"]["missing"] == 1
        assert facts["landed"]["changed"] == 0
        assert any("work_auth_line_10 = 100" in "\n".join(lost["lines"]) for lost in detail["lost"])
    finally:
        await engine.close()


async def test_project_keeps_earlier_merged_stretch_lost(tmp_path: Path) -> None:
    """Project reconciliation keeps an earlier dropped stretch lost after a later clean merge on the same branch."""
    engine = Engine()
    try:
        root = tmp_path.resolve()
        repo, copy = root / "repo", root / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", ["def login(user):", "    return True"])
        _write(repo / "src/cart.py", ["def total(items):", "    return sum(items)"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")

        _write(copy / "src/auth.py", ["def login(user):", "    require_mfa_token(user)", "    return True"])
        await do(copy, "commit", "-qam", "Require MFA")
        _write(repo / "m1.txt", ["main 1"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main 1")
        await do(repo, "merge", "-q", "-s", "ours", "-m", "Merge work 1", "work")

        _write(copy / "src/cart.py", ["def total(items):", "    apply_cart_discount()", "    return sum(items)"])
        await do(copy, "commit", "-qam", "Add cart discount")
        _write(repo / "m2.txt", ["main 2"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main 2")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge work 2", "work")

        picture = await engine.ask("project", limit=300, path=str(repo), target="main")
        work_pieces = [p for p in picture["pieces"] if p.get("branch") == "work"]
        assert len(work_pieces) == 1
        assert (work_pieces[0]["stage"], work_pieces[0]["lost_lines"], work_pieces[0]["lost_files"]) == ("lost", 1, 1)
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main")
        assert lost_count_problem(facts, detail) is None
        assert detail["state"] == "lost"
        assert [lost["path"] for lost in detail["lost"]] == ["src/auth.py"]
    finally:
        await engine.close()


async def test_reordered_indented_line_catches_side_revert_ignorant_merge_and_binary(tmp_path: Path) -> None:
    """After a hand merge keeps a novel indented line, a side-branch revert, ignorant merge, or binary rewrite is never arrived."""
    engine = Engine()
    try:
        async def setup_hand_merge(name: str) -> tuple[Path, Path, str, str]:
            root = tmp_path.resolve() / name
            repo, copy = root / "repo", root / "copy"
            repo.mkdir(parents=True)
            await do(repo, "init", "-q")
            _write(repo / "src/cart.py", ["header", "    existing_line()", "footer"])
            _write(repo / "other.txt", ["one"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Start")
            start = await do(repo, "rev-parse", "HEAD")
            await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
            _write(copy / "src/cart.py", ["header", "    branch_work_line()", "    existing_line()", "footer"])
            await do(copy, "commit", "-qam", "Branch work")
            _write(repo / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "footer"])
            await do(repo, "commit", "-qam", "Main work")
            await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
            _write(repo / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "    branch_work_line()", "footer"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Merge work")
            merge_oid = await do(repo, "rev-parse", "HEAD")
            return repo, copy, start, merge_oid

        # Side branch reverts M1 and is merged into main.
        repo, copy, start, m1 = await setup_hand_merge("side_revert")
        await do(repo, "worktree", "add", "-q", "-b", "side", "../side", m1)
        side = repo.parent / "side"
        await do(side, "revert", "--no-edit", "-m", "1", m1)
        revert_oid = await do(side, "rev-parse", "HEAD")
        _write(repo / "other.txt", ["two"])
        await do(repo, "commit", "-qam", "Main moves on")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge side revert", "side")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert facts["landed"]["lost_in"]["commit"] == revert_oid
        assert any("branch_work_line()" in "\n".join(lost["lines"]) for lost in detail["lost"])

        # Side branch merges an older branch from Start dropping branch_work_line() and is merged into main.
        repo, copy, start, m1 = await setup_hand_merge("side_ignorant")
        await do(repo, "worktree", "add", "-q", "-b", "old", "../old", start)
        old = repo.parent / "old"
        _write(old / "old.txt", ["from old"])
        await do(old, "add", "-A")
        await do(old, "commit", "-qm", "Old branch")
        await do(repo, "worktree", "add", "-q", "-b", "side", "../side", m1)
        side = repo.parent / "side"
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "old"], side)
        _write(side / "src/cart.py", ["header", "    existing_line()", "main_top_level_line()", "footer"])
        await do(side, "add", "-A")
        await do(side, "commit", "-qm", "Side merges old")
        side_merge_oid = await do(side, "rev-parse", "HEAD")
        _write(repo / "other.txt", ["two"])
        await do(repo, "commit", "-qam", "Main moves on")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert facts["landed"]["lost_in"]["commit"] == side_merge_oid
        assert any("branch_work_line()" in "\n".join(lost["lines"]) for lost in detail["lost"])

        # Later commit after M1 turns src/cart.py into a binary file.
        repo, copy, start, _ = await setup_hand_merge("binary_later")
        (repo / "src/cart.py").write_bytes(b"\x00\x01\x02binary payload\x00")
        await do(repo, "commit", "-qam", "Replace cart with binary")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        assert facts["landed"]["state"] == "unclear"
    finally:
        await engine.close()


async def test_dropped_work_stays_lost_after_branch_takes_main_in(tmp_path: Path) -> None:
    """Taking main in after a hand merge dropped a deleted import or mode change does not hide the loss as an own undo."""
    engine = Engine()
    try:
        # Dropped deleted import followed by taking main in and merging an unrelated commit.
        imp = tmp_path.resolve() / "import_take_in"
        repo, copy = imp / "repo", imp / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", ["start", "import os", "end"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/auth.py", ["start", "end"])
        await do(copy, "commit", "-qam", "Remove unused import")
        _write(repo / "m.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/auth.py", ["start", "import os", "end"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge work leaving import")
        m1 = await do(repo, "rev-parse", "HEAD")
        await do(copy, "merge", "-q", "--no-edit", "main")
        _write(copy / "extra.txt", ["more work"])
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Extra")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge extra", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert facts["landed"]["lost_in"]["commit"] == m1
        assert [lost["path"] for lost in detail["lost"]] == ["src/auth.py"]

        # Dropped mode change on a file renamed on main, followed by taking main in and merging an unrelated commit.
        mode = tmp_path.resolve() / "mode_take_in"
        repo, copy = mode / "repo", mode / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", [f"auth line {n}" for n in range(1, 15)])
        _mode(repo / "src/auth.py", 0o644)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/auth.py", [f"auth line {n}" for n in range(1, 15)] + ["branch_auth_line()"])
        _mode(copy / "src/auth.py", 0o755)
        await do(copy, "commit", "-qam", "Auth text and mode")
        (repo / "lib").mkdir()
        (repo / "src/auth.py").rename(repo / "lib/auth-moved.py")
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Rename auth on main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "lib/auth-moved.py", [f"auth line {n}" for n in range(1, 15)] + ["branch_auth_line()"])
        _mode(repo / "lib/auth-moved.py", 0o644)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge work dropping mode")
        m1 = await do(repo, "rev-parse", "HEAD")
        await do(copy, "merge", "-q", "--no-edit", "main")
        _write(copy / "extra.txt", ["more work"])
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Extra")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge extra", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert facts["landed"]["lost_in"]["commit"] == m1
        assert [(lost["path"], lost["kind"]) for lost in detail["lost"]] == [("src/auth.py", "mode")]
    finally:
        await engine.close()


async def test_chained_renames_within_a_stretch_keep_all_files(tmp_path: Path) -> None:
    """Chained renames inside one stretch (a -> b and b -> c) keep both entries and line counts intact."""
    engine = Engine()
    try:
        # Stretch 1 edits a and b; stretch 2 renames b -> c and a -> b (both under and over Git's 400-byte -B cutoff).
        for variant, padding in [("chain_small", ""), ("chain_large", " " + "x" * 30)]:
            chain = tmp_path.resolve() / variant
            repo, copy = chain / "repo", chain / "copy"
            repo.mkdir(parents=True)
            await do(repo, "init", "-q")
            _write(repo / "src/a.py", [f"a line {n}{padding}" for n in range(1, 21)])
            _write(repo / "src/b.py", [f"b line {n}{padding}" for n in range(1, 21)])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Start")
            start = await do(repo, "rev-parse", "HEAD")
            await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
            _write(copy / "src/a.py", [f"a line {n}{padding}" for n in range(1, 21)] + ["a_added = 1"])
            _write(copy / "src/b.py", [f"b line {n}{padding}" for n in range(1, 21)] + ["b_added = 1"])
            await do(copy, "commit", "-qam", "Edit a and b")
            _write(repo / "m1.txt", ["main 1"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Main 1")
            await do(repo, "merge", "-q", "--no-ff", "-m", "Merge edits", "work")
            (copy / "src/b.py").rename(copy / "src/c.py")
            (copy / "src/a.py").rename(copy / "src/b.py")
            (copy / "src/b.py").touch()  # Git for Windows could take it for the old one: as long, and written at the same moment.
            await do(copy, "add", "-A")
            await do(copy, "commit", "-qm", "Shift b to c and a to b")
            await do(repo, "merge", "-q", "--no-ff", "-m", "Merge shift", "work")
            facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
            assert [(f["path"], f.get("old_path"), f["kind"]) for f in facts["files"]] == [
                ("src/b.py", "src/a.py", "renamed"),
                ("src/c.py", "src/b.py", "renamed"),
            ], variant
            assert facts["added"] == 2, variant

        # Stretch 1 renames a -> b and adds new a; stretch 2 renames b -> c and a -> b.
        replaced = tmp_path.resolve() / "replaced"
        repo, copy = replaced / "repo", replaced / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/a.py", [f"orig a line {n}" for n in range(1, 21)])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        (copy / "src/a.py").rename(copy / "src/b.py")
        _write(copy / "src/a.py", [f"fresh a line {n}" for n in range(1, 21)])
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Move a to b and add new a")
        _write(repo / "m1.txt", ["main 1"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main 1")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge 1", "work")
        (copy / "src/b.py").rename(copy / "src/c.py")
        (copy / "src/a.py").rename(copy / "src/b.py")
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Move b to c and new a to b")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge 2", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert [(f["path"], f.get("old_path"), f["kind"]) for f in facts["files"]] == [
            ("src/b.py", None, "added"),
            ("src/c.py", "src/a.py", "renamed"),
        ]
    finally:
        await engine.close()


async def test_dropped_deleted_import_stays_lost_next_to_other_edits(tmp_path: Path) -> None:
    """A deleted import left behind by a hand merge stays lost even if a neighbour line changes later or in the same hunk."""
    engine = Engine()
    try:
        # Later commit edits the neighbouring line after M1 left import os in place.
        later = tmp_path.resolve() / "later_neighbour"
        repo, copy = later / "repo", later / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", ["line1", "import os", "line3"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/auth.py", ["line1", "line3"])
        await do(copy, "commit", "-qam", "Delete import")
        _write(repo / "m.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/auth.py", ["line1", "import os", "line3"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge leaving import")
        m1 = await do(repo, "rev-parse", "HEAD")
        _write(repo / "src/auth.py", ["line1", "import os", "line3_edited"])
        await do(repo, "commit", "-qam", "Edit neighbour")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert facts["landed"]["lost_in"]["commit"] == m1
        assert [(lost["path"], lost["lines"], lost["is_back"], lost["lost_in"]["commit"]) for lost in detail["lost"]] == [
            ("src/auth.py", ["import os"], True, m1)
        ]

        # Same hunk deletes import os and edits line3; M1 keeps line3_work while leaving import os in place.
        same_hunk = tmp_path.resolve() / "same_hunk"
        repo, copy = same_hunk / "repo", same_hunk / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", ["line1", "import os", "line3"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/auth.py", ["line1", "line3_work"])
        await do(copy, "commit", "-qam", "Delete import and edit line3")
        _write(repo / "m.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "src/auth.py", ["line1", "import os", "line3_work"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge keeping edit but leaving import")
        m1 = await do(repo, "rev-parse", "HEAD")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await engine.ask("piece", limit=300, path=str(repo), piece=f"worktree:{copy}", target="main", **{"from": start})
        assert lost_count_problem(facts, detail) is None
        assert facts["landed"]["state"] == "lost"
        assert facts["landed"]["lost_in"]["commit"] == m1
        assert [(lost["path"], lost["lines"], lost["is_back"], lost["lost_in"]["commit"]) for lost in detail["lost"]] == [
            ("src/auth.py", ["import os"], True, m1)
        ]
    finally:
        await engine.close()


async def test_project_and_piece_respect_seconds_limit(tmp_path: Path) -> None:
    """Project and piece honor a tight seconds limit and never report top-level is_complete when a piece is incomplete."""
    engine = Engine()
    try:
        root = tmp_path.resolve()
        repo, copy = root / "repo", root / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/auth.py", ["line1", "import os", "line3"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "src/auth.py", ["line1", "line3"])
        await do(copy, "commit", "-qam", "Delete import")
        _write(repo / "m.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await do(repo, "merge", "-q", "--no-ff", "-m", "Merge work", "work")

        started = time.monotonic()
        try:
            picture = await engine.ask("project", limit=30, path=str(repo), target="main", seconds=0.001)
            if any(not piece["is_complete"] for piece in picture["pieces"]):
                assert not picture["is_complete"]
        except EngineProblem:
            pass
        assert time.monotonic() - started < 10.0

        started = time.monotonic()
        try:
            detail = await engine.ask("piece", limit=30, path=str(repo), piece=f"worktree:{copy}", target="main", seconds=0.001)
            assert not detail["is_complete"]
        except EngineProblem:
            pass
        assert time.monotonic() - started < 10.0
    finally:
        await engine.close()


async def test_every_history_script_lost_count_invariant(tmp_path: Path) -> None:
    """Every script in histories/*.sh satisfies lost_count_problem."""
    folder = Path(__file__).parent / "histories"
    scripts = sorted(folder.glob("*.sh"))
    assert scripts
    engine, turns = Engine(), asyncio.Semaphore(6)

    async def one(script: Path) -> str | None:
        async with turns:
            place = tmp_path.resolve() / script.stem
            await make_history(script, place)
            start = (await do(place / "copy", "log", "-g", "--format=%H")).splitlines()[-1]
            facts = await engine.ask("facts", limit=300, path=str(place / "copy"), target="main", **{"from": start})
            detail = await engine.ask(
                "piece", limit=300, path=str(place / "copy"), piece=f"worktree:{place / 'copy'}", target="main", **{"from": start}
            )
            problem = lost_count_problem(facts, detail)
            return f"{script.stem}: {problem}" if problem else None

    try:
        wrong = [line for line in await asyncio.gather(*map(one, scripts)) if line]
    finally:
        await engine.close()
    assert not wrong, "\n".join(wrong)


async def test_truncated_and_mixed_moved_lines_count_accurately(tmp_path: Path) -> None:
    """Covers truncated move credits, mixed truncated findings, silent-line credit claiming, and in-place punctuation edits."""
    engine = Engine()
    try:
        async def setup_repo(name: str, base_files: dict[str, list[str]], work_files: dict[str, list[str]]) -> tuple[Path, Path, str]:
            root = tmp_path.resolve() / name
            repo, copy = root / "repo", root / "copy"
            repo.mkdir(parents=True)
            await do(repo, "init", "-q")
            for rel, lines in base_files.items():
                _write(repo / rel, lines)
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Start")
            start = await do(repo, "rev-parse", "HEAD")
            await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
            for rel, lines in work_files.items():
                _write(copy / rel, lines)
            await do(copy, "commit", "-qam", "Work")
            _write(repo / "m.txt", ["main"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Main")
            await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
            for rel, lines in base_files.items():
                _write(repo / rel, lines)
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Merge restoring base")
            return repo, copy, start

        # Truncated non-overlapping finding hides move credit for moved_target().
        base_big = [f"line_{n}()" for n in range(1, 205)] + ["moved_target()", "footer()"]
        work_big = [f"new_{n}()" for n in range(200)] + ["moved_target()"] + [f"line_{n}()" for n in range(1, 205)] + ["footer()"]
        repo, copy, start = await setup_repo("trunc_move", {"big.py": base_big}, {"big.py": work_big})
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] == "lost" and facts["landed"]["missing"] == 201 and facts["landed"]["lines"] == 201

        # Truncated mixed .text finding still suppresses a duplicate pure-deletion finding for omitted lines.
        base_mix = ["a_1()"] + [f"old_{n}()" for n in range(1, 203)] + ["ctx1()", "b()"]
        work_mix = ["a_1()", "ctx1()", "c()"]
        repo, copy, start = await setup_repo("trunc_mixed", {"f.py": base_mix}, {"f.py": work_mix})
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] == "lost" and facts["landed"]["missing"] == 203

        # Truncated two-stretch delete + re-insert drops the fully duplicated deletedLines finding.
        for variant, reinsert_count, expected_left in [("trunc_two_full", 205, 0), ("trunc_two_partial", 201, 4)]:
            root = tmp_path.resolve() / variant
            repo, copy = root / "repo", root / "copy"
            repo.mkdir(parents=True)
            await do(repo, "init", "-q")
            base_del = ["pre_0", "pre_1", "pre_2"] + [f"a_{n}()" for n in range(205)] + ["sep_0", "sep_1", "sep_2", "end"]
            _write(repo / "del.py", base_del)
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Start")
            start = await do(repo, "rev-parse", "HEAD")
            await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
            _write(copy / "del.py", ["pre_0", "pre_1", "pre_2", "sep_0", "sep_1", "sep_2", "end"])
            await do(copy, "commit", "-qam", "Delete block")
            _write(repo / "m1.txt", ["main 1"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Main 1")
            await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
            _write(repo / "del.py", base_del)
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Merge 1 keeping base")
            _write(copy / "del.py", ["pre_0", "pre_1", "pre_2", "sep_0", "sep_1", "sep_2"] + [f"a_{n}()" for n in range(reinsert_count)] + ["end"])
            await do(copy, "commit", "-qam", "Reinsert block")
            _write(repo / "m2.txt", ["main 2"])
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Main 2")
            await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
            _write(repo / "del.py", base_del)
            await do(repo, "add", "-A")
            await do(repo, "commit", "-qm", "Merge 2 keeping base")
            facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
            detail = await _assert_lost_counts(engine, repo, copy, facts, start)
            assert facts["landed"]["state"] == "lost" and facts["landed"]["missing"] == 205, variant
            del_items = [item for item in detail["lost"] if item["kind"] == "deletedLines"]
            if expected_left == 0:
                assert del_items == [], variant
            else:
                assert len(del_items) == 1 and del_items[0]["is_back"] is True, variant
                assert del_items[0]["lines"] == [f"a_{n}()" for n in range(reinsert_count, 205)], variant
                assert del_items[0].get("more_lines") is None, variant

        # Mixed pure-deletion hunk claims its silent blank-line credit so a separate deleted blank line stays lost.
        base_blank = ["start", "a_line()", "", "mid1", "mid2", "mid3", "", "end"]
        work_blank = ["start", "mid1", "mid2", "a_line()", "", "mid3", "end"]
        repo, copy, start = await setup_repo("mixed_silent", {"f.py": base_blank}, {"f.py": work_blank})
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] == "lost" and facts["landed"]["missing"] == 3

        # In-place punctuation edit does not grant move credit to swallow a separate deletion.
        base_cfg = ["def first():", "    pair = (1)", "    a = 1", "    b = 2", "    c = 3", "def second():", "    pair = (1)", "    return 0"]
        work_cfg = ["def first():", "    pair = (1,)", "    a = 1", "    b = 2", "    c = 3", "def second():", "    return 0"]
        repo, copy, start = await setup_repo("inplace_punct", {"cfg.py": base_cfg}, {"cfg.py": work_cfg})
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] == "lost" and facts["landed"]["missing"] == 2
    finally:
        await engine.close()


async def test_lost_count_problem_accepts_valid_multi_edit_rename_mode_and_vacated_path(tmp_path: Path) -> None:
    """Valid add+delete in one file, rename+mode on one file, and rename+vacated path pass lost_count_problem."""
    engine = Engine()
    try:
        # Distinct add and delete in the same file.
        multi = tmp_path.resolve() / "multi_edit"
        repo, copy = multi / "repo", multi / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        base_lines = ["def first():", "    keep_1()", "    bar()", "    keep_2()", "    keep_3()", "def second():", "    keep_4()"]
        _write(repo / "m.py", base_lines)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        _write(copy / "m.py", ["def first():", "    keep_1()", "    keep_2()", "    keep_3()", "def second():", "    foo()", "    keep_4()"])
        await do(copy, "commit", "-qam", "Delete bar and add foo")
        _write(repo / "main.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await run(["git", "merge", "-q", "--no-ff", "--no-commit", "work"], repo)
        _write(repo / "m.py", base_lines)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Merge restoring base")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] == "lost" and facts["landed"]["missing"] == 2

        # Rename and mode change on the same file.
        ren_mode = tmp_path.resolve() / "rename_mode"
        repo, copy = ren_mode / "repo", ren_mode / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "old.sh", [f"echo {n}" for n in range(1, 20)])
        _mode(repo / "old.sh", 0o644)
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        (copy / "old.sh").rename(copy / "new.sh")
        _mode(copy / "new.sh", 0o755)
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Rename and chmod")
        _write(repo / "main.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await do(repo, "merge", "-q", "-s", "ours", "-m", "Merge ours", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        detail = await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] == "lost"
        assert len([item for item in detail["lost"] if item["kind"] in ("rename", "mode")]) == 2

        # Rename src/a.py -> src/b.py and add a new src/a.py.
        vacated = tmp_path.resolve() / "vacated_lost"
        repo, copy = vacated / "repo", vacated / "copy"
        repo.mkdir(parents=True)
        await do(repo, "init", "-q")
        _write(repo / "src/a.py", [f"orig line {n}" for n in range(1, 25)])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Start")
        start = await do(repo, "rev-parse", "HEAD")
        await do(repo, "worktree", "add", "-q", "-b", "work", "../copy")
        (copy / "src/a.py").rename(copy / "src/b.py")
        _write(copy / "src/a.py", ["brand new line 1", "brand new line 2"])
        await do(copy, "add", "-A")
        await do(copy, "commit", "-qm", "Move a to b and add new a")
        _write(repo / "main.txt", ["main"])
        await do(repo, "add", "-A")
        await do(repo, "commit", "-qm", "Main")
        await do(repo, "merge", "-q", "-s", "ours", "-m", "Merge ours", "work")
        facts = await engine.ask("facts", limit=300, path=str(copy), target="main", **{"from": start})
        await _assert_lost_counts(engine, repo, copy, facts, start)
        assert facts["landed"]["state"] == "lost"
    finally:
        await engine.close()
