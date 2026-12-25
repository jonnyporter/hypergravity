"""Line history with real files and local repositories."""

from __future__ import annotations

import subprocess
from pathlib import Path
from time import perf_counter

import pytest

from histories import limited
from hypergravity_server.origins import Origins


def test_steps_keep_their_own_checks_and_the_edits_in_between(tmp_path: Path) -> None:
    db = tmp_path / "history.sqlite"
    start = "class Importer:\n"
    first = start + "    limit = 1970\n"
    hand = first + "    allow_negative = True\n"
    last = hand.replace("1970", "1900")
    with Origins(db) as notes:
        notes.wrote("a", "Use the epoch", "one", "A", "dates", start, first)
        notes.landed("a", "old", {"passed": 34})
        notes.wrote("a", "Accept older records", "two", "B", "dates", hand, last)
        assert [origin.confidence for origin in notes.why(tmp_path, "dates", 1, last)] == ["around"] * 2
        assert notes.why(tmp_path, "dates", 2, last)[0].commit is None
        notes.landed("a", "new", 12)
        notes.followed("old", "intermediate")
        notes.followed("intermediate", "squashed")
        notes.followed("new", "squashed")
    assert b"allow_negative" not in db.read_bytes()
    with Origins(db) as notes:
        now, prior = notes.why(tmp_path, "dates", 2, last)
        assert (now.message, now.worker, now.step, now.checks) == ("Accept older records", "B", "two", 12)
        assert (prior.message, prior.worker, prior.step, prior.checks) == ("Use the epoch", "A", "one", {"passed": 34})
        assert now.date and prior.date and now.commit == prior.commit == "squashed"
        assert notes.why(tmp_path, "dates", 3, last)[0].kind == "hand"
        assert notes.why(tmp_path, "dates", 2, last.replace("1900", "1800"))[0].kind == "hand"
        for line in (0, -1, 4):
            assert not notes.why(tmp_path, "dates", line, last)
    notes.forget()
    assert not db.exists()


def test_command_moves_copies_formats_and_wraps(tmp_path: Path) -> None:
    original = "date = load(day, month)\nreturn date\n"
    other = "return zone\n"
    wrapped = "  date=load(day,\n      month)\n  return date\n"
    with Origins(tmp_path / "db") as notes:
        notes.wrote("a", "Load the date", "write", "A", "src", None, original)
        notes.wrote("b", "Use the zone", "write", "B", "dest", None, other)
        notes.wrote("c", "Move", "command", "C", "src", original, None)
        notes.wrote("c", "Move", "command", "C", "dest", other, other + original)
        notes.wrote("d", "Wrap", "format", "D", "dest", other + original, other + wrapped)
        notes.wrote("d", "Copy", "copy", "D", "copy", "", wrapped)
        notes.wrote("d", "Join", "join", "D", "dest", other + wrapped, other + original)
        assert [notes.why(tmp_path, "dest", n, other + original)[0].worker for n in (1, 2, 3)] == ["B", "A", "A"]
        # Who copied it is why it is there.
        assert [notes.why(tmp_path, "copy", n, wrapped)[0].worker for n in (1, 2, 3)] == ["D"] * 3


def test_do_not_guess_between_two_writers(tmp_path: Path) -> None:
    one = "first()\nreturn value\n"
    two = "second()\nreturn value\n"
    with Origins(tmp_path / "db") as notes:
        notes.wrote("a", "First", "one", "A", "a", None, one)
        notes.wrote("b", "Second", "two", "B", "b", None, two)
        notes.wrote("c", "Another", "three", "C", "c", None, one + two)
        assert [notes.why(tmp_path, "c", n, one + two)[0].worker for n in (1, 2, 3, 4)] == ["C"] * 4
        assert not notes.why(tmp_path, "absent", 1, "return value\n")
        assert not notes.why(tmp_path, "c", 1, b"a\0b")


def git(repo: Path, *args: str, fail: bool = False, data: bytes | None = None) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=Harper", "-c", "user.email=h@example.org", "-c", "commit.gpgsign=false",
         "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "gc.auto=0", *args],
        cwd=repo, capture_output=True, input=data,
    )
    assert bool(result.returncode) == fail, (args, result.stderr, result.stdout)
    return result.stdout.decode().strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    return root


def save(repo: Path, subject: str, *, tracked: bool = False) -> str:
    if not tracked:
        git(repo, "add", "-A")
    git(repo, "commit", "-qam", subject)
    # All test branches are local. The latest loose ref saves a process per commit.
    head = repo / ".git" / "HEAD"
    ref = head.read_text().strip()
    return (head.parent / ref[5:]).read_text().strip() if ref.startswith("ref: ") else ref


