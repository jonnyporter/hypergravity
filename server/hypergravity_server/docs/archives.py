"""Read-only `zip` and `tar` archive inspection without extracting to disk."""

from __future__ import annotations

import bz2
import gzip
import io
import lzma
import os
import stat
import struct
import tarfile
import zipfile
import zlib
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import IO, Any

from .. import words
from ..files import text as texts
from ..files.hiding import looks_secret, names_only
from ..files.spots import Refused, refused
from ..platform import at
from .ooxml_safe import member_name

DEFAULT_ARCHIVE_LIMIT = 200
MAX_ARCHIVE_LIMIT = 500
MAX_ARCHIVE_ENTRIES = 10_000
MAX_ENTRY_BYTES = 256 * 1024
MAX_COMPRESSION_RATIO = 100
# Allows empty tar EOF block padding on small valid compressed tar archives without disabling bomb checks.
_MIN_TAR_STREAM_BYTES = 64 * 1024
_LOCAL_HEADER = struct.Struct("<4s2B4HL2L2H")
_LOCAL_SIG = b"PK\x03\x04"
_ZIP_READ_CHUNK = 4096

_TAR_FORMATS: tuple[tuple[str, str], ...] = (
    (".tar.gz", "tar.gz"),
    (".tgz", "tar.gz"),
    (".tar.bz2", "tar.bz2"),
    (".tar.xz", "tar.xz"),
    (".tar", "tar"),
)


class _DecompressionBomb(Exception):
    pass


class _BoundedStream:
    """Wraps a compressed tar stream and aborts once decoded bytes exceed `limit`."""

    def __init__(self, stream: IO[bytes], limit: int) -> None:
        self._stream = stream
        self._limit = limit
        self._read = 0

    def read(self, size: int = -1) -> bytes:
        remaining = self._limit - self._read
        if remaining < 0:
            raise _DecompressionBomb
        to_read = remaining + 1 if size < 0 else min(size, remaining + 1)
        chunk = self._stream.read(to_read)
        self._read += len(chunk)
        if self._read > self._limit:
            raise _DecompressionBomb
        return chunk


@dataclass(frozen=True)
class ArchiveItem:
    """One metadata entry from a `zip` or `tar` listing."""

    path: str
    size: int
    compressed_size: int | None
    modified_at: str | None
    is_dir: bool
    is_symlink: bool
    is_safe: bool
    unsafe_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size": self.size,
            "compressed_size": self.compressed_size,
            "modified_at": self.modified_at,
            "is_dir": self.is_dir,
            "is_symlink": self.is_symlink,
            "is_safe": self.is_safe,
            "unsafe_reason": self.unsafe_reason,
        }


@dataclass(frozen=True)
class ArchiveListing:
    """One paged slice of archive member metadata."""

    format: str
    entries: list[ArchiveItem]
    total_entries: int
    offset: int
    is_complete: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "entries": [entry.to_dict() for entry in self.entries],
            "total_entries": self.total_entries,
            "offset": self.offset,
            "is_complete": self.is_complete,
        }


@dataclass(frozen=True)
class ArchiveEntry:
    """Decoded text content of one safe archive member."""

    path: str
    text: str
    size: int
    compressed_size: int | None
    is_redacted: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "text": self.text,
            "size": self.size,
            "compressed_size": self.compressed_size,
            "is_redacted": self.is_redacted,
        }


def archive_format(path: str | os.PathLike[str]) -> str | None:
    lower = os.path.basename(os.fspath(path)).lower()
    if lower.endswith(".zip"):
        return "zip"
    for suffix, fmt in _TAR_FORMATS:
        if lower.endswith(suffix):
            return fmt
    return None


def list_archive(
    path: str | os.PathLike[str],
    *,
    offset: int = 0,
    limit: int = DEFAULT_ARCHIVE_LIMIT,
) -> ArchiveListing:
    """Lists archive entries without extracting, capped at `MAX_ARCHIVE_ENTRIES` scanned items."""
    raw_path = os.fspath(path)
    fmt = archive_format(raw_path)
    if fmt is None:
        raise Refused(415, words.ARCHIVE_UNSUPPORTED)
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(int(limit), MAX_ARCHIVE_LIMIT))
    fh, info = _open_regular(raw_path)
    try:
        if fmt == "zip":
            return _list_zip(fh, info.st_size, fmt, safe_offset, safe_limit)
        return _list_tar(fh, info.st_size, fmt, safe_offset, safe_limit)
    finally:
        fh.close()


