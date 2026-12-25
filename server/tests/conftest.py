"""What holds for every test."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _without_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine is only there for the tests that ask for it, so all others are quick and also
    show that everything goes on without it."""
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
