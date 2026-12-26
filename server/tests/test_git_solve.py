"""Run Git on both sides before asking whether their additions can stand together."""

import subprocess
from pathlib import Path

import pytest

from hypergravity_server.git_solve import LIMIT, solve

BASE = "def helper(): return 1\n"
ONE = "def test_one(): assert helper()\n"
KELVIN = "def test_\u212a(): pass\n"
TWO = "def test_two(): assert helper() == 1\n"


def clash(tmp_path: Path, base: str, ours: str, theirs: str) -> None:
    for name, contents in zip(("base", "ours", "theirs"), (base, ours, theirs), strict=True):
        (tmp_path / name).write_bytes(contents.encode())
    assert subprocess.run(
        ["git", "merge-file", "-p", "ours", "base", "theirs"], cwd=tmp_path, capture_output=True
    ).returncode == 1


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("ends", [False, True])
@pytest.mark.parametrize("file,base,one,two", [
    ("test_a.py", BASE, ONE, TWO),
    ("sub/.gitignore", "old\n", "dist/\n", "*.log\n"),
])
def test_independent(tmp_path: Path, newline: str, ends: bool, file: str, base: str, one: str, two: str) -> None:
    def data(text: str) -> str:
        return (text if ends else text.rstrip()).replace("\n", newline)

    versions = data(base), data(base + one), data(base + two)
    clash(tmp_path, *versions)
    found = solve(file, *versions)
    assert found and found.text == data(base + one + two)
    assert (found.first, found.ours, found.theirs) == (2, 1, 1)


@pytest.mark.parametrize("file,base,a,b", [
    ("test_a.py", BASE, BASE + ONE, BASE + TWO.replace("test_two", "test_one")),
    ("test_a.py", KELVIN, KELVIN + "def test_K(): pass\n", KELVIN + TWO),
    ("test_a.py", BASE, BASE + ONE, BASE + "def test_other(): test_\uff4fne()\n"),
    ("test_a.py", BASE, BASE + "def test_q\u0301(): pass\n", BASE + "def test_x(): test_q\u0301()\n"),
    ("test_a.py", ONE, ONE.replace("helper()", "True"), ONE.replace("helper()", "False")),
    ("test_a.py", BASE, BASE.replace("helper", "new") + ONE, BASE + TWO),
    ("test_a.py", BASE, BASE + ONE, BASE + "def support(): pass\n"),
    ("test_a.py", BASE, BASE + ONE, BASE + "def test_other(): test_one()\n"),
    ("test_a.py", BASE, BASE + ONE, BASE + "def test_other(): settings.x = 1\n"),
    ("test_a.py", BASE, BASE + ONE, BASE + "def test_other(x: run()): pass\n"),
    ("app.py", BASE, BASE + ONE, BASE + TWO),
    (".gitignore", "a\n", "a\n!b\n", "a\nc\n"),
    (".gitignore", "!a\n", "!a\nb\n", "!a\nc\n"),
])
def test_leave_open(tmp_path: Path, file: str, base: str, a: str, b: str) -> None:
    clash(tmp_path, base, a, b)
    assert solve(file, base, a, b) is solve(file, base, b, a) is None


def test_limits() -> None:
    assert solve("test_a.py", BASE, BASE + ONE + "#" * LIMIT, BASE + TWO) is None
    assert solve("test_a.py", BASE, BASE + ONE, BASE + TWO.replace("\n", "\r\n")) is None
