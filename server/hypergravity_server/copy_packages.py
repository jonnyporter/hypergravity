"""Share ignored dependencies with a new worktree. A miss leaves setup in charge."""

from __future__ import annotations

import asyncio
import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import sys
import tempfile
import threading
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO

from . import git_run, platform, project_text
from .files.hiding import has_secret
from .platform import at, is_elsewhere

_DEFAULTS = ("node_modules", "target", "Pods", ".venv", "venv", "vendor/bundle")
_INPUTS = (
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock",
    "bun.lock", "bun.lockb", "Cargo.toml", "Cargo.lock", "pom.xml", "Podfile", "Podfile.lock",
    "Gemfile", "Gemfile.lock", "pyproject.toml", "uv.lock", "poetry.lock", "Pipfile", "Pipfile.lock",
    "requirements.txt", "pdm.lock", "Package.swift", "Package.resolved", "go.mod", "go.sum",
    "composer.json", "composer.lock", ".gitignore",
)
_UNSAFE = project_text._SECRET_FOLDERS | {
    ".git", ".build", "deriveddata", "cmakecache.txt", "cmakefiles", "build.db", "xcbuilddata",
    "modulecache.noindex", ".envrc", ".config",
}
# Elsewhere than on the Mac this may be a real copy, and setup is faster than that for what is larger.
_MOST_FILES, _MOST_BYTES = 60_000, 4 << 30


