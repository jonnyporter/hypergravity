"""Streaming CSV/TSV table reader using a cached `(path, version, delimiter)` byte-offset index."""

from __future__ import annotations

import codecs
import io
import os
import re
import stat
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import IO, Any, Literal

from .. import words
from ..files.spots import Refused, refused
from ..platform import at

DEFAULT_PAGE_LIMIT = 200
MAX_PAGE_LIMIT = 500
MAX_CELL_CHARS = 2000
CHECKPOINT_STRIDE = 200
_CHUNK_BYTES = 64 * 1024
_READ_CHUNK_CHARS = 8 * 1024
_MAX_HEADER_BYTES = 2 * 1024 * 1024
_MAX_CACHED_TABLES = 32

_START_RECORD, _START_FIELD, _IN_FIELD, _IN_QUOTED, _AFTER_QUOTE, _AFTER_CR = range(6)
_QUOTE, _CR, _LF = ord('"'), ord("\r"), ord("\n")
_OTHER_BOMS = (codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
_DELIMITERS: dict[str, str] = {".csv": ",", ".tsv": "\t", ".tab": "\t"}
_SPECIAL_PATTERNS: dict[int, re.Pattern[bytes]] = {}
_CHAR_SPECIAL_PATTERNS: dict[str, re.Pattern[str]] = {}


@dataclass(frozen=True)
class TablePage:
    """One paged slice of a CSV/TSV table."""

    sheet: str
    sheets: list[str]
    headers: list[str]
    rows: list[list[str]]
    total_rows: int
    total_cols: int
    offset: int
    is_complete: bool
    truncated_cells: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "sheet": self.sheet,
            "sheets": list(self.sheets),
            "headers": list(self.headers),
            "rows": [list(row) for row in self.rows],
            "total_rows": self.total_rows,
            "total_cols": self.total_cols,
            "offset": self.offset,
            "is_complete": self.is_complete,
            "truncated_cells": self.truncated_cells,
        }


@dataclass
class _TableIndex:
    delimiter: str
    sheet: str
    headers: list[str]
    total_cols: int
    file_size: int
    stride: int
    # checkpoints[k] holds the byte offset where data row k * stride begins.
    checkpoints: list[int] = field(default_factory=list)
    indexed_rows: int = 0
    scan_offset: int = 0
    is_complete: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)


class TableCache:
    """Bounded LRU cache of sparse CSV/TSV byte-offset indexes keyed by `(path, version, delimiter)`."""

    def __init__(self, max_entries: int = _MAX_CACHED_TABLES, stride: int = CHECKPOINT_STRIDE) -> None:
        self._max_entries = max(1, max_entries)
        self._stride = max(1, stride)
        self._entries: OrderedDict[tuple[str, str, str], _TableIndex] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str, str]) -> _TableIndex | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
            return entry

    def put(self, key: tuple[str, str, str], entry: _TableIndex) -> _TableIndex:
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None:
                self._entries.move_to_end(key)
                return existing
            self._entries[key] = entry
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
            return entry

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


_DEFAULT_CACHE = TableCache()


def table_format(path: str | os.PathLike[str]) -> Literal["csv", "tsv"] | None:
    ext = os.path.splitext(os.fspath(path))[1].lower()
    if ext == ".csv":
        return "csv"
    if ext in (".tsv", ".tab"):
        return "tsv"
    return None


