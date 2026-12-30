"""Safety guards for OOXML and OpenDocument ZIP archives, XML streams, and pictures."""

from __future__ import annotations

import codecs
import io
import math
import os
import re
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import IO, Any, BinaryIO, cast
from urllib.parse import unquote

from ..platform import at

_CHUNK_SIZE = 64 * 1024
_RAW_READ_SIZE = 16 * 1024
_DECL_TAIL_BYTES = 64
_MAX_PROLOG_BYTES = 512
_ALLOWED_METHODS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
_FORBIDDEN_XML_DECL = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_ENCODING_DECL = re.compile(rb"""encoding\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_ALLOWED_ENCODINGS = frozenset({
    "utf-8", "utf8", "us-ascii", "ascii",
    "iso-8859-1", "iso8859-1", "iso8859_1", "latin-1", "latin1",
    "utf-16", "utf-16le", "utf-16be", "utf-16-le", "utf-16-be",
    "utf-32", "utf-32le", "utf-32be", "utf-32-le", "utf-32-be",
})
_ODF_RESOURCE_TAGS = frozenset({
    "image", "object", "object-ole", "applet", "plugin",
    "floating-frame", "table-source", "section-source", "dde-source",
})
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


class OOXMLSafeError(ValueError):
    """Raised when an archive, XML stream, relationship, or picture fails safety checks."""

    def __init__(self, detail: str, *, reason: str = "unsafe") -> None:
        super().__init__(detail)
        self.detail = detail
        self.reason = reason


@dataclass(frozen=True)
class Limits:
    max_entries: int = 2_000
    max_member_bytes: int = 256 * 1024 * 1024
    max_total_bytes: int = 512 * 1024 * 1024
    max_xml_bytes: int = 32 * 1024 * 1024
    max_ratio: float = 100.0
    max_xml_depth: int = 128
    max_picture_bytes: int = 20 * 1024 * 1024
    max_cols: int = 512
    max_repeat: int = 10_000
    max_rows: int = 100_000


DEFAULT_LIMITS = Limits()


@dataclass(frozen=True)
class PictureInfo:
    ext: str
    content_type: str
    size: int


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[1] if "}" in tag else tag


def validate_picture(data: bytes, *, max_bytes: int = DEFAULT_LIMITS.max_picture_bytes) -> PictureInfo:
    """Checks picture bytes by size and magic signature without decoding or re-encoding."""
    size = len(data)
    if size == 0:
        raise OOXMLSafeError("Picture is empty.", reason="picture")
    if size > max_bytes:
        raise OOXMLSafeError("Picture exceeds size limit.", reason="picture")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PictureInfo("png", "image/png", size)
    if data.startswith(b"\xff\xd8\xff"):
        return PictureInfo("jpg", "image/jpeg", size)
    if data.startswith((b"GIF87a", b"GIF89a")):
        return PictureInfo("gif", "image/gif", size)
    if size >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return PictureInfo("webp", "image/webp", size)
    if data.startswith(b"BM"):
        return PictureInfo("bmp", "image/bmp", size)
    raise OOXMLSafeError("Unsupported or invalid picture format.", reason="picture")


def is_external_target(target: str) -> bool:
    raw = target.strip()
    if not raw:
        return False
    unquoted = unquote(raw).strip()
    for candidate in (raw, unquoted):
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate) or "\\" in candidate:
            return True
        if candidate.startswith("#"):
            continue
        if candidate.startswith("//") or _URI_SCHEME.match(candidate):
            return True
    return False


def check_odf_href(tag: str, attrib: dict[str, str]) -> None:
    if local_name(tag) not in _ODF_RESOURCE_TAGS:
        return
    for key, value in attrib.items():
        if local_name(key) != "href":
            continue
        if is_external_target(value):
            raise OOXMLSafeError("Document contains an external relationship.", reason="external_ref")
        path_part = unquote(value.strip()).strip().split("#", 1)[0].split("?", 1)[0]
        if path_part.startswith("/") or ".." in path_part.split("/"):
            raise OOXMLSafeError("Document relationship escapes package root.", reason="path")


def _rels_base_parts(owner_path: str) -> list[str]:
    parts = owner_path.split("/")
    if len(parts) >= 2 and parts[-2].casefold() == "_rels":
        return parts[:-2]
    return parts[:-1]


def resolve_rel_target(owner_path: str, target: str) -> str:
    """Resolves an internal OOXML relationship target and rejects external or escaping paths."""
    raw = target.strip()
    if not raw or raw.startswith("#"):
        return ""
    if is_external_target(raw):
        raise OOXMLSafeError("Archive contains an external relationship.", reason="external_ref")
    path_part = unquote(raw).strip().split("#", 1)[0].split("?", 1)[0]
    if not path_part:
        return ""
    if path_part.startswith("/"):
        resolved: list[str] = []
        rel_parts = path_part.lstrip("/").split("/")
    else:
        resolved = list(_rels_base_parts(owner_path))
        rel_parts = path_part.split("/")
    for part in rel_parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not resolved:
                raise OOXMLSafeError("Archive relationship escapes package root.", reason="path")
            resolved.pop()
        else:
            resolved.append(part)
    return "/".join(resolved)


def _detect_xml_encoding(prefix: bytes) -> str | None:
    if prefix.startswith(b"\xff\xfe\x00\x00") or prefix.startswith(b"\x3c\x00\x00\x00"):
        return "utf-32-le"
    if prefix.startswith(b"\x00\x00\xfe\xff") or prefix.startswith(b"\x00\x00\x00\x3c"):
        return "utf-32-be"
    if prefix.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if prefix.startswith(b"\xfe\xff"):
        return "utf-16-be"
    # Detect BOM-less UTF-16 even when the document starts with <!DOCTYPE instead of <?xml.
    if len(prefix) >= 4 and prefix[0] == 0x3C and prefix[1] == 0x00 and (prefix[2] or prefix[3]):
        return "utf-16-le"
    if len(prefix) >= 2 and prefix[0] == 0x00 and prefix[1] == 0x3C:
        return "utf-16-be"
    return None


class _XmlGuardStream:
    """Scans raw XML bytes for DTD/entity declarations and unsupported encodings before expat parses."""

    def __init__(self, raw: IO[bytes]) -> None:
        self._raw = raw
        self._started = False
        self._detected: str | None = None
        self._decoder: codecs.IncrementalDecoder | None = None
        self._tail = b""
        self._prolog_buf = b""
        self._prolog_checked = False
        self._overflow = b""

    def read(self, size: int | None = -1) -> bytes:
        if size == 0:
            return b""
        if self._overflow:
            if size is None or size < 0 or size >= len(self._overflow):
                out, self._overflow = self._overflow, b""
                return out
            out, self._overflow = self._overflow[:size], self._overflow[size:]
            return out
        if not self._started:
            buf = self._read_prefix(size)
            eof = size is None or size < 0 or len(buf) < max(size, 4)
            self._started = True
            self._scan(buf, final=eof)
            if size is not None and size >= 0 and len(buf) > size:
                self._overflow = buf[size:]
                return buf[:size]
            return buf
        data = self._raw.read(size if size is not None else -1)
        self._scan(data, final=(data == b""))
        return data

    def _read_prefix(self, size: int | None) -> bytes:
        if size is None or size < 0:
            return self._raw.read(-1)
        target = max(size, 4)
        chunks: list[bytes] = []
        total = 0
        while total < target:
            chunk = self._raw.read(target - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return b"".join(chunks)

    def _scan(self, data: bytes, *, final: bool) -> None:
        if self._decoder is None and self._detected is None and data:
            self._detected = _detect_xml_encoding(data)
            if self._detected is not None:
                self._decoder = codecs.getincrementaldecoder(self._detected)("strict")
        if self._decoder is not None:
            try:
                scan_bytes = self._decoder.decode(data, final=final).encode("utf-8")
            except UnicodeDecodeError as exc:
                raise OOXMLSafeError("XML part has invalid encoding.", reason="encoding") from exc
        else:
            scan_bytes = data
        if not self._prolog_checked:
            self._check_prolog(scan_bytes, final=final)
        window = self._tail + scan_bytes
        if match := _FORBIDDEN_XML_DECL.search(window):
            is_entity = b"entity" in match.group(0).lower()
            detail = (
                "XML part contains a forbidden entity declaration."
                if is_entity
                else "XML part contains a forbidden DTD declaration."
            )
            raise OOXMLSafeError(detail, reason="entity" if is_entity else "dtd")
        self._tail = window[-_DECL_TAIL_BYTES:]

    def _check_prolog(self, scan_bytes: bytes, *, final: bool) -> None:
        self._prolog_buf += scan_bytes
        stripped = self._prolog_buf.removeprefix(b"\xef\xbb\xbf")
        if not stripped:
            if final:
                self._prolog_checked = True
            return
        if len(stripped) < 5:
            if final:
                self._prolog_checked = True
            return
        if not stripped.startswith(b"<?xml"):
            self._prolog_checked = True
            self._prolog_buf = b""
            return
        end = stripped.find(b"?>")
        if end != -1 and end < _MAX_PROLOG_BYTES:
            self._check_encoding_decl(stripped[: end + 2])
            self._prolog_checked = True
            self._prolog_buf = b""
        elif end != -1 or len(stripped) >= _MAX_PROLOG_BYTES:
            raise OOXMLSafeError("XML declaration exceeds length limit.", reason="encoding")
        elif final:
            self._check_encoding_decl(stripped)
            self._prolog_checked = True
            self._prolog_buf = b""

    def _check_encoding_decl(self, decl: bytes) -> None:
        match = _ENCODING_DECL.search(decl)
        if not match:
            return
        declared = match.group(1).decode("ascii", "replace").strip().lower()
        if declared not in _ALLOWED_ENCODINGS:
            raise OOXMLSafeError("XML part uses an unsupported encoding.", reason="encoding")
        if self._detected is None and declared.startswith(("utf-16", "utf-32")):
            raise OOXMLSafeError("XML encoding declaration does not match bytes.", reason="encoding")
        if self._detected is not None and not declared.startswith(self._detected[:6]):
            raise OOXMLSafeError("XML encoding declaration does not match bytes.", reason="encoding")


def check_xml_bytes(data: bytes) -> None:
    """Rejects DTD declarations, entity declarations, and unsupported encodings in raw XML bytes."""
    guard = _XmlGuardStream(io.BytesIO(data))
    while guard.read(_CHUNK_SIZE):
        pass


def parse_xml_bytes(data: bytes, *, limits: Limits = DEFAULT_LIMITS) -> ET.Element:
    """Validates and parses XML bytes while enforcing size and element nesting depth limits."""
    if len(data) > limits.max_xml_bytes:
        raise OOXMLSafeError("XML part exceeds size limit.", reason="size")
    check_xml_bytes(data)
    depth = 0
    root: ET.Element | None = None
    try:
        for event, elem in ET.iterparse(io.BytesIO(data), events=("start", "end")):
            if event == "start":
                depth += 1
                if depth > limits.max_xml_depth:
                    raise OOXMLSafeError("XML nesting exceeds limit.", reason="depth")
            else:
                depth -= 1
                if depth == 0:
                    root = elem
    except ET.ParseError as exc:
        raise OOXMLSafeError("XML part is malformed.", reason="corrupt") from exc
    if root is None:
        raise OOXMLSafeError("XML part is empty.", reason="corrupt")
    return root


class _GuardedStream:
    """Enforces actual decompressed member size, total size, and compression ratio while reading."""

    def __init__(self, raw: IO[bytes], info: zipfile.ZipInfo, archive: SafeZip, *, max_bytes: int) -> None:
        self._raw = raw
        self._info = info
        self._archive = archive
        self._max_bytes = max_bytes
        self._read = 0
        self._ratio_cap = math.floor(info.compress_size * archive.limits.max_ratio)

    def _remaining(self) -> int:
        if self._info.compress_size == 0:
            return 0
        return min(
            self._max_bytes - self._read,
            self._archive._remaining_bytes(),
            self._ratio_cap - self._read,
        )

    def _account(self, count: int) -> None:
        if count == 0:
            return
        self._read += count
        if self._read > self._max_bytes:
            raise OOXMLSafeError(f"Archive member exceeds size limit: {self._info.filename}", reason="size")
        if self._info.compress_size == 0 or self._read > self._ratio_cap:
            raise OOXMLSafeError(
                f"Archive member exceeds compression ratio limit: {self._info.filename}", reason="ratio"
            )
        self._archive._add_read_bytes(count)

    def read(self, size: int | None = -1) -> bytes:
        if size == 0:
            return b""
        if size is None or size < 0:
            chunks: list[bytes] = []
            while True:
                remaining = self._remaining()
                to_read = _CHUNK_SIZE if remaining >= _CHUNK_SIZE else max(remaining, 0) + 1
                chunk = self._raw.read(to_read)
                if not chunk:
                    break
                self._account(len(chunk))
                chunks.append(chunk)
            return b"".join(chunks)
        to_read = min(size, max(self._remaining(), 0) + 1)
        chunk = self._raw.read(to_read)
        self._account(len(chunk))
        return chunk


class _RawMemberStream:
    """Reads one ZIP member from the archive stream while counting actual compressed bytes consumed."""

    def __init__(
        self,
        fp: BinaryIO,
        data_start: int,
        info: zipfile.ZipInfo,
        *,
        ratio_limit: float,
    ) -> None:
        self._fp = fp
        self._pos = data_start
        self._compress_left = info.compress_size
        self._expected_crc = info.CRC
        self._running_crc = 0
        self._decompressor = (
            zlib.decompressobj(-zlib.MAX_WBITS)
            if info.compress_type == zipfile.ZIP_DEFLATED
            else None
        )
        self._compressed_fed = 0
        self._decompressed = 0
        self._eof = False
        self._buf = b""
        self._buf_pos = 0
        self._name = info.filename
        self._ratio_limit = ratio_limit

    def _read_compressed(self, limit: int) -> bytes:
        if self._compress_left <= 0:
            return b""
        self._fp.seek(self._pos)
        raw = self._fp.read(min(limit, self._compress_left))
        if not raw:
            raise zipfile.BadZipFile("Unexpected end of archive member.")
        self._pos += len(raw)
        self._compress_left -= len(raw)
        self._compressed_fed += len(raw)
        return raw

    def _finish_eof(self) -> None:
        self._eof = True
        if self._decompressor is not None:
            actual_consumed = self._compressed_fed - len(self._decompressor.unused_data)
        else:
            actual_consumed = self._compressed_fed
        if self._decompressed > 0 and (
            actual_consumed <= 0 or self._decompressed > actual_consumed * self._ratio_limit
        ):
            raise OOXMLSafeError(
                f"Archive member exceeds compression ratio limit: {self._name}", reason="ratio"
            )
        if self._running_crc != self._expected_crc:
            raise zipfile.BadZipFile(f"Bad CRC-32 for file {self._name!r}")

    def _fill(self, want: int) -> None:
        while self._buf_pos >= len(self._buf) and not self._eof:
            self._buf = b""
            self._buf_pos = 0
            if self._decompressor is None:
                if self._compress_left <= 0:
                    self._finish_eof()
                    return
                chunk = self._read_compressed(min(max(want, 1), _CHUNK_SIZE))
                self._decompressed += len(chunk)
                self._running_crc = zlib.crc32(chunk, self._running_crc)
                self._buf = chunk
                if self._compress_left == 0:
                    self._finish_eof()
                return
            src = self._decompressor.unconsumed_tail
            if not src:
                src = self._read_compressed(_RAW_READ_SIZE)
            if not src:
                chunk = self._decompressor.flush()
                if not self._decompressor.eof:
                    raise zipfile.BadZipFile("Truncated deflate stream.")
                if chunk:
                    self._decompressed += len(chunk)
                    self._running_crc = zlib.crc32(chunk, self._running_crc)
                    self._buf = chunk
                self._finish_eof()
                return
            chunk = self._decompressor.decompress(src, max(want, 1))
            self._decompressed += len(chunk)
            self._running_crc = zlib.crc32(chunk, self._running_crc)
            if self._decompressor.eof:
                self._buf = chunk
                self._finish_eof()
                return
            if self._decompressed > max(self._compressed_fed, _CHUNK_SIZE) * self._ratio_limit:
                raise OOXMLSafeError(
                    f"Archive member exceeds compression ratio limit: {self._name}", reason="ratio"
                )
            if chunk:
                self._buf = chunk

    def read(self, size: int | None = -1) -> bytes:
        if size == 0:
            return b""
        target = _CHUNK_SIZE if size is None or size < 0 else size
        out: list[bytes] = []
        remaining = target
        while remaining > 0:
            if self._buf_pos >= len(self._buf):
                if self._eof:
                    break
                self._fill(remaining)
                if self._buf_pos >= len(self._buf):
                    break
            avail = len(self._buf) - self._buf_pos
            take = min(remaining, avail)
            out.append(self._buf[self._buf_pos : self._buf_pos + take])
            self._buf_pos += take
            remaining -= take
            if size is None or size < 0:
                if self._eof and self._buf_pos >= len(self._buf):
                    break
                if sum(len(part) for part in out) >= _CHUNK_SIZE:
                    break
        return b"".join(out)


def _member_data_start(fp: BinaryIO, info: zipfile.ZipInfo) -> int:
    fp.seek(info.header_offset)
    header = fp.read(30)
    if len(header) < 30 or header[:4] != b"PK\x03\x04":
        raise OOXMLSafeError("Archive header is invalid.", reason="corrupt")
    fname_len, extra_len = struct.unpack_from("<HH", header, 26)
    return info.header_offset + 30 + fname_len + extra_len


def _check_member_path(name: str) -> None:
    if not name or "\0" in name or "\\" in name or name.startswith("/") or _DRIVE_PREFIX.match(name):
        raise OOXMLSafeError("Archive contains an unsafe member path.", reason="path")
    parts = name.rstrip("/").split("/") if name.endswith("/") else name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise OOXMLSafeError("Archive contains an unsafe member path.", reason="path")


def member_name(info: zipfile.ZipInfo) -> str:
    """The name as the archive has it. On Windows Python turns every backslash around, which would hide where it leads."""
    if os.sep == "/":
        return info.filename
    written = info.orig_filename.split("\0", 1)[0]
    return written if written.replace(os.sep, "/") == info.filename else info.filename


def _validate_zip(
    zf: zipfile.ZipFile,
    *,
    archive_start: int,
    archive_size: int | None,
    limits: Limits,
) -> tuple[tuple[str, ...], dict[str, int]]:
    infos = zf.infolist()
    if len(infos) > limits.max_entries:
        raise OOXMLSafeError("Archive exceeds member count limit.", reason="entries")
    if zf.fp is None:
        raise OOXMLSafeError("Archive is corrupt or unreadable.", reason="corrupt")
    fp = cast(BinaryIO, zf.fp)
    saved_pos = fp.tell()
    seen: set[str] = set()
    names: list[str] = []
    data_starts: dict[str, int] = {}
    ranges: list[tuple[int, int]] = []
    total_size = 0
    total_compress = 0
    try:
        for info in infos:
            name = member_name(info)
            _check_member_path(name)
            key = name.casefold()
            if key in seen:
                raise OOXMLSafeError("Archive contains duplicate member names.", reason="duplicate")
            seen.add(key)
            if info.flag_bits & 0x1:
                raise OOXMLSafeError("Archive is encrypted.", reason="encrypted")
            mode = stat.S_IFMT(info.external_attr >> 16)
            if mode == stat.S_IFLNK:
                raise OOXMLSafeError("Archive contains a symlink member.", reason="symlink")
            if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise OOXMLSafeError("Archive contains an unsupported entry type.", reason="path")
            if info.compress_type not in _ALLOWED_METHODS:
                raise OOXMLSafeError("Archive uses an unsupported compression method.", reason="corrupt")
            if info.file_size < 0 or info.compress_size < 0 or info.header_offset < archive_start:
                raise OOXMLSafeError("Archive metadata is invalid.", reason="corrupt")
            if archive_size is not None and info.compress_size > archive_size:
                raise OOXMLSafeError("Archive metadata is invalid.", reason="corrupt")
            total_compress += info.compress_size
            if archive_size is not None and total_compress > archive_size:
                raise OOXMLSafeError("Archive metadata is invalid.", reason="corrupt")
            if info.file_size > limits.max_member_bytes:
                raise OOXMLSafeError(f"Archive member exceeds size limit: {name}", reason="size")
            total_size += info.file_size
            if total_size > limits.max_total_bytes:
                raise OOXMLSafeError("Archive exceeds total uncompressed size limit.", reason="size")
            if info.file_size > 0 and (
                info.compress_size == 0 or info.file_size > info.compress_size * limits.max_ratio
            ):
                raise OOXMLSafeError(f"Archive member exceeds compression ratio limit: {name}", reason="ratio")
            data_start = _member_data_start(fp, info)
            data_end = data_start + info.compress_size
            if data_end > zf.start_dir:
                raise OOXMLSafeError("Archive metadata is invalid.", reason="corrupt")
            data_starts[name] = data_start
            ranges.append((info.header_offset, data_end))
            names.append(name)
    finally:
        fp.seek(saved_pos)
    prev_end = archive_start
    for entry_start, data_end in sorted(ranges):
        if entry_start < prev_end:
            raise OOXMLSafeError("Archive contains overlapping entries.", reason="corrupt")
        prev_end = data_end
    return tuple(names), data_starts


class SafeZip:
    """Read-only ZIP wrapper enforcing size, count, ratio, path, XML, and relationship guards."""

    def __init__(
        self,
        zf: zipfile.ZipFile,
        names: tuple[str, ...],
        data_starts: dict[str, int],
        limits: Limits,
        *,
        owned_file: BinaryIO | None = None,
    ) -> None:
        self._zf = zf
        self._owned_file = owned_file
        self.names = names
        self._data_starts = data_starts
        self.limits = limits
        self._by_key = {name.casefold(): name for name in names}
        self._read_total = 0
        self._rels_cache: dict[str, dict[str, tuple[str, str]]] = {}

    def __enter__(self) -> SafeZip:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        try:
            self._zf.close()
        finally:
            if self._owned_file is not None:
                self._owned_file.close()
                self._owned_file = None

    def _remaining_bytes(self) -> int:
        return self.limits.max_total_bytes - self._read_total

    def _add_read_bytes(self, count: int) -> None:
        self._read_total += count
        if self._read_total > self.limits.max_total_bytes:
            raise OOXMLSafeError("Archive exceeds total uncompressed size limit.", reason="size")

    def _resolve(self, name: str) -> str:
        key = name.lstrip("/").casefold()
        found = self._by_key.get(key)
        if found is None:
            raise KeyError(name)
        return found

    def has(self, name: str) -> bool:
        return name.lstrip("/").casefold() in self._by_key

    def cached_rels(self, rels_path: str) -> dict[str, tuple[str, str]] | None:
        return self._rels_cache.get(rels_path.lstrip("/").casefold())

    @contextmanager
    def open_member(self, name: str, *, max_bytes: int | None = None) -> Iterator[_GuardedStream]:
        resolved = self._resolve(name)
        info = self._zf.getinfo(resolved)
        cap = self.limits.max_member_bytes if max_bytes is None else min(max_bytes, self.limits.max_member_bytes)
        if self._zf.fp is None:
            raise OOXMLSafeError("Archive is corrupt or unreadable.", reason="corrupt")
        try:
            raw = _RawMemberStream(
                cast(BinaryIO, self._zf.fp),
                self._data_starts[resolved],
                info,
                ratio_limit=self.limits.max_ratio,
            )
            yield _GuardedStream(cast(IO[bytes], raw), info, self, max_bytes=cap)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, RuntimeError) as exc:
            raise OOXMLSafeError("Archive is corrupt or unreadable.", reason="corrupt") from exc

    def read_bytes(self, name: str, *, max_bytes: int | None = None) -> bytes:
        with self.open_member(name, max_bytes=max_bytes) as stream:
            return stream.read(-1)

    def parse_xml(self, name: str, *, max_bytes: int | None = None) -> ET.Element:
        cap = self.limits.max_xml_bytes if max_bytes is None else max_bytes
        return parse_xml_bytes(self.read_bytes(name, max_bytes=cap), limits=self.limits)

    def iter_xml(self, name: str, *, max_bytes: int | None = None) -> Iterator[tuple[str, ET.Element]]:
        """Streams `(event, elem)` pairs with DTD/entity scanning and XML depth enforcement."""
        cap = self.limits.max_member_bytes if max_bytes is None else max_bytes
        with self.open_member(name, max_bytes=cap) as stream:
            guarded = _XmlGuardStream(cast(IO[bytes], stream))
            depth = 0
            try:
                for event, elem in ET.iterparse(guarded, events=("start", "end")):
                    if event == "start":
                        depth += 1
                        if depth > self.limits.max_xml_depth:
                            raise OOXMLSafeError("XML nesting exceeds limit.", reason="depth")
                    else:
                        depth -= 1
                    yield event, elem
            except ET.ParseError as exc:
                raise OOXMLSafeError("XML part is malformed.", reason="corrupt") from exc
            except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, RuntimeError) as exc:
                raise OOXMLSafeError("Archive is corrupt or unreadable.", reason="corrupt") from exc


def check_relationships(archive: SafeZip) -> None:
    """Rejects external or escaping OOXML `.rels` targets and unsafe ODF manifest entries."""
    for name in archive.names:
        parts = name.split("/")
        if len(parts) >= 2 and parts[-2].casefold() == "_rels" and parts[-1].casefold().endswith(".rels"):
            root = archive.parse_xml(name)
            parsed: dict[str, tuple[str, str]] = {}
            for elem in root.iter():
                if local_name(elem.tag) != "Relationship":
                    continue
                mode = (elem.attrib.get("TargetMode") or "").strip().lower()
                if mode and mode != "internal":
                    raise OOXMLSafeError("Archive contains an external relationship.", reason="external_ref")
                target = elem.attrib.get("Target") or ""
                resolved = resolve_rel_target(name, target)
                rid = elem.attrib.get("Id")
                if rid:
                    parsed[rid] = (elem.attrib.get("Type") or "", resolved)
            archive._rels_cache[name.casefold()] = parsed
        elif name.casefold() == "meta-inf/manifest.xml":
            root = archive.parse_xml(name)
            for elem in root.iter():
                if local_name(elem.tag) != "file-entry":
                    continue
                for key, value in elem.attrib.items():
                    if local_name(key) != "full-path" or value == "/":
                        continue
                    if is_external_target(value):
                        raise OOXMLSafeError("Archive contains an external relationship.", reason="external_ref")
                    _check_member_path(value)


def _open_regular_file(path: str | os.PathLike[str]) -> BinaryIO:
    flags = os.O_RDONLY | at.O_NOFOLLOW | at.O_NONBLOCK
    fd = at.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OOXMLSafeError("Document path is not a regular file.", reason="path")
        return os.fdopen(fd, "rb")
    except Exception:
        os.close(fd)
        raise


def open_safe_zip(
    source: str | os.PathLike[str] | BinaryIO,
    *,
    limits: Limits = DEFAULT_LIMITS,
    check_rels: bool = True,
) -> SafeZip:
    """Opens an OOXML or ODF archive after verifying member, size, ratio, and relationship safety."""
    owned: BinaryIO | None = None
    fp: BinaryIO
    if isinstance(source, (str, os.PathLike)):
        owned = _open_regular_file(source)
        fp = owned
    else:
        fp = source
    archive_start = 0
    archive_size: int | None = None
    try:
        if fp.seekable():
            archive_start = fp.tell()
            archive_size = fp.seek(0, io.SEEK_END) - archive_start
            fp.seek(archive_start)
        zf = zipfile.ZipFile(cast(Any, fp), "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, RuntimeError) as exc:
        if owned is not None:
            owned.close()
        raise OOXMLSafeError("Archive is corrupt or unreadable.", reason="corrupt") from exc
    except Exception:
        if owned is not None:
            owned.close()
        raise
    try:
        names, data_starts = _validate_zip(zf, archive_start=archive_start, archive_size=archive_size, limits=limits)
        safe = SafeZip(zf, names, data_starts, limits, owned_file=owned)
    except Exception:
        zf.close()
        if owned is not None:
            owned.close()
        raise
    if check_rels:
        try:
            check_relationships(safe)
        except Exception:
            safe.close()
            raise
    return safe