def read_archive_entry(path: str | os.PathLike[str], member: str) -> ArchiveEntry:
    """Reads one safe text member up to 256 KB and 100:1 compression ratio without extracting."""
    raw_path = os.fspath(path)
    fmt = archive_format(raw_path)
    if fmt is None:
        raise Refused(415, words.ARCHIVE_UNSUPPORTED)
    if not _is_safe_member_path(member):
        raise Refused(400, words.ARCHIVE_ENTRY_UNSAFE)
    fh, info = _open_regular(raw_path)
    try:
        if fmt == "zip":
            return _read_zip_entry(fh, info.st_size, member)
        return _read_tar_entry(fh, info.st_size, fmt, member)
    finally:
        fh.close()


def _open_regular(path: str) -> tuple[io.BufferedReader, os.stat_result]:
    try:
        fd = at.open(path, os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW)
    except OSError as exc:
        raise refused(exc) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(404, words.NOT_A_FILE)
        fh = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    return fh, info


def _is_safe_member_path(name: str) -> bool:
    if not name or "\x00" in name:
        return False
    normalized = name.replace("\\", "/")
    if normalized.startswith("/"):
        return False
    if len(normalized) >= 2 and normalized[1] == ":":
        return False
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    return ".." not in parts


def _is_bomb(size: int, compressed_size: int) -> bool:
    if size <= 0:
        return False
    if compressed_size <= 0:
        return True
    return size > compressed_size * MAX_COMPRESSION_RATIO


def _zip_item(info: zipfile.ZipInfo, archive_size: int) -> ArchiveItem:
    mode = info.external_attr >> 16
    file_type = stat.S_IFMT(mode)
    is_symlink = file_type == stat.S_IFLNK
    is_dir = info.is_dir() or file_type == stat.S_IFDIR
    is_special = file_type not in (0, stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK)
    is_encrypted = bool(info.flag_bits & 0x1)
    # Clamp against archive_size so a patched central-directory compress_size cannot hide a ratio > 100:1.
    is_bomb = _is_bomb(info.file_size, min(info.compress_size, archive_size))
    reason: str | None = None
    if not _is_safe_member_path(member_name(info)):
        reason = "path"
    elif is_symlink:
        reason = "symlink"
    elif is_special:
        reason = "special"
    elif is_encrypted:
        reason = "encrypted"
    elif is_bomb:
        reason = "bomb"
    return ArchiveItem(
        path=member_name(info),
        size=max(0, info.file_size),
        compressed_size=max(0, info.compress_size),
        modified_at=_zip_time(info.date_time),
        is_dir=is_dir,
        is_symlink=is_symlink,
        is_safe=reason is None,
        unsafe_reason=reason,
    )


def _tar_item(member: tarfile.TarInfo, archive_size: int, is_compressed: bool) -> ArchiveItem:
    is_symlink = member.issym()
    is_hardlink = member.islnk()
    is_dir = member.isdir()
    is_regular = member.isreg()
    is_special = member.size < 0 or (not is_regular and not is_dir and not is_symlink and not is_hardlink)
    is_bomb = is_compressed and member.size > 0 and _is_bomb(member.size, archive_size)
    reason: str | None = None
    if not _is_safe_member_path(member.name):
        reason = "path"
    elif is_symlink:
        reason = "symlink"
    elif is_hardlink:
        reason = "link"
    elif is_special:
        reason = "special"
    elif is_bomb:
        reason = "bomb"
    return ArchiveItem(
        path=member.name,
        size=max(0, member.size),
        compressed_size=None,
        modified_at=_tar_time(member.mtime),
        is_dir=is_dir,
        is_symlink=is_symlink,
        is_safe=reason is None,
        unsafe_reason=reason,
    )


def _zip_time(parts: tuple[int, int, int, int, int, int]) -> str | None:
    try:
        return datetime(*parts).isoformat()
    except ValueError:
        return None


def _tar_time(epoch: int | float) -> str | None:
    if epoch <= 0:
        return None
    try:
        return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def _open_tar(stack: ExitStack, fh: io.BufferedReader, archive_size: int, fmt: str) -> tuple[tarfile.TarFile, bool]:
    if fmt == "tar":
        return stack.enter_context(tarfile.open(fileobj=fh, mode="r:")), False
    limit = max(archive_size * MAX_COMPRESSION_RATIO, _MIN_TAR_STREAM_BYTES)
    if fmt == "tar.gz":
        raw = stack.enter_context(gzip.GzipFile(fileobj=fh, mode="rb"))
    elif fmt == "tar.bz2":
        raw = stack.enter_context(bz2.BZ2File(fh, mode="rb"))
    else:
        raw = stack.enter_context(lzma.LZMAFile(fh, mode="rb"))
    bounded = _BoundedStream(raw, limit)
    return stack.enter_context(tarfile.open(fileobj=bounded, mode="r|")), True  # type: ignore[arg-type]


