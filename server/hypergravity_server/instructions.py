"""What a project asks of everybody who works on it, for a model on this Mac.

Codex, Claude Code and Antigravity read these files on their own. A model can't, so it is told: every
file on the way from the home folder down to the folder of the session. The nearest one counts most,
so it gets its room first. Those further down are told with the first file that is read there.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import platform
from .conversation import as_told
from .files import spots
from .files import text as texts
from .files.hiding import looks_secret
from .models import Instructions
from .platform import at

# Of each folder only the first that is there. The others say the same to another agent.
_NAMES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
RULE_NAMES = ("AGENTS.md", "CLAUDE.md")
# In letters, about 6,000 tokens. Of a short conversation it may take only a sixth.
MOST = 24_000
MOST_BELOW = 8_000
_SHARE = 6
# A piece that is shorter than this helps nobody.
_LEAST = 400
_LARGEST_FILE = 256 * 1024
_MAX_RULE_FILE = 2 * 1024 * 1024
_MOST_IMPORTS = 12

_CODE = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`", re.DOTALL)
# What nobody sees who looks at the finished page. Nothing hidden there may give orders. In an example
# of code it can be seen, so there it stays.
_COMMENT = re.compile(rf"({_CODE.pattern})|<!--.*?(?:-->|\Z)", re.DOTALL)
# "@docs/rules.md" in the files of Claude Code and Gemini takes in another file.
_IMPORT = re.compile(r"(?<![\w.@/])@((?:~/|/)?[\w.-]+(?:/[\w.-]+)*)")

_MEANS = (
    "What this project asks of everybody who works on it. Where two of them disagree, the later one "
    "counts. What the user says counts more than all of them."
)
_MEANS_BELOW = "The folder of this file has instructions of its own. They count more than those above it."


@dataclass(frozen=True)
class _File:
    # As the model is told. The same in each copy of a project.
    name: str
    lines: list[str]
    # Where the model can read the rest of it with its own tools.
    path: str | None

    def cut_to(self, room: int) -> str:
        """As much of it as there is room for, in whole lines."""
        text = _tidy(self.lines)
        if len(text) <= room:
            return text
        size, count = 0, 0
        for line in self.lines:
            size += len(line) + 1
            if size > room - 120:
                break
            count += 1
        if size < _LEAST or not count:
            return ""
        rest = f"Read {self.path} from line {count + 1} for the rest." if self.path else "The rest was left out."
        return f"{_tidy(self.lines[:count])}\n[{rest}]"


def of_project(folder: str, original: str | None = None, *, room: int) -> Instructions:
    """For a session in this folder. `original` is the repository when the folder is a copy of it, and
    `room` the length of the conversation in tokens."""
    here, home = Path(folder).resolve(), Path.home().resolve()
    top = _top_of(here)
    # A copy lies somewhere else, but it belongs where the original is. All copies get the same words
    # then, and a model that has read them once knows them in each.
    place = _top_of(Path(original).resolve()) if original else top
    above = _Place(home, here, "~/")
    groups = [above.files_of(p) for p in reversed(place.parents) if p.is_relative_to(home)]
    groups += [_Place(top, here).files_of(p) for p in _way(top, here)]
    return _written(_MEANS, groups, min(MOST, room * 4 // _SHARE))


def below(folder: str, path: str, is_told: Callable[[str], bool]) -> str:
    """What the folders between that of the session and this file ask for, if the model does not know
    it yet. It goes with the result of the step that touched the file."""
    here = Path(folder).resolve()
    file = Path(os.path.normpath(here / path))
    if not file.is_relative_to(here) or file.parent == here:
        return ""
    place = _Place(_top_of(here), here)
    groups = [place.files_of(p) for p in _way(here, file.parent)[1:]]
    # Whoever reads the file itself has it already.
    new = [files for files in groups if files and files[0].name != place.name(file) and not is_told(heading(files[0].name))]
    told = _written(_MEANS_BELOW, new, MOST_BELOW)
    return as_told(told) if told.files else ""


def heading(name: str) -> str:
    return f"\n# {name}\n"


def rule_lines(
    folder: str,
    *,
    names: tuple[str, ...] = RULE_NAMES,
    max_bytes: int = _MAX_RULE_FILE,
) -> list[str]:
    """Non-empty lines from top-level instruction files, skipping symlinks, binary, and secret paths."""
    lines: list[str] = []
    for name in names:
        try:
            spot = spots.find(folder, name, follows=False)
            if not spot.path or looks_secret(spot.path):
                continue
            with spots.held(spot) as opened:
                info = platform.dir_stat(opened, spot.name, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
                    continue
                fd = platform.dir_open(
                    opened,
                    spot.name,
                    os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW | platform.O_BINARY,
                )
                try:
                    data = _read_all(fd, max_bytes)
                finally:
                    os.close(fd)
        except (spots.Refused, OSError):
            continue
        if len(data) > max_bytes:
            continue
        try:
            text, _ = texts.read(data)
        except texts.NotText:
            continue
        text = _COMMENT.sub(lambda found: found[1] or "\n" * found[0].count("\n"), text)
        lines.extend(line.strip() for line in text.split("\n") if line.strip())
    return lines


def _read_all(fd: int, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    remaining = max_bytes + 1
    while remaining > 0:
        chunk = os.read(fd, min(remaining, 1 << 20))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _written(means: str, groups: list[list[_File]], room: int) -> Instructions:
    """The nearest folder comes last, because it counts most. It is also the first to get room."""
    room -= len(means)
    kept: list[tuple[str, str]] = []
    for files in reversed(groups):
        parts = []
        for file in files:
            text = file.cut_to(room - len(file.name) - 8) if room > _LEAST else ""
            if text:
                parts.append((file.name, text))
                room -= len(text) + len(file.name) + 8
        kept[:0] = parts
    if not kept:
        return Instructions()
    text = means + "\n" + "\n".join(f"{heading(name)}{text}" for name, text in kept)
    return Instructions(files=[name for name, _ in kept], text=text)


def _top_of(folder: Path) -> Path:
    """The folder of the project: where its Git is, or the folder itself."""
    return next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder)


def _way(top: Path, folder: Path) -> list[Path]:
    """All folders from the first to the second, both of them included."""
    return [top, *(p for p in reversed(folder.parents) if p.is_relative_to(top) and p != top), *([folder] if folder != top else [])]


@dataclass(frozen=True)
class _Place:
    """The home folder or a project. Nothing outside of it is read."""

    top: Path
    # The folder of the session, which the tools of the model start from.
    here: Path
    mark: str = ""

    def name(self, file: Path) -> str:
        return f"{self.mark}{file.relative_to(self.top).as_posix()}"

    def files_of(self, folder: Path) -> list[_File]:
        for name in _NAMES:
            lines = _lines_of(folder / name, self.top)
            if lines is not None:
                first = self._file(folder / name, lines)
                return [first] if name == _NAMES[0] else [first, *self._imports(folder / name, lines)]
        return []

    def _file(self, file: Path, lines: list[str]) -> _File:
        inside = not self.mark and file.is_relative_to(self.here)
        return _File(self.name(file), lines, file.relative_to(self.here).as_posix() if inside else None)

    def _imports(self, file: Path, lines: list[str]) -> Iterator[_File]:
        """Files that this one takes in, and those that they take in."""
        seen, waiting = {file.resolve()}, [(file, lines)]
        while waiting:
            by, said = waiting.pop(0)
            for found in _IMPORT.finditer(_CODE.sub("", "\n".join(said))):
                other = Path(os.path.normpath(by.parent / Path(found.group(1).rstrip(".")).expanduser()))
                if not other.is_relative_to(self.top) or other.resolve() in seen or len(seen) > _MOST_IMPORTS:
                    continue
                seen.add(other.resolve())
                text = _lines_of(other, self.top)
                if text is not None:
                    waiting.append((other, text))
                    yield self._file(other, text)


def _lines_of(file: Path, limit: Path) -> list[str] | None:
    """Its lines, with the numbers they have in the file. Nothing when it is empty or no text, or when
    it is a link that leads out: a project from the internet must not name files of this Mac."""
    try:
        real = file.resolve(strict=True)
        if not real.is_relative_to(limit) or not real.is_file() or looks_secret(str(file)) or looks_secret(str(real)):
            return None
        with real.open("rb") as opened:
            data = opened.read(_LARGEST_FILE)
    except OSError:
        return None
    if b"\0" in data:
        return None
    text = data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    text = _COMMENT.sub(lambda found: found[1] or "\n" * found[0].count("\n"), text)
    return text.split("\n") if text.strip() else None


def _tidy(lines: list[str]) -> str:
    return re.sub(r"\n[ \t]*(?:\n[ \t]*)+\n", "\n\n", "\n".join(line.rstrip() for line in lines)).strip()
