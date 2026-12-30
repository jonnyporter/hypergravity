"""Drives that macOS lists and that don't answer. Nothing may wait for one of them for good."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from hypergravity_server.localmodels import drives, find, service, words
from hypergravity_server.localmodels.process import EngineError
from hypergravity_server.platform import is_process_alive
from slow_drive import Drive, hold  # noqa: F401
from support.junction import junction
from test_local_models import lm, look, make_gguf
from test_local_service import Make, ask, make  # noqa: F401

Hold = Callable[[Path], Drive]


def left() -> int:
    return sum(thread.name == "asks a drive" for thread in threading.enumerate())


@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS has /sbin/mount and /Volumes")
def test_macos_says_which_drives_there_are() -> None:
    told = subprocess.run(["/sbin/mount"], capture_output=True, text=True, check=True).stdout
    names = re.findall(r" on /Volumes/(.+) \(", told)
    assert set(drives.connected()) == {drives._folded(name) for name in names}
    assert all(drives.is_connected(name.upper()) for name in names)
    assert not drives.is_connected("No such drive")


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has letters")
def test_windows_tells_its_own_disks_from_the_other_drives(tmp_path: Path) -> None:
    own = os.environ["SystemDrive"]
    assert own not in drives.connected(exact=True) and drives.name_of(tmp_path) == drives.name_of(f"{own}/") == ""
    there = {name.upper() for name in drives.connected()}
    away = next(f"{letter}:" for letter in "QRSTUVWXYZ" if not os.path.exists(f"{letter}:/") and f"{letter}:" not in there)
    assert drives.name_of(f"{away.lower()}/models/x.gguf") == away and not drives.is_connected(away)
    assert drives.folder_of(away) == f"{away}\\"
    # Nobody can say whether another computer is there without asking it.
    share = "\\\\server\\models"
    assert drives.outside(f"{share}\\x.gguf") == drives.outside("//server/models/x.gguf") == share
    assert drives.outside("\\\\?\\UNC\\server\\models\\x.gguf") == share and drives.is_connected(share)
    junction(tmp_path / "models", f"{away}\\deep")
    assert drives.name_of(tmp_path / "models/me/x.gguf") == away
    assert find.state_of(Path(f"{away}/deep")) == find.DRIVE_MISSING


@pytest.mark.skipif(sys.platform == "win32", reason="Only Windows has letters")
def test_a_link_leads_to_its_drive(tmp_path: Path) -> None:
    (tmp_path / "models").symlink_to("/Volumes/Some Drive/deep")
    (tmp_path / "again").symlink_to("models")
    assert drives.name_of(tmp_path / "again/me/x.gguf") == "Some Drive"
    assert drives.name_of("/Volumes/Some Drive/x.gguf") == "Some Drive"
    assert drives.name_of(tmp_path / "x.gguf") == drives.name_of("/") == ""
    (tmp_path / "round").symlink_to("round")
    assert drives.name_of(tmp_path / "round/x.gguf") == ""


def test_a_drive_that_hangs_is_left_out_until_it_answers(tmp_path: Path, hold: Hold) -> None:  # noqa: F811
    make_gguf(tmp_path / "drive/models/me/x/away.gguf")
    make_gguf(lm(tmp_path) / "me/x/here.gguf")
    lib = look(tmp_path)
    lib.add_place(tmp_path / "drive/models")
    assert {e.id: e.why for e in lib.look()} == {"away": "", "here": ""}

    drive = hold(tmp_path / "drive")
    drive.hang()
    # The first look finds out. Nobody else has to wait meanwhile, not even for the list.
    looking = threading.Thread(target=lib.look)
    looking.start()
    while not drive.waiting:
        time.sleep(0.01)
    began = time.monotonic()
    assert len(lib.entries()) == 2 and lib.get("here") and lib.settings and lib.places()
    assert time.monotonic() - began < 0.2
    looking.join(10)
    assert {e.id: e.why for e in lib.entries()} == {"away": "drive_silent", "here": ""}
    assert lib.get("away").line == "Drive not responding, Slow"  # type: ignore[union-attr]
    assert [p.state for p in lib.places() if p.kind == "added"] == ["drive_silent"]
    make_gguf(lm(tmp_path) / "me/x/new.gguf")
    # From then on nobody asks it any more, and only one is left waiting for it.
    for _ in range(3):
        began = time.monotonic()
        assert {e.id: e.why for e in lib.look()} == {"away": "drive_silent", "here": "", "new": ""}
        assert time.monotonic() - began < 0.25
    assert drive.waiting == left() == 1

    # Who comes back late changes nothing. The next look finds everything again.
    before = lib.looked_at
    drive.answer()
    assert left() == 0 and lib.looked_at == before and len(lib.entries()) == 3
    assert {e.why for e in lib.look()} == {""}


def test_a_drive_that_was_plugged_in_again_is_asked_at_once(
    tmp_path: Path, hold: Hold, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    file = make_gguf(tmp_path / "drive/x.gguf")
    drive = hold(tmp_path / "drive")
    drives.read_a_little(file)
    drive.hang()
    assert not drives.is_there(file) and drives.silent(file) == "Slow"
    drive.volume = b"second"
    assert drives.silent(file) == ""
    # Nothing may show that it is back. So somebody tries again after a while, and only one.
    with pytest.raises(drives.DriveSilent, match="Slow"):
        drives.read_a_little(file)
    monkeypatch.setattr(drives, "TRY_AGAIN", 0.0)
    drives._silent["Slow"] = (b"second", 0.0)
    assert not drives.is_there(file) and drive.waiting == 3
    drives._silent["Slow"] = (b"second", 0.0)
    drive._answers.set()
    assert drives.is_there(file) and drives.silent(file) == ""


def test_slow_is_not_silent(tmp_path: Path, hold: Hold) -> None:  # noqa: F811
    hold(tmp_path / "drive")

    def work() -> str:
        for number in range(4):
            drives.at(tmp_path / f"drive/{number}")
            time.sleep(0.2)
        drives.at(tmp_path / "drive/large", 2.0)
        time.sleep(0.5)
        return "done"

    assert drives.watch(work) == "done"
    # On this Mac's own disk it takes as long as it takes.
    assert drives.watch(lambda: time.sleep(0.5) or "own") == "own"
    with pytest.raises(ZeroDivisionError):
        drives.ask(tmp_path / "drive/x", lambda: 1 // 0)


async def test_a_model_on_a_drive_that_hangs(tmp_path: Path, make: Make, hold: Hold) -> None:  # noqa: F811
    models = make()
    assert [m.state for m in await models.list_models()] == ["ready", "ready"]
    drive = hold(lm(tmp_path))
    drive.hang()
    asking = asyncio.create_task(ask(models))
    # Everything else goes on in the meantime.
    began, longest = time.monotonic(), 0.0
    while not asking.done():
        now = time.monotonic()
        await asyncio.sleep(0.01)
        longest = max(longest, time.monotonic() - now)
        assert time.monotonic() - began < 20
    assert longest < 1.0
    with pytest.raises(EngineError) as told:
        asking.result()
    assert str(told.value) == words.not_usable("One", "Drive not responding, Slow")
    rows = await models.list_models()
    assert [(m.state, m.line) for m in rows] == [("drive_missing", "Drive not responding, Slow")] * 2
    drive.answer()
    models.library.looked_at = None
    assert "content_delta" in [e.kind for e in await ask(models)]


async def test_a_loaded_model_goes_on_without_its_drive(tmp_path: Path, make: Make, hold: Hold) -> None:  # noqa: F811
    models = make()
    await models.look()
    await ask(models)
    drive = hold(lm(tmp_path))
    drive.hang()
    await models.look()
    assert models.library.get("one").why == "drive_silent"  # type: ignore[union-attr]
    rows = {m.id: m for m in await models.list_models()}
    assert (rows["one"].state, rows["one"].engine, rows["two"].state) == ("loaded", "llama", "drive_missing")
    assert models.is_ours("one") and not models.is_ours("two")
    assert "content_delta" in [e.kind for e in await ask(models)]
    await models.unload_all()
    assert not models.is_ours("one")


async def test_loading_ends_when_the_drive_hangs(
    tmp_path: Path, make: Make, hold: Hold, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(service, "STUCK", 0.2)
    control = tmp_path / "control"
    control.mkdir()
    (control / "load").write_text("hang")
    models = make(one={"control": str(control)})
    await models.look()
    drive = hold(lm(tmp_path))
    asking = asyncio.create_task(ask(models))
    while models._starting is None or not (control / "pids").exists():
        await asyncio.sleep(0.01)
    # While the drive answers, the model may take its time.
    await asyncio.sleep(1.0)
    assert not asking.done()
    drive.hang()
    with pytest.raises(EngineError) as told:
        await asyncio.wait_for(asking, 20)
    assert str(told.value) == words.drive_stopped("One", "Slow")
    assert len(str(told.value)) <= 160
    # Its program is gone, and the next message loads it again.
    assert not is_process_alive(int((control / "pids").read_text().split()[0]))
    drive.answer()
    models.library.looked_at = None
    assert "content_delta" in [e.kind for e in await ask(models)]
