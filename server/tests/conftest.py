"""What holds for every test."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

import pytest
import uvloop

# These work with sockets themselves, so they run on the loop that the real helper has.
_ON_THE_REAL_LOOP = {"test_attacks", "test_before", "test_channel", "test_relay"}


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> dict[str, Callable[[], asyncio.AbstractEventLoop]]:
    if item.path.stem in _ON_THE_REAL_LOOP:
        return {"uvloop": uvloop.new_event_loop}
    return {"asyncio": asyncio.new_event_loop}


@pytest.fixture(autouse=True)
def _on_its_own(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test writes next to the database and the settings of a person, or into the Trash. The engine is only there for the tests that
    ask for it, so all others are quick and also show that everything goes on without it."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HYPERGRAVITY_DB", str(home / "test.db"))
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(home / "config.json"))
    (home / "Trash").mkdir()
    monkeypatch.setenv("HYPERGRAVITY_TRASH", str(home / "Trash"))
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")


@pytest.fixture(autouse=True)
def _without_the_agents_of_this_mac(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Somebody works with them. No test finds or starts one, or opens a page in the browser."""
    monkeypatch.setenv("HYPERGRAVITY_AGENTS_IN", str(tmp_path / "programs"))
