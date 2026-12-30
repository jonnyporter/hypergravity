"""The Recycle Bin and the Trash of Linux, and taking something out of them again."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from hypergravity_server import words
from hypergravity_server.files import disk
from hypergravity_server.files.spots import Refused, find
from hypergravity_server.platform import at, desktop

NOT_ON_MAC = pytest.mark.skipif(sys.platform == "darwin", reason="The Mac has programs of its own for it")


@NOT_ON_MAC
@pytest.mark.parametrize("is_folder", [False, True])
def test_what_went_into_the_trash_comes_back_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_folder: bool) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    place = tmp_path / "project" / "thing é"
    place.parent.mkdir()
    if is_folder:
        (place / "deep").mkdir(parents=True)
        (place / "deep/kept.txt").write_bytes(b"kept\r\n")
    else:
        place.write_bytes(b"kept\r\n")
    spot = find(str(place.parent), place.name, follows=False)
    opened = at.open(place, os.O_RDONLY | at.O_NOFOLLOW)
    try:
        assert desktop.to_trash(place) and not place.exists()
        gone = at.path_of(opened)
        note = desktop.note_of_trashed(gone)
        assert note and os.path.exists(note)
        disk.put_back(opened, spot, is_folder=is_folder, led_to=None)
        assert (place / "deep/kept.txt" if is_folder else place).read_bytes() == b"kept\r\n"
        assert not os.path.exists(note) and not os.path.lexists(gone)
    finally:
        os.close(opened)


@NOT_ON_MAC
def test_a_file_comes_back_after_the_trash_was_emptied(tmp_path: Path) -> None:
    place = tmp_path / "note.txt"
    place.write_bytes(b"still here")
    spot = find(str(tmp_path), "note.txt", follows=False)
    opened = at.open(place, os.O_RDONLY | at.O_NOFOLLOW)
    try:
        place.unlink()
        disk.put_back(opened, spot, is_folder=False, led_to=None)
        assert place.read_bytes() == b"still here"
    finally:
        os.close(opened)


@NOT_ON_MAC
def test_nothing_is_written_over(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    place, elsewhere = tmp_path / "note.txt", tmp_path / "moved.txt"
    place.write_bytes(b"old")
    spot = find(str(tmp_path), "note.txt", follows=False)
    opened = at.open(place, os.O_RDONLY | at.O_NOFOLLOW)
    try:
        place.rename(elsewhere)
        place.write_bytes(b"new")
        with pytest.raises(Refused) as why:
            disk.put_back(opened, spot, is_folder=False, led_to=None)
        assert str(why.value) == words.NAME_IS_TAKEN and place.read_bytes() == b"new"
    finally:
        os.close(opened)


@pytest.mark.skipif(sys.platform != "win32", reason="How the bin of Windows is set up")
def test_what_the_bin_cannot_keep_stays_where_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "large.bin"
    file.write_bytes(b"x")
    monkeypatch.setattr(desktop, "_size", lambda _full, enough: enough)
    assert not desktop.to_trash(file) and file.exists()


def test_only_addresses_are_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "_open", lambda _what: pytest.fail("It was opened"))
    assert not desktop.open_page("file:///C:/Windows/notepad.exe") and not desktop.open_page("calc.exe")