class _Copies:
    """What the Mac does with a clone. Windows and Linux copy each file, and share what is the same where the volume can."""

    def clonefileat(self, folder: int, name: bytes, to: int, new: bytes, _flags: int) -> int:
        here, there = os.fsdecode(name), os.fsdecode(new)
        if platform.IS_WINDOWS:
            source, dest = os.path.join(at.path_of(folder), here), os.path.join(at.path_of(to), there)
            if os.path.isjunction(source):
                raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP), here)
            shutil.copy2(source, dest, follow_symlinks=False)
            return 0
        info = at.lstat(here, dir_fd=folder)
        if stat.S_ISLNK(info.st_mode):
            os.symlink(at.readlink(here, dir_fd=folder), there, dir_fd=to)
            return 0
        with (
            os.fdopen(at.open(here, os.O_RDONLY | at.O_NOFOLLOW | at.O_NONBLOCK, dir_fd=folder), "rb") as source,
            os.fdopen(at.open(there, os.O_WRONLY | os.O_CREAT | os.O_EXCL | at.O_NOFOLLOW, 0o600, dir_fd=to), "wb") as dest,
        ):
            self._share(source, dest)
            os.fchmod(dest.fileno(), stat.S_IMODE(info.st_mode))
            os.utime(dest.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
        return 0

    @staticmethod
    def _share(source: BinaryIO, dest: BinaryIO) -> None:
        import fcntl

        try:
            fcntl.ioctl(dest.fileno(), 0x40049409, source.fileno())  # FICLONE, on Btrfs and XFS.
        except OSError:
            shutil.copyfileobj(source, dest, 1 << 20)
            dest.flush()

    def fclonefileat(self, folder: int, to: int, name: bytes, _flags: int) -> int:
        new = os.fsdecode(name)
        at.mkdir(new, dir_fd=to)
        out = at.open(new, at.O_DIRECTORY | at.O_NOFOLLOW, dir_fd=to)
        try:
            for one in at.listdir(folder):
                self.clonefileat(folder, os.fsencode(one), out, os.fsencode(one), 0)
        finally:
            os.close(out)
        return 0

    def renameatx_np(self, folder: int, name: bytes, to: int, new: bytes, _flags: int) -> int:
        at.rename_new(os.fsdecode(name), os.fsdecode(new), src_dir_fd=folder, dst_dir_fd=to)
        return 0


_LIB: Any = ctypes.CDLL(None, use_errno=True) if sys.platform == "darwin" else _Copies()
_NOFOLLOW = platform.O_NOFOLLOW_ANY
_CLONE_NOFOLLOW = 1
_RENAME_EXCL = 4


def _safe(name: str) -> bool:
    plain = unicodedata.normalize("NFKC", name).casefold()
    return (
        plain not in _UNSAFE and not plain.startswith(".env") and ".local" not in plain
        and not project_text._is_secret(plain)
        and plain.isprintable()
    )


def allowed(path: str) -> bool:
    return (
        0 < len(path) <= 240 and path == path.strip() and not path.startswith(("-", ":"))
        and not any(c in path for c in "\\*?[]")
        and all(part not in ("", ".", "..") and _safe(part) for part in path.split("/"))
        and not has_secret(path)
    )


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    fd = at.open(path, at.O_DIRECTORY | _NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def _check(ok: bool) -> None:
    if not ok:
        raise OSError


def _read(path: Path, limit: int = 16 << 20) -> bytes:
    if platform.IS_WINDOWS and path.is_symlink():
        raise OSError
    fd = at.open(path, os.O_RDONLY | _NOFOLLOW | at.O_NONBLOCK | platform.O_BINARY)
    with os.fdopen(fd, "rb") as stream:
        _check(stat.S_ISREG(os.fstat(fd).st_mode))
        data = stream.read(limit + 1)
        _check(len(data) <= limit)
        return data


def _versions(source: Path, copy: Path, folder: str) -> bytes:
    digest = hashlib.sha256()
    parent = Path(folder).parent
    for level in (parent, *parent.parents):
        for name in _INPUTS:
            path = level / name
            try:
                data = _read(source / path)
            except FileNotFoundError:
                _check(not os.path.lexists(copy / path))
                continue
            _check(data == _read(copy / path))
            digest.update(bytes(path) + b"\0" + hashlib.sha256(data).digest())
    return digest.digest()


def _check_link(root: Path, path: Path, target: str) -> None:
    if platform.IS_WINDOWS:
        target = target.replace("\\", "/")
        if path.is_junction():
            # It always says the whole path, also when it leads to somewhere inside, as those of pnpm do.
            inside = Path(target)
            _check(inside.is_relative_to(root))
            path, target = root / "-", inside.relative_to(root).as_posix()
    # Reject chains through other links, including a link followed by "..".
    _check(not os.path.isabs(target))
    here = path.parent
    for part in target.split("/"):
        if part == "..":
            _check(here != root)
            here = here.parent
        elif part not in ("", "."):
            here /= part
            _check(not here.is_symlink() and not here.is_junction())
    _check(here.exists())


def _inventory(root: Path, stop: threading.Event, flat: set[tuple[int, int]] | None = None) -> bytes:
    digest = hashlib.sha256()
    checked: set[str] = set()

    def visit(path: Path, depth: int) -> None:
        _check(depth < 100)
        with _directory(path) as fd, at.scandir(fd) as it:
            folder = os.fstat(fd)
            identity = (folder.st_ino, folder.st_ctime_ns)
            digest.update(struct.pack("Qq", *identity))
            regular, count = True, 0
            for entry in it:
                _check(not stop.is_set())
                count += 1
                if flat is not None and entry.name not in checked:
                    _check(_safe(entry.name))
                    if len(checked) < 4096:
                        checked.add(entry.name)
                info = entry.stat(follow_symlinks=False)
                digest.update(os.fsencode(entry.name))
                digest.update(struct.pack("Qqqq", info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size))
                if stat.S_ISDIR(info.st_mode):
                    regular = False
                    visit(path / entry.name, depth + 1)
                elif stat.S_ISLNK(info.st_mode):
                    regular = False
                    _check_link(root, path / entry.name, at.readlink(entry.name, dir_fd=fd))
                else:
                    _check(stat.S_ISREG(info.st_mode) and not is_elsewhere(info))
            if flat is not None and regular and 8 <= count <= 512:
                flat.add(identity)

    visit(root, 0)
    return digest.digest()


def _weigh(root: Path, stop: threading.Event) -> None:
    """Whether a real copy is quick enough and leaves room on the disk."""
    files = size = 0
    folders = [str(root)]
    while folders:
        _check(not stop.is_set())
        with os.scandir(folders.pop()) as it:
            for entry in it:
                files += 1
                if entry.is_dir(follow_symlinks=False) and not (platform.IS_WINDOWS and entry.is_junction()):
                    folders.append(entry.path)
                else:
                    size += entry.stat(follow_symlinks=False).st_size
        _check(files <= _MOST_FILES and size <= _MOST_BYTES)
    _check(size * 2 < shutil.disk_usage(root).free)


def _populate_together(path: Path, dest: Path, flat: set[tuple[int, int]], stop: threading.Event) -> None:
    """Several folders at a time, as a real copy mostly waits for the disk."""
    with ThreadPoolExecutor(8) as pool:
        started: list[Future[None]] = []

        def later(path: Path, dest: Path) -> None:
            started.append(pool.submit(_populate, path, dest, flat, stop, later))

        later(path, dest)
        try:
            # A folder is only done once those in it are in the list too.
            for one in started:
                one.result()
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise


def _populate(
    path: Path, dest: Path, flat: set[tuple[int, int]], stop: threading.Event, later: Callable[[Path, Path], None] | None = None
) -> None:
    _check(not stop.is_set())
    with _directory(path) as fd:
        # Keep kernel work bounded. Only small leaves with regular files can go in one call.
        info = os.fstat(fd)
        if (info.st_ino, info.st_ctime_ns) in flat:
            with _directory(dest.parent) as out:
                _check(_LIB.fclonefileat(fd, out, os.fsencode(dest.name), _CLONE_NOFOLLOW) == 0)
            return
        # Windows would lock out the other accounts that an agent works in.
        dest.mkdir(mode=0o777 if platform.IS_WINDOWS else 0o700)
        with _directory(dest) as out, at.scandir(fd) as it:
            for entry in it:
                _check(not stop.is_set())
                if entry.is_dir(follow_symlinks=False):
                    if later:
                        later(path / entry.name, dest / entry.name)
                    else:
                        _populate(path / entry.name, dest / entry.name, flat, stop)
                elif platform.IS_WINDOWS and (path / entry.name).is_junction():
                    continue
                else:
                    name = os.fsencode(entry.name)
                    _check(_LIB.clonefileat(fd, name, out, name, _CLONE_NOFOLLOW) == 0)


def _junctions(original: Path, stage: Path, final: Path, stop: threading.Event) -> None:
    """They come last on Windows, as they say where they lead from the drive on, and that is the new place."""
    folders = [original]
    while folders:
        _check(not stop.is_set())
        with os.scandir(folders.pop()) as it:
            for entry in it:
                if entry.is_junction():
                    link = Path(entry.path)
                    leads_to = Path(at.readlink(link)).relative_to(original)
                    _junction(stage / link.relative_to(original), str(final / leads_to))
                elif entry.is_dir(follow_symlinks=False):
                    folders.append(Path(entry.path))


def _junction(path: Path, to: str) -> None:
    """Python only makes one to a folder that is there already."""
    import _winapi
    from ctypes import wintypes

    real, seen = f"\\??\\{to}".encode("utf-16-le"), to.encode("utf-16-le")
    names = struct.pack("<HHHH", 0, len(real), len(real) + 2, len(seen)) + real + b"\0\0" + seen + b"\0\0"
    data = struct.pack("<IHH", 0xA0000003, len(names), 0) + names
    path.mkdir()
    # To write, only when there is one, as a folder and not what it leads to.
    handle = _winapi.CreateFile(str(path), 0x40000000, 0, _winapi.NULL, 3, 0x02200000, _winapi.NULL)
    try:
        ask = ctypes.WinDLL("kernel32", use_last_error=True).DeviceIoControl
        ask.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_char_p, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                        wintypes.LPVOID, wintypes.LPVOID)
        _check(bool(ask(handle, 0x900A4, data, len(data), None, 0, ctypes.byref(wintypes.DWORD()), None)))
    finally:
        _winapi.CloseHandle(handle)


# How a starter of pip looks: its Python after "#!", and then the packed script. Others keep the path in their own way.
_STARTER = re.compile(rb'#!"?[^\0\r\n"]+python[\w.]*\.exe"?[^\0\r\n]*\r?\n(?=PK\x03\x04)', re.IGNORECASE)


def _relocate_on_windows(folder: Path, source: Path, copy: Path) -> None:
    """A path is written there as it is, with each backslash twice in what Python reads, and with "/" in what Git Bash does.
    Large and small letters are the same, and the drive is often written small."""
    _check((folder / "Scripts/python.exe").is_file())
    old, new = str(source), str(copy)
    forms = [(old, new), (old.replace("\\", "\\\\"), new.replace("\\", "\\\\")), (source.as_posix(), copy.as_posix())]
    looks_for = [(re.compile(re.escape(was.encode()) + rb"(?![\w.-])", re.IGNORECASE), becomes.encode()) for was, becomes in forms]
    # An older tool writes the name of a person in the letters of this computer. That is for setup to do again.
    others = [other for was, _ in forms if (other := was.encode("mbcs", "replace")) != was.encode()]
    for path in [folder / "pyvenv.cfg", *(folder / "Scripts").iterdir(), *folder.glob("Lib/site-packages/*")]:
        script = path.parent.name == "Scripts"
        if path.parent.name == "site-packages" and path.suffix not in (".pth", ".egg-link") and not path.name.startswith("__editable__"):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        data = _read(path, 32 << 20)
        _check(not any(other in data for other in others))
        changed, places = data, 0
        for looks, becomes in looks_for:
            changed, found = looks.subn(lambda _, becomes=becomes: becomes, changed)
            places += found
        if not places:
            continue
        _check(b"\0" not in data or (script and places == 1 and len(_STARTER.findall(data)) == 1))
        path.write_bytes(changed)


def _relocate(folder: Path, source: Path, copy: Path) -> None:
    config = folder / "pyvenv.cfg"
    if not config.exists():
        _check(folder.name not in (".venv", "venv"))
        return
    if platform.IS_WINDOWS:
        return _relocate_on_windows(folder, source, copy)
    _check((folder / "bin/python").is_file())
    for path in [config, *(folder / "bin").iterdir(), *folder.glob("lib/python*/site-packages/*")]:
        script = path.parent.name == "bin"
        if path != config and not script and path.suffix not in (".pth", ".egg-link") and not path.name.startswith("__editable__"):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        data = _read(path, 32 << 20)
        if bytes(source) not in data or b"\0" in data:
            continue
        changed = data.replace(bytes(source) + b"/", bytes(copy) + b"/")
        if changed.rstrip() == bytes(source):
            changed = changed.replace(bytes(source), bytes(copy))
        if script and changed.startswith(b"#!"):
            first = changed.split(b"\n", 1)[0]
            _check(len(first) < 512 and not (bytes(copy) in first and b" " in bytes(copy)))
        _check(bytes(source) not in changed)
        path.write_bytes(changed)


def _clone(source: Path, copy: Path, folder: str, stop: threading.Event) -> None:
    original = source / folder
    versions = _versions(source, copy, folder)
    with tempfile.TemporaryDirectory(dir=copy.parent) as staging:
        parent = copy
        parts = Path(folder).parts
        for i, part in enumerate(parts):
            if not os.path.lexists(parent / part):
                break
            parent /= part
        else:
            raise FileExistsError
        # Publish the whole missing suffix, even when vendor/ did not exist.
        stage = Path(staging).joinpath(*parts[i:])
        stage.parent.mkdir(parents=True, exist_ok=True)
        flat: set[tuple[int, int]] = set()
        is_real_copy = isinstance(_LIB, _Copies)
        if is_real_copy:
            _weigh(original, stop)
        before = _inventory(original, stop, flat)
        (_populate_together if is_real_copy else _populate)(original, stage, flat, stop)
        if platform.IS_WINDOWS:
            _junctions(original, stage, copy / folder, stop)
        _check(before == _inventory(original, stop))
        _relocate(stage, source, copy)
        _check(versions == _versions(source, copy, folder))
        with _directory(Path(staging)) as dest, _directory(parent) as target:
            name = os.fsencode(parts[i])
            _check(not stop.is_set())
            _check(_LIB.renameatx_np(dest, name, target, name, _RENAME_EXCL) == 0)


async def prepare(project: str, worktree: str, chosen: Sequence[str]) -> list[str]:
    if not all(hasattr(_LIB, call) for call in ("clonefileat", "fclonefileat", "renameatx_np")):
        return []
    source, copy = Path(project), Path(worktree)
    brought: list[str] = []
    stop = threading.Event()
    for name in dict.fromkeys((*_DEFAULTS, *chosen)):
        if not allowed(name) or not os.path.lexists(source / name) or os.path.lexists(copy / name):
            continue
        try:
            for root in (source, copy):
                _check(await git_run.ask(root, "check-ignore", "-q", "--", name + "/") == "")
                _check(await git_run.ask(root, "ls-files", "--", name) == "")
            task = asyncio.create_task(asyncio.to_thread(_clone, source, copy, name, stop))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                stop.set()
                await asyncio.gather(task, return_exceptions=True)
                raise
            brought.append(name)
        except (OSError, git_run.GitProblem):
            continue
    return brought


def installed(project: str, worktree: str) -> bool:
    """Only a completed npm install with the same locked packages and no project hooks."""
    try:
        root = Path(worktree)
        _versions(Path(project), root, "node_modules")
        package = json.loads(_read(root / "package.json"))
        if package.get("scripts") or package.get("workspaces") or (root / "binding.gyp").exists():
            return False
        locked = json.loads(_read(root / "package-lock.json"))["packages"]
        actual = json.loads(_read(root / "node_modules/.package-lock.json"))["packages"]
        for group in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
            if package.get(group) != locked.get("", {}).get(group):
                return False
        return bool(actual) and actual == {k: v for k, v in locked.items() if k} and all(
            path.startswith("node_modules/") and ".." not in path.split("/") and (root / path).is_dir()
            for path in actual
        )
    except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
        return False
