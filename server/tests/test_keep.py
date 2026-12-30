"""What models have read is kept on the disk: within limits, only for this user, not for ever."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from support.rights import has_rights
from hypergravity_server.localmodels import keep
from hypergravity_server.localmodels.keep import Kept


@pytest.fixture
def kept(tmp_path: Path) -> Kept:
    return Kept(tmp_path / "settings" / "read")


def written(folder: Path, size: int = 1000) -> Path:
    folder.mkdir(exist_ok=True)
    file = folder / "fresh.bin"
    file.write_bytes(b"x" * size)
    return file


def test_kept_files_leave_the_reserve_free(kept: Kept, monkeypatch: pytest.MonkeyPatch) -> None:
    kept.folder.parent.mkdir()
    usage = keep.shutil.disk_usage(kept.folder.parent)
    assert kept.has_room(1024, 1024)
    monkeypatch.setattr(keep.shutil, "disk_usage", lambda path: usage._replace(free=keep._DISK_RESERVE + 1024))
    assert not kept.has_room(1024, 1024)
    assert kept.has_room(1023, 1024)


def test_a_file_is_found_for_its_model_only(kept: Kept, tmp_path: Path) -> None:
    file = written(tmp_path / "engine")
    assert kept.take(file, "model one", "a-session", 10_000) and not file.exists()
    place = kept.find("model one", "a-session")
    assert place and place.read_bytes() == b"x" * 1000 and kept.size() == 1000
    assert kept.find("model two", "a-session") is None and kept.find("model one", "other") is None
    # What was said is in there.
    assert has_rights(place, 0o600) and has_rights(kept.folder, 0o700)
    if sys.platform == "darwin":
        marked = subprocess.run(["/usr/bin/xattr", str(kept.folder)], capture_output=True, text=True)
        assert "com_apple_backup_excludeItem" in marked.stdout


def test_it_goes_with_its_session(kept: Kept, tmp_path: Path) -> None:
    for model in ("one", "two"):
        for session in ("a", "b"):
            assert kept.take(written(tmp_path / "engine"), model, session, 10_000)
    kept.forget("a")
    assert [kept.find(m, s) is not None for m in ("one", "two") for s in ("a", "b")] == [
        False, True, False, True,
    ]


def test_what_an_engine_saves_late_does_not_come_back(kept: Kept, tmp_path: Path) -> None:
    kept.forget("a")
    file = written(tmp_path / "engine")
    assert not kept.take(file, "one", "a", 10_000) and not file.exists() and kept.size() == 0
    # The helper ended in between: the file was there before the note was.
    assert kept.take(written(tmp_path / "engine"), "one", "b", 10_000)
    place = kept.find("one", "b")
    assert place
    content = place.read_bytes()
    kept.forget("b")
    place.write_bytes(content)
    assert kept.find("one", "b") is None
    Kept(kept.folder).clean(10_000, restarting=True)
    assert not place.exists() and not list(kept.folder.glob("*.gone"))
    # And the one that no engine knows any more leaves no note.
    kept.forget("c")
    kept.forgotten("c")
    assert not list(kept.folder.glob("*.gone"))


def test_the_oldest_goes_when_it_is_too_much(kept: Kept, tmp_path: Path) -> None:
    for age, name in enumerate(("old", "middle", "new")):
        assert kept.take(written(tmp_path / "engine"), "model", name, 10_000)
        place = kept.find("model", name)
        assert place
        os.utime(place, (0, time.time() - 1000 + age))
    kept.find("model", "old")
    assert kept.take(written(tmp_path / "engine"), "model", "newest", 3000)
    assert [kept.find("model", n) is not None for n in ("old", "middle", "new", "newest")] == [
        True, False, True, True,
    ]


def test_old_and_half_written_files_go(kept: Kept, tmp_path: Path) -> None:
    assert kept.take(written(tmp_path / "engine"), "model", "a", 10_000)
    place = kept.find("model", "a")
    assert place
    half, fresh = place.with_name("b.half"), place.with_name("c.half")
    for file in (half, fresh):
        file.write_bytes(b"x")
    os.utime(half, (0, time.time() - 7200))
    os.utime(place, (0, time.time() - 15 * 24 * 3600))
    kept.clean(10_000)
    assert [f.exists() for f in (place, half, fresh)] == [False, False, True]


def test_there_are_limits(kept: Kept, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept.folder.parent.mkdir()
    assert kept.has_room(1000, 1000) and not kept.has_room(1001, 1000) and not kept.has_room(0, 0)
    # So much each day, however large the limit is.
    monkeypatch.setattr(keep, "_A_DAY", 2500)
    for name in "ab":
        assert kept.has_room(1000, 10_000)
        assert kept.take(written(tmp_path / "engine"), "model", name, 10_000)
    assert not kept.has_room(1000, 10_000) and kept.has_room(400, 10_000)
    # The disk is never filled up.
    monkeypatch.setattr(keep, "_DISK_RESERVE", 10**18)
    assert not kept.has_room(100, 10_000)


def test_a_place_that_is_not_there_is_no_trouble(kept: Kept, tmp_path: Path) -> None:
    assert kept.size() == 0 and kept.find("model", "a") is None and not kept.has_room(1, 10)
    kept.clean(0)
    kept.folder.parent.mkdir()
    kept.folder.write_text("a file is in the way")
    kept.forget("a")
    kept.forgotten("a")
    file = written(tmp_path / "engine")
    assert not kept.take(file, "model", "a", 10_000) and not file.exists()


def test_a_strange_name_stays_inside(kept: Kept, tmp_path: Path) -> None:
    assert kept.take(written(tmp_path / "engine"), "model", "../../../evil", 10_000)
    place = kept.find("model", "../../../evil")
    assert place and place.resolve().is_relative_to(kept.folder.resolve())


def test_even_a_valid_header_does_not_make_a_slot_safe(kept: Kept, tmp_path: Path) -> None:
    for bad in (b"read:a", b"read:foreign", b"read:damaged"):
        file = written(tmp_path / "engine")
        file.write_bytes(b"read:correct")
        assert kept.take(file, "model", "a", 1000)
        place = kept.find("model", "a")
        assert place
        if sys.platform == "win32":
            time.sleep(0.05)  # The times of files go in steps of 16 ms there.
        place.write_bytes(bad)
        assert kept.find("model", "a") is None
        assert not place.exists()


def test_a_slot_moved_between_models_is_not_used(kept: Kept, tmp_path: Path) -> None:
    for model in ("one", "two"):
        assert kept.take(written(tmp_path / "engine"), model, "a", 10000)
    first, second = kept.find("one", "a"), kept.find("two", "a")
    assert first and second
    second.unlink()
    first.rename(second.parent / first.name)
    assert kept.find("two", "a") is None


def test_a_full_disk_leaves_no_partial_slot(
    kept: Kept, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replace = os.replace

    def fail(source: Path, target: Path) -> None:
        if target.suffix == ".read":
            raise OSError(28, "disk full")
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail)
    assert not kept.take(written(tmp_path / "engine"), "model", "a", 10000)
    assert kept.size() == 0


def test_the_write_limit_uses_real_sizes_even_after_restart(
    kept: Kept, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keep, "_A_DAY", 1500)
    assert kept.take(written(tmp_path / "engine"), "model", "a", 10000)
    kept.forget("a")
    again = Kept(kept.folder)
    assert again.has_room(400, 10000)
    assert not again.has_room(600, 10000)
    assert not again.take(written(tmp_path / "engine"), "model", "b", 10000)
    assert again.size() == 0
