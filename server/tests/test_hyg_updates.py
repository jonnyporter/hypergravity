from __future__ import annotations

import asyncio
import io
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock

import pytest

from hypergravity_server import platform
from hypergravity_server.hyg import __main__, updates
from hypergravity_server.hyg.confirm import NotConfirmed
from hypergravity_server.hyg.screen import Keyboard, Screen


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("HOME", str(tmp_path.resolve()))
    root = tmp_path / ".hypergravity/updates"
    root.mkdir(mode=0o700, parents=True)
    report = {
        "running": {"version": "2.1", "build": "11"},
        "ready": {"version": "2.2", "build": "12", "size": 4567890, "notes": {"en": ["Fixes a bug"]}},
    }
    (root / "terminal").write_text(json.dumps(report))
    (root / "terminal").chmod(0o600)
    with (root / "instance").open("wb") as lock:
        platform.fchmod(lock.fileno(), 0o600)
        platform.lock_file(lock.fileno(), exclusive=True)
        yield root


def test_version_and_no_unattended_install(app: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert __main__.main(["version"]) == 0
    text = capsys.readouterr().out
    assert "Hypergravity 2.1 (11)" in text and "2.2 (12) is ready" in text
    assert __main__.main(["update", "--yes"]) == 2
    assert __main__.main(["update"]) == 3
    assert not (app / "review").exists()


def test_stale_or_linked_report_is_never_shown(app: Path) -> None:
    file = app / "terminal"
    file.rename(app / "moved")
    file.symlink_to(app / "moved")
    assert "ready" not in updates.version()
    file.unlink()
    (app / "moved").rename(file)
    (app / "instance").unlink()
    assert "ready" not in updates.version()


async def test_terminal_requests_only_a_review(app: Path) -> None:
    err = io.StringIO()
    screen = Screen(err=err)
    folder = updates._folder()
    keyboard = AsyncMock(spec=Keyboard)
    keyboard.key.return_value = "n"
    try:
        with pytest.raises(NotConfirmed):
            await updates._request(folder, cast(Keyboard, keyboard), screen)
        assert not (app / "review").exists()
        keyboard.key.return_value = "y"

        async def read() -> None:
            async with asyncio.timeout(3):
                while not (app / "review").exists():
                    await asyncio.sleep(0.01)
                assert json.loads((app / "review").read_bytes()) == {"pid": os.getpid(), "build": "12"}
                (app / "review").unlink()

        await asyncio.gather(updates._request(folder, cast(Keyboard, keyboard), screen), read())
    finally:
        os.close(folder)
    assert "Fixes a bug" in err.getvalue() and "2.2 (12)" in err.getvalue()


def test_bundled_mac_version_without_signed_feed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(updates, "packaged_build", lambda: "12345")
    assert "Hypergravity " + updates.__version__ in updates.version()
    assert "12345" not in updates.version()
