"""Private per-session storage for before, after, and recording proof files."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .. import platform
from ..config import get_db_path
from ..git_work import TOOL_FOLDERS
from ..models import ProofSummary
from ..platform import at
from ..work import ProofRecord, is_proof_stale

ProofKind = Literal["before", "after", "recording"]

MAX_PROOF_ARTIFACT_BYTES = 20 * 1024 * 1024
MAX_SESSION_PROOF_BYTES = 50 * 1024 * 1024

_JPEG_MAGIC = b"\xff\xd8\xff"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_TMP_ARTIFACT_RE = re.compile(
    r"^\.[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.(?:jpg|mp4)\.(?:pruning\.)?[A-Za-z0-9_-]+\.tmp$"
)
_STALE_TMP_SECONDS = 5 * 60
_SKIP_DIRS = TOOL_FOLDERS | {".git", ".hypergravity"}
_KIND_FORMAT: dict[str, tuple[str, str]] = {
    "before": ("jpg", "image/jpeg"),
    "after": ("jpg", "image/jpeg"),
    "recording": ("mp4", "video/mp4"),
}
_EXT_MEDIA_TYPE: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".mp4": "video/mp4",
}
_LOCKS_GUARD = threading.Lock()
_SESSION_LOCKS: dict[tuple[Path, str], list[Any]] = {}


def _name_key(name: str) -> str:
    # `os.path.normcase` is a no-op on macOS even on default case-insensitive APFS.
    return name.casefold() if sys.platform == "darwin" else os.path.normcase(name)


def _restore_backups(backups: list[tuple[Path, Path]]) -> None:
    for original, backup in reversed(backups):
        if backup.exists() and not original.exists():
            with suppress(OSError):
                os.replace(backup, original)


def _cleanup_stale_tmp(session_dir: Path) -> None:
    cutoff = time.time() - _STALE_TMP_SECONDS
    for child in session_dir.iterdir():
        if not _TMP_ARTIFACT_RE.fullmatch(child.name) or child.is_symlink():
            continue
        try:
            info = child.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        if info.st_mtime < cutoff:
            with suppress(OSError):
                child.unlink(missing_ok=True)


@contextmanager
def _hold_session_lock(base: Path, safe_session: str) -> Iterator[None]:
    """Serialize writes, prunes, and deletes for one proof session folder."""
    key = (base.resolve(), safe_session.casefold())
    with _LOCKS_GUARD:
        slot = _SESSION_LOCKS.get(key)
        if slot is None:
            slot = [threading.Lock(), 0]
            _SESSION_LOCKS[key] = slot
        slot[1] += 1
        lock: threading.Lock = slot[0]
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _LOCKS_GUARD:
            slot[1] -= 1
            if slot[1] == 0 and _SESSION_LOCKS.get(key) is slot:
                del _SESSION_LOCKS[key]


@dataclass(frozen=True)
class SavedProofArtifact:
    artifact_id: str
    kind: ProofKind
    ext: str
    media_type: str
    path: Path
    size_bytes: int
    pruned: tuple[str, ...] = ()


def proof_root() -> Path:
    """Return the proof folder beside the database (`~/.hypergravity/proof` by default)."""
    return get_db_path().parent / "proof"


def _validate_id(value: str, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or ".." in value
        or "/" in value
        or "\\" in value
        or "\x00" in value
        or not _SAFE_ID_RE.fullmatch(value)
    ):
        raise ValueError(f"Invalid {label}.")
    return value


def validate_session_id(session_id: str) -> str:
    """Reject empty, separator, dot-segment, or otherwise unsafe session identifiers."""
    return _validate_id(session_id, "session ID")


def validate_artifact_id(artifact_id: str) -> str:
    """Reject empty, separator, dot-segment, or otherwise unsafe artifact identifiers."""
    return _validate_id(artifact_id, "artifact ID")


def _session_dir(session_id: str, root: Path | None = None) -> tuple[Path, Path]:
    safe_session = validate_session_id(session_id)
    base = proof_root() if root is None else Path(root)
    if base.is_symlink():
        raise ValueError("Proof root cannot be a symlink.")
    target = base / safe_session
    if target.is_symlink():
        raise ValueError("Session proof directory cannot be a symlink.")
    if target.resolve().parent != base.resolve():
        raise ValueError("Invalid session ID.")
    return base, target


def _has_valid_magic(kind: ProofKind, data: bytes) -> bool:
    if kind in ("before", "after"):
        return len(data) >= 3 and data[:3] == _JPEG_MAGIC
    return len(data) >= 12 and data[4:8] == b"ftyp"


def _ensure_private_dir(path: Path) -> None:
    if path.is_symlink():
        raise ValueError("Proof directory cannot be a symlink.")
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _write_private_bytes(dest: Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dest.name}.",
        suffix=".tmp",
        dir=str(dest.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        platform.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        at.replace(tmp_path, dest)
        os.chmod(dest, 0o600)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def save_artifact(
    session_id: str,
    kind: ProofKind,
    data: bytes,
    *,
    artifact_id: str | None = None,
    pinned_ids: Collection[str] = (),
    max_session_bytes: int = MAX_SESSION_PROOF_BYTES,
    max_artifact_bytes: int = MAX_PROOF_ARTIFACT_BYTES,
    root: Path | None = None,
) -> SavedProofArtifact:
    """Validate and atomically write a proof JPEG or MP4 with mode 0600, then enforce the session cap."""
    fmt = _KIND_FORMAT.get(kind)
    if fmt is None:
        raise ValueError(f"Unsupported proof kind: {kind!r}")
    if not data:
        raise ValueError("Proof file is empty.")
    if len(data) > max_artifact_bytes:
        raise ValueError(f"Proof artifact exceeds {max_artifact_bytes} bytes.")
    if not _has_valid_magic(kind, data):
        expected = "JPEG" if fmt[0] == "jpg" else "MP4"
        raise ValueError(f"Proof artifact is not a valid {expected} file.")

    ext, media_type = fmt
    safe_session = validate_session_id(session_id)
    safe_artifact = validate_artifact_id(
        f"p_{uuid.uuid4().hex[:12]}" if artifact_id is None else artifact_id
    )
    base, _ = _session_dir(safe_session, root)
    with _hold_session_lock(base, safe_session):
        base, session_dir = _session_dir(safe_session, root)
        dest = session_dir / f"{safe_artifact}.{ext}"
        if dest.is_symlink():
            raise ValueError("Proof artifact path cannot be a symlink.")
        if dest.exists() and not stat.S_ISREG(dest.lstat().st_mode):
            raise ValueError("Proof artifact path is not a regular file.")

        protected = {safe_artifact, *pinned_ids}
        backups: list[tuple[Path, Path]] = []
        # Stage pruned files as hidden backups so a failed write restores them.
        pruned = _prune_dir(
            session_dir,
            pinned=protected,
            max_bytes=max_session_bytes,
            reserve_bytes=len(data),
            exclude_ids=(safe_artifact,),
            backups=backups,
        )

        try:
            _ensure_private_dir(base)
            _ensure_private_dir(session_dir)
            _write_private_bytes(dest, data)
        except BaseException:
            _restore_backups(backups)
            raise

        for _, backup in backups:
            with suppress(OSError):
                backup.unlink(missing_ok=True)

        # Remove any stale file under the same artifact ID with the other extension only after replace succeeds.
        other_ext = "mp4" if ext == "jpg" else "jpg"
        other = session_dir / f"{safe_artifact}.{other_ext}"
        if other.exists() and not other.is_symlink():
            other.unlink(missing_ok=True)

    return SavedProofArtifact(
        artifact_id=safe_artifact,
        kind=kind,
        ext=ext,
        media_type=media_type,
        path=dest,
        size_bytes=len(data),
        pruned=tuple(pruned),
    )


def _prune_dir(
    session_dir: Path,
    *,
    pinned: set[str],
    max_bytes: int,
    reserve_bytes: int = 0,
    exclude_ids: Collection[str] = (),
    backups: list[tuple[Path, Path]] | None = None,
) -> list[str]:
    if not session_dir.exists():
        if reserve_bytes > max_bytes:
            raise ValueError(f"Proof session storage exceeds {max_bytes} bytes.")
        return []
    if not session_dir.is_dir():
        raise ValueError("Session proof path is not a directory.")

    _cleanup_stale_tmp(session_dir)

    excluded = {_name_key(item) for item in exclude_ids}
    pinned_keys = {_name_key(item) for item in pinned}
    entries: list[tuple[int, str, Path, int]] = []
    total = 0
    replacing = 0
    pinned_other = 0
    for child in session_dir.iterdir():
        if child.name.startswith(".") or child.suffix not in _EXT_MEDIA_TYPE or child.is_symlink():
            continue
        try:
            info = child.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        total += info.st_size
        stem_key = _name_key(child.stem)
        if stem_key in excluded:
            replacing += info.st_size
        elif stem_key in pinned_keys:
            pinned_other += info.st_size
        entries.append((info.st_mtime_ns, child.stem, child, info.st_size))

    if reserve_bytes > 0 and pinned_other + reserve_bytes > max_bytes:
        raise ValueError(f"Proof session storage exceeds {max_bytes} bytes.")

    effective_total = total - replacing + reserve_bytes
    if effective_total <= max_bytes:
        return []

    removed: list[str] = []
    try:
        for _, artifact_id, path, size in sorted(entries, key=lambda item: (item[0], item[1])):
            if effective_total <= max_bytes:
                break
            stem_key = _name_key(artifact_id)
            if stem_key in pinned_keys or stem_key in excluded:
                continue
            if backups is not None:
                backup = path.parent / f".{path.name}.pruning.{uuid.uuid4().hex[:8]}.tmp"
                try:
                    os.replace(path, backup)
                except FileNotFoundError:
                    continue
                backups.append((path, backup))
            else:
                try:
                    path.unlink()
                except FileNotFoundError:
                    continue
            effective_total -= size
            removed.append(artifact_id)
    except BaseException:
        if backups is not None:
            _restore_backups(backups)
        raise
    return removed


def prune_session(
    session_id: str,
    *,
    pinned_ids: Collection[str] = (),
    max_bytes: int = MAX_SESSION_PROOF_BYTES,
    root: Path | None = None,
) -> list[str]:
    """Delete oldest unpinned proof files until the session directory fits within `max_bytes`."""
    safe_session = validate_session_id(session_id)
    base, _ = _session_dir(safe_session, root)
    with _hold_session_lock(base, safe_session):
        _, session_dir = _session_dir(safe_session, root)
        return _prune_dir(session_dir, pinned=set(pinned_ids), max_bytes=max_bytes)


def artifact_path(
    session_id: str,
    artifact_id: str,
    *,
    root: Path | None = None,
) -> Path | None:
    """Locate a stored regular proof file for `(session_id, artifact_id)`, or None."""
    safe_artifact = validate_artifact_id(artifact_id)
    _, session_dir = _session_dir(session_id, root)
    if not session_dir.is_dir():
        return None
    dir_resolved = session_dir.resolve()
    for ext in ("jpg", "mp4"):
        candidate = session_dir / f"{safe_artifact}.{ext}"
        if candidate.is_symlink():
            continue
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode) and candidate.resolve().parent == dir_resolved:
            return candidate
    return None


def read_artifact(
    session_id: str,
    artifact_id: str,
    *,
    root: Path | None = None,
) -> tuple[bytes, str] | None:
    """Read `(bytes, media_type)` for a stored proof file without following symlinks."""
    path = artifact_path(session_id, artifact_id, root=root)
    if path is None:
        return None
    try:
        fd = at.open(path, os.O_RDONLY | at.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        data = handle.read()
    return data, _EXT_MEDIA_TYPE[path.suffix]


def delete_session(session_id: str, *, root: Path | None = None) -> bool:
    """Validate `session_id` has no traversal segments and remove its proof folder."""
    safe_session = validate_session_id(session_id)
    base, _ = _session_dir(safe_session, root)
    with _hold_session_lock(base, safe_session):
        base, target = _session_dir(safe_session, root)
        if not base.exists() or not target.exists():
            return False
        if not target.is_dir():
            raise ValueError("Session proof path is not a directory.")
        shutil.rmtree(target)
        return True


def folder_tree_digest(folder: str | Path) -> str:
    """Compute a prefixed file-list digest for non-Git folders without reading file contents."""
    root = Path(folder)
    if not root.is_dir():
        return ""
    hasher = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in _SKIP_DIRS)
        rel_dir = Path(dirpath).relative_to(root)
        for name in sorted(filenames):
            full = Path(dirpath) / name
            try:
                info = full.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            rel = name if rel_dir == Path(".") else f"{rel_dir.as_posix()}/{name}"
            hasher.update(f"{rel}\0{info.st_size}\0{info.st_mtime_ns}\n".encode("utf-8"))
    return f"dir:{hasher.hexdigest()}"


def apply_proof_capture(
    existing: ProofRecord | None,
    *,
    kind: ProofKind,
    artifact_id: str,
    tree: str | None = None,
    source: str | None = None,
    size: str | None = None,
    captured_at: str | None = None,
    had_sign_in: bool = False,
) -> ProofRecord:
    """Return an updated `ProofRecord` keeping `had_sign_in` sticky across captures."""
    safe_artifact = validate_artifact_id(artifact_id)
    base = existing.model_copy() if existing is not None else ProofRecord()
    stamp = captured_at or _utc_now()
    # Keep Mac-only protection while any retained artifact may have been captured signed in.
    signed_in = base.had_sign_in or had_sign_in
    updates: dict[str, object] = {
        "source": source if source is not None else base.source,
        "size": size if size is not None else base.size,
        "captured_at": stamp,
        "had_sign_in": signed_in,
    }
    if kind == "before":
        updates["before_id"] = safe_artifact
        updates["before_tree"] = tree
    elif kind == "after":
        updates["after_id"] = safe_artifact
        updates["after_tree"] = tree
    elif kind == "recording":
        updates["recording_id"] = safe_artifact
        updates["recording_tree"] = tree
    else:
        raise ValueError(f"Unsupported proof kind: {kind!r}")
    return base.model_copy(update=updates)


def proof_summary(
    session_id: str,
    proof: ProofRecord | None,
    *,
    current_tree: str | None = None,
) -> ProofSummary | None:
    """Build the API summary for a session's proof record, or None when empty."""
    if proof is None:
        return None
    if proof.before_id is None and proof.after_id is None and proof.recording_id is None:
        return None
    safe_session = validate_session_id(session_id)

    def url_for(artifact_id: str | None) -> str | None:
        if artifact_id is None:
            return None
        return f"/api/sessions/{safe_session}/proof/{validate_artifact_id(artifact_id)}"

    return ProofSummary(
        before_url=url_for(proof.before_id),
        after_url=url_for(proof.after_id),
        recording_url=url_for(proof.recording_id),
        before_tree=proof.before_tree,
        after_tree=proof.after_tree,
        is_stale=is_proof_stale(proof, current_tree),
        captured_at=proof.captured_at,
        had_sign_in=proof.had_sign_in,
    )
