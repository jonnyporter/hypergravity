"""Structural word and cell diffs for PDF, Office, ODF, and CSV/TSV files."""

from __future__ import annotations

import difflib
import errno
import itertools
import os
import re
import stat
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import words
from ..files import env as env_rules
from ..files.hiding import (
    _A_PLACE,
    _HAS_A_PASSWORD,
    _INLINE_ASSIGN,
    _NAMES_A_SECRET,
    _QUERY_PARAM,
    _QUOTED_WITH_A_NAME,
    _SHORTEST,
    _looks_random,
    without_secrets,
)
from ..files.spots import Refused
from . import extract, ooxml_read, tables
from .ooxml_safe import OOXMLSafeError
from .ooxml_write_sheet import column_letter

MAX_DIFF_LINES = 20
_MAX_SNIPPET_CHARS = 60
_MAX_DIFF_PDF_PAGES = 50
_PDF_DIFF_TIMEOUT = 15.0
_MAX_DIFF_LINE_SEQ = 200
_MAX_DIFF_BYTES = 16 * 1024 * 1024
_MAX_DIFF_HIDDEN_CHARS = 4_000
_TABLE_PAGE_SIZE = 200
_COMPARE_CHUNK = 64 * 1024

_HIDDEN_TOKEN = re.compile(r"\(hidden: [^()\n]+\)")
_SNIPPET_TOKEN = re.compile(r"\(hidden: [^()\n]+\)|\S+")
_PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|$)",
    re.DOTALL,
)
_EXTRA_HIDDEN = frozenset({"\u034f", "\u115f", "\u1160", "\u3164", "\uffa0"})

Scrubber = Callable[[str], str]


@dataclass(frozen=True)
class DocumentDiff:
    """Bounded structural diff sentences plus the overflow count."""

    lines: list[str]
    more_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_diff": list(self.lines),
            "doc_diff_more": self.more_count,
        }


class _DiffCollector:
    """Keeps at most `max_lines` sentences and counts everything past the cap."""

    def __init__(self, max_lines: int) -> None:
        self.limit = max(0, int(max_lines))
        self.lines: list[str] = []
        self.more_count = 0

    def add(self, line: str) -> None:
        if len(self.lines) < self.limit:
            self.lines.append(line)
        else:
            self.more_count += 1

    def add_range(self, start: int, end: int, build: Callable[[int], str]) -> None:
        if end < start:
            return
        room = self.limit - len(self.lines)
        if room > 0:
            emit_end = min(end, start + room - 1)
            for num in range(start, emit_end + 1):
                self.lines.append(build(num))
            start = emit_end + 1
        if start <= end:
            self.more_count += end - start + 1

    def build(self) -> DocumentDiff:
        return DocumentDiff(lines=self.lines, more_count=self.more_count)


def is_diffable_document(path: str | os.PathLike[str]) -> bool:
    """Returns `True` for document and table extensions supported by structural diff."""
    return extract.document_format(path) is not None


def _clean_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for ch in normalized:
        code = ord(ch)
        if ch in "\n\t":
            out.append(ch)
            continue
        if ch in _EXTRA_HIDDEN or 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF:
            continue
        cat = unicodedata.category(ch)
        if cat in ("Zl", "Zp"):
            out.append("\n")
        elif cat in ("Cf", "Cc"):
            continue
        else:
            out.append(ch)
    return "".join(out)


def _is_worth_it_named(name: str, value: str) -> bool:
    if len(value) < _SHORTEST or env_rules.is_harmless(name, value):
        return False
    if env_rules.begins_like_a_secret(value) or _looks_random(value):
        return True
    return _NAMES_A_SECRET.search(env_rules.in_capitals(name)) is not None and _A_PLACE.fullmatch(value) is None


