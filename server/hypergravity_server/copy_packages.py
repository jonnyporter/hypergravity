"""Share ignored dependencies with a new worktree. A miss leaves setup in charge."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import json
import os
import stat
import struct
import tempfile
import threading
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from . import git_run, project_text
from .files.hiding import has_secret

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
_LIB = ctypes.CDLL(None, use_errno=True) if os.name != "nt" else None
_NOFOLLOW = getattr(os, "O_NOFOLLOW_ANY", getattr(os, "O_NOFOLLOW", 0))
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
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
    fd = os.open(path, _O_DIRECTORY | _NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def _check(ok: bool) -> None:
    if not ok:
        raise OSError


def _read(path: Path, limit: int = 16 << 20) -> bytes:
    if os.name == "nt":
        _check(not path.is_symlink())
        with open(path, "rb") as stream:
            _check(stat.S_ISREG(os.fstat(stream.fileno()).st_mode))
            data = stream.read(limit + 1)
            _check(len(data) <= limit)
            return data
    fd = os.open(path, _NOFOLLOW | _O_NONBLOCK)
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
    # Reject chains through other links, including a link followed by "..".
    _check(not os.path.isabs(target))
    here = path.parent
    for part in target.split("/"):
        if part == "..":
            _check(here != root)
            here = here.parent
        elif part not in ("", "."):
            here /= part
            _check(not here.is_symlink())
    _check(here.exists())


def _inventory(root: Path, stop: threading.Event, flat: set[tuple[int, int]] | None = None) -> bytes:
    digest = hashlib.sha256()
    checked: set[str] = set()

    def visit(path: Path, depth: int) -> None:
        _check(depth < 100)
        with _directory(path) as fd, os.scandir(fd) as it:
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
                    _check_link(root, path / entry.name, os.readlink(entry.name, dir_fd=fd))
                else:
                    _check(stat.S_ISREG(info.st_mode) and not info.st_flags & 0x40000000)
            if flat is not None and regular and 8 <= count <= 512:
                flat.add(identity)

    visit(root, 0)
    return digest.digest()


def _populate(path: Path, dest: Path, flat: set[tuple[int, int]], stop: threading.Event) -> None:
    _check(not stop.is_set())
    with _directory(path) as fd:
        # Keep kernel work bounded. Only small leaves with regular files can go in one call.
        info = os.fstat(fd)
        if (info.st_ino, info.st_ctime_ns) in flat:
            with _directory(dest.parent) as out:
                _check(_LIB.fclonefileat(fd, out, os.fsencode(dest.name), _CLONE_NOFOLLOW) == 0)
            return
        dest.mkdir(mode=0o700)
        with _directory(dest) as out, os.scandir(fd) as it:
            for entry in it:
                _check(not stop.is_set())
                if entry.is_dir(follow_symlinks=False):
                    _populate(path / entry.name, dest / entry.name, flat, stop)
                else:
                    name = os.fsencode(entry.name)
                    _check(_LIB.clonefileat(fd, name, out, name, _CLONE_NOFOLLOW) == 0)


def _relocate(folder: Path, source: Path, copy: Path) -> None:
    config = folder / "pyvenv.cfg"
    if not config.exists():
        _check(folder.name not in (".venv", "venv"))
        return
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
        before = _inventory(original, stop, flat)
        _populate(original, stage, flat, stop)
        _check(before == _inventory(original, stop))
        _relocate(stage, source, copy)
        _check(versions == _versions(source, copy, folder))
        with _directory(Path(staging)) as dest, _directory(parent) as target:
            name = os.fsencode(parts[i])
            _check(not stop.is_set())
            _check(_LIB.renameatx_np(dest, name, target, name, _RENAME_EXCL) == 0)


async def prepare(project: str, worktree: str, chosen: Sequence[str]) -> list[str]:
    if _LIB is None or not all(hasattr(_LIB, call) for call in ("clonefileat", "fclonefileat", "renameatx_np")):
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