def test_git_before_work_and_after_a_rename(repo: Path, tmp_path: Path) -> None:
    old = repo / "early.txt"
    old.write_text("def early():\n    return epoch(1969, earliest)\n")
    first = save(repo, "Handle old records (#43)\n\nThe epoch is too late.")
    with Origins(tmp_path / "db") as notes:
        start = old.read_text()
        added = start + "def load(date):\n    return read(date)\n"
        notes.wrote("a", "Load each day", "w", "A", old.name, start, added)
        old.write_text(added)
        second = save(repo, "Read dates")
        notes.landed("a", second, ["ok"])
        new = old.rename(repo / "renamed with a\ttab")
        new.write_text(added.replace("date", "day").replace("    ", "  "))
        save(repo, "Rename it")
        notes.prepare(repo)
        why = notes.why(repo, new.name, 2, new.read_bytes())[0]
        assert why.commit == first and why.author == "Harper" and why.worker is None
        assert why.pull_request == 43 and why.message and why.message.endswith("The epoch is too late.")
        for line in (3, 4):
            who = notes.why(repo, new.name, line, new.read_bytes())[0]
            assert (who.commit, who.worker, who.checks) == (second, "A", ["ok"])


def test_conflict_and_both_parents(repo: Path, tmp_path: Path) -> None:
    path = repo / "fee.txt"
    start = "fee = 0\n"
    path.write_text(start)
    save(repo, "Free")
    with Origins(tmp_path / "db") as notes:
        for branch, value in (("branch", 1), ("main", 2)):
            git(repo, "switch", *(["-c"] if value == 1 else []), branch)
            new = f"fee = {value}\nfrom_{branch}()\n"
            path.write_text(new)
            notes.wrote(branch, "Set a fee", "w", branch, path.name, start, new)
            notes.landed(branch, save(repo, "Set the fee"), 1)
        git(repo, "merge", "--no-edit", "branch", fail=True)
        assert "<<<<<<<" in path.read_text()
        path.write_text("fee = 3\nfrom_main()\nfrom_branch()\n")
        merge = save(repo, "Combine both fees")
        actual = [notes.why(repo, path.name, i, path.read_text())[0] for i in range(1, 4)]
        assert actual[0].commit == merge and actual[0].kind == "git" and actual[0].author == "Harper"
        assert [item.worker for item in actual] == [None, "main", "branch"]


def test_plain_cherry_pick_and_both_reverts(repo: Path, tmp_path: Path) -> None:
    path = repo / "cost"
    base = "rate = 1\n"
    path.write_text(base)
    initial = save(repo, "Initial rate")
    git(repo, "switch", "-c", "rates")
    final = "rate = 6\n"
    path.write_text(final)
    with Origins(tmp_path / "db") as notes:
        notes.wrote("a", "Charge more", "w", "A", "cost", base, final)
        original = save(repo, "Raise the rate")
        notes.landed("a", original, 2)
        git(repo, "switch", "main")
        (repo / "other").write_text("other file\n")
        save(repo, "Unrelated")
        git(repo, "cherry-pick", original)
        picked = git(repo, "rev-parse", "HEAD")
        assert picked != original
        assert notes.why(repo, "cost", 1, final)[0].worker == "A"
        git(repo, "revert", "--no-edit", "HEAD")
        notes.prepare(repo)
        assert notes.why(repo, "cost", 1, base)[0].commit == initial
        git(repo, "revert", "--no-edit", "HEAD")
        notes.prepare(repo)
        who = notes.why(repo, "cost", 1, final)[0]
        assert (who.worker, who.commit, who.checks) == ("A", picked, 2)


def test_a_file_that_gets_its_old_name_back(repo: Path, tmp_path: Path) -> None:
    """The names led in a circle, and the search for the source of a copy never ended."""
    block = "".join(f"    total_{name} = count(orders, {name})\n" for name in ("paid", "open", "late", "lost"))
    (repo / "orders").write_text(block)
    first = save(repo, "Count the orders")
    git(repo, "mv", "orders", "sales")
    save(repo, "Call them sales")
    git(repo, "mv", "sales", "orders")
    save(repo, "Call them orders again")
    (repo / "copy").write_text("def report(orders):\n" + block)
    last = save(repo, "Report on them")
    with Origins(tmp_path / "db") as notes, limited(3):
        assert [origin.commit for origin in notes.why(repo, "copy", 2, "def report(orders):\n" + block)] == [last, first]
        assert [origin.commit for origin in notes.why(repo, "orders", 2, block)] == [first]


