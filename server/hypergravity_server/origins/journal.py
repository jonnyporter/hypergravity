"""What was written down while work was done, in one private file for each project.

It holds what people asked for, who did it and where. Of the code it holds a number of five bytes for each
line that was written. Nobody can read the line from that, but somebody who has this file could check a guess.
So nothing is written down about files that are there to hold secrets, and a request in which there may be a key
or a password is not written down either.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha1
from pathlib import Path
from typing import Any

from .lines import Content

STEP, HAND, FOUND = 0, 1, 2
_LONGEST = 2000
_KEPT_TREES = 12

# A name for something secret, and then what it is.
_NAMED = re.compile(
    r"(?i)(pass(?:word|phrase|wd|code|wort)?|pwd|kennwort|secret|token|api[ _-]?key|(?:access|private|secret|auth)[ _-]?key"
    r"|\bpin\b|\bkey\b|credentials?|login|bearer|authorization)\w*[\"'`]?\s*(=+>?|:+=?|->|\b(?:is|was|ist|lautet|to|as)\b|\s)\s*"
    r"[\"'`(\[<]*([^\s\"'`)\]>,;]{4,})"
)
_KNOWN = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY|\b(sk|pk|rk|whsec)[-_][\w-]{16,}|\bgh[a-z]_\w{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{16,}"
    r"|\b(AKIA|ASIA)[0-9A-Z]{16}\b|\bAIza[\w-]{30,}|\bxox[a-z]-[\w-]{10,}|\bnpm_\w{30,}|\beyJ[\w-]{10,}\.[\w-]{10,}"
    r"|\bSG\.[\w-]{16,}\.|hooks\.slack\.com/services/\w|[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@"
)
_WORDLIKE = re.compile(r"[\w+/=.~-]{20,}")
_COMMIT = re.compile(r"(?i)(commit|revert|cherry|sha|rev|hash)\W{0,12}(\w+\W{1,3})?$")
# Files that are there to hold secrets. Nothing at all is written down about them.
_SECRET_FILE = re.compile(r"(?i)(^|/)(\.env[^/]*|\.netrc|\.npmrc|\.pypirc|id_(rsa|dsa|ecdsa|ed25519)|[^/]*credentials?[^/.]*(\.json)?|"
                          r"[^/]*secrets?\.[^/]*|[^/]*\.(pem|key|p8|p12|pfx|keystore|jks|mobileprovision))$")  # fmt: skip
_UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def is_secret_file(path: str) -> bool:
    return bool(_SECRET_FILE.search(path)) and not path.endswith((".example", ".sample", ".template"))


def may_hold_secret(text: str) -> bool:
    """Rather too often than once too rarely: without its text a request still has its day and its worker."""
    if _KNOWN.search(text):
        return True
    for found in _NAMED.finditer(text):
        sign, value = found[2], found[3].rstrip(".!?:")
        looks_odd = bool(re.search(r"\d", value)) or bool(re.search(r"[^\w./()-]|_.*_|[a-z][A-Z]", value))
        if looks_odd or (sign.strip(" \t") and not sign.isalpha() and len(value) > 5 and "(" not in value):
            return True
        if sign.lower() in ("is", "was", "ist", "lautet") and re.search(r"(?i)pass|pwd|kennwort|\bpin", found[1]):
            if not re.match(r"(?i)(not|no|in|on|too|set|the|a|an|now|only|always|never|still|also|wrong|empty|missing|required|optional|sent|"
                            r"shown|hidden|saved|stored|checked|asked|needed|used|valid|invalid|correct|expired|visible|there)\b|\w+(ed|ing)$", value):  # fmt: skip
                return True
    for found in _WORDLIKE.finditer(text):
        word = found[0]
        if _UUID.fullmatch(word) or word.count("/") > 1 and "." in word:
            continue
        kinds = sum(bool(re.search(kind, word)) for kind in ("[a-z]", "[A-Z]", r"\d"))
        if re.fullmatch(r"[0-9a-fA-F]{32,}", word):
            if not _COMMIT.search(text[max(0, found.start() - 60) : found.start()]):
                return True
        elif kinds == 3 and len(set(word)) >= 12 and len(re.findall(r"\d", word)) >= 2 and not re.search(r"[A-Za-z]{12}", word):
            return True
    return False


def blob_id(content: Content) -> bytes:
    """The beginning of the name that Git gives a file with this content."""
    if content is None:
        return b""
    raw = content.encode(errors="surrogateescape") if isinstance(content, str) else content
    return sha1(b"blob %d\0" % len(raw) + raw).digest()[:8]


def short(oid: str) -> bytes:
    return bytes.fromhex(oid[:16])


@dataclass(slots=True)
class Patch:
    """What an edit did: for each hunk the place, how many lines went, and for each line that came 0 if it is
    new, else twice the old line it was before, and one more if it says something else now."""

    before: int
    hunks: list[tuple[int, int, list[int]]]
    keys: list[int]
    # A block that stood elsewhere before: line, length, the edit that took it away there, and its line there.
    away: list[tuple[int, int, int, int]]

    def pack(self) -> bytes:
        numbers = [self.before, len(self.hunks)]
        last = 0
        for start, went, links in self.hunks:
            numbers += [start - last, went, len(links), *links]
            last = start
        for block in self.away:
            numbers += block
        data = bytearray()
        for number in [len(numbers), *numbers]:
            while number > 127:
                data.append(number & 127 | 128)
                number >>= 7
            data.append(number)
        return bytes(data) + b"".join(value.to_bytes(5) for value in self.keys)

    @classmethod
    def unpack(cls, data: bytes) -> Patch:
        at = 0

        def number() -> int:
            nonlocal at
            value = shift = 0
            while True:
                byte = data[at]
                at += 1
                value |= (byte & 127) << shift
                shift += 7
                if byte < 128:
                    return value

        numbers = [number() for _ in range(number())]
        before, count, *rest = numbers
        parts, start = [], 0
        for _ in range(count):
            start += rest[0]
            parts.append((start, rest[1], rest[3 : 3 + rest[2]]))
            rest = rest[3 + rest[2] :]
        away = [(rest[i], rest[i + 1], rest[i + 2], rest[i + 3]) for i in range(0, len(rest), 4)]
        return cls(before, parts, [int.from_bytes(data[i : i + 5]) for i in range(at, len(data), 5)], away)


@dataclass(slots=True)
class Edit:
    id: int
    kind: int
    path: str
    session: str
    at: int
    before: bytes
    after: bytes
    # The commit in which the work of its session arrived.
    landed: str | None


class Journal:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=20)
        self.db.executescript("""
            PRAGMA auto_vacuum = FULL;
            PRAGMA secure_delete = ON;
            CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, session TEXT, text TEXT, is_held_back INTEGER);
            CREATE TABLE IF NOT EXISTS steps (
                id INTEGER PRIMARY KEY, request INTEGER, name TEXT, worker TEXT, at INTEGER, landing INTEGER
            );
            CREATE TABLE IF NOT EXISTS edits (
                id INTEGER PRIMARY KEY, step INTEGER, kind INTEGER, path TEXT, before BLOB, after BLOB, patch BLOB
            );
            CREATE TABLE IF NOT EXISTS landings (id INTEGER PRIMARY KEY, at INTEGER, commit_id TEXT, checks TEXT);
            CREATE TABLE IF NOT EXISTS pages (id INTEGER PRIMARY KEY, data BLOB);
            CREATE TABLE IF NOT EXISTS trees (commit_id TEXT PRIMARY KEY, at INTEGER, data BLOB) WITHOUT ROWID;
        """)
        self._requests: dict[tuple[str, str], int] = {}
        self._steps: dict[tuple[int, str, str], int] = {}

    # Writing down

    def step(self, session: str, message: str, name: str, worker: str) -> int:
        with self.db:
            request = self._requests.get((session, message))
            if request is None:
                # A key can begin in the part that is kept and end after it.
                is_held_back = may_hold_secret(message[: _LONGEST + 300])
                text = None if is_held_back else message[:_LONGEST]
                known = self.db.execute("SELECT id FROM requests WHERE session=? AND text=?", (session, text)).fetchone()
                request = known[0] if known else self.db.execute(
                    "INSERT INTO requests VALUES (NULL, ?, ?, ?)", (session, text, is_held_back)).lastrowid  # fmt: skip
                assert request is not None
                self._requests[session, message] = request
            name = "" if may_hold_secret(name[:_LONGEST]) else name[:200]
            step = self._steps.get((request, name, worker))
            if step is None:
                step = self.db.execute(
                    "INSERT INTO steps VALUES (NULL, ?, ?, ?, ?, NULL)", (request, name, worker, int(time.time()))).lastrowid  # fmt: skip
                assert step is not None
                self._steps[request, name, worker] = step
        return step

    def edit(self, step: int, kind: int, path: str, before: bytes, after: bytes, patch: bytes) -> int:
        with self.db:
            row = self.db.execute("INSERT INTO edits VALUES (NULL, ?, ?, ?, ?, ?, ?)", (step, kind, path, before, after, patch))
        assert row.lastrowid is not None
        return row.lastrowid

    def land(self, session: str, commit: str, checks: object) -> None:
        self._steps.clear()
        told = json.dumps(checks, separators=(",", ":"), ensure_ascii=False)
        if len(told) > _LONGEST or may_hold_secret(told):
            told = "null"
        with self.db:
            mine = "landing IS NULL AND request IN (SELECT id FROM requests WHERE session=?)"
            began = self.db.execute(f"SELECT min(at) FROM steps WHERE {mine}", (session,)).fetchone()[0]
            if began is None:
                return
            landing = self.db.execute("INSERT INTO landings VALUES (NULL, ?, ?, ?)", (int(time.time()), commit, told)).lastrowid
            self.db.execute(f"UPDATE steps SET landing=? WHERE {mine}", (landing, session))
            # A commit that was read before this was known is read again.
            self.db.execute("DELETE FROM trees WHERE at >= ?", (began,))

    def follow(self, old: str, new: str) -> None:
        with self.db:
            began = self.db.execute("SELECT min(at) FROM landings WHERE commit_id=?", (old,)).fetchone()[0]
            if began is not None:
                self.db.execute("UPDATE landings SET commit_id=? WHERE commit_id=?", (new, old))
                self.db.execute("DELETE FROM trees WHERE at >= ?", (began,))

    def forget(self, session: str) -> None:
        self._requests.clear()
        with self.db:
            self.db.execute("UPDATE requests SET text=NULL WHERE session=?", (session,))

    # Reading

    def edits(self) -> list[Edit]:
        rows = self.db.execute("""
            SELECT edits.id, kind, path, session, steps.at, before, after, commit_id FROM edits
            JOIN steps ON steps.id = step JOIN requests ON requests.id = request
            LEFT JOIN landings ON landings.id = landing ORDER BY edits.id
        """)
        return [Edit(*row) for row in rows]

    def patch(self, edit: int) -> Patch:
        return Patch.unpack(self.db.execute("SELECT patch FROM edits WHERE id=?", (edit,)).fetchone()[0])

    def correct(self, edit: int, patch: Patch) -> None:
        with self.db:
            self.db.execute("UPDATE edits SET patch=? WHERE id=?", (patch.pack(), edit))

    def knows(self, path: str, state: bytes) -> bool:
        return self.db.execute("SELECT 1 FROM edits WHERE path=? AND after=? LIMIT 1", (path, state)).fetchone() is not None

    def last_state(self, session: str, path: str) -> bytes | None:
        row = self.db.execute("""
            SELECT after FROM edits JOIN steps ON steps.id = step JOIN requests ON requests.id = request
            WHERE path = ? AND session = ? ORDER BY edits.id DESC LIMIT 1
        """, (path, session)).fetchone()  # fmt: skip
        return row[0] if row else None

    def reason(self, edit: int) -> tuple[Any, ...]:
        """Kind, session, text, whether it is held back, step, worker, time, commit, checks."""
        return self.db.execute("""
            SELECT kind, session, text, is_held_back, name, worker, steps.at, commit_id, checks FROM edits
            JOIN steps ON steps.id = step JOIN requests ON requests.id = request
            LEFT JOIN landings ON landings.id = landing WHERE edits.id = ?
        """, (edit,)).fetchone()  # fmt: skip

    # What was read from Git

    def trees(self) -> list[str]:
        return [row[0] for row in self.db.execute("SELECT commit_id FROM trees")]

    def tree(self, commit: str) -> dict[str, int]:
        row = self.db.execute("SELECT data FROM trees WHERE commit_id=?", (commit,)).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else {}

    def page(self, id: int) -> Any:
        return json.loads(zlib.decompress(self.db.execute("SELECT data FROM pages WHERE id=?", (id,)).fetchone()[0]))

    def keep(self, commit: str, known: dict[str, int], new: dict[str, Any], began: int) -> None:
        """Keeps how a commit was read. Pages that it shares with others are kept once."""
        with self.db:
            for path, page in new.items():
                data = zlib.compress(json.dumps(page, separators=(",", ":")).encode())
                known[path] = self.db.execute("INSERT INTO pages VALUES (NULL, ?)", (data,)).lastrowid or 0
            data = zlib.compress(json.dumps(known, separators=(",", ":")).encode())
            self.db.execute("INSERT OR REPLACE INTO trees VALUES (?, ?, ?)", (commit, began, data))
            old = self.db.execute("SELECT commit_id FROM trees ORDER BY at DESC LIMIT -1 OFFSET ?", (_KEPT_TREES,)).fetchall()
            self.db.executemany("DELETE FROM trees WHERE commit_id=?", old)
            used: set[int] = set().union(*(self.tree(tip).values() for tip in self.trees()))
            gone = [(id,) for (id,) in self.db.execute("SELECT id FROM pages") if id not in used]
            self.db.executemany("DELETE FROM pages WHERE id=?", gone)


def by_path(edits: Iterable[Edit]) -> dict[str, list[Edit]]:
    found: dict[str, list[Edit]] = {}
    for edit in edits:
        found.setdefault(edit.path, []).append(edit)
    return found