def read_table_page(
    path: str | os.PathLike[str],
    *,
    sheet: str | None = None,
    offset: int = 0,
    limit: int = DEFAULT_PAGE_LIMIT,
    delimiter: str | None = None,
    version: str | None = None,
    cache: TableCache | None = None,
) -> TablePage:
    """Reads one page of data rows from a CSV/TSV file without loading the full file."""
    raw_path = os.fspath(path)
    chosen = _delimiter_for(raw_path, delimiter)
    sheet_name = os.path.basename(raw_path) or "Sheet1"
    if sheet not in (None, "", sheet_name):
        raise Refused(404, words.TABLE_BAD_SHEET)

    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(int(limit), MAX_PAGE_LIMIT))
    target_cache = cache if cache is not None else _DEFAULT_CACHE
    fh, info = _open_regular(raw_path)
    try:
        key_version = version if version is not None else _stamp_version(info)
        key = (os.path.abspath(raw_path), key_version, chosen)
        entry = target_cache.get(key)
        if entry is None:
            built = _build_index(fh, info.st_size, chosen, sheet_name, target_cache._stride)
            entry = target_cache.put(key, built)
        with entry.lock:
            if not entry.is_complete and entry.indexed_rows <= safe_offset + safe_limit:
                _advance_index(fh, entry, safe_offset + safe_limit)
            rows, truncated = _read_slice(fh, entry, safe_offset, safe_limit)
            total_cols = max([entry.total_cols, *(len(row) for row in rows)], default=0)
            entry.total_cols = total_cols
            return TablePage(
                sheet=entry.sheet,
                sheets=[entry.sheet],
                headers=list(entry.headers),
                rows=rows,
                total_rows=entry.indexed_rows,
                total_cols=total_cols,
                offset=safe_offset,
                is_complete=entry.is_complete,
                truncated_cells=truncated,
            )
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


def _stamp_version(info: os.stat_result) -> str:
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}"


def _delimiter_for(path: str, delimiter: str | None) -> str:
    if delimiter is None:
        ext = os.path.splitext(path)[1].lower()
        found = _DELIMITERS.get(ext)
        if found is None:
            raise Refused(400, words.DOC_UNREADABLE)
        return found
    if len(delimiter) != 1 or delimiter in ("\r", "\n", '"') or ord(delimiter) > 127:
        raise Refused(400, words.DOC_UNREADABLE)
    return delimiter


def _special_re(delim_byte: int) -> re.Pattern[bytes]:
    pattern = _SPECIAL_PATTERNS.get(delim_byte)
    if pattern is None:
        pattern = re.compile(rb"[" + re.escape(bytes([delim_byte])) + rb"\r\n]")
        _SPECIAL_PATTERNS[delim_byte] = pattern
    return pattern


def _char_special_re(delimiter: str) -> re.Pattern[str]:
    pattern = _CHAR_SPECIAL_PATTERNS.get(delimiter)
    if pattern is None:
        pattern = re.compile("[" + re.escape(delimiter) + "\r\n]")
        _CHAR_SPECIAL_PATTERNS[delimiter] = pattern
    return pattern


def _advance_state(
    chunk: bytes,
    base: int,
    state: int,
    delim_byte: int,
    special_re: re.Pattern[bytes],
    on_record_start: Callable[[int], bool],
) -> tuple[int, bool]:
    """Advances CSV/TSV record state across chunk bytes. Returns `(new_state, stopped)`."""
    idx, end = 0, len(chunk)
    # Fast path for unquoted LF-only slices aligned to a record start.
    if state == _START_RECORD and b'"' not in chunk and b"\r" not in chunk:
        while idx < end:
            if on_record_start(base + idx):
                return _START_RECORD, True
            nl = chunk.find(b"\n", idx)
            if nl == -1:
                return _IN_FIELD, False
            idx = nl + 1
        return _START_RECORD, False

    while idx < end:
        if state == _AFTER_CR:
            state = _START_RECORD
            if chunk[idx] == _LF:
                idx += 1
            continue
        if state == _IN_QUOTED:
            q = chunk.find(b'"', idx)
            if q == -1:
                return _IN_QUOTED, False
            idx = q + 1
            state = _AFTER_QUOTE
            continue
        if state == _IN_FIELD:
            match = special_re.search(chunk, idx)
            if match is None:
                return _IN_FIELD, False
            byte = match.group(0)[0]
            idx = match.end()
            if byte == delim_byte:
                state = _START_FIELD
            elif byte == _LF:
                state = _START_RECORD
            else:
                state = _AFTER_CR
            continue
        if state == _START_RECORD and on_record_start(base + idx):
            return _START_RECORD, True
        byte = chunk[idx]
        idx += 1
        if byte == _QUOTE:
            state = _IN_QUOTED
        elif byte == delim_byte:
            state = _START_FIELD
        elif byte == _LF:
            state = _START_RECORD
        elif byte == _CR:
            state = _AFTER_CR
        else:
            state = _IN_FIELD
    return state, False