def _scrub_unlearned(text: str) -> str:
    """Redacts URL secrets, private keys, and spaced assignments that `without_secrets` misses."""
    if not text:
        return ""
    text = _PRIVATE_KEY_BLOCK.sub("...", text)

    def sub_password(match: re.Match[str]) -> str:
        group = 1 if match[1] is not None else 2
        raw_val = match[group].rstrip("\"'`<>()")
        if not _is_worth_it_named("PASSWORD", raw_val):
            return match[0]
        start = match.start(group) - match.start(0)
        return match[0][:start] + "..." + match[0][start + len(raw_val) :]

    def sub_query(match: re.Match[str]) -> str:
        if not _is_worth_it_named(match[1], match[2]):
            return match[0]
        start = match.start(2) - match.start(0)
        return match[0][:start] + "..." + match[0][match.end(2) - match.start(0) :]

    def sub_quoted(match: re.Match[str]) -> str:
        group = next(i for i in (2, 3, 4) if match[i] is not None)
        if not _is_worth_it_named(match[1], match[group]):
            return match[0]
        start = match.start(group) - match.start(0)
        return match[0][:start] + "..." + match[0][match.end(group) - match.start(0) :]

    def sub_assign(match: re.Match[str]) -> str:
        if not _is_worth_it_named(match[1], match[2]):
            return match[0]
        start = match.start(2) - match.start(0)
        return match[0][:start] + "..." + match[0][match.end(2) - match.start(0) :]

    text = _HAS_A_PASSWORD.sub(sub_password, text)
    text = _QUERY_PARAM.sub(sub_query, text)
    text = _QUOTED_WITH_A_NAME.sub(sub_quoted, text)
    text = _INLINE_ASSIGN.sub(sub_assign, text)
    return without_secrets(text)


def _inserted_hidden_spans(cleaned: str, scrubbed: str) -> list[tuple[int, int]]:
    """Returns `(hidden: ...)` spans newly introduced by `scrub` so literal ones stay scrubbed."""
    if len(cleaned) > _MAX_DIFF_HIDDEN_CHARS or len(scrubbed) > _MAX_DIFF_HIDDEN_CHARS:
        return [
            (match.start(), match.end())
            for match in _HIDDEN_TOKEN.finditer(scrubbed)
            if match.group(0) not in cleaned
        ]
    spans: list[tuple[int, int]] = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, cleaned, scrubbed, autojunk=False).get_opcodes():
        if tag not in ("replace", "insert"):
            continue
        if "(hidden: " not in scrubbed[j1:j2]:
            continue
        # Include one trailing char in case SequenceMatcher placed the closing `)` in an equal span.
        limit = min(len(scrubbed), j2 + 1)
        for match in _HIDDEN_TOKEN.finditer(scrubbed, j1, limit):
            if match.start() >= j1 and match.end() <= limit:
                spans.append((match.start(), match.end()))
    return spans


def _scrub_text(text: str, scrub: Scrubber | None) -> str:
    cleaned = _clean_text(text)
    if not cleaned:
        return ""
    if scrub is None:
        return _scrub_unlearned(cleaned)
    scrubbed = scrub(cleaned)
    if scrubbed == cleaned or "(hidden: " not in scrubbed:
        return _scrub_unlearned(scrubbed)
    protected = _inserted_hidden_spans(cleaned, scrubbed)
    if not protected:
        return _scrub_unlearned(scrubbed)
    out: list[str] = []
    pos = 0
    for start, end in protected:
        if start < pos:
            continue
        out.append(_scrub_unlearned(scrubbed[pos:start]))
        out.append(scrubbed[start:end])
        pos = end
    out.append(_scrub_unlearned(scrubbed[pos:]))
    return "".join(out)


def _clip_snippet(text: str, limit: int = _MAX_SNIPPET_CHARS) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    pieces = _SNIPPET_TOKEN.findall(collapsed)
    if not pieces:
        return collapsed[: max(0, limit - 1)] + "…"
    kept: list[str] = []
    total = 0
    for piece in pieces:
        added = len(piece) if not kept else len(piece) + 1
        if kept and total + added > limit - 1:
            break
        if not kept and len(piece) > limit:
            if _HIDDEN_TOKEN.fullmatch(piece):
                return piece
            return piece[: max(0, limit - 1)] + "…"
        kept.append(piece)
        total += added
    return " ".join(kept) + "…"


