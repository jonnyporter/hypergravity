"""Folder suggestions and starter sentences for the first minute."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request

from . import no_project, words
from .clients import is_this_mac
from .db import Database
from .rights import allow
from .hyg.words import plain
from .localmodels import drives
from .localmodels.find import (
    collapse_leading_slashes,
    fold_path_part,
    is_guarded_path,
    resolve_links_no_volumes,
    split_windows,
    strip_data_prefix,
    tcc_roots_for,
    walk_links_no_volumes,
)
from .models import SessionSummary
from .platform import at
from .own_folders import is_own_home, own_disks, personal
from .work_keeper import WorkKeeper

FolderKind = Literal["web", "code", "docs", "empty", "other"]

DEV_ROOT_NAMES = (
    "Developer",
    "Projects",
    "Code",
    "src",
    "repos",
    "Sites",
    "Workspace",
    "work",
)

_IDE_ROOT_NAMES = (
    "PycharmProjects",
    "IdeaProjects",
    "WebstormProjects",
    "RiderProjects",
    "AndroidStudioProjects",
    "StudioProjects",
)

SUGGESTED_LIMIT = 200
SUGGESTED_DEADLINE = 0.30
SUGGESTED_GIT_TOP = 3
SUGGESTED_GIT_TIMEOUT = 0.08
STARTERS_DEADLINE = 0.20
STARTERS_GIT_TIMEOUT = 0.15
_GIT_KILL_WAIT = 0.05
_MAX_MANIFEST_BYTES = 256 * 1024

_IGNORED_ENTRIES = frozenset({".git", ".DS_Store"})
_SKIP_DIRS = frozenset({
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "target",
    "build",
    "dist",
    ".build",
    "DerivedData",
    "Pods",
    ".pytest_cache",
    ".next",
    ".cache",
})
_SOURCE_SUBDIRS = frozenset({
    "src",
    "lib",
    "pkg",
    "cmd",
    "internal",
    "include",
    "public",
    "static",
    "assets",
    "scripts",
    "styles",
    "pages",
    "components",
    "source",
    "sources",
})
_WEB_CONFIG_PREFIXES = (
    "astro.config.",
    "next.config.",
    "vite.config.",
    "nuxt.config.",
    "svelte.config.",
    "gatsby-config.",
    "webpack.config.",
    "tailwind.config.",
)
_WEB_EXTS = frozenset({".html", ".htm", ".css", ".scss", ".sass", ".less"})
_BACKEND_MANIFESTS = frozenset({
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "cargo.toml",
    "go.mod",
    "package.swift",
    "gemfile",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "cmakelists.txt",
    "makefile",
    "composer.json",
    "mix.exs",
    "flake.nix",
})
_CODE_MANIFESTS = _BACKEND_MANIFESTS | frozenset({"package.json", "tsconfig.json"})
_CODE_EXTS = frozenset({
    ".py", ".swift", ".rs", ".go", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cc", ".m", ".mm", ".rb", ".php",
    ".cs", ".ex", ".exs", ".sh", ".sql", ".zig", ".lua", ".scala", ".clj",
})  # fmt: skip
_DOCS_EXTS = frozenset({
    ".md", ".markdown", ".txt", ".rst", ".adoc", ".pdf", ".docx", ".doc", ".rtf", ".tex", ".org", ".pages",
})  # fmt: skip
_TEST_DIRS = frozenset({"tests", "test", "__tests__", "spec"})
_CHECK_CONFIG_FILES = frozenset({
    "pytest.ini",
    "tox.ini",
    "noxfile.py",
    "biome.json",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    ".flake8",
})
_CHECK_CONFIG_PREFIXES = (
    "jest.config.",
    "vitest.config.",
    "playwright.config.",
    "cypress.config.",
    ".eslintrc",
    "eslint.config.",
)
_TEST_FILE_SUFFIXES = (
    "_test.py",
    "_test.go",
    ".test.ts",
    ".test.tsx",
    ".test.js",
    ".test.jsx",
    ".spec.ts",
    ".spec.tsx",
    ".spec.js",
    ".spec.jsx",
    "tests.swift",
)
_PACKAGE_CHECK_SCRIPTS = frozenset({"test", "check", "lint", "typecheck", "build"})
_PYPROJECT_CHECK_MARKERS = ("[tool.pytest", "[tool.ruff", "[tool.mypy", "[tool.unittest")


@dataclass
class _Inspection:
    has_git: bool = False
    kind: FolderKind = "empty"
    has_checks: bool = False
    has_marker: bool = False
    direct_files: int = 0
    subdirs: list[str] | None = None
    mtime: float = 0.0


@dataclass
class _Candidate:
    path: str
    name: str
    short_path: str
    has_git: bool
    open_files: int | None
    kind: FolderKind
    updated_at: str
    sort_time: float
    source: Literal["session", "recent"]


def _clean_exact(path: str) -> str:
    """Normalizes slashes and `.` segments without collapsing `..` across symlinks."""
    cleaned = collapse_leading_slashes(os.path.expanduser(path))
    if sys.platform == "win32":
        top, parts = split_windows(cleaned)
        return "\\".join([top, *(p for p in parts if p != ".")])
    parts = [p for p in cleaned.split("/") if p and p != "."]
    return "/" + "/".join(parts)


def _unfirmlink_path(path: str) -> Path:
    if sys.platform == "win32":
        return Path(path)
    parts = [p for p in path.split("/") if p]
    folded = tuple(fold_path_part(p) for p in parts)
    if len(folded) >= 3 and folded[:3] == ("system", "volumes", "data"):
        parts = parts[3:]
    return Path("/" + "/".join(parts))


def _volume_name_from_resolved(resolved: str) -> str:
    if sys.platform != "darwin" and (name := drives.outside(resolved)):
        return name
    parts = [p for p in resolved.split("/") if p]
    folded = strip_data_prefix(tuple(fold_path_part(p) for p in parts))
    offset = len(parts) - len(folded)
    if len(folded) >= 2 and folded[0] == "volumes":
        return parts[offset + 1]
    return ""


def _volume_name(path: str) -> str:
    """Extracts a /Volumes/<name> segment case-insensitively without probing the drive."""
    return _volume_name_from_resolved(resolve_links_no_volumes(path))


def _silent_match(drive: str) -> tuple[str, bytes, float] | None:
    """Finds a case- and NFC/NFD-folded match in `drives._silent`, if any."""
    if not drives._silent:
        return None
    drive_key = fold_path_part(drive)
    with drives._lock:
        for key, (volume, retry_at) in drives._silent.items():
            if fold_path_part(key) == drive_key:
                return key, volume, retry_at
    return None


def _drive_state(path: str) -> tuple[str, bool, bool]:
    """Returns `(volume_key, unavailable, retry_ready)` without consuming retry windows."""
    resolved, _, hit_limit = walk_links_no_volumes(path)
    if hit_limit:
        return "", True, False
    drive = _volume_name_from_resolved(resolved)
    if not drive:
        return "", False, False
    if not drives.is_connected(drive):
        return drive, True, False
    matched = _silent_match(drive)
    if matched is not None:
        key, volume, retry_at = matched
        drive_key = fold_path_part(drive)
        if drives.volume_of(drive) == volume:
            if time.monotonic() < retry_at:
                return key, True, False
            return key, False, True
        return drive, False, False
    return drive, False, False


def _drive_unavailable(path: str, *, consume_retry: bool = True) -> bool:
    """True when a path points at a disconnected or silent external volume."""
    volume_key, unavailable, retry_ready = _drive_state(path)
    if unavailable or not volume_key:
        return unavailable
    if retry_ready and not consume_retry:
        return True
    try:
        drives.at(drives.folder_of(volume_key))
    except OSError:
        return True
    return False


def _is_link(entry: os.DirEntry[str]) -> bool:
    """Also a junction, which is how most people link folders on Windows."""
    return entry.is_symlink() or entry.is_junction()


def _is_guarded(path: str, home: Path) -> bool:
    """For a folder in one that was already looked at. Only macOS guards some of them."""
    return sys.platform == "darwin" and is_guarded_path(path, home)


def _is_kept_out(path: str, home: Path) -> bool:
    """Whether nobody may look into what lies in a folder that was already looked at and is no link itself."""
    if sys.platform != "darwin":
        return bool(drives.outside(path))
    return is_guarded_path(path, home) or _drive_unavailable(path, consume_retry=False)


def _is_phone(request: Request) -> bool:
    return "phone" in request.scope or not is_this_mac(
        request.client.host if request.client else None
    )


@lru_cache(maxsize=4)
def _real(home: str) -> str:
    return os.path.realpath(home)


def _short_path(path: str, home: Path) -> str:
    home_str = str(home)
    if sys.platform == "win32":
        for base in (_real(home_str), home_str):
            if os.path.normcase(path + "\\").startswith(os.path.normcase(base + "\\")):
                return plain("~" + path[len(base) :].replace("\\", "/"), strict=True)
        return plain(path, strict=True)
    home_real = os.path.realpath(home_str)
    for prefix in (home_real, home_str):
        base = prefix.rstrip("/")
        if path == base:
            return "~"
        if path.startswith(base + "/"):
            return plain("~" + path[len(base) :], strict=True)
    return plain(path, strict=True)


def _iso_time(timestamp: float) -> str:
    return datetime.fromtimestamp(max(0.0, timestamp), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _parse_iso(stamp: str) -> float:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _read_small_text(path: str) -> str:
    """Reads a regular non-symlink file up to _MAX_MANIFEST_BYTES without following links."""
    flags = os.O_RDONLY | at.O_NOFOLLOW
    try:
        fd = at.open(path, flags)
    except OSError:
        return ""
    try:
        if os.fstat(fd).st_size > _MAX_MANIFEST_BYTES:
            return ""
        chunks: list[bytes] = []
        total = 0
        while total < _MAX_MANIFEST_BYTES:
            data = os.read(fd, 65536)
            if not data:
                break
            chunks.append(data)
            total += len(data)
        return b"".join(chunks).decode("utf-8", "replace")
    except OSError:
        return ""
    finally:
        os.close(fd)


def _manifest_has_checks(path: str, low_name: str) -> bool:
    text = _read_small_text(path)
    if not text:
        return False
    if low_name == "package.json":
        try:
            data = json.loads(text)
        except ValueError:
            return False
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if not isinstance(scripts, dict):
            return False
        for key, value in scripts.items():
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            key_low = key.lower()
            if key_low in _PACKAGE_CHECK_SCRIPTS or key_low.startswith("test:"):
                if "no test specified" not in value.lower():
                    return True
        return False
    if low_name == "pyproject.toml":
        low = text.lower()
        return any(marker in low for marker in _PYPROJECT_CHECK_MARKERS)
    if low_name == "makefile":
        return any(
            line.startswith(("test:", "check:", "lint:")) for line in text.splitlines()
        )
    if low_name == "cargo.toml":
        return "[dev-dependencies]" in text.lower()
    return False


def _is_check_filename(low_name: str) -> bool:
    if low_name in _CHECK_CONFIG_FILES or low_name.startswith(_CHECK_CONFIG_PREFIXES):
        return True
    return low_name.startswith("test_") and low_name.endswith(".py") or low_name.endswith(
        _TEST_FILE_SUFFIXES
    )


def _parse_gitdir(dot_git_file: str, folder: str) -> str | None:
    text = _read_small_text(dot_git_file)
    if not text:
        return None
    lines = text.splitlines()
    if not lines:
        return None
    first = lines[0].strip()
    if not first.lower().startswith("gitdir:"):
        return None
    raw = first[7:].strip()
    if not raw or "\0" in raw:
        return None
    return raw if os.path.isabs(raw) else os.path.join(folder, raw)


def _git_config_is_safe(config_path: str) -> bool:
    try:
        st = os.lstat(config_path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_MANIFEST_BYTES:
        return False
    text = _read_small_text(config_path)
    if not text and st.st_size > 0:
        return False
    section = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and "]" in line:
            close = line.index("]")
            header = line[1:close].strip()
            section = header.split(None, 1)[0].strip('"').lower()
            if section in ("include", "includeif"):
                return False
            line = line[close + 1 :].strip()
            if not line or line.startswith(("#", ";")):
                continue
        if section == "core":
            key = line.split("=", 1)[0].strip().lower()
            if key == "worktree":
                return False
    return True


def _git_target_allowed(
    target_real: str,
    folder: str,
    *,
    dev_roots: list[str] | None,
    is_phone: bool,
) -> bool:
    if not is_phone:
        return True
    target_path = Path(target_real)
    if target_path.is_relative_to(Path(folder)):
        return True
    for root in dev_roots or ():
        root_path = Path(root)
        if target_path.is_relative_to(root_path):
            rel = target_path.relative_to(root_path)
            if len(rel.parts) >= 2 and rel.parts[0] != ".git":
                return True
    return False


def _resolve_safe_git_dir(
    raw_path: str,
    folder: str,
    home: Path,
    *,
    is_phone: bool,
    dev_roots: list[str] | None,
) -> str | None:
    if (
        is_guarded_path(raw_path, home)
        or _volume_name(raw_path)
        or _drive_unavailable(raw_path, consume_retry=False)
    ):
        return None
    try:
        resolved = os.path.realpath(raw_path)
    except OSError:
        return None
    if (
        is_guarded_path(resolved, home)
        or _volume_name(resolved)
        or _drive_unavailable(resolved, consume_retry=False)
    ):
        return None
    if not _git_target_allowed(resolved, folder, dev_roots=dev_roots, is_phone=is_phone):
        return None
    return resolved


def _is_safe_git_entry(
    folder: str,
    entry: os.DirEntry[str],
    home: Path,
    *,
    is_phone: bool = False,
    dev_roots: list[str] | None = None,
) -> bool:
    """True only when `.git` and its config avoid TCC folders, volumes, and external worktrees."""
    if _is_link(entry):
        return False
    try:
        is_dir = entry.is_dir(follow_symlinks=False)
        is_file = entry.is_file(follow_symlinks=False)
    except OSError:
        return False
    if not is_dir and not is_file:
        return False

    if is_dir:
        gitdir_real = entry.path
    else:
        raw_gitdir = _parse_gitdir(entry.path, folder)
        if raw_gitdir is None:
            return False
        resolved = _resolve_safe_git_dir(
            raw_gitdir, folder, home, is_phone=is_phone, dev_roots=dev_roots
        )
        if resolved is None:
            return False
        gitdir_real = resolved

    if not _git_config_is_safe(os.path.join(gitdir_real, "config")):
        return False

    commondir_file = os.path.join(gitdir_real, "commondir")
    try:
        st = os.lstat(commondir_file)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    common_text = _read_small_text(commondir_file)
    if not common_text:
        return False
    common_lines = common_text.splitlines()
    common_raw = common_lines[0].strip() if common_lines else ""
    if not common_raw or "\0" in common_raw:
        return False
    common_path = (
        common_raw if os.path.isabs(common_raw) else os.path.join(gitdir_real, common_raw)
    )
    common_real = _resolve_safe_git_dir(
        common_path, folder, home, is_phone=is_phone, dev_roots=dev_roots
    )
    if common_real is None:
        return False
    return _git_config_is_safe(os.path.join(common_real, "config"))


def _note_dotfile_check(
    entry: os.DirEntry[str],
    info: _Inspection,
    *,
    check_scripts: bool,
) -> None:
    if not check_scripts or _is_link(entry):
        return
    low = entry.name.lower()
    if low in _CHECK_CONFIG_FILES or low.startswith(_CHECK_CONFIG_PREFIXES):
        try:
            if entry.is_file(follow_symlinks=False):
                info.has_checks = True
        except OSError:
            pass


def _inspect_folder(
    path: str,
    *,
    deadline: float,
    check_scripts: bool = False,
    home: Path | None = None,
    is_phone: bool = False,
    dev_roots: list[str] | None = None,
) -> tuple[_Inspection, bool]:
    """Inspects depth-1 and depth-2 entries with follow_symlinks=False."""
    info = _Inspection(subdirs=[])
    truncated = False
    base_home = home if home is not None else Path.home()
    try:
        info.mtime = os.stat(path, follow_symlinks=False).st_mtime
    except OSError:
        info.kind = "other"
        return info, False

    seen_any = False
    has_top_web = False
    has_any_web = False
    has_web_config = False
    has_backend_manifest = False
    has_code = False
    has_docs = False
    depth2_dirs: list[str] = []

    def note_entry(name: str, full: str, is_dir: bool, is_file: bool, depth: int) -> None:
        nonlocal seen_any, has_top_web, has_any_web, has_web_config
        nonlocal has_backend_manifest, has_code, has_docs
        low = name.lower()
        if is_dir and low in _TEST_DIRS:
            info.has_checks = True
            info.has_marker = True
        if is_dir and (low.endswith(".xcodeproj") or low.endswith(".xcworkspace")):
            has_code = True
            info.has_marker = True
        if is_dir:
            seen_any = True
            return
        if not is_file:
            return
        seen_any = True
        if depth == 1:
            info.direct_files += 1
        ext = os.path.splitext(low)[1]
        if low.startswith(_WEB_CONFIG_PREFIXES):
            has_web_config = True
            has_any_web = True
            info.has_marker = True
        if ext in _WEB_EXTS:
            has_any_web = True
            if depth == 1 and low == "index.html":
                has_top_web = True
                info.has_marker = True
            elif depth == 2 and low == "index.html":
                has_any_web = True
        if low in _BACKEND_MANIFESTS:
            has_backend_manifest = True
            has_code = True
            info.has_marker = True
        elif low in _CODE_MANIFESTS:
            has_code = True
            info.has_marker = True
        elif ext in _CODE_EXTS:
            has_code = True
        elif ext in _DOCS_EXTS:
            has_docs = True
        if check_scripts and not info.has_checks:
            if _is_check_filename(low):
                info.has_checks = True
            elif depth == 1 and low in ("package.json", "pyproject.toml", "makefile", "cargo.toml"):
                if _manifest_has_checks(full, low):
                    info.has_checks = True

    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if time.monotonic() >= deadline:
                    truncated = True
                    break
                name = entry.name
                if name == ".git":
                    if _is_safe_git_entry(
                        path, entry, base_home, is_phone=is_phone, dev_roots=dev_roots
                    ):
                        info.has_git = True
                        info.has_marker = True
                    continue
                if check_scripts and name == ".github" and not _is_link(entry):
                    workflows = os.path.join(entry.path, "workflows")
                    try:
                        if stat.S_ISDIR(at.lstat(workflows).st_mode):
                            info.has_checks = True
                    except OSError:
                        pass
                    continue
                if name in _IGNORED_ENTRIES:
                    continue
                if name.startswith("."):
                    _note_dotfile_check(entry, info, check_scripts=check_scripts)
                    continue
                if _is_link(entry):
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                    is_file = entry.is_file(follow_symlinks=False)
                    mtime = entry.stat(follow_symlinks=False).st_mtime
                except OSError:
                    continue
                if mtime > info.mtime:
                    info.mtime = mtime
                note_entry(name, entry.path, is_dir, is_file, depth=1)
                if is_dir and name not in _SKIP_DIRS and not _is_guarded(entry.path, base_home):
                    assert info.subdirs is not None
                    info.subdirs.append(entry.path)
                    depth2_dirs.append(entry.path)
    except OSError:
        info.kind = "other"
        return info, truncated

    for subdir in depth2_dirs:
        if time.monotonic() >= deadline:
            truncated = True
            break
        try:
            with os.scandir(subdir) as entries:
                for entry in entries:
                    if time.monotonic() >= deadline:
                        truncated = True
                        break
                    name = entry.name
                    if name in _IGNORED_ENTRIES:
                        continue
                    if name.startswith("."):
                        _note_dotfile_check(entry, info, check_scripts=check_scripts)
                        continue
                    if _is_link(entry):
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        is_file = entry.is_file(follow_symlinks=False)
                        mtime = entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        continue
                    if mtime > info.mtime:
                        info.mtime = mtime
                    note_entry(name, entry.path, is_dir, is_file, depth=2)
        except OSError:
            continue

    if truncated and (not seen_any or not info.has_marker):
        info.kind = "other"
    elif not seen_any:
        info.kind = "empty"
    elif has_top_web or has_web_config or (has_any_web and not has_backend_manifest):
        info.kind = "web"
    elif has_code:
        info.kind = "code"
    elif has_docs:
        info.kind = "docs"
    else:
        info.kind = "other"
    return info, truncated


def _usual_folders(home: Path) -> list[Path]:
    """Where projects usually are. On Windows and Linux that is also where Visual Studio, JetBrains and GitHub Desktop
    put them, in Documents, and on Windows at the top of a disk, which macOS allows nobody."""
    usual = [home / name for name in DEV_ROOT_NAMES]
    if sys.platform == "darwin":
        return usual
    names = (*DEV_ROOT_NAMES, "dev", "git", "GitHub")
    documents = personal("Documents", home)
    usual = [home / "source" / "repos", *(home / name for name in (*names, *_IDE_ROOT_NAMES))]
    usual += [documents / name for name in names]
    if is_own_home(home):
        usual += [top / name for top in own_disks() for name in names]
    if sys.platform != "win32":
        # There `Projects` and `projects` are two folders.
        usual += [folder.with_name(folder.name.lower()) for folder in usual]
    return usual


def _dev_roots(home: Path) -> list[str]:
    roots: list[str] = []
    seen: set[str] = set()
    home_unfirmlinked = _unfirmlink_path(os.path.realpath(str(home)))
    for raw in _usual_folders(home):
        if sys.platform != "darwin" and not drives.outside(str(raw)) and not os.path.lexists(raw):
            # Most of them are nowhere, and this is the quickest way to see that.
            continue
        if is_guarded_path(raw, home) or _drive_unavailable(str(raw), consume_retry=False):
            continue
        try:
            if not os.path.isdir(raw):
                continue
            resolved = os.path.realpath(raw)
        except OSError:
            continue
        if (
            is_guarded_path(resolved, home)
            or _drive_unavailable(resolved, consume_retry=False)
            or home_unfirmlinked.is_relative_to(_unfirmlink_path(resolved))
        ):
            continue
        if resolved not in seen:
            seen.add(resolved)
            roots.append(resolved)
    return roots


def _cached_open_files(
    sessions: list[SessionSummary],
    facts_by_session: dict[str, tuple[bool, int]],
    home: Path,
) -> dict[str, tuple[bool, int]]:
    """Maps resolved session roots to (is_repo, open_files) from a WorkKeeper snapshot."""
    cached: dict[str, tuple[bool, int]] = {}
    for session in sessions:
        snap = facts_by_session.get(session.id)
        if snap is None:
            continue
        is_repo, open_files = snap
        root = collapse_leading_slashes(os.path.expanduser(session.copy_of or session.workspace_path))
        if _drive_unavailable(root, consume_retry=False):
            continue
        key = _clean_exact(root)
        if not _volume_name(root) and not is_guarded_path(root, home):
            try:
                key = os.path.realpath(root)
            except OSError:
                continue
        if key not in cached:
            cached[key] = (is_repo, open_files if is_repo else 0)
    return cached


def _is_plain_source_subdir(path: str, low_name: str) -> bool:
    """True for standard project subdirs like src/ or lib/ that are not standalone repos."""
    if low_name not in _SOURCE_SUBDIRS:
        return False
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                low = entry.name.lower()
                if low == ".git" or low in _CODE_MANIFESTS or low.startswith(_WEB_CONFIG_PREFIXES):
                    return False
    except OSError:
        return True
    return True


def _cheap_entry_scan(path: str, home: Path, deadline: float) -> tuple[float, list[str], bool]:
    """Quick depth-1 stat and container check for ranking before full inspection."""
    try:
        mtime = os.stat(path, follow_symlinks=False).st_mtime
    except OSError:
        return 0.0, [], False
    has_git = False
    direct_files = 0
    has_marker = False
    subdirs: list[str] = []
    truncated = False
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if time.monotonic() >= deadline:
                    truncated = True
                    break
                name = entry.name
                if name == ".git":
                    if not _is_link(entry) and (
                        entry.is_dir(follow_symlinks=False) or entry.is_file(follow_symlinks=False)
                    ):
                        has_git = True
                        has_marker = True
                    continue
                if name in _IGNORED_ENTRIES or name.startswith(".") or _is_link(entry):
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                    is_file = entry.is_file(follow_symlinks=False)
                    entry_mtime = entry.stat(follow_symlinks=False).st_mtime
                except OSError:
                    continue
                if entry_mtime > mtime:
                    mtime = entry_mtime
                low = name.lower()
                if is_dir:
                    if low in _TEST_DIRS or low.endswith((".xcodeproj", ".xcworkspace")):
                        has_marker = True
                    if name not in _SKIP_DIRS and not _is_guarded(entry.path, home):
                        subdirs.append(entry.path)
                elif is_file:
                    direct_files += 1
                    if low in _CODE_MANIFESTS or low == "index.html" or low.startswith(_WEB_CONFIG_PREFIXES):
                        has_marker = True
    except OSError:
        return mtime, [], truncated
    if (
        not has_git
        and not has_marker
        and direct_files == 0
        and subdirs
        and not any(
            _is_plain_source_subdir(sub, os.path.basename(sub).lower()) for sub in subdirs
        )
    ):
        return mtime, subdirs, truncated
    return mtime, [], truncated


def _collect_candidates(
    sessions: list[SessionSummary],
    facts_by_session: dict[str, tuple[bool, int]],
    home: Path,
    deadline: float,
    limit: int,
    *,
    is_phone: bool = False,
) -> tuple[list[_Candidate], bool]:
    candidates: list[_Candidate] = []
    seen: set[str] = set()
    truncated = False
    home_real = os.path.realpath(str(home))
    dev_roots = _dev_roots(home)
    cached_open = _cached_open_files(sessions, facts_by_session, home)

    def add_folder(
        path: str,
        *,
        source: Literal["session", "recent"],
        updated_at: str | None = None,
        info: _Inspection | None = None,
        partial: bool = False,
        on_volume: bool = False,
    ) -> bool:
        nonlocal truncated
        if path in seen:
            return True
        if len(candidates) >= limit:
            truncated = True
            return False
        if info is None:
            info, part_cut = _inspect_folder(
                path,
                deadline=deadline,
                home=home,
                is_phone=is_phone,
                dev_roots=dev_roots,
            )
            truncated = truncated or part_cut
            partial = partial or part_cut
        if updated_at:
            stamp = updated_at
            sort_time = _parse_iso(updated_at)
        else:
            stamp = _iso_time(info.mtime)
            sort_time = info.mtime
        cached = cached_open.get(path)
        open_files: int | None
        if cached is not None:
            open_files = cached[1]
        elif on_volume or partial:
            open_files = None
        elif not info.has_git:
            open_files = 0
        else:
            open_files = None
        name = plain(os.path.basename(path), strict=True) or "/"
        candidates.append(
            _Candidate(
                path=path,
                name=name,
                short_path=_short_path(path, home),
                has_git=info.has_git,
                open_files=open_files,
                kind=info.kind,
                updated_at=stamp,
                sort_time=sort_time,
                source=source,
            )
        )
        seen.add(path)
        return True

    ordered_sessions = sorted(sessions, key=lambda s: s.updated_at, reverse=True)
    for session in ordered_sessions:
        if time.monotonic() >= deadline:
            truncated = True
            break
        raw_root = collapse_leading_slashes(
            os.path.expanduser(session.copy_of or session.workspace_path)
        )
        if _drive_unavailable(raw_root, consume_retry=False):
            continue
        if _volume_name(raw_root):
            norm_root = _clean_exact(raw_root)
            cached = cached_open.get(norm_root)
            info = _Inspection(has_git=cached[0] if cached is not None else False, kind="other")
            if not add_folder(
                norm_root, source="session", updated_at=session.updated_at, info=info, on_volume=True
            ):
                break
            continue
        try:
            if not os.path.isdir(raw_root):
                continue
            root = os.path.realpath(raw_root)
        except OSError:
            continue
        if _drive_unavailable(root, consume_retry=False):
            continue
        if root == home_real:
            # Never walk $HOME itself (contains ~/Desktop, ~/Documents, ~/Downloads).
            if not add_folder(
                root, source="session", updated_at=session.updated_at, info=_Inspection(kind="other")
            ):
                break
            continue
        if not add_folder(root, source="session", updated_at=session.updated_at):
            break

    # Enumerate all dev roots with cheap stat first so newer projects past entry 200 win.
    raw_recent: list[tuple[float, str, str]] = []
    seen_recent: set[str] = set()
    for dev_root in dev_roots:
        if time.monotonic() >= deadline:
            truncated = True
            break
        try:
            with os.scandir(dev_root) as entries:
                for entry in entries:
                    if time.monotonic() >= deadline:
                        truncated = True
                        break
                    if entry.name.startswith(".") or entry.name in _SKIP_DIRS:
                        continue
                    if _is_link(entry):
                        continue
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    child = entry.path
                    if _is_kept_out(child, home):
                        continue
                    mtime, container_subs, part_cut = _cheap_entry_scan(child, home, deadline)
                    truncated = truncated or part_cut
                    if container_subs:
                        for sub in container_subs:
                            if time.monotonic() >= deadline:
                                truncated = True
                                break
                            if _is_kept_out(sub, home):
                                continue
                            if sub in seen or sub in seen_recent:
                                continue
                            try:
                                sub_mtime = os.stat(sub, follow_symlinks=False).st_mtime
                            except OSError:
                                continue
                            seen_recent.add(sub)
                            raw_recent.append((sub_mtime, sub, plain(os.path.basename(sub), strict=True)))
                    elif child not in seen and child not in seen_recent:
                        seen_recent.add(child)
                        raw_recent.append((mtime, child, plain(entry.name, strict=True)))
                    if truncated:
                        break
        except OSError:
            continue
        if truncated:
            break

    remaining = max(0, limit - len(candidates))
    if len(raw_recent) > remaining:
        truncated = True
    raw_recent.sort(key=lambda item: (-item[0], item[2].lower(), item[1]))
    for mtime, path, _ in raw_recent[:remaining]:
        if time.monotonic() >= deadline:
            truncated = True
            break
        info, part_cut = _inspect_folder(
            path, deadline=deadline, home=home, is_phone=is_phone, dev_roots=dev_roots
        )
        truncated = truncated or part_cut
        if info.mtime < mtime:
            info.mtime = mtime
        if not add_folder(path, source="recent", info=info, partial=part_cut):
            break

    candidates.sort(
        key=lambda c: (0 if c.source == "session" else 1, -c.sort_time, c.name.lower(), c.path)
    )
    return candidates, truncated


async def _kill_and_wait(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=_GIT_KILL_WAIT)
    except (asyncio.TimeoutError, TimeoutError, ProcessLookupError):
        pass


async def _git_open_files(path: str, timeout: float) -> int | None:
    """Counts lines from git status --porcelain, killing the subprocess on timeout."""
    if timeout <= 0:
        return None
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            "-c",
            "core.fsmonitor=false",
            "-c",
            f"core.worktree={path}",
            "status",
            "--porcelain",
            cwd=path,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
        )
    except OSError:
        return None
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (asyncio.TimeoutError, TimeoutError):
        await _kill_and_wait(proc)
        return None
    except asyncio.CancelledError:
        await _kill_and_wait(proc)
        raise
    if proc.returncode != 0:
        return None
    return sum(1 for line in stdout.decode("utf-8", "replace").splitlines() if line.strip())


def _is_under_dev_roots(target_real: str, dev_roots_real: list[str]) -> bool:
    target = Path(target_real)
    for root in dev_roots_real:
        root_path = Path(root)
        if target.is_relative_to(root_path):
            rel = target.relative_to(root_path)
            if 1 <= len(rel.parts) <= 2:
                return True
    return False


def _safe_realpath_and_isdir(path: str, *, volume_key: str = "") -> tuple[str, bool]:
    """Resolves a path and checks isdir, guarding /Volumes/* with drives.watch."""
    drive = volume_key or _volume_name(path)
    watch_path = drives.folder_of(drive) if drive else ""

    def check() -> tuple[str, bool]:
        if watch_path:
            drives.at(watch_path)
        resolved = os.path.realpath(path)
        if watch_path:
            resolved_drive = _volume_name_from_resolved(resolved)
            if resolved_drive and fold_path_part(resolved_drive) != fold_path_part(drive):
                drives.at(drives.folder_of(resolved_drive))
        return resolved, os.path.isdir(resolved)

    if watch_path:
        return drives.watch(check, path=watch_path)
    return check()


def _resolve_for_starters(
    raw_path: str,
    *,
    is_phone: bool,
    sessions: list[SessionSummary],
    home: Path,
) -> tuple[str, bool, list[str] | None]:
    """Validates a starters path and returns (resolved_path, should_walk, dev_roots)."""
    if not raw_path or "\0" in raw_path:
        if is_phone:
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)

    expanded = os.path.expanduser(raw_path)
    if not os.path.isabs(expanded):
        if is_phone:
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
    expanded = collapse_leading_slashes(expanded)
    home_real = os.path.realpath(str(home))

    if is_phone:
        exact_expanded = _clean_exact(expanded)
        raw_session_roots = {
            _clean_exact(session.copy_of or session.workspace_path) for session in sessions
        }
        in_session_raw = exact_expanded in raw_session_roots
        if not in_session_raw and is_guarded_path(expanded, home):
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)

        volume_key, unavailable, _ = _drive_state(expanded)
        if unavailable:
            if in_session_raw:
                raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        try:
            target_real, target_is_dir = _safe_realpath_and_isdir(expanded, volume_key=volume_key)
        except drives.DriveSilent as exc:
            if in_session_raw:
                raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER) from exc
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT) from exc
        except OSError as exc:
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT) from exc

        dev_roots = _dev_roots(home)
        if not in_session_raw:
            if not (
                not is_guarded_path(target_real, home)
                and _is_under_dev_roots(target_real, dev_roots)
            ):
                target_vol_folded = fold_path_part(_volume_name_from_resolved(target_real))
                tcc_roots = tcc_roots_for(home)

                def matches_tcc(parts: list[str]) -> bool:
                    folded = strip_data_prefix(tuple(fold_path_part(p) for p in parts))
                    return any(folded[: len(root)] == root for root in tcc_roots)

                found_session = False
                for session in sessions:
                    root = _clean_exact(session.copy_of or session.workspace_path)
                    root_vol = _volume_name_from_resolved(root)
                    if not root_vol:
                        root_resolved, stopped, hit_limit = walk_links_no_volumes(
                            root, stop_at=matches_tcc
                        )
                        root_vol = _volume_name_from_resolved(root_resolved)
                        if not root_vol and (stopped or hit_limit):
                            continue
                    if root_vol:
                        if not target_vol_folded or fold_path_part(root_vol) != target_vol_folded:
                            continue
                        r_key, r_unavailable, _ = _drive_state(root)
                        if r_unavailable:
                            continue
                        watch_root = drives.folder_of(r_key or root_vol)
                        try:
                            root_real = drives.watch(
                                lambda r=root, w=watch_root: (drives.at(w), os.path.realpath(r))[1],
                                path=watch_root,
                            )
                        except OSError:
                            continue
                    else:
                        if target_vol_folded:
                            continue
                        try:
                            root_real = os.path.realpath(root)
                        except OSError:
                            continue
                    if root_real == target_real:
                        found_session = True
                        break
                if not found_session:
                    raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)

        if target_real == home_real:
            return target_real, False, dev_roots
        if not target_is_dir:
            raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
        return target_real, True, dev_roots

    volume_key, unavailable, _ = _drive_state(expanded)
    if unavailable:
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)

    # On this Mac, avoid walking $HOME itself.
    try:
        target_real, target_is_dir = _safe_realpath_and_isdir(expanded, volume_key=volume_key)
    except OSError as exc:
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER) from exc

    if target_real == home_real:
        return target_real, False, None
    if not target_is_dir:
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
    return target_real, True, None


def _starter(starter_id: str, mode: Literal["ask", "agent"]) -> dict[str, str]:
    return {
        "id": starter_id,
        "label": words.STARTER_LABELS[starter_id],
        "prompt": words.STARTER_PROMPTS[starter_id],
        "mode": mode,
    }


def _starters_for(kind: FolderKind, has_checks: bool, open_files: int) -> list[dict[str, str]]:
    if open_files > 0:
        first = {
            "id": "uncommitted",
            "label": words.continue_uncommitted(open_files),
            "prompt": words.continue_uncommitted_prompt(open_files),
            "mode": "agent",
        }
        if has_checks:
            return [first, _starter("checks", "ask"), _starter("overview", "ask")]
        if kind == "web":
            return [first, _starter("web_colors", "agent"), _starter("web_overview", "ask")]
        return [first, _starter("summarize", "ask"), _starter("overview", "ask")]
    if kind == "web":
        return [
            _starter("web_colors", "agent"),
            _starter("web_mobile", "agent"),
            _starter("web_overview", "ask"),
        ]
    if has_checks:
        return [
            _starter("checks", "ask"),
            _starter("tests", "agent"),
            _starter("overview", "ask"),
        ]
    if kind == "empty":
        return [
            _starter("empty_web", "agent"),
            _starter("empty_python", "agent"),
            _starter("empty_project", "agent"),
        ]
    return [
        _starter("summarize", "ask"),
        _starter("organize", "ask"),
        _starter("overview", "ask"),
    ]


def register_first_start_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    guards = [Depends(require_auth), allow("look")]

    @app.get("/api/workspaces/suggested", dependencies=guards)
    async def suggested_workspaces(request: Request) -> dict[str, Any]:
        database: Database = request.app.state.db
        work: WorkKeeper = request.app.state.work
        # Folders that were made for a question, or for work without a project, are nobody's project.
        sessions = [s for s in await database.list_sessions() if not no_project.is_without(database.db_path, s)]
        home = Path.home()
        deadline = time.monotonic() + SUGGESTED_DEADLINE
        facts_by_session = {
            sid: (record.facts.is_repo, record.facts.open_files)
            for sid, record in work.records.items()
            if not record.is_copy and record.facts is not None
        }
        phone = _is_phone(request)
        candidates, looking = await asyncio.to_thread(
            _collect_candidates,
            sessions,
            facts_by_session,
            home,
            deadline,
            SUGGESTED_LIMIT,
            is_phone=phone,
        )

        top_needing_git = [
            item
            for item in candidates[:SUGGESTED_GIT_TOP]
            if item.has_git and item.open_files is None and not _volume_name(item.path)
        ]
        if top_needing_git:
            counts = await asyncio.gather(
                *(_git_open_files(item.path, SUGGESTED_GIT_TIMEOUT) for item in top_needing_git)
            )
            for item, count in zip(top_needing_git, counts, strict=True):
                item.open_files = count

        return {
            "folders": [
                {
                    "path": item.path,
                    "name": item.name,
                    "short_path": item.short_path,
                    "has_git": item.has_git,
                    "open_files": item.open_files,
                    "kind": item.kind,
                    "updated_at": item.updated_at,
                    "source": item.source,
                }
                for item in candidates
            ],
            "looking": looking,
        }

    @app.get("/api/workspaces/starters", dependencies=guards)
    async def workspace_starters(
        request: Request,
        path: str = Query(..., min_length=1, max_length=4096),
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        sessions = await database.list_sessions()
        home = Path.home()
        phone = _is_phone(request)
        target, should_walk, dev_roots = await asyncio.to_thread(
            _resolve_for_starters, path, is_phone=phone, sessions=sessions, home=home
        )
        if not should_walk:
            return {
                "path": target,
                "has_git": False,
                "open_files": 0,
                "has_checks": False,
                "kind": "other",
                "starters": _starters_for("other", False, 0),
            }

        deadline = time.monotonic() + STARTERS_DEADLINE
        target_vol = _volume_name(target)

        def inspect() -> tuple[_Inspection, bool]:
            if target_vol:
                drives.at(drives.folder_of(target_vol))
            return _inspect_folder(
                target,
                deadline=deadline,
                check_scripts=True,
                home=home,
                is_phone=phone,
                dev_roots=dev_roots,
            )

        try:
            info, truncated = await asyncio.to_thread(
                lambda: drives.watch(inspect, path=drives.folder_of(target_vol)) if target_vol else inspect()
            )
        except drives.DriveSilent:
            return {
                "path": target,
                "has_git": False,
                "open_files": 0,
                "has_checks": False,
                "kind": "other",
                "starters": _starters_for("other", False, 0),
            }

        open_files = 0
        if info.has_git and not truncated and not target_vol and not _drive_unavailable(target, consume_retry=False):
            remaining = min(STARTERS_GIT_TIMEOUT, max(0.0, deadline - time.monotonic()))
            count = await _git_open_files(target, remaining)
            open_files = count if count is not None else 0

        if truncated:
            kind: FolderKind = "other" if info.kind == "empty" else info.kind
            return {
                "path": target,
                "has_git": info.has_git,
                "open_files": open_files,
                "has_checks": info.has_checks,
                "kind": kind,
                "starters": _starters_for("other", False, 0),
            }

        return {
            "path": target,
            "has_git": info.has_git,
            "open_files": open_files,
            "has_checks": info.has_checks,
            "kind": info.kind,
            "starters": _starters_for(info.kind, info.has_checks, open_files),
        }