def _build_index(fh: io.BufferedReader, file_size: int, delimiter: str, sheet: str, stride: int) -> _TableIndex:
    fh.seek(0)
    lead = fh.read(4)
    if any(lead.startswith(bom) for bom in _OTHER_BOMS):
        raise Refused(400, words.DOC_UNREADABLE)
    data_start = len(codecs.BOM_UTF8) if lead.startswith(codecs.BOM_UTF8) else 0
    if file_size <= data_start:
        return _TableIndex(delimiter, sheet, [], 0, file_size, stride, [], 0, file_size, True)

    delim_byte = ord(delimiter)
    special_re = _special_re(delim_byte)
    fh.seek(data_start)
    pos, state, seen = data_start, _START_RECORD, 0
    d0_offset: int | None = None

    def on_record(offset: int) -> bool:
        nonlocal seen, d0_offset
        if seen == 0:
            seen = 1
            return False
        d0_offset = offset
        return True

    while pos - data_start <= _MAX_HEADER_BYTES:
        chunk = fh.read(_CHUNK_BYTES)
        if not chunk:
            break
        if b"\x00" in chunk:
            raise Refused(400, words.DOC_UNREADABLE)
        state, stopped = _advance_state(chunk, pos, state, delim_byte, special_re, on_record)
        pos += len(chunk)
        if stopped:
            break
    else:
        raise Refused(400, words.DOC_UNREADABLE)

    header_end = d0_offset if d0_offset is not None else file_size
    if header_end - data_start > _MAX_HEADER_BYTES:
        raise Refused(400, words.DOC_UNREADABLE)
    fh.seek(data_start)
    raw_header = fh.read(header_end - data_start)
    headers, _ = _parse_single_row(raw_header, delimiter)
    if d0_offset is None:
        return _TableIndex(delimiter, sheet, headers, len(headers), file_size, stride, [], 0, file_size, True)
    return _TableIndex(
        delimiter=delimiter,
        sheet=sheet,
        headers=headers,
        total_cols=len(headers),
        file_size=file_size,
        stride=stride,
        checkpoints=[d0_offset],
        indexed_rows=1,
        scan_offset=d0_offset,
        is_complete=False,
    )


def _advance_index(fh: io.BufferedReader, entry: _TableIndex, target_row: int) -> None:
    """Extends sparse byte-offset checkpoints forward until `target_row` is located or EOF."""
    delim_byte = ord(entry.delimiter)
    special_re = _special_re(delim_byte)
    fh.seek(entry.scan_offset)
    pos, state, first = entry.scan_offset, _START_RECORD, True
    indexed_rows = entry.indexed_rows
    scan_offset = entry.scan_offset
    is_complete = entry.is_complete
    new_checkpoints: list[int] = []

    def on_record(offset: int) -> bool:
        nonlocal first, indexed_rows, scan_offset
        if first:
            first = False
            return False
        row_idx = indexed_rows
        indexed_rows += 1
        scan_offset = offset
        if row_idx % entry.stride == 0:
            new_checkpoints.append(offset)
        return indexed_rows > target_row

    while True:
        chunk = fh.read(_CHUNK_BYTES)
        if not chunk:
            is_complete = True
            scan_offset = entry.file_size
            break
        if b"\x00" in chunk:
            raise Refused(400, words.DOC_UNREADABLE)
        state, stopped = _advance_state(chunk, pos, state, delim_byte, special_re, on_record)
        pos += len(chunk)
        if stopped:
            break

    # Commit progress only after a clean scan so failed reads leave cached state intact.
    entry.indexed_rows = indexed_rows
    entry.scan_offset = scan_offset
    entry.is_complete = is_complete
    if new_checkpoints:
        entry.checkpoints.extend(new_checkpoints)


def _parse_single_row(raw: bytes, delimiter: str) -> tuple[list[str], int]:
    rows, truncated = _read_rows(io.BytesIO(raw), delimiter, skip=0, limit=1)
    return (rows[0], truncated) if rows else ([], 0)


