"""Which scripts only read. All others need a yes."""

from __future__ import annotations

import pytest

from hypergravity_server.computer.scripts import is_reading


@pytest.mark.parametrize(
    "script",
    [
        'tell application "Numbers" to get name of every document',
        'tell application "Mail"\n  set found to subject of message 1 of inbox\n  return found\nend tell',
        '-- nothing but "a note"\ntell application "Notes" to count notes',
    ],
)
def test_a_script_that_reads_needs_no_yes(script: str) -> None:
    assert is_reading(script)


@pytest.mark.parametrize(
    "script",
    [
        "",
        'tell application "Music" to play',
        'tell application "Music"\nfrobnicate\nend tell',
        "set x to frobnicate document 1",
        "return found",
        'tell application "Mail" to delete message 1 of inbox',
        'do shell script "ls"',
        'set name of document 1 to "x"',
        'tell application "Finder" to empty trash',
        "get name of (make new document)",
        "get name of every document\rdelete document 1",
        'get name of every document -- "\ndelete document 1 --"',
        'get name of every document (* " *) & (delete document 1) (* " *)',
        "get name of every document ¬\n & delete document 1",
        # These ask macOS itself about the files of the person.
        'list folder "Macintosh HD:Users"',
        "list disks",
        "get path to home folder as text",
        'get size of (info for "x")',
    ],
)
def test_every_other_script_does(script: str) -> None:
    assert not is_reading(script)
