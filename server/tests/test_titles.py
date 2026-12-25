"""The name a session gets from its first message."""

from __future__ import annotations

import pytest

from hypergravity_server.models import title_for


@pytest.mark.parametrize(
    ("asked", "title"),
    [
        ("Why is the build slow?", "Why is the build slow?"),
        ("Write tests for the importer. Start with rows that have no date.", "Write tests for the importer"),
        ("\n  Fix it.\nThen commit.", "Fix it"),
        ("Fix it. And then say what was wrong with it", "Fix it. And then say what was wrong with it"),
        ("Move the settings page to its own window and keep the shortcuts", "Move the settings page to its own window and..."),
        ("a" * 60, "a" * 48 + "..."),
        ("Version 1.2 is out", "Version 1.2 is out"),
    ],
)
def test_names_a_session_after_what_was_asked(asked: str, title: str) -> None:
    assert title_for(asked) == title