def _trim_common_edges(old_items: list[str], new_items: list[str]) -> tuple[list[str], list[str]]:
    start = 0
    min_len = min(len(old_items), len(new_items))
    while start < min_len and old_items[start] == new_items[start]:
        start += 1
    end = 0
    while end < min_len - start and old_items[-1 - end] == new_items[-1 - end]:
        end += 1
    old_mid = old_items[start : len(old_items) - end]
    new_mid = new_items[start : len(new_items) - end]
    return old_mid, new_mid


def _emit_token_diff(out: _DiffCollector, label: str, old_line: str, new_line: str) -> None:
    old_mid, new_mid = _trim_common_edges(_SNIPPET_TOKEN.findall(old_line), _SNIPPET_TOKEN.findall(new_line))
    before = _clip_snippet(" ".join(old_mid))
    after = _clip_snippet(" ".join(new_mid))
    if before and after:
        if before == after:
            out.add(words.doc_diff_unit_changed(label))
        else:
            out.add(words.doc_diff_changed_text(label, before, after))
    elif after:
        out.add(words.doc_diff_added_text(label, after))
    elif before:
        out.add(words.doc_diff_removed_text(label, before))
    else:
        out.add(words.doc_diff_unit_changed(label))


def _diff_text_pair(
    out: _DiffCollector,
    label: str,
    raw_old: str,
    raw_new: str,
    scrub: Scrubber | None,
) -> None:
    old_clean = _clean_text(raw_old)
    new_clean = _clean_text(raw_new)
    if old_clean == new_clean:
        return
    # Scrub full text before extracting snippets so truncation never leaves half a secret.
    old_scrub = _scrub_text(old_clean, scrub)
    new_scrub = _scrub_text(new_clean, scrub)
    if old_scrub == new_scrub:
        out.add(words.doc_diff_unit_changed(label))
        return

    old_lines = old_scrub.splitlines()
    new_lines = new_scrub.splitlines()
    if len(old_lines) > _MAX_DIFF_LINE_SEQ or len(new_lines) > _MAX_DIFF_LINE_SEQ:
        old_mid, new_mid = _trim_common_edges(old_lines, new_lines)
        _emit_token_diff(out, label, " ".join(old_mid), " ".join(new_mid))
        return

    before_count = len(out.lines) + out.more_count
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            if i2 - i1 == j2 - j1:
                for old_line, new_line in zip(old_lines[i1:i2], new_lines[j1:j2], strict=True):
                    _emit_token_diff(out, label, old_line, new_line)
            else:
                _emit_token_diff(out, label, " ".join(old_lines[i1:i2]), " ".join(new_lines[j1:j2]))
        elif tag == "insert":
            added = _clip_snippet(" ".join(new_lines[j1:j2]))
            if added:
                out.add(words.doc_diff_added_text(label, added))
        elif tag == "delete":
            removed = _clip_snippet(" ".join(old_lines[i1:i2]))
            if removed:
                out.add(words.doc_diff_removed_text(label, removed))

    if len(out.lines) + out.more_count == before_count:
        out.add(words.doc_diff_unit_changed(label))


def _diff_tables(
    out: _DiffCollector,
    label: str,
    old_tables: tuple[tuple[tuple[str, ...], ...], ...],
    new_tables: tuple[tuple[tuple[str, ...], ...], ...],
    scrub: Scrubber | None,
) -> None:
    if old_tables == new_tables:
        return
    if len(old_tables) != len(new_tables):
        out.add(words.doc_diff_table_changed(label))
        return
    for old_tbl, new_tbl in zip(old_tables, new_tables, strict=True):
        if old_tbl == new_tbl:
            continue
        if len(old_tbl) != len(new_tbl):
            out.add(words.doc_diff_table_changed(label))
            continue
        for old_row, new_row in zip(old_tbl, new_tbl, strict=True):
            if old_row == new_row:
                continue
            width = max(len(old_row), len(new_row))
            for col in range(width):
                old_cell = old_row[col] if col < len(old_row) else ""
                new_cell = new_row[col] if col < len(new_row) else ""
                _diff_text_pair(out, label, old_cell, new_cell, scrub)


