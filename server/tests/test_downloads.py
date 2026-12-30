"""Fetching models from a site that breaks off, sends the wrong thing, or is gone."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from hypergravity_server.localmodels import downloads as d
from hypergravity_server.localmodels import fit, getting, words
from hypergravity_server.localmodels.downloads import Download, NoRoom
from hypergravity_server.localmodels.hub import HubError
from hypergravity_server.localmodels.library import Engines, Library
from slow_drive import Drive, hold  # noqa: F401
from support.fake_hub import Site
from support.rights import not_writable
from test_local_models import make_gguf, make_mlx

GB = 10**9
Desk = Callable[[], getting.Getting]


@pytest.fixture
async def site(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Site]:
    monkeypatch.setattr(d, "_PIECE", 4096)
    monkeypatch.setattr(d, "_FIRST_PAUSE", 0.01)
    monkeypatch.setattr(d, "_TELL_EVERY", 0.0)
    monkeypatch.setattr(d, "free_on_disk", lambda path: 100 * GB)
    monkeypatch.setattr(fit, "is_plugged_in", lambda: False)
    monkeypatch.setattr(fit, "graphics_limit", lambda: 24 * GB)
    async with Site() as made:
        yield made


@pytest.fixture
async def desk(site: Site, tmp_path: Path) -> AsyncIterator[Desk]:
    made: list[getting.Getting] = []

    def build() -> getting.Getting:
        engines = Engines(mlx_families=frozenset({"qwen3"}))
        library = Library(tmp_path / "settings", home=tmp_path / "home", env={}, engines=engines,
                          use_spotlight=False)

        async def look() -> None:
            await asyncio.to_thread(library.look)

        made.append(getting.Getting(library, engines, look, site=site.address))
        return made[-1]

    yield build
    for one in made:
        await one.close()


def model(tmp_path: Path, name: str = "small-Q4_K_M", size: int = 300_000, family: str = "qwen3") -> bytes:
    file = make_gguf(tmp_path / f"made/{name}.gguf", family)
    return file.read_bytes() + os.urandom(size)


async def until(download: Download, *states: str, seconds: float = 5.0) -> None:
    async with asyncio.timeout(seconds):
        while download.state not in states:
            await asyncio.sleep(0.005)


def folder(tmp_path: Path, name: str = "maker/small") -> Path:
    return tmp_path / "settings/models" / name


async def test_a_model_is_fetched_and_can_be_used(site: Site, desk: Desk, tmp_path: Path) -> None:
    data = model(tmp_path)
    site.add("maker/small", {"small-Q4_K_M.gguf": data, "README.md": b"hello"})
    here, told = desk(), []

    async def tell(row: dict[str, Any]) -> None:
        told.append(row)

    here.downloads.tell = tell
    download = await here.get("maker/small")
    await until(download, "done")
    assert (folder(tmp_path) / "small-Q4_K_M.gguf").read_bytes() == data
    assert os.listdir(folder(tmp_path)) == ["small-Q4_K_M.gguf"]
    entry = here.library.get(download.model_id)
    assert entry and not entry.why and entry.found.publisher == "maker"
    assert told[0]["state"] == "running" and told[-1]["state"] == "done"
    assert told[-1]["model_id"] == entry.id and told[-1]["progress"] == 1
    # It is there already, so nothing is fetched twice.
    asked = len(site.ranges)
    again = await here.get("maker/small")
    await until(again, "done")
    assert len([r for r in site.ranges[asked:] if r != "bytes=0-131071"]) == 0


async def test_it_goes_on_where_it_broke_off(site: Site, desk: Desk, tmp_path: Path) -> None:
    data = model(tmp_path)
    site.add("maker/small", {"small-Q4_K_M.gguf": data})
    site.faults = ["break", "503", "429", "break"]
    here = desk()
    states: list[str] = []

    async def tell(row: dict[str, Any]) -> None:
        states.append(row["state"])

    here.downloads.tell = tell
    download = await here.get("maker/small")
    await until(download, "done")
    assert (folder(tmp_path) / "small-Q4_K_M.gguf").read_bytes() == data
    assert "offline" in states and "failed" not in states
    begun = [int(r.removeprefix("bytes=").split("-")[0]) for r in site.ranges if r and r != "bytes=0-131071"]
    assert begun == sorted(begun) and begun[0] > 100_000 and begun[-1] > begun[0]


async def test_a_site_that_sends_everything_again_is_no_trouble(site: Site, desk: Desk, tmp_path: Path) -> None:
    data = model(tmp_path)
    site.add("maker/small", {"small-Q4_K_M.gguf": data})
    site.faults = ["break", "whole"]
    download = await desk().get("maker/small")
    await until(download, "done")
    assert (folder(tmp_path) / "small-Q4_K_M.gguf").read_bytes() == data


async def test_it_goes_on_after_the_helper_was_away(site: Site, desk: Desk, tmp_path: Path) -> None:
    data = model(tmp_path)
    site.add("maker/small", {"small-Q4_K_M.gguf": data})
    site.faults = ["wait"]
    here = desk()
    download = await here.get("maker/small")
    async with asyncio.timeout(5):
        while download.done < 100_000:
            await asyncio.sleep(0.005)
    await here.close()
    there = (folder(tmp_path) / "small-Q4_K_M.gguf.part").stat().st_size
    assert 100_000 < there < len(data)
    site.go_on.set()
    after = desk()
    await after.start()
    (download,) = after.downloads.all
    assert download.done == there
    await until(download, "done")
    assert site.ranges[-1] == f"bytes={there}-"
    assert (folder(tmp_path) / "small-Q4_K_M.gguf").read_bytes() == data
    # What is over is not written down.
    assert json.loads((tmp_path / "settings/downloads.json").read_text()) == {"downloads": []}


async def test_a_damaged_file_is_fetched_once_more(site: Site, desk: Desk, tmp_path: Path) -> None:
    data = model(tmp_path)
    site.add("maker/small", {"small-Q4_K_M.gguf": data})
    site.faults = ["damaged"]
    here = desk()
    download = await here.get("maker/small")
    await until(download, "done", "failed")
    assert download.state == "done"
    # The other way round: damaged again and again.
    site.add("maker/other", {"other-Q4_K_M.gguf": model(tmp_path, "other-Q4_K_M")})
    site.faults = ["damaged"] * 2
    download = await here.get("maker/other")
    await until(download, "done", "failed")
    assert download.row()["line"] == words.download_failed(words.WHY_DAMAGED)
    assert not (folder(tmp_path, "maker/other") / "other-Q4_K_M.gguf").exists()
    await here.downloads.resume(download)
    await until(download, "done")


async def test_pause_resume_and_cancel(site: Site, desk: Desk, tmp_path: Path) -> None:
    data = model(tmp_path)
    site.add("maker/small", {"small-Q4_K_M.gguf": data})
    site.faults = ["wait", "wait"]
    here = desk()
    download = await here.get("maker/small")
    async with asyncio.timeout(5):
        while download.done < 100_000:
            await asyncio.sleep(0.005)
    await here.downloads.pause(download)
    part = folder(tmp_path) / "small-Q4_K_M.gguf.part"
    size = part.stat().st_size
    assert download.state == "paused" and download.row()["bytes_per_second"] is None
    # A click on Download goes on with it.
    assert await here.get("maker/small") is download
    async with asyncio.timeout(5):
        while download.done <= size:
            await asyncio.sleep(0.005)
    # Something of the person's in the same folder stays.
    (folder(tmp_path) / "notes.txt").write_text("mine")
    await here.downloads.cancel(download)
    assert not part.exists() and (folder(tmp_path) / "notes.txt").exists()
    assert here.downloads.rows() == [] and download.state == "cancelled"
    # With nothing else in it, the folder goes too.
    download = await here.get("maker/small")
    (folder(tmp_path) / "notes.txt").unlink()
    await here.downloads.cancel(download)
    assert not folder(tmp_path).parent.exists()


async def test_one_after_the_other(site: Site, desk: Desk, tmp_path: Path) -> None:
    for name in ("small", "other"):
        site.add(f"maker/{name}", {f"{name}-Q4_K_M.gguf": model(tmp_path, f"{name}-Q4_K_M")})
    site.faults = ["wait"]
    here = desk()
    first, second = await here.get("maker/small"), await here.get("maker/other")
    await asyncio.sleep(0.05)
    assert (first.state, second.state) == ("running", "waiting")
    assert second.row()["line"] == words.DOWNLOAD_WAITING
    await here.downloads.pause(first)
    await until(second, "done")
    assert first.state == "paused"


async def test_a_full_disk_is_said(
    site: Site, desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.add("maker/small", {"small-Q4_K_M.gguf": model(tmp_path)})
    here = desk()
    monkeypatch.setattr(d, "free_on_disk", lambda path: d.KEEP_FREE + 1000)
    with pytest.raises(NoRoom, match=r"Only 0\.0 GB is free"):
        await here.get("maker/small")
    assert here.downloads.rows() == []
    # It fills up while the model arrives.
    left = iter([100 * GB] * 2)
    monkeypatch.setattr(d, "free_on_disk", lambda path: next(left, d.KEEP_FREE + 1000))
    monkeypatch.setattr(d.shutil, "disk_usage", lambda path: type("Usage", (), {"free": 0}))
    download = await here.get("maker/small")
    await until(download, "failed", "done")
    assert download.row()["line"] == words.download_failed(words.WHY_NO_ROOM)
    # No row for it is there twice when the person tries again.
    monkeypatch.setattr(d, "free_on_disk", lambda path: 100 * GB)
    assert await here.get("maker/small") is download
    await until(download, "done")


async def test_a_disk_that_refuses(
    site: Site, desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.add("maker/small", {"small-Q4_K_M.gguf": model(tmp_path)})
    here = desk()

    def full(self: Any, piece: bytes) -> None:
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(d._Part, "add", full)
        download = await here.get("maker/small")
        await until(download, "failed")
        assert download.why == words.WHY_NO_ROOM
    with monkeypatch.context() as patch:
        patch.setattr(d, "drive_of", lambda path: "Ext")
        with pytest.raises(OSError):
            await here.downloads.resume(download)
    settings = here.library.settings
    here.library.change_settings({"folder": str(tmp_path / "closed")})
    (tmp_path / "closed").mkdir()
    site.add("maker/other", {"other-Q4_K_M.gguf": model(tmp_path, "other-Q4_K_M")})
    with not_writable(tmp_path / "closed"):
        download = await here.get("maker/other")
        await until(download, "failed")
        assert download.why == words.WHY_NOT_WRITABLE
    here.library.change_settings(settings)


async def test_a_drive_that_hangs(
    site: Site, desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    hold: Callable[[Path], Drive],  # noqa: F811
) -> None:
    file = model(tmp_path)
    site.add("maker/small", {"small-Q4_K_M.gguf": file})
    here, folder = desk(), tmp_path / "outside"
    folder.mkdir()
    here.library.change_settings({"folder": str(folder)})
    drive, real = hold(folder), d._Part.add
    monkeypatch.setattr(d, "_WRITING", 0.3)
    parts: list[d._Part] = []

    def add(self: Any, piece: bytes) -> None:
        parts.append(self)
        d.drives.at(self.path, d._WRITING)
        drive.wait()
        real(self, piece)

    monkeypatch.setattr(d._Part, "add", add)
    drive.hang()
    with monkeypatch.context() as patch:
        # It hangs only when the first piece is written.
        patch.setattr(drive, "has", lambda path: False)
        patch.setattr(d.drives, "name_of", lambda path: "Slow" if str(path).startswith(str(folder)) else "")
        download = await here.get("maker/small")
        await until(download, "failed")
    assert download.row()["line"] == words.download_failed("drive not responding")
    # As long as it hangs, nothing about this download can be done, and nobody waits for it.
    for change in (here.downloads.resume, here.downloads.cancel):
        with pytest.raises(d.drives.DriveSilent):
            await asyncio.wait_for(change(download), 5)
        assert download in here.downloads.all and download.state == "failed"
    drive.answer()
    # Windows cannot replace an open file. Recovery must not depend on when
    # the garbage collector happens to release the previous writer.
    assert parts and all(part.file.closed for part in parts)
    await here.downloads.resume(download)
    await until(download, "done")
    assert Path(download.files[0].place).read_bytes() == file


@pytest.mark.parametrize(("status", "why"), [("404", words.WHY_GONE), ("403", words.WHY_GATED), ("400", words.WHY_OTHER)])
async def test_a_refusal_is_no_reason_to_wait(site: Site, desk: Desk, tmp_path: Path, status: str, why: str) -> None:
    site.add("maker/small", {"small-Q4_K_M.gguf": model(tmp_path)})
    site.faults = [status]
    download = await desk().get("maker/small")
    await until(download, "failed", "done")
    assert download.why == why


async def test_what_can_not_be_fetched_is_said_before(site: Site, desk: Desk, tmp_path: Path) -> None:
    here = desk()
    with pytest.raises(HubError) as problem:
        await here.get("maker/nothing")
    assert problem.value.status == 401
    site.add("maker/gated", {"small-Q4_K_M.gguf": model(tmp_path)}, gated="manual",
             gguf={"architecture": "qwen3"})
    with pytest.raises(HubError):
        await here.get("maker/gated")
    site.add("maker/small", {"small-Q4_K_M.gguf": model(tmp_path)})
    with pytest.raises(HubError, match=words.WHY_GONE):
        await here.get("maker/small", "small-Q9")
    assert here.downloads.rows() == []


async def test_another_version_does_not_write_over_the_first(site: Site, desk: Desk, tmp_path: Path) -> None:
    old = folder(tmp_path) / "small-Q4_K_M.gguf"
    make_gguf(old, "qwen3")
    before = old.read_bytes()
    site.add("maker/small", {"small-Q4_K_M.gguf": model(tmp_path)})
    download = await desk().get("maker/small")
    await until(download, "done")
    assert old.read_bytes() == before and download.folder == f"{folder(tmp_path)}-aaaaaaa"


async def test_a_file_that_only_looks_right_is_not_taken_for_the_model(
    site: Site, desk: Desk, tmp_path: Path
) -> None:
    data = model(tmp_path)
    wrong, right = bytes(len(data)), data
    names = ("small", "small-aaaaaaa", "small-aaaaaaa-2", "small-aaaaaaa-3")
    there = [folder(tmp_path, f"maker/{name}") / "small-Q4_K_M.gguf" for name in names]
    for file, content in zip(there, (wrong, wrong, b"another version"), strict=False):
        file.parent.mkdir(parents=True)
        file.write_bytes(content)
    site.add("maker/small", {"small-Q4_K_M.gguf": data})
    here, states = desk(), []

    async def tell(row: dict[str, Any]) -> None:
        states.append(row["state"])

    here.downloads.tell = tell
    download = await here.get("maker/small")
    await until(download, "done")
    assert [file.read_bytes() for file in there] == [wrong, wrong, b"another version", right]
    assert "checking" in states and here.library.get(download.model_id)
    # What is there and right is read once and not fetched.
    asked = len(site.ranges)
    here.downloads.all.clear()
    there[0].write_bytes(right)
    again = await here.get("maker/small")
    await until(again, "done")
    assert again.files[0].place == str(there[0]) and again.checked == [str(there[0])]
    assert all(seen == "bytes=0-131071" for seen in site.ranges[asked:])


async def test_parts_of_two_versions_are_never_mixed(site: Site, desk: Desk, tmp_path: Path) -> None:
    parts = {f"big-Q4_K_M-0000{i}-of-00003.gguf": model(tmp_path, f"big{i}", 50_000 * i) for i in (1, 2, 3)}
    old = folder(tmp_path, "maker/big")
    old.mkdir(parents=True)
    # The second one is from an older version. Nobody can see that from its length.
    names = list(parts)
    (old / names[0]).write_bytes(parts[names[0]])
    (old / names[1]).write_bytes(bytes(len(parts[names[1]])))
    site.add("maker/big", parts)
    download = await desk().get("maker/big")
    await until(download, "done")
    new = folder(tmp_path, "maker/big-aaaaaaa")
    assert download.folder == str(new)
    assert {name: (new / name).read_bytes() for name in os.listdir(new)} == parts
    assert sorted(os.listdir(old)) == names[:2]


async def test_a_file_that_appears_while_it_is_fetched(site: Site, desk: Desk, tmp_path: Path) -> None:
    """LM Studio may fetch the same model into the same folder."""
    data = model(tmp_path)
    for name, content in (("small", data), ("other", b"mine")):
        site.add(f"maker/{name}", {"config.md": b"x" * 100, f"{name}-Q4_K_M.gguf": data})
        site.faults = ["wait"]
        download = await desk().get(f"maker/{name}")
        async with asyncio.timeout(5):
            while download.done < 100_000:
                await asyncio.sleep(0.005)
        file = folder(tmp_path, f"maker/{name}") / f"{name}-Q4_K_M.gguf"
        file.write_bytes(content)
        site.go_on.set()
        await until(download, "done")
        assert file.read_bytes() == content
        assert Path(download.files[-1].place).read_bytes() == data
        assert (Path(download.files[-1].place) == file) is (content == data)


async def test_what_another_model_needs_stays(site: Site, desk: Desk, tmp_path: Path) -> None:
    eyes = make_gguf(tmp_path / "made/mmproj-F16.gguf", "clip", chats="", clip__vision__projection_dim=64)
    files = {"mmproj-F16.gguf": eyes.read_bytes()}
    files |= {f"sees-{q}.gguf": model(tmp_path, f"sees-{q}", n) for q, n in (("Q4_K_M", 300_000), ("Q8_0", 400_000))}
    site.add("maker/sees", files)
    site.faults = ["", "wait"]
    here = desk()
    shared = folder(tmp_path, "maker/sees") / "mmproj-F16.gguf"
    first = await here.get("maker/sees", "sees-Q4_K_M")
    async with asyncio.timeout(5):
        while first.done < 100_000:
            await asyncio.sleep(0.005)
    await here.downloads.pause(first)
    site.go_on.set()
    second = await here.get("maker/sees", "sees-Q8_0")
    await until(second, "done")
    assert str(shared) in first.written and second.checked == [str(shared)]
    # Finished downloads are forgotten when the helper ends. The model is still there.
    here.downloads.all.remove(second)
    await here.downloads.cancel(first)
    assert sorted(os.listdir(shared.parent)) == ["mmproj-F16.gguf", "sees-Q8_0.gguf"]
    # The model itself is no reason to keep a part of it.
    third = await here.get("maker/sees", "sees-Q4_K_M")
    await until(third, "done")
    third.state = "paused"
    await here.downloads.cancel(third)
    assert sorted(os.listdir(shared.parent)) == ["mmproj-F16.gguf", "sees-Q8_0.gguf"]


@pytest.mark.parametrize("what", ["pause", "cancel"])
async def test_the_next_one_begins_also_when_nobody_waits_for_the_answer(
    site: Site, desk: Desk, tmp_path: Path, what: str
) -> None:
    for name in ("first", "second"):
        site.add(f"maker/{name}", {f"{name}-Q4_K_M.gguf": model(tmp_path, name)})
    site.faults = ["wait"]
    here = desk()
    first, second = await here.get("maker/first"), await here.get("maker/second")
    async with asyncio.timeout(5):
        while first.done < 50_000:
            await asyncio.sleep(0.005)
    # For example because the helper is about to end.
    asking = asyncio.create_task(getattr(here.downloads, what)(first))
    await asyncio.sleep(0)
    asking.cancel()
    await asyncio.gather(asking, return_exceptions=True)
    site.go_on.set()
    await until(second, "done")
    part = folder(tmp_path, "maker/first") / "first-Q4_K_M.gguf.part"
    assert (first.state, part.exists()) == (("paused", True) if what == "pause" else ("cancelled", False))


async def test_a_model_of_many_files_and_no_programs(site: Site, desk: Desk, tmp_path: Path) -> None:
    made = make_mlx(tmp_path / "made/qwen3-4bit")
    files = {f.name: f.read_bytes() for f in made.iterdir()}
    weights = sum(len(data) for name, data in files.items() if name.endswith(".safetensors"))
    config = json.loads(files["config.json"])
    site.add("maker/qwen3-4bit", files | {"run.py": b"bad()", "sub/extra.json": b"{}"},
             config=config, safetensors={"totalFileSize": weights})
    here = desk()
    download = await here.get("maker/qwen3-4bit")
    await until(download, "done")
    assert sorted(os.listdir(folder(tmp_path, "maker/qwen3-4bit"))) == sorted(files)
    entry = here.library.get(download.model_id)
    assert entry and entry.found.form == "mlx" and not entry.why


async def test_the_list_shows_what_is_on_its_way(site: Site, desk: Desk, tmp_path: Path) -> None:
    site.add("maker/small", {"small-Q4_K_M.gguf": model(tmp_path)})
    site.faults = ["wait"]
    here = desk()
    download = await here.get("maker/small")
    async with asyncio.timeout(5):
        while download.done < 100_000:
            await asyncio.sleep(0.005)
    await asyncio.to_thread(here.library.look)
    # The finder has seen the first part of it.
    from hypergravity_server.localmodels.listing import describe

    rows = [describe(e, "", fit.room_usual()) for e in here.library.entries()]
    assert [r.state for r in rows] == ["incomplete"] and rows[0].repo == "maker/small"
    here.add_downloads(rows)
    (row,) = rows
    assert row.state == "downloading" and row.download_id == download.id and 0.3 < (row.progress or 0) < 1
    assert row.quant_format == "Q4_K_M" and row.line and "Downloading" in row.line


@pytest.mark.parametrize("text", ["", "[]", '{"downloads": [1, {}, {"files": []}, {"files": [["a"]]}]}', "{"])
async def test_a_broken_list_of_downloads_is_no_trouble(desk: Desk, tmp_path: Path, text: str) -> None:
    (tmp_path / "settings").mkdir()
    (tmp_path / "settings/downloads.json").write_text(text)
    here = desk()
    await here.start()
    assert here.downloads.rows() == []
