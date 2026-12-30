"""One sentence for every system, with the names people know there."""

from __future__ import annotations

import pytest

from hypergravity_server import i18n
from hypergravity_server.platform import names

SAID = [
    ("Move {name} to the Trash?", "Move {name} to the Recycle Bin?", "Move {name} to the Trash?"),
    ("This app is not on this Mac.", "This app is not on this computer.", "This app is not on this computer."),
    ("Show it in the Finder", "Show it in File Explorer", "Show it in your file manager"),
    ("macOS denied access.", "Windows denied access.", "The system denied access."),
    ("Add a Mac or Linux computer", "Add a Mac or Linux computer", "Add a Mac or Linux computer"),
    ("Open the Mac app", "Open the Mac app", "Open the Mac app"),
    ("Off on this whole Mac", "Off on this whole computer", "Off on this whole computer"),
    ("Your Macs", "Your computers", "Your computers"),
]


@pytest.mark.parametrize(("mac", "windows", "linux"), SAID)
def test_names(monkeypatch: pytest.MonkeyPatch, mac: str, windows: str, linux: str) -> None:
    for table, said in (({}, mac), (names._WINDOWS, windows), (names._LINUX, linux)):
        monkeypatch.setattr(names, "_NAMES", table)
        names.here.cache_clear()
        assert names.here(mac) == said
    names.here.cache_clear()


def test_words_of_the_person_stay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(names, "_NAMES", names._WINDOWS)
    names.here.cache_clear()
    assert i18n.t("test.trash", "Moved {name} to the Trash", name="Trash of this Mac") == "Moved Trash of this Mac to the Recycle Bin"
    assert str(i18n.Word("test.word", "In the Trash")) == "In the Recycle Bin"
    names.here.cache_clear()