def _strip_title_line(text: str, title: str | None) -> str:
    if not title or not text.startswith(title):
        return text
    rest = text[len(title) :]
    if not rest:
        return ""
    return rest[1:] if rest.startswith("\n") else text


def _diff_units(
    out: _DiffCollector,
    unit_label: str,
    old_units: tuple[ooxml_read.DocumentUnit, ...],
    new_units: tuple[ooxml_read.DocumentUnit, ...],
    scrub: Scrubber | None,
    *,
    is_slides: bool,
) -> None:
    count = max(len(old_units), len(new_units))
    for idx in range(count):
        label = f"{unit_label} {idx + 1:,}"
        if idx >= len(old_units):
            out.add(words.doc_diff_unit_added(label))
            continue
        if idx >= len(new_units):
            out.add(words.doc_diff_unit_removed(label))
            continue
        old_u, new_u = old_units[idx], new_units[idx]
        if is_slides:
            if (old_u.name or "") != (new_u.name or ""):
                out.add(words.doc_diff_title_changed(label))
            old_body = _strip_title_line(old_u.text, old_u.name)
            new_body = _strip_title_line(new_u.text, new_u.name)
        else:
            old_body, new_body = old_u.text, new_u.text
        _diff_text_pair(out, label, old_body, new_body, scrub)
        _diff_tables(out, label, old_u.tables, new_u.tables, scrub)
        if is_slides and _clean_text(old_u.notes) != _clean_text(new_u.notes):
            out.add(words.doc_diff_notes_changed(label))


def _pdf_total(path: Path | None, helper: Path | None, deadline: float) -> int:
    if path is None:
        return 0
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Refused(504, words.DOC_HELPER_TIMEOUT)
    info = extract.pdf_info(path, helper=helper, timeout=remaining)
    if info["encrypted"]:
        raise Refused(400, words.DOC_ENCRYPTED)
    return info["pages"]


def _diff_pdf(
    out: _DiffCollector,
    old_path: Path | None,
    new_path: Path | None,
    scrub: Scrubber | None,
    helper: Path | None,
) -> None:
    deadline = time.monotonic() + _PDF_DIFF_TIMEOUT
    old_total = _pdf_total(old_path, helper, deadline)
    new_total = _pdf_total(new_path, helper, deadline)
    min_total = min(old_total, new_total)
    fetch_end = min(min_total, _MAX_DIFF_PDF_PAGES)
    if fetch_end > 0 and old_path is not None and new_path is not None:
        left_budget = deadline - time.monotonic()
        if left_budget <= 0:
            raise Refused(504, words.DOC_HELPER_TIMEOUT)
        old_fetched = extract.pdf_pages(old_path, 1, fetch_end, ocr=False, helper=helper, timeout=left_budget)
        right_budget = deadline - time.monotonic()
        if right_budget <= 0:
            raise Refused(504, words.DOC_HELPER_TIMEOUT)
        new_fetched = extract.pdf_pages(new_path, 1, fetch_end, ocr=False, helper=helper, timeout=right_budget)
        old_pages = [item["text"] for item in old_fetched["pages"]]
        new_pages = [item["text"] for item in new_fetched["pages"]]
        for idx in range(min(len(old_pages), len(new_pages))):
            _diff_text_pair(out, f"Page {idx + 1:,}", old_pages[idx], new_pages[idx], scrub)
        if min(len(old_pages), len(new_pages)) < fetch_end:
            out.add(words.DOC_DIFF_UNCOMPARABLE)

    if min_total > _MAX_DIFF_PDF_PAGES:
        out.add(words.DOC_DIFF_UNCOMPARABLE)
    if new_total > old_total:
        out.add_range(old_total + 1, new_total, lambda num: words.doc_diff_unit_added(f"Page {num:,}"))
    elif old_total > new_total:
        out.add_range(new_total + 1, old_total, lambda num: words.doc_diff_unit_removed(f"Page {num:,}"))


