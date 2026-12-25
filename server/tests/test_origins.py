"""Line history with real files and local repositories."""

from __future__ import annotations

import subprocess
from pathlib import Path
from time import perf_counter

import pytest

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
        assert not notes.why(tmp_path, "dates", 1, last)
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
        assert [notes.why(tmp_path, "copy", n, wrapped)[0].worker for n in (1, 2, 3)] == ["A"] * 3
        assert notes.why(tmp_path, "copy", 1, wrapped)[0].confidence == "inferred"


def test_do_not_guess_between_two_writers(tmp_path: Path) -> None:
    one = "first()\nreturn value\n"
    two = "second()\nreturn value\n"
    with Origins(tmp_path / "db") as notes:
        notes.wrote("a", "First", "one", "A", "a", None, one)
        notes.wrote("b", "Second", "two", "B", "b", None, two)
        notes.wrote("c", "Another", "three", "C", "c", None, one + two)
        assert notes.why(tmp_path, "c", 2, one + two)[0].worker == "A"
        assert notes.why(tmp_path, "c", 4, one + two)[0].worker == "B"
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


def test_git_before_work_and_after_a_rename(repo: Path) -> None:
    old = repo / "early.txt"
    old.write_text("def early():\n    return 1969\n")
    first = save(repo, "Handle old records (#43)\n\nThe epoch is too late.")
    with Origins(":memory:") as notes:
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


def test_conflict_and_both_parents(repo: Path) -> None:
    path = repo / "fee.txt"
    start = "fee = 0\n"
    path.write_text(start)
    save(repo, "Free")
    with Origins(":memory:") as notes:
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


def test_plain_cherry_pick_and_both_reverts(repo: Path) -> None:
    path = repo / "cost"
    base = "rate = 1\n"
    path.write_text(base)
    initial = save(repo, "Initial rate")
    git(repo, "switch", "-c", "rates")
    final = "rate = 6\n"
    path.write_text(final)
    with Origins(":memory:") as notes:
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