def _list_zip(fh: io.BufferedReader, archive_size: int, fmt: str, offset: int, limit: int) -> ArchiveListing:
    items: list[ArchiveItem] = []
    count = 0
    is_complete = True
    try:
        with zipfile.ZipFile(fh, mode="r") as zf:
            for info in zf.infolist():
                if count >= MAX_ARCHIVE_ENTRIES:
                    is_complete = False
                    break
                if offset <= count < offset + limit:
                    items.append(_zip_item(info, archive_size))
                count += 1
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, OSError) as exc:
        raise Refused(400, words.ARCHIVE_CORRUPT) from exc
    return ArchiveListing(format=fmt, entries=items, total_entries=count, offset=offset, is_complete=is_complete)


def _list_tar(fh: io.BufferedReader, archive_size: int, fmt: str, offset: int, limit: int) -> ArchiveListing:
    items: list[ArchiveItem] = []
    count = 0
    is_complete = True
    try:
        with ExitStack() as stack:
            tf, is_compressed = _open_tar(stack, fh, archive_size, fmt)
            for member in tf:
                if count >= MAX_ARCHIVE_ENTRIES:
                    is_complete = False
                    break
                item = _tar_item(member, archive_size, is_compressed)
                if offset <= count < offset + limit:
                    items.append(item)
                count += 1
                if item.unsafe_reason == "bomb":
                    is_complete = False
                    break
    except _DecompressionBomb as exc:
        raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE) from exc
    except (tarfile.TarError, lzma.LZMAError, zlib.error, EOFError, OSError) as exc:
        raise Refused(400, words.ARCHIVE_CORRUPT) from exc
    return ArchiveListing(format=fmt, entries=items, total_entries=count, offset=offset, is_complete=is_complete)


def _zip_payload_offset(fh: io.BufferedReader, archive_size: int, target: zipfile.ZipInfo) -> int:
    if target.header_offset < 0 or target.header_offset + _LOCAL_HEADER.size > archive_size:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    fh.seek(target.header_offset)
    header = fh.read(_LOCAL_HEADER.size)
    if len(header) != _LOCAL_HEADER.size:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    sig, *_, fname_len, extra_len = _LOCAL_HEADER.unpack(header)
    if sig != _LOCAL_SIG:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    offset = target.header_offset + _LOCAL_HEADER.size + fname_len + extra_len
    if offset > archive_size:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    return offset


def _open_zip_lzma(fh: io.BufferedReader) -> tuple[lzma.LZMADecompressor, int]:
    hdr = fh.read(4)
    if len(hdr) != 4:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    _major, _minor, prop_size = struct.unpack("<BBH", hdr)
    if prop_size != 5:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    props = fh.read(5)
    if len(props) != 5 or props[0] >= 225:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    d = props[0]
    lc = d % 9
    d //= 9
    lp = d % 5
    pb = d // 5
    (dict_size,) = struct.unpack("<I", props[1:5])
    filters = [{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": dict_size}]
    return lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=filters), 4 + prop_size


def _read_zip_payload(fh: io.BufferedReader, archive_size: int, target: zipfile.ZipInfo) -> tuple[bytes, int]:
    if target.compress_type == zipfile.ZIP_STORED:
        if target.file_size != target.compress_size:
            if target.file_size > target.compress_size:
                raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE)
            raise Refused(400, words.ARCHIVE_CORRUPT)
        if target.file_size > MAX_ENTRY_BYTES:
            raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE)
        fh.seek(_zip_payload_offset(fh, archive_size, target))
        data = fh.read(target.file_size)
        if len(data) != target.file_size:
            raise Refused(400, words.ARCHIVE_CORRUPT)
        if (zlib.crc32(data) & 0xFFFFFFFF) != (target.CRC & 0xFFFFFFFF):
            raise Refused(400, words.ARCHIVE_CORRUPT)
        return data, len(data)

    fh.seek(_zip_payload_offset(fh, archive_size, target))
    header_bytes = 0
    decomp: Any
    if target.compress_type == zipfile.ZIP_DEFLATED:
        decomp = zlib.decompressobj(-zlib.MAX_WBITS)
    elif target.compress_type == zipfile.ZIP_BZIP2:
        decomp = bz2.BZ2Decompressor()
    elif target.compress_type == zipfile.ZIP_LZMA:
        decomp, header_bytes = _open_zip_lzma(fh)
    else:
        raise Refused(400, words.ARCHIVE_CORRUPT)

    chunks: list[bytes] = []
    total_out = 0
    bytes_fed = 0
    pending = b""
    while True:
        remaining = MAX_ENTRY_BYTES + 1 - total_out
        if pending:
            in_data = pending
            pending = b""
        elif getattr(decomp, "needs_input", True):
            raw_chunk = fh.read(_ZIP_READ_CHUNK)
            if not raw_chunk:
                break
            bytes_fed += len(raw_chunk)
            in_data = raw_chunk
        else:
            in_data = b""
        part = decomp.decompress(in_data, remaining)
        if part:
            chunks.append(part)
            total_out += len(part)
            if total_out > MAX_ENTRY_BYTES:
                raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE)
        if decomp.eof:
            break
        tail = getattr(decomp, "unconsumed_tail", b"")
        if tail:
            pending = tail

    if not decomp.eof:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    compressed_consumed = header_bytes + bytes_fed - len(decomp.unused_data)
    if compressed_consumed < 0:
        raise Refused(400, words.ARCHIVE_CORRUPT)
    if _is_bomb(total_out, compressed_consumed):
        raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE)
    data = b"".join(chunks)
    if (zlib.crc32(data) & 0xFFFFFFFF) != (target.CRC & 0xFFFFFFFF):
        raise Refused(400, words.ARCHIVE_CORRUPT)
    return data, compressed_consumed