def _iter_csv_rows(path: Path | None) -> Iterator[list[str]]:
    if path is None:
        return
    cache = tables.TableCache(max_entries=2)
    offset = 0
    first = True
    while True:
        page = tables.read_table_page(path, offset=offset, limit=_TABLE_PAGE_SIZE, cache=cache)
        if first:
            first = False
            if page.headers or page.rows:
                yield page.headers
        if not page.rows:
            break
        yield from page.rows
        offset += len(page.rows)
        if page.is_complete:
            break


def _diff_row_streams(
    out: _DiffCollector,
    sheet_prefix: str | None,
    old_rows: Iterator[list[str]],
    new_rows: Iterator[list[str]],
    scrub: Scrubber | None,
) -> None:
    for row_num, (old_row, new_row) in enumerate(itertools.zip_longest(old_rows, new_rows, fillvalue=()), start=1):
        if old_row == new_row:
            continue
        width = max(len(old_row), len(new_row))
        where = f"{sheet_prefix}, row {row_num:,}" if sheet_prefix else f"Row {row_num:,}"
        for col_idx in range(width):
            raw_old = old_row[col_idx] if col_idx < len(old_row) else ""
            raw_new = new_row[col_idx] if col_idx < len(new_row) else ""
            old_clean = _clean_text(raw_old)
            new_clean = _clean_text(raw_new)
            if old_clean == new_clean:
                continue
            ref = f"{column_letter(col_idx + 1)}{row_num}"
            old_scrub = _scrub_text(old_clean, scrub)
            new_scrub = _scrub_text(new_clean, scrub)
            if old_scrub == new_scrub:
                out.add(words.doc_diff_cell_changed(where, ref, None, None))
            else:
                old_disp = _clip_snippet(old_scrub) if old_scrub else ""
                new_disp = _clip_snippet(new_scrub) if new_scrub else ""
                if old_disp == new_disp:
                    out.add(words.doc_diff_cell_changed(where, ref, None, None))
                else:
                    out.add(words.doc_diff_cell_changed(where, ref, old_disp, new_disp))


def _diff_spreadsheets(
    out: _DiffCollector,
    old_path: Path | None,
    new_path: Path | None,
    scrub: Scrubber | None,
) -> None:
    old_sheets = ooxml_read.list_sheets(old_path) if old_path is not None else []
    new_sheets = ooxml_read.list_sheets(new_path) if new_path is not None else []
    old_set = set(old_sheets)
    new_set = set(new_sheets)
    ordered = list(dict.fromkeys([*old_sheets, *new_sheets]))
    for sheet_name in ordered:
        safe_sheet = _clip_snippet(_scrub_text(sheet_name, scrub))
        label = f"Sheet {safe_sheet}"
        if sheet_name not in old_set:
            out.add(words.doc_diff_unit_added(label))
            continue
        if sheet_name not in new_set:
            out.add(words.doc_diff_unit_removed(label))
            continue
        assert old_path is not None and new_path is not None
        with (
            closing(ooxml_read.iter_sheet_rows(old_path, sheet_name)) as old_stream,
            closing(ooxml_read.iter_sheet_rows(new_path, sheet_name)) as new_stream,
        ):
            _diff_row_streams(out, label, old_stream, new_stream, scrub)


def _open_regular_fd(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "Not a regular file")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _files_identical(old_path: Path, new_path: Path) -> bool:
    left_fd = _open_regular_fd(old_path)
    try:
        right_fd = _open_regular_fd(new_path)
    except BaseException:
        os.close(left_fd)
        raise
    with os.fdopen(left_fd, "rb") as left, os.fdopen(right_fd, "rb") as right:
        if os.fstat(left.fileno()).st_size != os.fstat(right.fileno()).st_size:
            return False
        while True:
            a = left.read(_COMPARE_CHUNK)
            b = right.read(_COMPARE_CHUNK)
            if a != b:
                return False
            if not a:
                return True


