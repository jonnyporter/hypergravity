"""Which file a path means. Never one outside of its folder, and never one inside of `.git`."""

from __future__ import annotations

import errno
import fcntl
import os
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .. import words
from ..config import is_config_file

_LONGEST = 4096


class Refused(Exception):
    """It was not done, and this is why, in words for the person. Nothing was written."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


@dataclass(frozen=True)
class Spot:
    """A name in a folder, spelled as on the disk and without a link in it."""

    root: str
    path: str

    @property
    def full(self) -> str:
        return os.path.join(self.root, self.path) if self.path else self.root

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


def find(root: str, path: str, *, follows: bool = True) -> Spot:
    """A link is followed, and then what it leads to counts. When something is made, renamed or deleted, the
    last part is not followed: that is about the link itself."""
    true_root = true_folder(root)
    parts = parts_of(root, path)
    given = os.path.join(true_root, *parts)
    if follows:
        given = os.path.realpath(given)
    if given == true_root:
        return Spot(true_root, "")
    folder, name = os.path.split(given)
    _below(true_root, folder := os.path.realpath(folder))
    # As it is spelled on the disk. A Mac does not tell large letters from small ones, or the two ways to
    # write an accent.
    with _held(folder) as opened:
        inside = _below(true_root, _path_of(opened))
        name = _as_on_disk(opened, name)
    if _is_git(name):
        raise Refused(403, words.FILE_IN_GIT)
    return Spot(true_root, os.path.join(inside, name) if inside else name)


@contextmanager
def held(spot: Spot) -> Iterator[int]:
    """The folder it lies in, open. Whatever is put in the place of that folder meanwhile, for example a link
    that leads out, everything still happens in the one that was meant."""
    with _held(os.path.dirname(spot.full)) as folder:
        yield folder


def true_folder(path: str) -> str:
    try:
        folder = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except (FileNotFoundError, NotADirectoryError, ValueError) as exc:
        raise Refused(404, words.NO_SUCH_FOLDER) from exc
    except OSError as exc:
        raise refused(exc) from exc
    try:
        return _path_of(folder)
    finally:
        os.close(folder)


@contextmanager
def _held(folder: str) -> Iterator[int]:
    try:
        opened = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW_ANY)
    except OSError as exc:
        # A link that was not there a moment ago.
        raise Refused(403, words.FILE_LEADS_OUT) if exc.errno == errno.ELOOP else refused(exc) from exc
    try:
        yield opened
    finally:
        os.close(opened)


def refused(exc: OSError) -> Refused:
    match exc.errno:
        case errno.ENOENT | errno.ENOTDIR | errno.ENAMETOOLONG | errno.EILSEQ | errno.EINVAL:
            return Refused(404, words.NO_SUCH_FILE)
        case errno.EACCES | errno.EPERM | errno.EROFS | errno.ELOOP:
            return Refused(403, words.FILE_NOT_ALLOWED)
        case errno.ENODEV | errno.ENXIO | errno.EIO | errno.ESTALE:
            return Refused(503, words.DRIVE_UNAVAILABLE)
        case errno.ENOSPC | errno.EDQUOT:
            return Refused(507, words.DISK_IS_FULL)
        case errno.EEXIST | errno.ENOTEMPTY:
            return Refused(400, words.NAME_IS_TAKEN)
    return Refused(500, words.FILE_TROUBLE)


def parts_of(root: str, path: str) -> list[str]:
    if "\0" in path or len(path) > _LONGEST:
        raise Refused(404, words.NO_SUCH_FILE)
    if path.startswith("/"):
        # Agents name files in full. That is fine as long as they lie in here.
        bases = [base for base in (root, true_folder(root)) if path.startswith(base.rstrip("/") + "/")]
        if not bases:
            raise Refused(403, words.FILE_LEADS_OUT)
        path = path[len(bases[0]) :]
    parts = [part for part in path.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise Refused(403, words.FILE_LEADS_OUT)
    if any(_is_git(part) for part in parts):
        raise Refused(403, words.FILE_IN_GIT)
    return parts


def _below(root: str, folder: str) -> str:
    if folder != root and not folder.startswith(root.rstrip("/") + "/"):
        raise Refused(403, words.FILE_LEADS_OUT)
    inside = folder[len(root) :].strip("/")
    if any(_is_git(part) for part in inside.split("/")):
        raise Refused(403, words.FILE_IN_GIT)
    return inside


def _is_git(name: str) -> bool:
    """In every spelling that a disk of a Mac takes for the same name."""
    plain = "".join(letter for letter in unicodedata.normalize("NFKC", name) if unicodedata.category(letter) != "Cf")
    return plain.casefold() == ".git"


def _path_of(opened: int) -> str:
    try:
        return os.fsdecode(fcntl.fcntl(opened, fcntl.F_GETPATH, b"\0" * 1024).rstrip(b"\0"))
    except OSError as exc:
        # It was deleted since.
        raise refused(exc) from exc


def _as_on_disk(folder: int, name: str) -> str:
    try:
        there = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
    except OSError:
        # Not there yet, a link, or not for us to read. Then it is spelled as it was asked for.
        return name
    try:
        found = os.path.basename(_path_of(there))
        settings = is_config_file(there)
    except Refused:
        return name
    finally:
        os.close(there)
    if settings:
        raise Refused(403, words.FILE_NOT_ALLOWED)
    return found if plain(found) == plain(name) else name


def plain(name: str) -> str:
    """Two names that are the same for a disk of a Mac are the same here."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())
