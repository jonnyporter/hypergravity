"""Keeps what a model has read on the disk, with closed 8-bit parts in files of their own.

Each closed part is written once under `<model>/parts/` and shared by conversations that name it.
A conversation file holds only the open rest, the marks, and the list of its part IDs.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import struct
import threading
import time
import zlib
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

from ..config import _write_private_file
from . import keep

logger = logging.getLogger(__name__)

_PARTS = "parts"
_PART_SUFFIX = ".part"
# Matches safetensors' own 100 MiB header limit so 1M-token conversations are never misread.
_MAX_HEADER = 100 * 1024 * 1024
_PART_ID_RE = re.compile(r"^[a-f0-9]{1,64}$")
_PART_FILE_RE = re.compile(r"^([a-f0-9]{1,64})\.[a-f0-9]{8}\.part$")
_READ_FILE_RE = re.compile(r"^([a-f0-9]{32})\.[a-f0-9]{8}\.read$")


def is_part_file(name: str, part_id: str) -> bool:
    match = _PART_FILE_RE.fullmatch(name)
    return bool(match and match.group(1) == part_id)


def parts_in(file: Path) -> list[str] | None:
    """Closed part IDs named in a safetensors file, empty for other files, `None` when malformed."""
    try:
        with file.open("rb") as data:
            file_size = os.fstat(data.fileno()).st_size
            head = data.read(8)
            if len(head) < 8:
                return []
            size = struct.unpack("<Q", head)[0]
            if size > _MAX_HEADER:
                # An oversized safetensors header must not be misread as having no parts.
                if 8 + size <= file_size and data.read(1) == b"{":
                    return None
                return []
            if size < 2 or 8 + size > file_size:
                return []
            raw = data.read(size)
        if len(raw) < size:
            return []
        try:
            header = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None if raw.startswith(b"{") else []
    except OSError:
        return []
    meta = header.get("__metadata__") if isinstance(header, dict) else None
    raw_parts = meta.get("parts") if isinstance(meta, dict) else None
    if raw_parts is None:
        return []
    if not isinstance(raw_parts, str):
        return None
    try:
        listed = json.loads(raw_parts)
    except ValueError:
        return None
    if not isinstance(listed, list) or not all(isinstance(pid, str) and _PART_ID_RE.fullmatch(pid) for pid in listed):
        return None
    return listed


class Kept(keep.Kept):
    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self._lock = threading.RLock()
        # Refcounts of `(model_dir, part_id)` pinned by in-flight saves so `forget` cannot drop them.
        self._pinned: dict[tuple[str, str], int] = {}

    def pin_parts(self, model: str) -> set[str]:
        """Snapshots kept parts for `model` and pins them until `unpin_parts`."""
        with self._lock:
            found = self.parts_of(model)
            key = self._model(model).name
            for pid in found:
                self._pinned[(key, pid)] = self._pinned.get((key, pid), 0) + 1
            return found

    def unpin_parts(self, model: str, parts: Iterable[str]) -> None:
        """Releases parts pinned by `pin_parts` and sweeps any no longer referenced."""
        with self._lock:
            folder = self._model(model)
            key = folder.name
            released = False
            for pid in parts:
                count = self._pinned.get((key, pid), 0)
                if count <= 1:
                    if self._pinned.pop((key, pid), None) is not None:
                        released = True
                else:
                    self._pinned[(key, pid)] = count - 1
            if released and folder.is_dir():
                self._sweep_parts(folder)

    def _pinned_in(self, folder: Path) -> set[str]:
        return {pid for (name, pid) in self._pinned if name == folder.name}

    def parts_of(self, model: str) -> set[str]:
        """Closed parts already kept on the disk for this model."""
        with self._lock:
            parts_folder = self._model(model) / _PARTS
            found: set[str] = set()
            try:
                if parts_folder.is_symlink() or not parts_folder.is_dir():
                    return found
                for file in list(parts_folder.iterdir()):
                    match = _PART_FILE_RE.fullmatch(file.name)
                    if not match or file.is_symlink():
                        continue
                    pid = match.group(1)
                    if self._part_is_whole(file, model, pid):
                        found.add(pid)
                    else:
                        file.unlink(missing_ok=True)
            except OSError:
                return found
            return found

    def kept_parts_bytes(self, model: str, conversation: str) -> int:
        """Bytes of closed parts already kept for this conversation."""
        with self._lock:
            folder = self._model(model)
            parts_folder = folder / _PARTS
            try:
                if folder.is_symlink() or parts_folder.is_symlink() or not parts_folder.is_dir():
                    return 0
                for file in folder.glob(keep._pattern(conversation)):
                    if file.is_symlink():
                        continue
                    part_ids = parts_in(file)
                    if not part_ids:
                        return 0
                    return sum(
                        part.stat().st_size for pid in dict.fromkeys(part_ids)
                        if (part := _find_part(parts_folder, pid)) is not None
                    )
            except OSError:
                return 0
            return 0

    def bytes_of(self, file: Path) -> int:
        """Bytes of a kept conversation, its closed parts included."""
        with self._lock:
            try:
                total = file.stat().st_size
            except OSError:
                return 0
            part_ids = parts_in(file)
            if not part_ids:
                return total
            parts_folder = file.parent / _PARTS
            for pid in dict.fromkeys(part_ids):
                if (part := _find_part(parts_folder, pid)) is not None:
                    with suppress(OSError):
                        total += part.stat().st_size
            return total

    def find(self, model: str, conversation: str) -> Path | None:
        with self._lock:
            folder = self._model(model)
            try:
                if not folder.is_symlink() and not self._note(conversation).exists():
                    for file in folder.glob(keep._pattern(conversation)):
                        if not file.is_symlink() and self._is_whole(file, model, conversation):
                            part_ids = parts_in(file)
                            if part_ids is not None and self._parts_are_whole(folder, model, part_ids):
                                # The oldest go first, and this one is used.
                                os.utime(file)
                                self._checked[file] = keep._marks(file)
                                return file
                        self._drop(file)
            except OSError:
                return None
            return None

    def discard(self, file: Path) -> None:
        """Removes a broken conversation file, and any parts that only it named."""
        with self._lock:
            self._drop(file)

    def _drop(self, file: Path) -> None:
        self._checked.pop(file, None)
        file.unlink(missing_ok=True)
        self._sweep_parts(file.parent)

    def _part_is_whole(self, file: Path, model: str, part_id: str) -> bool:
        try:
            marks = keep._marks(file)
        except OSError:
            self._checked.pop(file, None)
            return False
        if self._checked.get(file) == marks:
            return True
        if file.name == _part_name(file, model, part_id):
            self._checked[file] = marks
            return True
        self._checked.pop(file, None)
        return False

    def _parts_are_whole(self, folder: Path, model: str, part_ids: list[str]) -> bool:
        if not part_ids:
            return True
        parts_folder = folder / _PARTS
        if parts_folder.is_symlink() or not parts_folder.is_dir():
            return False
        for pid in dict.fromkeys(part_ids):
            part = _find_part(parts_folder, pid)
            if part is None or part.is_symlink():
                return False
            if not self._part_is_whole(part, model, pid):
                part.unlink(missing_ok=True)
                return False
        return True

    def has_room(self, size: int, limit: int, *, new: int | None = None) -> bool:
        """Whether a conversation of `size` bytes can be kept when `new` bytes are written now."""
        with self._lock:
            writing = size if new is None else new
            now = keep._minute()
            # What is written down for a time that is still to come is from a clock that was wrong.
            self._written = {m: n for m, n in self._written.items() if now - 24 * 60 < m <= now}
            if sum(self._written.values()) + writing > keep._A_DAY:
                return False
            try:
                free = shutil.disk_usage(self.folder.parent).free
            except OSError:
                return False
            return 0 < limit >= size and free - writing > keep._DISK_RESERVE

    def _record_written(self, amount: int) -> None:
        if amount <= 0:
            return
        minute = keep._minute()
        self._written[minute] = self._written.get(minute, 0) + amount
        _write_private_file(self._usage, json.dumps(self._written))

    def take(self, file: Path, model: str, conversation: str, limit: int) -> bool:
        """Moves a file and any new closed parts here that an engine has written, and makes room."""
        parts_src = file.with_suffix(".parts")
        folder = self._model(model)
        parts_folder = folder / _PARTS
        try:
            with self._lock:
                self._make_folder(folder)
                os.chmod(file, 0o600)
                file_bytes = file.stat().st_size
                staged_bytes = _staged_bytes(parts_src)
                part_ids = parts_in(file)
                if part_ids is None:
                    self._record_written(file_bytes + staged_bytes)
                    return False
                new_parts: list[tuple[str, Path, int]] = []
                existing_bytes = 0
                has_parts_dir = parts_folder.is_dir() and not parts_folder.is_symlink()
                for pid in dict.fromkeys(part_ids):
                    existing = _find_part(parts_folder, pid) if has_parts_dir else None
                    if existing is not None and not existing.is_symlink() and self._part_is_whole(existing, model, pid):
                        existing_bytes += existing.stat().st_size
                        continue
                    if existing is not None:
                        existing.unlink(missing_ok=True)
                    src = parts_src / f"{pid}.safetensors"
                    if not src.is_file() or src.is_symlink():
                        self._record_written(file_bytes + staged_bytes)
                        return False
                    os.chmod(src, 0o600)
                    new_parts.append((pid, src, src.stat().st_size))
                new_bytes = sum(size for _, _, size in new_parts)
                written_now = file_bytes + max(staged_bytes, new_bytes)
                total_size = file_bytes + new_bytes + existing_bytes
                has_room = self.has_room(total_size, limit, new=written_now)
                # The disk was used, whether the file is kept or not.
                self._record_written(written_now)
                if not file_bytes or not has_room or self._note(conversation).exists():
                    return False
                if new_parts:
                    parts_folder.mkdir(exist_ok=True, mode=0o700)
                    for pid, src, _ in new_parts:
                        part_place = parts_folder / _part_name(src, model, pid)
                        part_half = part_place.with_suffix(".half")
                        try:
                            shutil.move(src, part_half)
                            os.replace(part_half, part_place)
                        finally:
                            part_half.unlink(missing_ok=True)
                        self._checked[part_place] = keep._marks(part_place)
                # On another volume this copies it, so a half copied file must not have the right name.
                place = folder / keep._name(file, model, conversation)
                half = place.with_suffix(".half")
                try:
                    shutil.move(file, half)
                    os.replace(half, place)
                finally:
                    half.unlink(missing_ok=True)
                gone = self._note(conversation).exists()
                for older in folder.glob(keep._pattern(conversation)):
                    if gone or older != place:
                        self._checked.pop(older, None)
                        older.unlink(missing_ok=True)
                if gone:
                    self._sweep_parts(folder)
                    return False
                self._checked[place] = keep._marks(place)
                self.clean(limit)
                return True
        except OSError as exc:
            logger.warning("What was read could not be kept: %s", exc)
            with self._lock, suppress(OSError):
                if folder.is_dir():
                    self._sweep_parts(folder)
            return False
        finally:
            file.unlink(missing_ok=True)
            if parts_src.is_dir():
                shutil.rmtree(parts_src, ignore_errors=True)

    def _remove(self, conversation: str) -> None:
        with self._lock:
            for folder in self._models():
                removed = False
                for file in folder.glob(keep._pattern(conversation)):
                    self._checked.pop(file, None)
                    file.unlink(missing_ok=True)
                    removed = True
                if removed:
                    self._sweep_parts(folder)

    def _sweep_parts(self, folder: Path) -> None:
        """Deletes part files in `folder` that no conversation file or in-flight save names."""
        parts_folder = folder / _PARTS
        if parts_folder.is_symlink() or not parts_folder.is_dir():
            return
        used = self._pinned_in(folder)
        try:
            for file in folder.iterdir():
                if file.is_file() and not file.is_symlink() and _READ_FILE_RE.fullmatch(file.name):
                    used.update(parts_in(file) or ())
            for part in list(parts_folder.iterdir()):
                match = _PART_FILE_RE.fullmatch(part.name)
                if match and match.group(1) not in used:
                    self._checked.pop(part, None)
                    part.unlink(missing_ok=True)
            with suppress(OSError):
                parts_folder.rmdir()
        except OSError:
            return

    def clean(self, limit: int, *, restarting: bool = False) -> None:
        """Removes what is old, unreferenced parts, and the oldest conversations when over limit."""
        with self._lock:
            now = time.time()
            for note in self.folder.glob("*" + keep._GONE) if restarting else ():
                for file in self.folder.glob(f"*/{note.stem}.*"):
                    file.unlink(missing_ok=True)
                note.unlink(missing_ok=True)
            entries: list[tuple[int, int, Path, list[Path]]] = []
            part_sizes: dict[Path, int] = {}
            pinned_paths: set[Path] = set()
            for folder in self._models():
                parts_folder = folder / _PARTS
                by_id = self._scan_parts(parts_folder, part_sizes, now, restarting)
                pinned_paths.update(by_id[pid] for pid in self._pinned_in(folder) if pid in by_id)
                entries.extend(self._scan_reads(folder, parts_folder, by_id, now, restarting))
            used = 0
            kept_parts: set[Path] = set()
            over = False
            for _, size, file, part_files in sorted(entries, key=lambda e: e[0], reverse=True):
                extra = size + sum(part_sizes[p] for p in part_files if p not in kept_parts)
                if over or used + extra > limit:
                    over = True
                    self._checked.pop(file, None)
                    file.unlink(missing_ok=True)
                else:
                    used += extra
                    kept_parts.update(part_files)
            for part in part_sizes:
                if part not in kept_parts and part not in pinned_paths:
                    self._checked.pop(part, None)
                    part.unlink(missing_ok=True)
            for folder in self._models():
                with suppress(OSError):
                    (folder / _PARTS).rmdir()
                with suppress(OSError):
                    folder.rmdir()

    def _scan_parts(
        self, parts_folder: Path, part_sizes: dict[Path, int], now: float, restarting: bool
    ) -> dict[str, Path]:
        by_id: dict[str, Path] = {}
        if parts_folder.is_symlink():
            parts_folder.unlink(missing_ok=True)
            return by_id
        if not parts_folder.is_dir():
            return by_id
        for part in list(parts_folder.iterdir()):
            if part.is_symlink():
                part.unlink(missing_ok=True)
                continue
            try:
                stat = part.stat()
            except OSError:
                continue
            if part.is_dir():
                continue
            is_whole = part.suffix == _PART_SUFFIX
            if not restarting and not is_whole and now - stat.st_mtime < 3600:
                continue
            match = _PART_FILE_RE.fullmatch(part.name)
            if not match:
                part.unlink(missing_ok=True)
                continue
            pid = match.group(1)
            if pid in by_id:
                prev = by_id[pid]
                if stat.st_mtime_ns > prev.stat().st_mtime_ns:
                    part_sizes.pop(prev, None)
                    prev.unlink(missing_ok=True)
                    by_id[pid] = part
                    part_sizes[part] = stat.st_size
                else:
                    part.unlink(missing_ok=True)
            else:
                by_id[pid] = part
                part_sizes[part] = stat.st_size
        return by_id

    def _scan_reads(
        self, folder: Path, parts_folder: Path, by_id: dict[str, Path], now: float, restarting: bool
    ) -> list[tuple[int, int, Path, list[Path]]]:
        by_conv: dict[str, tuple[int, int, Path, list[Path]]] = {}
        for file in list(folder.iterdir()):
            if file == parts_folder:
                continue
            if file.is_symlink():
                file.unlink(missing_ok=True)
                continue
            try:
                stat = file.stat()
            except OSError:
                continue
            if file.is_dir():
                continue
            is_whole = file.suffix == keep._SUFFIX
            if not restarting and not is_whole and now - stat.st_mtime < 3600:
                continue
            match = _READ_FILE_RE.fullmatch(file.name)
            if not match or now - stat.st_mtime > keep._OLDEST:
                file.unlink(missing_ok=True)
                continue
            part_ids = parts_in(file)
            if part_ids is None:
                file.unlink(missing_ok=True)
                continue
            unique_ids = list(dict.fromkeys(part_ids))
            if any(pid not in by_id for pid in unique_ids):
                file.unlink(missing_ok=True)
                continue
            conv_key = match.group(1)
            entry = (stat.st_mtime_ns, stat.st_size, file, [by_id[pid] for pid in unique_ids])
            if conv_key in by_conv:
                prev = by_conv[conv_key]
                if entry[0] >= prev[0]:
                    prev[2].unlink(missing_ok=True)
                    by_conv[conv_key] = entry
                else:
                    file.unlink(missing_ok=True)
            else:
                by_conv[conv_key] = entry
        return list(by_conv.values())

    def size(self) -> int:
        with self._lock:
            total = 0
            for folder in self._models():
                for entry in folder.iterdir():
                    try:
                        if entry.is_dir() and not entry.is_symlink() and entry.name == _PARTS:
                            total += sum(f.stat().st_size for f in entry.iterdir() if f.is_file())
                        elif entry.is_file():
                            total += entry.stat().st_size
                    except OSError:
                        continue
            return total


def _staged_bytes(parts_src: Path) -> int:
    if parts_src.is_symlink() or not parts_src.is_dir():
        return 0
    total = 0
    for entry in parts_src.iterdir():
        with suppress(OSError):
            if not entry.is_symlink() and entry.is_file():
                total += entry.stat().st_size
    return total


def _find_part(parts_folder: Path, part_id: str) -> Path | None:
    try:
        for file in parts_folder.glob(f"{part_id}.*{_PART_SUFFIX}"):
            if is_part_file(file.name, part_id):
                return file
    except OSError:
        return None
    return None


def _part_name(file: Path, model: str, part_id: str) -> str:
    check = zlib.crc32(f"{model}\0part\0{part_id}\0".encode())
    piece = bytearray(4 * 1024 * 1024)
    view = memoryview(piece)
    with file.open("rb", buffering=0) as data:
        while size := data.readinto(piece):
            check = zlib.crc32(view[:size], check)
    return f"{part_id}.{check:08x}{_PART_SUFFIX}"
