"""Real repositories. The list of writes is independent of Git's status and the landing proof."""

from __future__ import annotations

import asyncio
import os
import random
import secrets
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from office import git, make_repo, own_surroundings, put  # noqa: F401

from hypergravity_server import git_merge, git_work


@dataclass(frozen=True)
class Write:
    path: str
    data: bytes
    mode: int = 0o100644

    def make(self, root: Path) -> None:
        place = root / self.path
        place.parent.mkdir(exist_ok=True, parents=True)
        if self.mode == 0o120000:
            place.symlink_to(self.data.decode())
        else:
            place.write_bytes(self.data)
            place.chmod(self.mode & 0o777)

    def in_folder(self, root: Path) -> bool:
        place = root / self.path
        try:
            mode = place.lstat().st_mode
            if stat.S_ISLNK(mode):
                return self.mode == 0o120000 and os.readlink(place).encode() == self.data
            return mode == self.mode and place.read_bytes() == self.data
        except OSError:
            return False

    def in_commit(self, repo: Path, ref: str) -> bool:
        name = git(repo, "--literal-pathspecs", "ls-tree", ref, "--", self.path)
        if not name.startswith(f"{self.mode:o} blob "):
            return False
        return subprocess.check_output(["git", "cat-file", "blob", f"{ref}:{self.path}"], cwd=repo) == self.data


_ODD = [" leading space ", "-dash", ":(glob)*", "quote'\"", "tab\tline\n二", "[*]"]


async def history(root: Path, seed: int, large: bool) -> None:
    rng = random.Random(seed)
    repo = make_repo(root / "repo")
    start = git(repo, "rev-parse", "main")
    folders = await asyncio.gather(*(git_work.make_copy(str(repo), f"{n}{seed:x}") for n in (1, 2)))
    copies = list(map(Path, folders))
    rng.shuffle(copies)

    def text(who: str) -> bytes:
        return f"{who} {rng.getrandbits(64)}\n".encode()

    # The first draft is overwritten deliberately. Its saved state is the only witness.
    draft = Write("draft", text("first"))
    draft.make(copies[0])
    saved = await git_work.take_snapshot(str(copies[0]), "author", "before")
    assert saved
    shared = Write("b.txt", text("by hand"))
    shared.make(repo)
    local = Write("build/private/.env", text("ignored"))
    local.make(copies[1])
    writes: list[Write] = []
    lines = rng.sample([2, 7, 12, 17], 3)
    edits: dict[int, str] = {}

    async def work(n: int, copy: Path) -> None:
        changes = [Write(f"{n}/{odd}", text(odd)) for odd in rng.sample(_ODD, rng.randint(2, len(_ODD)))]
        if n == 0:
            changes += [Write("draft", text("final")), Write("link", b"missing destination", 0o120000)]
        else:
            changes += [Write("run", text("executable"), 0o100755)]
            if large:
                changes.append(Write("large", text("large") + bytes(21 * 1024 * 1024)))
        for change in changes:
            change.make(copy)
        writes.extend(changes)
        edits[lines[n]] = text(str(n)).decode().strip()
        put(copy, lines[n], edits[lines[n]])
        await git_work.commit(str(copy), f"Session {n}")

    await asyncio.gather(*(work(n, copy) for n, copy in enumerate(copies)))
    edits[lines[2]] = text("main").decode().strip()
    put(repo, lines[2], edits[lines[2]])
    git(repo, "commit", "-qm", "Meanwhile", "--", "a.txt")
    for copy in copies:
        with pytest.raises(git_merge.Moved):
            await git_merge.put_into(str(copy), "main", start)
        await git_merge.take_in(str(copy), "main")
        checked = git(copy, "rev-parse", "HEAD")
        tip = git(repo, "rev-parse", "main")
        await git_merge.put_into(str(copy), "main", tip, checked)
        assert git(repo, "rev-parse", "HEAD^2") == checked

    assert await git_work.remove_copy(str(copies[0]), has_landed=True) == git_work.Removed()
    assert await git_work.remove_copy(str(copies[1]), has_landed=True) == git_work.Removed(only_there=local.path)
    assert local.in_folder(Path(os.environ["HYPERGRAVITY_TRASH"]) / copies[1].name) and shared.in_folder(repo)
    assert draft.in_commit(repo, "refs/hypergravity/author/before")
    for change in writes:
        assert change.in_folder(repo) and change.in_commit(repo, "main"), (seed, change.path, change.mode)
    committed = git(repo, "show", "main:a.txt").splitlines()
    assert committed == (repo / "a.txt").read_text().splitlines()
    assert committed == [edits.get(i, f"line {i}") for i in range(1, 21)]
    assert git(repo, "diff", "--cached", "--name-only") == ""


async def test_histories(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed = int(os.environ.get("HYPERGRAVITY_SEED", secrets.randbits(63)))
    end = time.monotonic() + 60 * float(os.environ.get("HYPERGRAVITY_TORTURE", "0"))
    count = 0
    while True:
        with capsys.disabled():
            print(f"HYPERGRAVITY_SEED={seed}", flush=True)
        with TemporaryDirectory(dir=tmp_path) as root:
            await history(Path(root), seed, large=count % 10 == 0)
        count += 1
        if time.monotonic() >= end:
            break
        seed += 1