def diff_document_paths(
    old_path: str | os.PathLike[str] | None,
    new_path: str | os.PathLike[str] | None,
    *,
    scrub: Scrubber | None = None,
    max_lines: int = MAX_DIFF_LINES,
    format_hint: str | None = None,
    helper: Path | None = None,
) -> DocumentDiff:
    """Compares two document files structurally and returns up to `max_lines` scrubbed sentences."""
    if old_path is None and new_path is None:
        return DocumentDiff(lines=[], more_count=0)
    old_p = Path(old_path) if old_path is not None else None
    new_p = Path(new_path) if new_path is not None else None
    if old_p is not None and new_p is not None:
        try:
            if _files_identical(old_p, new_p):
                return DocumentDiff(lines=[], more_count=0)
        except OSError:
            return DocumentDiff(lines=[words.DOC_DIFF_UNCOMPARABLE], more_count=0)

    fmt = format_hint
    if fmt is None:
        sample = new_p if new_p is not None else old_p
        assert sample is not None
        fmt = extract.document_format(sample)
    if fmt is None:
        return DocumentDiff(lines=[words.DOC_DIFF_UNCOMPARABLE], more_count=0)

    collector = _DiffCollector(max_lines)
    try:
        if fmt == "pdf":
            _diff_pdf(collector, old_p, new_p, scrub, helper)
        elif fmt in ("csv", "tsv"):
            with closing(_iter_csv_rows(old_p)) as old_rows, closing(_iter_csv_rows(new_p)) as new_rows:
                _diff_row_streams(collector, None, old_rows, new_rows, scrub)
        elif fmt in ("xlsx", "ods"):
            _diff_spreadsheets(collector, old_p, new_p, scrub)
        elif fmt in ("docx", "pptx", "odt", "odp"):
            old_units = ooxml_read.read_document(old_p).units if old_p is not None else ()
            new_units = ooxml_read.read_document(new_p).units if new_p is not None else ()
            is_slides = fmt in ("pptx", "odp")
            _diff_units(collector, "Slide" if is_slides else "Page", old_units, new_units, scrub, is_slides=is_slides)
        else:
            return DocumentDiff(lines=[words.DOC_DIFF_UNCOMPARABLE], more_count=0)
    except (Refused, OOXMLSafeError, OSError, ValueError):
        return DocumentDiff(lines=[words.DOC_DIFF_UNCOMPARABLE], more_count=0)
    return collector.build()


def diff_document_bytes(
    old_bytes: bytes | None,
    new_bytes: bytes | None,
    *,
    path: str | os.PathLike[str],
    scrub: Scrubber | None = None,
    max_lines: int = MAX_DIFF_LINES,
    helper: Path | None = None,
) -> DocumentDiff:
    """Compares two in-memory document revisions structurally without modifying the workspace."""
    if old_bytes == new_bytes:
        return DocumentDiff(lines=[], more_count=0)
    fmt = extract.document_format(path)
    if fmt is None:
        return DocumentDiff(lines=[words.DOC_DIFF_UNCOMPARABLE], more_count=0)
    for data in (old_bytes, new_bytes):
        if data is not None and len(data) > _MAX_DIFF_BYTES:
            return DocumentDiff(lines=[words.DOC_DIFF_UNCOMPARABLE], more_count=0)

    ext = os.path.splitext(os.fspath(path))[1].lower()
    with tempfile.TemporaryDirectory(prefix="hg-docdiff-") as tmp_dir:
        old_p: Path | None = None
        new_p: Path | None = None
        if old_bytes is not None:
            old_p = Path(tmp_dir) / f"old{ext}"
            old_p.write_bytes(old_bytes)
        if new_bytes is not None:
            new_p = Path(tmp_dir) / f"new{ext}"
            new_p.write_bytes(new_bytes)
        return diff_document_paths(
            old_p,
            new_p,
            scrub=scrub,
            max_lines=max_lines,
            format_hint=fmt,
            helper=helper,
        )
