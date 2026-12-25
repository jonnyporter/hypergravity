"""What holds for every test."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _on_its_own(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test writes next to the database of a person. The engine is only there for the tests that
    ask for it, so all others are quick and also show that everything goes on without it."""
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path_factory.mktemp("home") / "test.db"))
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
