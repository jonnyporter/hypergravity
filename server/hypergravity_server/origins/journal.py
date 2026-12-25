"""An append-only record of the two sides of each file change."""

from __future__ import annotations

import json
import sqlite3
import struct
import time
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path

from .lines import Keys, Origin, Page, changed, differences, update

_RANGE = struct.Struct(">III")


def _pack(old: Keys, new: Keys) -> bytes:
    data = bytearray()
    for i, j, start, end in differences(old, new):
        data.extend(_RANGE.pack(i, j, end - start))
        for value in new[start:end]:
            data.append(len(value))
            data.extend(value)
    return zlib.compress(data) if data else b""


def _apply(old: Keys, patch: bytes) -> Keys:
    if not patch:
        return old
    data = zlib.decompress(patch)
    result: list[bytes] = []
    pos = last = 0
    while pos < len(data):
        start, last_edit, count = _RANGE.unpack_from(data, pos)
        pos += _RANGE.size
        result.extend(old[last:start])
        last = last_edit
        for _ in range(count):
            size = data[pos]
            pos += 1
            result.append(data[pos:pos + size])
            pos += size
    result.extend(old[last:])
    return tuple(result)


@dataclass(slots=True)
class Note:
    path: str
    before: Keys
    after: Keys
    origin: Origin


class Journal:
    def __init__(self, path: Path) -> None:
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            PRAGMA page_size = 1024;
            CREATE TABLE IF NOT EXISTS steps (
                id INTEGER PRIMARY KEY, session TEXT, message TEXT, step TEXT, worker TEXT,
                at INTEGER, path TEXT, before BLOB, after BLOB, landed TEXT, checks TEXT
            );
            CREATE TABLE IF NOT EXISTS moves (old TEXT PRIMARY KEY, new TEXT) WITHOUT ROWID;
        """)
        self.latest: dict[str, Keys] = {}
        for name, before, after in self.db.execute("SELECT path, before, after FROM steps ORDER BY id"):
            self.latest[name] = _apply(_apply(self.latest.get(name, ()), before), after)

    def write(self, session: str, message: str, step: str, worker: str, path: str, before: Keys, after: Keys) -> None:
        previous = self.latest.get(path, ())
        with self.db:
            self.db.execute(
                "INSERT INTO steps VALUES(NULL, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
                (session, message, step, worker, int(time.time()), path, _pack(previous, before), _pack(before, after)),
            )
        self.latest[path] = after

    def land(self, session: str, commit: str, checks: object) -> None:
        with self.db:
            self.db.execute(
                "UPDATE steps SET landed=?, checks=? WHERE session=? AND landed IS NULL",
                (commit, json.dumps(checks, separators=(",", ":")), session),
            )

    def follow(self, old: str, new: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO moves VALUES (?, ?)", (old, new))

    def notes(self) -> Iterator[Note]:
        moves = dict(self.db.execute("SELECT old, new FROM moves"))
        latest: dict[str, Keys] = {}
        for row in self.db.execute("SELECT * FROM steps ORDER BY id"):
            _, session, message, step, worker, at, path, start, finish, commit, checks = row
            seen: set[str] = set()
            while commit in moves and commit not in seen:
                seen.add(commit)
                commit = moves[commit]
            date = datetime.fromtimestamp(at, UTC).isoformat()
            origin = Origin("step", message, worker, date, commit, json.loads(checks) if checks else None, session, step)
            before = _apply(latest.get(path, ()), start)
            after = latest[path] = _apply(before, finish)
            yield Note(path, before, after, origin)


_HAND = Origin("hand", None, "person", None)


def replay(files: dict[str, Page], notes: list[Note]) -> None:
    for _, group in groupby(notes, lambda n: (n.origin.session, n.origin.step)):
        batch = list(group)
        for note in batch:
            page = files.get(note.path)
            if page is None:
                files[note.path] = Page(note.before, ((),) * len(note.before))
            elif page.keys != note.before:
                files[note.path] = changed(page, note.before, _HAND)
        update(files, {note.path: note.after for note in batch}, batch[0].origin)