def _read_rows(fh: IO[bytes], delimiter: str, skip: int, limit: int) -> tuple[list[list[str]], int]:
    """Streaming RFC 4180 parser that caps each cell at `MAX_CELL_CHARS` without a global field limit."""
    wrapper = io.TextIOWrapper(fh, encoding="utf-8", errors="replace", newline="")
    rows: list[list[str]] = []
    truncated_total = 0
    state = _START_RECORD
    row: list[str] = []
    row_truncated = 0
    cell_parts: list[str] = []
    cell_len = 0
    cell_truncated = False
    skipped = 0
    in_record = False
    special = _char_special_re(delimiter)

    def add_text(piece: str) -> None:
        nonlocal cell_len, cell_truncated
        if not piece or skipped < skip:
            return
        if cell_len >= MAX_CELL_CHARS:
            cell_truncated = True
            return
        room = MAX_CELL_CHARS - cell_len
        if len(piece) <= room:
            cell_parts.append(piece)
            cell_len += len(piece)
        else:
            cell_parts.append(piece[:room])
            cell_len = MAX_CELL_CHARS
            cell_truncated = True

    def finish_field() -> None:
        nonlocal row_truncated, cell_len, cell_truncated
        if skipped >= skip:
            row.append("".join(cell_parts))
            if cell_truncated:
                row_truncated += 1
        cell_parts.clear()
        cell_len = 0
        cell_truncated = False

    def finish_record() -> bool:
        nonlocal skipped, row_truncated, truncated_total
        if skipped < skip:
            skipped += 1
            return False
        rows.append(list(row))
        truncated_total += row_truncated
        row.clear()
        row_truncated = 0
        return len(rows) >= limit

    try:
        while True:
            chunk = wrapper.read(_READ_CHUNK_CHARS)
            if not chunk:
                break
            if "\x00" in chunk:
                raise Refused(400, words.DOC_UNREADABLE)
            idx, end = 0, len(chunk)
            while idx < end:
                if state == _AFTER_CR:
                    state = _START_RECORD
                    if chunk[idx] == "\n":
                        idx += 1
                    continue
                if state == _IN_QUOTED:
                    q = chunk.find('"', idx)
                    if q == -1:
                        add_text(chunk[idx:])
                        idx = end
                    else:
                        add_text(chunk[idx:q])
                        idx = q + 1
                        state = _AFTER_QUOTE
                    continue
                if state == _IN_FIELD:
                    match = special.search(chunk, idx)
                    if match is None:
                        add_text(chunk[idx:])
                        idx = end
                    else:
                        add_text(chunk[idx : match.start()])
                        ch = match.group(0)
                        idx = match.end()
                        if ch == delimiter:
                            finish_field()
                            state = _START_FIELD
                        else:
                            finish_field()
                            in_record = False
                            state = _START_RECORD if ch == "\n" else _AFTER_CR
                            if finish_record():
                                return rows, truncated_total
                    continue
                ch = chunk[idx]
                idx += 1
                was_start_record = state == _START_RECORD
                if was_start_record:
                    in_record = True
                if ch == '"':
                    if state == _AFTER_QUOTE:
                        add_text('"')
                    state = _IN_QUOTED
                elif ch == delimiter:
                    finish_field()
                    state = _START_FIELD
                elif ch == "\n" or ch == "\r":
                    if not was_start_record:
                        finish_field()
                    in_record = False
                    state = _START_RECORD if ch == "\n" else _AFTER_CR
                    if finish_record():
                        return rows, truncated_total
                else:
                    add_text(ch)
                    state = _IN_FIELD
        if in_record:
            finish_field()
            finish_record()
    finally:
        wrapper.detach()
    return rows, truncated_total


def _read_slice(fh: io.BufferedReader, entry: _TableIndex, offset: int, limit: int) -> tuple[list[list[str]], int]:
    if offset >= entry.indexed_rows:
        return [], 0
    cp_index = offset // entry.stride
    skip = offset - cp_index * entry.stride
    fh.seek(entry.checkpoints[cp_index])
    return _read_rows(fh, entry.delimiter, skip, limit)
