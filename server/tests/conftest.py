"""What holds for every test."""

from __future__ import annotations

import secrets
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _on_its_own(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test writes next to the database of a person, or into the Trash. The engine is only there for the tests that
    ask for it, so all others are quick and also show that everything goes on without it."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HYPERGRAVITY_DB", str(home / "test.db"))
    (home / "Trash").mkdir()
    monkeypatch.setenv("HYPERGRAVITY_TRASH", str(home / "Trash"))
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
    monkeypatch.setenv("HYPERGRAVITY_KEEP_KEY", secrets.token_hex(32))


@pytest.fixture(autouse=True, scope="module")
def _mlx_as_it_was() -> Iterator[None]:
    """Some files test MLX on the processor. The next file finds it as if it was the first, or its tests for the graphics
    chip would fail, or be left out without anybody noticing."""
    mx = sys.modules.get("mlx.core")
    before = mx.default_device() if mx else None
    yield
    if mx:
        mx.set_default_device(before)
        mx.clear_cache()


@pytest.fixture(autouse=True)
def _without_the_agents_of_this_mac(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Somebody works with them. No test finds or starts one, or opens a page in the browser."""
    monkeypatch.setenv("HYPERGRAVITY_AGENTS_IN", str(tmp_path / "programs"))
