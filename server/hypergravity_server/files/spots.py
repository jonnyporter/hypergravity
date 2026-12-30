"""Which file a path means. Never one outside of its folder, and never one inside of `.git`."""

from __future__ import annotations

import errno
import os
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .. import platform, words
from ..config import is_config_file
from ..platform import at

if not platform.IS_WINDOWS:
    import fcntl
else:
    fcntl = None  # type: ignore[assignment]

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
        if not self.path:
            return self.root
        rel = self.path.replace("/", os.sep) if platform.IS_WINDOWS else self.path
        return os.path.join(self.root, rel)

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1] if self.path else ""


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
    # The folder of a true path is a true one, and `_held` checks it once more.
    _below(true_root, folder := folder if follows and platform.IS_WINDOWS else os.path.realpath(folder))
    # As it is spelled on the disk. A Mac does not tell large letters from small ones, or the two ways to
    # write an accent.
    with _held(folder) as opened:
        inside = _below(true_root, _path_of(opened))
        name = _as_on_disk(opened, name)
    if _is_git(name):
        raise Refused(403, words.FILE_IN_GIT)
    return Spot(true_root, f"{inside}/{name}" if inside else name)


@contextmanager
def held(spot: Spot) -> Iterator[int]:
    """The folder it lies in, open. Whatever is put in the place of that folder meanwhile, for example a link
    that leads out, everything still happens in the one that was meant."""
    with _held(os.path.dirname(spot.full)) as folder:
        yield folder


def true_folder(path: str) -> str:
    if platform.IS_WINDOWS:
        if "\0" in path or not os.path.exists(path):
            raise Refused(404, words.NO_SUCH_FOLDER)
        if not os.path.isdir(path):
            raise Refused(404, words.NO_SUCH_FOLDER)
        return os.path.realpath(path)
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
    if platform.IS_WINDOWS:
        try:
            opened = at.open(folder, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW | at.O_STAYS)
        except OSError as exc:
            raise Refused(403, words.FILE_LEADS_OUT) if exc.errno == errno.ELOOP else refused(exc) from exc
        try:
            # Where it truly is, now that it is open. Another place means that a link was put somewhere on the way.
            if os.path.normcase(_path_of(opened)) != os.path.normcase(folder):
                raise Refused(403, words.FILE_LEADS_OUT)
            yield opened
        finally:
            os.close(opened)
        return
    try:
        opened = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | platform.O_NOFOLLOW_ANY)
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
    if platform.IS_WINDOWS:
        norm = path.replace("\\", "/")
        if os.path.isabs(path) or norm.startswith("/"):
            # Agents name files in full. That is fine as long as they lie in here.
            norm_cf = norm.casefold()
            matched_len: int | None = None
            for base in (root, true_folder(root)):
                b = base.replace("\\", "/").rstrip("/") + "/"
                if norm_cf.startswith(b.casefold()):
                    matched_len = len(b)
                    break
            if matched_len is None:
                raise Refused(403, words.FILE_LEADS_OUT)
            norm = norm[matched_len:]
        parts = [part for part in norm.split("/") if part not in ("", ".")]
    else:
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


def relative(path: str, start: str) -> str:
    """The way from a folder to what is in it, as Git and the apps write it on every system."""
    return os.path.relpath(path, start).replace(os.sep, "/")


def _below(root: str, folder: str) -> str:
    if platform.IS_WINDOWS:
        r_norm = root.replace("\\", "/").rstrip("/")
        f_norm = folder.replace("\\", "/").rstrip("/")
        if f_norm.casefold() != r_norm.casefold() and not f_norm.casefold().startswith(r_norm.casefold() + "/"):
            raise Refused(403, words.FILE_LEADS_OUT)
        inside = f_norm[len(r_norm) :].strip("/")
        if inside and any(_is_git(part) for part in inside.split("/")):
            raise Refused(403, words.FILE_IN_GIT)
        return inside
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
        if platform.IS_WINDOWS:
            path = at.path_of(opened)
            return f"\\\\{path[8:]}" if path.startswith("\\\\?\\UNC\\") else path.removeprefix("\\\\?\\")
        if fcntl is not None and hasattr(fcntl, "F_GETPATH"):
            return os.fsdecode(fcntl.fcntl(opened, fcntl.F_GETPATH, b"\0" * 1024).rstrip(b"\0"))
        proc_fd = f"/proc/self/fd/{opened}"
        if os.path.exists(proc_fd):
            return os.readlink(proc_fd)
        raise OSError(errno.ENOTSUP, "F_GETPATH unavailable")
    except OSError as exc:
        # It was deleted since.
        raise refused(exc) from exc


def _as_on_disk(folder: int, name: str) -> str:
    try:
        there = at.open(name, os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW, dir_fd=folder)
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
