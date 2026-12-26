"""Brings what a person has typed into a file, next to what somebody else has written there since."""

from __future__ import annotations

import hashlib
import os
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Literal

from .. import words
from . import disk
from . import text as texts
from .branch import Branch
from .merge import merge
from .spots import Refused, Spot

MOST_TO_CHANGE = 2 * 1024 * 1024
_MOST_KEPT = 64 * 1024 * 1024
_SALT = os.urandom(16)


def version_of(data: bytes, *, is_secret: bool = False) -> str:
    """A sum of a file with keys could be used to try out what is in it. So that one says nothing outside of here."""
    return hashlib.blake2b(data, key=_SALT if is_secret else b"", digest_size=16).hexdigest()


@dataclass(frozen=True)
class Given:
    text: str
    # What the folder was on when it was given out. `None` without Git.
    branch: Branch | None


class Versions:
    """The texts that were given out, so that a save can say what it is based on. The oldest ones go."""

    def __init__(self) -> None:
        self._kept: OrderedDict[tuple[str, str], Given] = OrderedDict()
        self._size = 0

    def keep(self, file: str, version: str, text: str, branch: Branch | None) -> None:
        if old := self._kept.pop((file, version), None):
            self._size -= sys.getsizeof(old.text)
        self._kept[(file, version)] = Given(text, branch)
        self._size += sys.getsizeof(text)
        while self._size > _MOST_KEPT and len(self._kept) > 1:
            self._size -= sys.getsizeof(self._kept.popitem(last=False)[1].text)

    def get(self, file: str, version: str | None) -> Given | None:
        return self._kept.get((file, version or ""))


@dataclass
class Saved:
    state: Literal["done", "clash", "base_needed"]
    version: str = ""
    text: str = ""
    # What stood there before, and whether somebody else had written since.
    before: str = ""
    theirs: str = ""
    was_changed: bool = False
    places: list[dict[str, list[int]]] = field(default_factory=list)
    stamp: disk.Stamp | None = None


def bring_in(spot: Spot, mine: str, common: str | None, based_on: str | None, *, is_secret: bool) -> Saved:
    found = disk.read(spot, MOST_TO_CHANGE)
    if found.data is None:
        raise Refused(413, words.FILE_TOO_LARGE)
    if not found.can_write:
        raise Refused(403, words.FILE_NOT_ALLOWED)
    version = before = version_of(found.data, is_secret=is_secret)
    try:
        theirs, shape = texts.read(found.data)
    except texts.NotText as exc:
        raise Refused(400, words.NOT_A_TEXT) from exc
    if common is None:
        if version != based_on:
            return Saved("base_needed")
        common = theirs
    merged = merge(common.split("\n"), mine.split("\n"), theirs.split("\n"))
    if merged.clashes:
        return Saved("clash", version, theirs, before, places=[clash.told() for clash in merged.clashes])
    text = "\n".join(merged.lines)
    stamp = found.stamp
    if text != theirs:
        data = in_bytes(text, shape, theirs)
        stamp = disk.replace(spot, data, found)
        version = version_of(data, is_secret=is_secret)
    return Saved("done", version, text, before, theirs, theirs != common, stamp=stamp)


def in_bytes(text: str, shape: texts.Shape, before: str) -> bytes:
    """Only bytes that say the same as the text when they are read again."""
    try:
        data = texts.write(text, shape, before)
        if texts.read(data)[0] != text:
            raise Refused(400, words.NOT_A_TEXT)
    except (UnicodeError, texts.NotText) as exc:
        raise Refused(400, words.NOT_A_TEXT) from exc
    if len(data) > MOST_TO_CHANGE:
        raise Refused(413, words.FILE_TOO_LARGE)
    return data
