"""Line history with real files and local repositories."""

from __future__ import annotations

from pathlib import Path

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
