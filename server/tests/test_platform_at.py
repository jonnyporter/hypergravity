"""Files named from an open folder, on every system."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from support.rights import without

from hypergravity_server.platform import at

FOLDER = os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW
FILE = os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW


def link(place: Path, to: Path) -> None:
    """A junction on Windows, where only an administrator may make symbolic links."""
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(place), str(to)], check=True, capture_output=True)
    else:
        place.symlink_to(to, target_is_directory=True)


@pytest.fixture
def folder(tmp_path: Path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in/one.txt").write_bytes(b"one\r\ntwo\n")
    (tmp_path / "in/deep").mkdir()
    fd = at.open(tmp_path / "in", FOLDER)
    yield fd
    os.close(fd)


def test_files_are_read_and_written_from_the_folder(folder: int, tmp_path: Path) -> None:
    fd = at.open("one.txt", FILE, dir_fd=folder)
    assert os.read(fd, 100) == b"one\r\ntwo\n"
    assert os.path.samestat(os.fstat(fd), at.stat("one.txt", dir_fd=folder, follow_symlinks=False))
    os.close(fd)
    fd = at.open("new", os.O_WRONLY | os.O_CREAT | os.O_EXCL | at.O_NOFOLLOW, 0o600, dir_fd=folder)
    os.write(fd, b"a\n")
    at.fsync(fd)
    os.close(fd)
    with pytest.raises(FileExistsError):
        at.open("new", os.O_WRONLY | os.O_CREAT | os.O_EXCL, dir_fd=folder)
    at.replace("new", "one.txt", src_dir_fd=folder, dst_dir_fd=folder)
    assert (tmp_path / "in/one.txt").read_bytes() == b"a\n"
    at.fsync(folder)


def test_the_folder_is_the_same_wherever_it_is_named(folder: int, tmp_path: Path) -> None:
    assert stat.S_ISDIR(os.fstat(folder).st_mode)
    assert os.path.samestat(os.fstat(folder), at.stat(tmp_path / "in"))
    assert sorted(at.listdir(folder)) == ["deep", "one.txt"]
    with at.scandir(folder) as entries:
        found = {entry.name: entry for entry in entries}
        assert found["deep"].is_dir(follow_symlinks=False) and found["one.txt"].is_file(follow_symlinks=False)
        assert found["one.txt"].stat(follow_symlinks=False).st_ino == (tmp_path / "in/one.txt").stat().st_ino


def test_links_are_not_followed(folder: int, tmp_path: Path) -> None:
    (tmp_path / "out").mkdir()
    (tmp_path / "out/kept").write_text("kept")
    link(tmp_path / "in/away", tmp_path / "out")
    assert stat.S_ISLNK(at.lstat("away", dir_fd=folder).st_mode)
    with pytest.raises(OSError):
        at.open("away", FOLDER, dir_fd=folder)
    with at.scandir(folder) as entries:
        assert [entry.name for entry in entries if entry.is_symlink()] == ["away"]
    at.unlink("away", dir_fd=folder)
    assert not (tmp_path / "in/away").exists() and (tmp_path / "out/kept").read_text() == "kept"


def test_a_file_is_no_folder(folder: int) -> None:
    with pytest.raises(NotADirectoryError):
        at.open("one.txt", FOLDER, dir_fd=folder)
    with pytest.raises(FileNotFoundError):
        at.open("none", FILE, dir_fd=folder)


def test_what_can_only_be_read_can_be_removed(folder: int, tmp_path: Path) -> None:
    (tmp_path / "in/one.txt").chmod(0o444)
    at.unlink("one.txt", dir_fd=folder)
    at.mkdir("made", dir_fd=folder)
    at.rmdir("made", dir_fd=folder)
    assert at.listdir(folder) == ["deep"]


@pytest.mark.skipif(sys.platform != "win32", reason="Names only mean this on Windows")
@pytest.mark.parametrize("name", ["one.txt:hidden", "..\\in\\one.txt", "../in/one.txt", "C:one.txt"])
def test_names_stay_in_the_folder(folder: int, name: str) -> None:
    with pytest.raises(OSError):
        at.open(name, FILE, dir_fd=folder)
    with pytest.raises(OSError):
        at.stat(name, dir_fd=folder)


@pytest.mark.skipif(sys.platform == "darwin", reason="It has calls of its own for this")
def test_two_files_change_places(folder: int, tmp_path: Path) -> None:
    here = tmp_path / "in"
    (here / "new").write_bytes(b"new")
    made = os.stat(here / "one.txt").st_ctime_ns
    at.swap("new", "one.txt", src_dir_fd=folder, dst_dir_fd=folder)
    assert (here / "one.txt").read_bytes() == b"new" and (here / "new").read_bytes() == b"one\r\ntwo\n"
    if sys.platform == "win32":
        assert os.stat(here / "one.txt").st_ctime_ns == made  # The day it was made stays.
    assert sorted(os.listdir(here)) == ["deep", "new", "one.txt"]
    with pytest.raises(FileExistsError):
        at.rename_new("new", "one.txt", src_dir_fd=folder, dst_dir_fd=folder)
    at.rename_new("new", "two.txt", src_dir_fd=folder, dst_dir_fd=folder)
    assert sorted(os.listdir(here)) == ["deep", "one.txt", "two.txt"]


@pytest.mark.skipif(sys.platform == "darwin", reason="It has calls of its own for this")
def test_a_file_is_found_under_its_new_name(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(b"a")
    number = os.stat(tmp_path / "a.txt").st_ino
    os.rename(tmp_path / "a.txt", tmp_path / "b.txt")
    found = at.with_number(str(tmp_path), number)
    assert found is not None and os.path.samefile(found, tmp_path / "b.txt")


@pytest.mark.skipif(sys.platform != "win32", reason="Elsewhere an open folder is found without its path")
def test_a_folder_stays_while_it_is_held(tmp_path: Path) -> None:
    (tmp_path / "in").mkdir()
    held = at.open(tmp_path / "in", FOLDER | at.O_STAYS)
    try:
        for away in (lambda: os.rename(tmp_path / "in", tmp_path / "out"), lambda: os.rmdir(tmp_path / "in")):
            with pytest.raises(PermissionError):
                away()
        (tmp_path / "in/new.txt").write_bytes(b"new")  # What is in it changes as ever.
    finally:
        os.close(held)
    os.rename(tmp_path / "in", tmp_path / "out")


@pytest.mark.skipif(sys.platform != "win32", reason="Elsewhere the system answers this itself")
def test_whether_something_may_be_changed(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(b"a")
    assert at.may_write(str(tmp_path)) and at.may_write(str(tmp_path / "a.txt"))
    with without(tmp_path / "a.txt", "(W)"):
        assert not at.may_write(str(tmp_path / "a.txt"))


def test_long_names_also_work_when_they_are_whole(tmp_path: Path) -> None:
    deep = os.path.join(str(tmp_path), *["a" * 60] * 5)
    os.makedirs(f"\\\\?\\{deep}" if sys.platform == "win32" else deep)
    place = os.path.join(deep, "one.txt")
    fd = at.open(place, os.O_WRONLY | os.O_CREAT)
    os.write(fd, b"far away")
    os.close(fd)
    assert at.stat(place).st_size == 8
    at.unlink(place)
    with pytest.raises(FileNotFoundError):
        at.stat(place)