def test_blocks_that_change_places(tmp_path: Path) -> None:
    """Both are put there before they are taken away, so each one leads to the other."""
    one, two = ("".join(f"{name}_{word} = load({word}, {name})\n" for word in ("day", "month", "year")) for name in ("start", "end"))
    head, tail = "import dates\n", "import times\n"
    with Origins(tmp_path / "db") as notes, limited(3):
        notes.wrote("a", "Load the start", "1", "A", "x", None, head + one)
        notes.wrote("b", "Load the end", "1", "B", "y", None, tail + two)
        for before, after in ((one, two), (two, one)) * 20:
            other, now = tail + after, tail + before
            notes.wrote("c", "Swap them", "1", "C", "y", other, other + before)
            notes.wrote("c", "Swap them", "1", "C", "x", head + before, head + before + after)
            notes.wrote("c", "Swap them", "1", "C", "x", head + before + after, head + after)
            notes.wrote("c", "Swap them", "1", "C", "y", other + before, now)
        assert [notes.why(tmp_path, "x", n, head + one)[0].worker for n in (1, 2, 3, 4)] == ["A"] * 4
        assert [notes.why(tmp_path, "y", n, tail + two)[0].worker for n in (1, 2, 3, 4)] == ["B"] * 4


@pytest.mark.parametrize("shape", ["equal lines", "a table", "one long line", "spaces", "a copy with changes", "brackets"])
def test_large_shapes_end_soon(repo: Path, tmp_path: Path, shape: str) -> None:
    """Files that nobody reads line by line. Nothing in here may take time that grows with the square."""
    size = 20_000
    old, new = {
        "equal lines": ("0,\n" * size, "1,\n" + "0,\n" * (size - 5) + "2,\n"),
        "a table": tuple("".join(f"{i * i * by % 7}, {i * by % 11}, {i % 13},\n" for i in range(size)) for by in (3, 5)),
        "one long line": tuple("".join(f"a{i}=b{i * by};" for i in range(100_000)) for by in (3, 5)),
        "spaces": (" " * 200_000 + "x\n", " " * 200_000 + "y\n" + "}" * 50_000 + "z\n"),
        "a copy with changes": tuple("".join(f"name_{i} = value({i}, {i % by})\n" for i in range(size)) for by in (1, 5)),
        "brackets": ("name = {\n" + "{\n},\n" * size, "other = {\n" + "},\n{\n" * size),
    }[shape]
    (repo / "a").write_text(old)
    save(repo, "Old")
    (repo / "a").write_text(new)
    (repo / "b").write_text(old)
    save(repo, "New")
    with Origins(tmp_path / "db") as notes, limited(6):
        notes.prepare(repo)
        found = notes.why(repo, "b", 2, old)
        if shape == "a copy with changes":
            assert [origin.message for origin in found] == ["Old"]
        notes.wrote("a", "Step", "1", "A", "a", new, old)
        notes.wrote("a", "Step", "2", "A", "b", old, None)
        for line in (1, 3, old.count("\n")):
            notes.why(repo, "a", line, old)


def test_large_file(repo: Path, tmp_path: Path) -> None:
    """Each of 2,000 commits really changes this file. Keep only one version in the generator."""
    db = tmp_path / "origins.sqlite"
    rows = [f"price_{i} = 100\n".encode() for i in range(5000)]
    initial = b"".join(rows)
    with subprocess.Popen(
        ["git", "-c", "pack.threads=1", "-c", "gc.auto=0", "fast-import", "--quiet", "--done"],
        cwd=repo, stdin=subprocess.PIPE,
    ) as proc:
        assert proc.stdin
        for i in range(2000):
            if i:
                rows[i] = rows[i].replace(b"100\n", b"200\n")
            content = b"".join(rows)
            proc.stdin.write(
                f"commit refs/heads/main\ncommitter Harper <h@example.org> {1700000000 + i} +0000\n"
                f"data <<END\nChange rate {i}\nEND\nM 100644 inline rates\ndata {len(content)}\n".encode()
            )
            proc.stdin.write(content)
            proc.stdin.write(b"\n")
        proc.stdin.write(b"done\n")
    assert proc.returncode == 0
    assert git(repo, "rev-list", "--count", "HEAD") == "2000"
    assert git(repo, "show", "HEAD:rates") == content.decode().strip()
    start = git(repo, "rev-list", "--max-parents=0", "HEAD")
    with Origins(db) as notes:
        notes.wrote("a", "Set default rates", "write", "A", "rates", None, initial)
        notes.landed("a", start, 34)
    with Origins(db) as notes:
        began = perf_counter()
        notes.prepare(repo)
        elapsed = perf_counter() - began
        times = []
        for line in [5000, 2000, 1, *range(1, 5001, 97)]:
            began = perf_counter()
            found = notes.why(repo, "rates", line, content)
            times.append(1000 * (perf_counter() - began))
            if 2 <= line <= 2000:
                assert found[0].message == f"Change rate {line - 1}"
            assert found[-1].worker == "A" and found[-1].checks == 34
        size = db.stat().st_size
        print(f"prepare {elapsed:.3f} s, first {times[0]:.3f} ms, max {max(times):.3f} ms, {size} bytes")
        assert max(times) < 100
        assert size <= 60 * len(rows)