def _read_zip_entry(fh: io.BufferedReader, archive_size: int, member: str) -> ArchiveEntry:
    try:
        with zipfile.ZipFile(fh, mode="r") as zf:
            matches = [info for info in zf.infolist() if member_name(info) == member]
        if not matches:
            raise Refused(404, words.ARCHIVE_ENTRY_NOT_FOUND)
        for info in matches:
            _reject_unsafe_item(_zip_item(info, archive_size))
            if info.file_size > MAX_ENTRY_BYTES:
                raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE)
        target = matches[0]
        data, compressed_consumed = _read_zip_payload(fh, archive_size, target)
        return _decode_entry(member_name(target), data, compressed_consumed)
    except Refused:
        raise
    except NotImplementedError as exc:
        raise Refused(400, words.ARCHIVE_CORRUPT) from exc
    except (zipfile.BadZipFile, zipfile.LargeZipFile, lzma.LZMAError, zlib.error, EOFError, OSError) as exc:
        raise Refused(400, words.ARCHIVE_CORRUPT) from exc


def _read_tar_entry(fh: io.BufferedReader, archive_size: int, fmt: str, member_name: str) -> ArchiveEntry:
    found: ArchiveEntry | None = None
    try:
        with ExitStack() as stack:
            tf, is_compressed = _open_tar(stack, fh, archive_size, fmt)
            for count, member in enumerate(tf):
                if count >= MAX_ARCHIVE_ENTRIES:
                    break
                if member.name != member_name:
                    continue
                _reject_unsafe_item(_tar_item(member, archive_size, is_compressed))
                if member.size > MAX_ENTRY_BYTES:
                    raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE)
                if found is not None:
                    continue
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise Refused(400, words.NOT_A_FILE)
                with extracted:
                    data = extracted.read(MAX_ENTRY_BYTES + 1)
                if len(data) > MAX_ENTRY_BYTES or (is_compressed and _is_bomb(len(data), archive_size)):
                    raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE)
                found = _decode_entry(member.name, data, None)
    except Refused:
        raise
    except _DecompressionBomb as exc:
        raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE) from exc
    except (tarfile.TarError, lzma.LZMAError, zlib.error, EOFError, OSError) as exc:
        raise Refused(400, words.ARCHIVE_CORRUPT) from exc
    if found is None:
        raise Refused(404, words.ARCHIVE_ENTRY_NOT_FOUND)
    return found


def _reject_unsafe_item(item: ArchiveItem) -> None:
    if not item.is_safe:
        if item.unsafe_reason == "encrypted":
            raise Refused(400, words.ARCHIVE_ENTRY_ENCRYPTED)
        if item.unsafe_reason == "bomb":
            raise Refused(413, words.ARCHIVE_ENTRY_TOO_LARGE)
        raise Refused(400, words.ARCHIVE_ENTRY_UNSAFE)
    if item.is_dir:
        raise Refused(400, words.NOT_A_FILE)


def _decode_entry(member: str, data: bytes, compressed_size: int | None) -> ArchiveEntry:
    try:
        decoded, _ = texts.read(data)
    except texts.NotText as exc:
        raise Refused(400, words.ARCHIVE_ENTRY_BINARY) from exc
    normalized = member.replace("\\", "/")
    if looks_secret(normalized):
        return ArchiveEntry(member, names_only(normalized, decoded), len(data), compressed_size, True)
    return ArchiveEntry(member, decoded, len(data), compressed_size, False)
