"""What holds for every test."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _without_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine is only there for the tests that ask for it, so all others are quick and also
    show that everything goes on without it."""
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")


@pytest.fixture(autouse=True)
def _without_the_agents_of_this_mac(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Somebody works with them. No test finds or starts one, or opens a page in the browser."""
    monkeypatch.setenv("HYPERGRAVITY_AGENTS_IN", str(tmp_path / "programs"))
