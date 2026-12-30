"""Finds files by a few letters of their names, words in all files, and what lies in a folder."""

from __future__ import annotations

import asyncio
import os
import stat
import sys
import time
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import words
from ..git_run import ask, end, run, start
from ..git_work import TOOL_FOLDERS
from ..work_keeper import WorkKeeper
from . import disk
from . import text as texts
from .hiding import looks_secret
from .pages import Files, Place, kind_of
from .spots import Refused, find, refused, true_folder
from .where import listed, walk

# A list that is older than this is still used, and a new one is made behind it.
_FRESH = 2.0
_MOST_LISTED = 200_000
_MOST_ENTRIES = 5_000
_WORDS_LIMIT = 15.0
_LONGEST_LINE, _BEFORE = 400, 100


@dataclass
class _Listing:
    paths: list[str] = field(default_factory=list)
    # The same in small letters, with the same places in them.
    small: list[str] = field(default_factory=list)
    changed: dict[str, str] = field(default_factory=dict)
    at: float = 0.0
    under_way: asyncio.Task[None] | None = None


class Finder:
    def __init__(self, files: Files, keeper: WorkKeeper) -> None:
        self._files, self._keeper = files, keeper
        self._listings: dict[str, _Listing] = {}

    async def close(self) -> None:
        """A directory can still be refreshing after its page has closed."""
        tasks = [listing.under_way for listing in self._listings.values() if listing.under_way is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._listings.clear()

    def look_again(self) -> None:
        """A file was made, renamed or deleted from here, and the next list has to know."""
        for listing in self._listings.values():
            listing.at = 0.0

    async def names(self, place: Place, query: str, limit: int) -> dict[str, Any]:
        root = await asyncio.to_thread(project_folder, place)
        listing = await self._listing(place, root)
        opened = self._files.opened.get(root, {})
        found, more = await asyncio.to_thread(_match, root, listing, opened, query, limit)
        files = [
            {"path": path, "at": at, "is_changed": path in listing.changed, "kind": kind_of(path)} for path, at in found
        ]
        return {"files": files, "more": more}

    async def _listing(self, place: Place, root: str) -> _Listing:
        # A session looks at its changes from another commit than the project does.
        key = "\n".join((root, *place.told.values()))
        listing = self._listings.setdefault(key, _Listing())
        if listing.under_way is None and time.monotonic() - listing.at > _FRESH:
            listing.under_way = asyncio.create_task(self._list(place, root, listing))
        if not listing.at and listing.under_way is not None:
            await asyncio.shield(listing.under_way)
        return listing

    async def _list(self, place: Place, root: str, listing: _Listing) -> None:
        try:
            tracked, new, gone, ignored = await asyncio.gather(
                listed(root, "--cached"),
                listed(root, "--others", "--exclude-standard"),
                listed(root, "--deleted"),
                listed(root, "--others", "--ignored", "--exclude-standard", "--directory"),
            )
            if tracked is None or new is None:
                paths = await asyncio.to_thread(walk, root)
                changed: dict[str, str] = {}
            else:
                # One looks for a file with keys more often than for others, and Git hides just that one.
                keys = [path for path in ignored or [] if not path.endswith("/") and looks_secret(path)]
                paths = list(dict.fromkeys([*tracked, *new, *keys]))
                changed = await self._changes(place, root) | dict.fromkeys(new, "new")
                if gone:
                    left = set(gone)
                    paths = [path for path in paths if path not in left]
                    changed = {path: state for path, state in changed.items() if path not in left}
            listing.paths = [unicodedata.normalize("NFC", path) for path in paths[:_MOST_LISTED]]
            listing.small = [_small(path) for path in listing.paths]
            listing.changed = changed
            listing.at = time.monotonic()
        finally:
            listing.under_way = None

    async def _changes(self, place: Place, folder: str) -> dict[str, str]:
        """What is different from the commit the session began with, or from the last one."""
        how = ("--name-status", "-z", "--no-renames", "--relative")
        parts = (await ask(folder, "diff", *how, self._files.began_at(place), "--", ".") or "").split("\0")
        pairs = zip(parts[::2], parts[1::2], strict=False)
        return {path: "new" if state == "A" else "changed" for state, path in pairs}

    async def words(
        self, place: Place, query: str, *, is_case: bool, is_regex: bool, is_whole: bool, limit: int
    ) -> dict[str, Any]:
        """With what Git has for it, which is on every Mac that has Git. Files with keys are never looked into."""
        root = await asyncio.to_thread(project_folder, place)
        if not query or "\n" in query or "\0" in query:
            return {"places": [], "more": False}
        has_git = await ask(root, "rev-parse", "--git-dir") is not None
        command = ["git", "grep", "-n", "--column", "-o", "-z", "-I", "--no-color"]
        command += ["--untracked"] if has_git else ["--no-index", "--exclude-standard"]
        command += ["-E" if is_regex else "-F", *([] if is_case else ["-i"]), *(["-w"] if is_whole else [])]
        command += ["-e", query, "--", "."]
        command += [f":(exclude,glob)**/{name}/**" for name in sorted(TOOL_FOLDERS)] if not has_git else []
        # The largest part of those with keys. What is left of them is taken out of the answer.
        command += [f":(exclude,icase,glob)**/{name}" for name in (".env", ".env.*", "*.env", ".envrc")]
        process = await start(command, root)
        assert process.stdout is not None
        found: list[tuple[str, int, int, bytes]] = []
        seen: set[tuple[str, int]] = set()
        more = False
        try:
            async with asyncio.timeout(_WORDS_LIMIT):
                while line := await _next(process.stdout):
                    path, number, column, match = line
                    if (path, number) in seen or looks_secret(path):
                        continue
                    if len(found) == limit:
                        more = True
                        break
                    seen.add((path, number))
                    found.append((path, number, column, match))
                if not more and await process.wait() > 1:
                    raise Refused(400, words.BAD_PATTERN)
        except TimeoutError:
            more = True
        finally:
            if process.returncode is None:
                await end(process)
        return {"places": await asyncio.to_thread(_with_lines, root, found), "more": more}

    async def folder(self, place: Place, path: str) -> dict[str, Any]:
        await asyncio.to_thread(project_folder, place)

        def look() -> tuple[str, str, list[tuple[str, bool, os.stat_result | None]]]:
            spot = find(place.folder, path)
            if not os.path.isdir(spot.full):
                raise Refused(404, words.NO_SUCH_FOLDER)
            try:
                with os.scandir(spot.full) as found:
                    there = [(entry.name, entry.is_dir(), _about(entry)) for entry in found if entry.name not in (".git", ".DS_Store")]
            except OSError as exc:
                raise refused(exc) from exc
            there.sort(key=lambda entry: (not entry[1], unicodedata.normalize("NFC", entry[0]).casefold()))
            return spot.full, spot.path, there[:_MOST_ENTRIES]

        full, inside, there = await asyncio.to_thread(look)
        (_, ignored, _), changed, new = await asyncio.gather(
            run(["git", "check-ignore", "-z", "--stdin"], full, given="".join(f"./{name}\0" for name, _, _ in there)),
            self._changes(place, full),
            listed(full, "--others", "--exclude-standard"),
        )
        hidden = {name.removeprefix("./") for name in ignored.split("\0")}
        state: dict[str, str] = {}
        for name, how in [*changed.items(), *((name, "new") for name in new or [])]:
            first, _, rest = name.partition("/")
            state[first] = "changed" if rest else how
        entries = [
            {
                "name": name,
                "path": f"{inside}/{name}" if inside else name,
                "is_folder": is_folder,
                "is_ignored": name in hidden,
                "state": state.get(name) or state.get(unicodedata.normalize("NFC", name)),
                "size": about.st_size if about and stat.S_ISREG(about.st_mode) else None,
                "changed_at": about.st_mtime if about else None,
            }
            for name, is_folder, about in there
        ]
        return {"entries": entries}


def _about(entry: os.DirEntry[str]) -> os.stat_result | None:
    """Of the entry itself. What a link leads to may be anywhere, also on a drive that does not answer."""
    try:
        return entry.stat(follow_symlinks=False)
    except OSError:
        return None


def project_folder(place: Place) -> str:
    """Nobody looks through all of a home folder, also not when a session works in it."""
    root = true_folder(place.folder)
    if place.is_alone or (os.path.realpath(Path.home()) + os.sep).startswith(root.rstrip(os.sep) + os.sep):
        raise Refused(403, words.NO_KNOWN_PROJECT)
    return root


def _small(name: str) -> str:
    small = name.lower()
    return small if len(small) == len(name) else name


def _match(
    root: str, listing: _Listing, opened: dict[str, float], query: str, limit: int
) -> tuple[list[tuple[str, list[int]]], bool]:
    wanted = _small(unicodedata.normalize("NFC", query)).split()
    if not wanted:
        return _newest(root, listing, opened, limit)
    ranked: list[tuple[Any, ...]] = []
    for path, small in zip(listing.paths, listing.small, strict=True):
        rank = 0
        for word in wanted:
            name = small.rfind("/") + 1
            at = small.find(word, name)
            if at >= 0:
                # At its start, at the start of a word in it, or somewhere in the name.
                rank += 0 if at == name else 1 if not small[at - 1].isalnum() else 2
            elif word in small:
                rank += 3
            elif _letters(small, word, name):
                rank += 5
            elif _letters(small, word, 0):
                rank += 7
            else:
                break
        else:
            ranked.append((rank, path not in opened, path not in listing.changed, len(path), path, small))
    ranked.sort()
    return [(path, _places(path, small, wanted)) for *_, path, small in ranked[:limit]], len(ranked) > limit


def _letters(small: str, word: str, start: int) -> list[int]:
    """Where the letters of a word stand one after the other, with others in between."""
    found = []
    at = start - 1
    for letter in word:
        at = small.find(letter, at + 1)
        if at < 0:
            return []
        found.append(at)
    return found


def _places(path: str, small: str, wanted: Iterable[str]) -> list[int]:
    found: set[int] = set()
    name = small.rfind("/") + 1
    for word in wanted:
        at = small.find(word, name)
        at = at if at >= 0 else small.find(word)
        found |= set(range(at, at + len(word)) if at >= 0 else _letters(small, word, name) or _letters(small, word, 0))
    return [texts.units(path[:at]) for at in sorted(found)]


def _newest(
    root: str, listing: _Listing, opened: dict[str, float], limit: int
) -> tuple[list[tuple[str, list[int]]], bool]:
    times = dict(opened)
    for path in listing.changed:
        try:
            times[path] = max(times.get(path, 0), os.stat(os.path.join(root, path)).st_mtime)
        except OSError:
            continue
    found = [path for path in sorted(times, key=lambda path: -times[path]) if os.path.isfile(os.path.join(root, path))]
    return [(path, []) for path in found[:limit]], len(found) > limit


async def _next(out: asyncio.StreamReader) -> tuple[str, int, int, bytes] | None:
    """One line of what Git has found: the name, the number of the line, where in it, and what."""
    try:
        path = (await out.readuntil(b"\0"))[:-1].decode("utf-8", "replace")
        number, column = int((await out.readuntil(b"\0"))[:-1]), int((await out.readuntil(b"\0"))[:-1])
        match = (await out.readuntil(b"\n"))[:-1]
    except (asyncio.IncompleteReadError, ValueError):
        return None
    except asyncio.LimitOverrunError:
        # A match that is longer than any line that a person reads.
        return None
    return path, number, column, match


def _with_lines(root: str, found: list[tuple[str, int, int, bytes]]) -> list[dict[str, Any]]:
    lines: dict[str, list[bytes]] = {}
    places: list[dict[str, Any]] = []
    for path, number, column, match in found:
        if path not in lines:
            try:
                # A name can have become a link since Git saw it.
                spot = find(root, path)
                data = None if looks_secret(spot.path) else disk.read(spot, sys.maxsize).data
                lines[path] = data.split(b"\n") if data is not None else []
            except (OSError, Refused):
                lines[path] = []
        if number > len(lines[path]):
            continue
        line = lines[path][number - 1]
        before, hit = (part.decode("utf-8", "replace") for part in (line[: column - 1], match))
        text = line.decode("utf-8", "replace").rstrip("\r")
        # In a very long line only what stands around it.
        cut = max(0, len(before) - _BEFORE) if len(text) > _LONGEST_LINE else 0
        text, before = text[cut : cut + _LONGEST_LINE], before[cut:]
        at = [texts.units(before), texts.units(hit[: len(text) - len(before)])]
        places.append({"path": path, "line": number, "text": text, "at": at})
    return places
