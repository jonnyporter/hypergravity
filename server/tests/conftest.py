"""What holds for every test."""

from __future__ import annotations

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
