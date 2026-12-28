"""Bounded slice extraction for PDF (via `hypergravity-docs`), Office, ODF, and CSV/TSV files."""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import selectors
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from ..system import host as native
from .. import words
from ..files.spots import Refused, refused
from . import ooxml_read, tables
from .ooxml_safe import OOXMLSafeError

DOCS_HELPER_NAME = "hypergravity-docs"
MAX_PDF_PAGES = 3
MAX_DOC_PAGES = 3
MAX_SLIDES = 5
MAX_ROWS = 200
MAX_OUTPUT_CHARS = 16_384

_PDF_INFO_TIMEOUT = 30.0
_PDF_PAGE_TIMEOUT = 30.0
_FIRST_OCR_TIMEOUT = 180.0
_PDF_TIMEOUT_SLACK = 15.0
_HELPER_EXIT_GRACE = 2.0
_MAX_HELPER_STDOUT_BYTES = 16 * 1024 * 1024
_MAX_HELPER_STDERR_BYTES = 8 * 1024
_OOXML_FORMATS = frozenset({"docx", "xlsx", "pptx", "odt", "ods", "odp"})
_SIZE_ERROR_REASONS = frozenset({"size", "ratio", "entries", "depth"})
_ENV_ALLOWLIST = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME")
_REQUEST_IDS = itertools.count(1)
_OCR_UPDATE: ContextVar[Callable[[int], None] | None] = ContextVar("ocr_update", default=None)
_T = TypeVar("_T")


async def with_ocr_status(read: Awaitable[_T], status: Callable[[str], Awaitable[None]]) -> _T:
    """Forward progress from this read's worker thread only while the step is active."""
    loop = asyncio.get_running_loop()
    active = True

    async def update(page: int) -> None:
        if active:
            await status(words.running_ocr(page, None))

    def report(page: int) -> None:
        if active:
            loop.call_soon_threadsafe(lambda: loop.create_task(update(page)))

    token = _OCR_UPDATE.set(report)
    try:
        return await read
    finally:
        active = False
        _OCR_UPDATE.reset(token)


@dataclass(frozen=True)
class DocumentInfo:
    """High-level metadata for a supported document or table."""

    format: str
    unit_kind: str
    pages: int | None = None
    slides: int | None = None
    sheets: tuple[str, ...] = ()
    rows: int | None = None
    cols: int | None = None
    encrypted: bool = False
    title: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "unit_kind": self.unit_kind,
            "pages": self.pages,
            "slides": self.slides,
            "sheets": list(self.sheets),
            "rows": self.rows,
            "cols": self.cols,
            "encrypted": self.encrypted,
            "title": self.title,
        }


@dataclass(frozen=True)
class DocumentSlice:
    """One bounded slice of extracted document text."""

    format: str
    unit_kind: str
    start: int
    end: int
    total: int
    text: str
    sheet: str | None = None
    sheets: tuple[str, ...] = ()
    next_hint: str | None = None
    used_ocr: bool = False
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "unit_kind": self.unit_kind,
            "start": self.start,
            "end": self.end,
            "total": self.total,
            "text": self.text,
            "sheet": self.sheet,
            "sheets": list(self.sheets),
            "next_hint": self.next_hint,
            "used_ocr": self.used_ocr,
            "truncated": self.truncated,
        }


def document_format(path: str | os.PathLike[str]) -> str | None:
    """Returns the canonical document format for supported extensions, or `None`."""
    ext = os.path.splitext(os.fspath(path))[1].lower()
    if ext == ".pdf":
        return "pdf"
    table_fmt = tables.table_format(path)
    if table_fmt is not None:
        return table_fmt
    bare = ext.lstrip(".")
    return bare if bare in _OOXML_FORMATS else None


def find_docs_helper() -> Path | None:
    """Finds `hypergravity-docs` beside the helper or in the checkout build folder."""
    chosen = os.environ.get("HYPERGRAVITY_DOCS")
    if chosen is not None:
        return Path(chosen) if Path(chosen).is_file() else None
    beside = Path(sys.executable).with_name(DOCS_HELPER_NAME)
    if beside.is_file():
        return beside
    built = Path(__file__).resolve().parents[3] / "docs-helper" / ".build"
    places = ("out/Products/Release", "out/Products/Debug", "release", "debug")
    found = [path for place in places if (path := built / place / DOCS_HELPER_NAME).is_file()]
    return max(found, key=lambda path: path.stat().st_mtime, default=None)


def _helper_env() -> dict[str, str]:
    env = {key: os.environ[key] for key in _ENV_ALLOWLIST if key in os.environ}
    env.setdefault("LANG", "en_US.UTF-8")
    return env


def _verify_regular_file(path: str | os.PathLike[str]) -> str:
    raw = os.fspath(path)
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(raw, flags)
    except OSError as exc:
        raise refused(exc) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Refused(404, words.NOT_A_FILE)
    finally:
        os.close(fd)
    return os.path.abspath(raw)


def _stop_process_group(proc: subprocess.Popen[bytes]) -> None:
    for sig, wait in ((signal.SIGTERM, _HELPER_EXIT_GRACE), (native.force, 1.0)):
        if proc.poll() is not None:
            return
        try:
            native.signal_tree(proc.pid, sig)
        except OSError:
            pass
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _parse_reply_line(raw_line: bytes, request_id: int) -> dict[str, Any] | None:
    try:
        parsed = json.loads(raw_line)
    except ValueError:
        return None
    msg_id = parsed.get("id") if isinstance(parsed, dict) else None
    if isinstance(msg_id, int) and not isinstance(msg_id, bool) and msg_id == request_id:
        return parsed
    return None


def _call_docs_helper(
    payload: dict[str, Any],
    *,
    timeout: float,
    helper: Path | None = None,
) -> dict[str, Any]:
    program = helper if helper is not None else find_docs_helper()
    if program is None:
        raise Refused(503, words.NO_DOCS_HELPER)
    request_id = next(_REQUEST_IDS)
    raw_request = (json.dumps({"id": request_id, **payload}, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        proc = subprocess.Popen(
            [str(program)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_helper_env(),
            start_new_session=True,
        )
    except OSError as exc:
        raise Refused(503, words.NO_DOCS_HELPER) from exc

    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    sel = selectors.DefaultSelector()
    stdout_buf = bytearray()
    stdout_total = 0
    stderr_total = 0
    reply: dict[str, Any] | None = None
    deadline = time.monotonic() + timeout
    cold = payload.get("progress") is True
    try:
        try:
            proc.stdin.write(raw_request)
            proc.stdin.flush()
        except OSError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

        for stream, tag in ((proc.stdout, "stdout"), (proc.stderr, "stderr")):
            os.set_blocking(stream.fileno(), False)
            sel.register(stream, selectors.EVENT_READ, data=tag)

        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Refused(504, words.DOC_HELPER_TIMEOUT)
            events = sel.select(timeout=remaining)
            if not events:
                raise Refused(504, words.DOC_HELPER_TIMEOUT)
            for key, _ in events:
                try:
                    chunk = os.read(key.fd, 65_536)
                except BlockingIOError:
                    continue
                except OSError:
                    sel.unregister(key.fileobj)
                    continue
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                if key.data == "stderr":
                    stderr_total = min(_MAX_HELPER_STDERR_BYTES, stderr_total + len(chunk))
                    continue
                stdout_total += len(chunk)
                if stdout_total > _MAX_HELPER_STDOUT_BYTES:
                    raise Refused(500, words.DOC_HELPER_FAILED)
                stdout_buf.extend(chunk)
                while (nl := stdout_buf.find(b"\n")) >= 0:
                    line = bytes(stdout_buf[:nl])
                    del stdout_buf[: nl + 1]
                    if (found := _parse_reply_line(line, request_id)) is not None:
                        if type(page := found.get("ocr_page")) is int and page > 0:
                            if cold:
                                deadline += _FIRST_OCR_TIMEOUT
                                cold = False
                            if report := _OCR_UPDATE.get():
                                report(page)
                            continue
                        reply = found
                        break
                if reply is not None:
                    break
            if reply is not None:
                break

        if reply is None and stdout_buf:
            reply = _parse_reply_line(bytes(stdout_buf), request_id)
        try:
            proc.wait(timeout=max(0.1, min(_HELPER_EXIT_GRACE, deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            _stop_process_group(proc)
    finally:
        sel.close()
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except OSError:
                pass
        if proc.poll() is None:
            _stop_process_group(proc)

    if reply is None:
        raise Refused(500, words.DOC_HELPER_FAILED)
    if "ok" in reply and isinstance(reply["ok"], dict):
        return reply["ok"]
    why = str(reply.get("why") or "").lower()
    err = str(reply.get("error") or "").lower()
    if why == "timeout":
        raise Refused(504, words.DOC_HELPER_TIMEOUT)
    if why == "limit":
        raise Refused(413, words.DOC_UNREADABLE)
    if why == "encrypted" or "password" in err or "encrypted" in err:
        raise Refused(400, words.DOC_ENCRYPTED)
    raise Refused(400, words.DOC_HELPER_FAILED)


def pdf_info(
    path: str | os.PathLike[str],
    *,
    helper: Path | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Queries `hypergravity-docs` for page count, encryption flag, and title."""
    abs_path = _verify_regular_file(path)
    limit = _PDF_INFO_TIMEOUT if timeout is None else max(0.05, float(timeout))
    result = _call_docs_helper({"do": "pdf_info", "path": abs_path}, timeout=limit, helper=helper)
    raw_pages = result.get("pages", 0)
    if isinstance(raw_pages, bool) or not isinstance(raw_pages, int) or raw_pages < 0:
        raise Refused(500, words.DOC_HELPER_FAILED)
    title = result.get("title")
    return {
        "pages": raw_pages,
        "encrypted": bool(result.get("encrypted")),
        "title": title if isinstance(title, str) and title else None,
    }


def pdf_pages(
    path: str | os.PathLike[str],
    start: int,
    end: int,
    *,
    ocr: bool = False,
    helper: Path | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Reads 1-based inclusive PDF pages from `hypergravity-docs`, with optional OCR."""
    abs_path = _verify_regular_file(path)
    safe_start = max(1, int(start))
    safe_end = max(safe_start, int(end))
    count = safe_end - safe_start + 1
    limit = (_PDF_PAGE_TIMEOUT * count + _PDF_TIMEOUT_SLACK) if timeout is None else max(0.05, float(timeout))
    result = _call_docs_helper(
        {"do": "pdf_pages", "path": abs_path, "start": safe_start, "end": safe_end,
         "ocr": bool(ocr), "progress": timeout is None},
        timeout=limit,
        helper=helper,
    )
    raw_list = result.get("pages")
    if not isinstance(raw_list, list):
        raise Refused(500, words.DOC_HELPER_FAILED)
    pages: list[dict[str, Any]] = []
    for offset, entry in enumerate(raw_list):
        if not isinstance(entry, dict):
            continue
        raw_num = entry.get("page", safe_start + offset)
        page_num = raw_num if isinstance(raw_num, int) and not isinstance(raw_num, bool) else safe_start + offset
        raw_text = entry.get("text")
        pages.append({
            "page": page_num,
            "text": raw_text if isinstance(raw_text, str) else "",
            "used_ocr": bool(entry.get("used_ocr")),
        })
    raw_total = result.get("total", len(pages))
    total = raw_total if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0 else len(pages)
    return {"pages": pages, "total": total}


def _safe_error(exc: OOXMLSafeError) -> Refused:
    if exc.reason == "encrypted":
        return Refused(400, words.DOC_FILE_ENCRYPTED)
    status = 413 if exc.reason in _SIZE_ERROR_REASONS else 400
    return Refused(status, words.DOC_UNREADABLE)


def _truncate_text(text: str, limit: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    suffix = "\n... [output truncated]"
    budget = max(0, limit - len(suffix))
    if budget == 0:
        return text[:limit], True
    cut = text[:budget]
    split_at = max(cut.rfind("\n"), cut.rfind(" "), cut.rfind("\t"))
    if split_at >= max(0, budget - 500):
        cut = cut[:split_at].rstrip()
    return f"{cut}{suffix}", True


def _format_tables(doc_tables: tuple[tuple[tuple[str, ...], ...], ...]) -> str:
    blocks: list[str] = []
    for table in doc_tables:
        if table:
            blocks.append("\n".join("\t".join(row) for row in table))
    return "\n\n".join(blocks)


def _slice_pdf(
    path: str | os.PathLike[str],
    *,
    page_start: int,
    page_end: int,
    ocr: bool,
    helper: Path | None,
    max_chars: int,
) -> DocumentSlice:
    name = os.path.basename(os.fspath(path))
    info = pdf_info(path, helper=helper)
    if info["encrypted"]:
        raise Refused(400, words.DOC_ENCRYPTED)
    total = info["pages"]
    if total == 0:
        body = f"Document: {name} (PDF, 0 pages)\n\n{words.DOC_NO_TEXT}"
        text, truncated = _truncate_text(body, max_chars)
        return DocumentSlice("pdf", "page", 0, 0, 0, text, truncated=truncated)

    start = max(1, int(page_start))
    if start > total:
        header = f"Document: {name} (PDF, {total:,} {'page' if total == 1 else 'pages'}; requested page {start:,} is past the end)"
        text, truncated = _truncate_text(header, max_chars)
        return DocumentSlice("pdf", "page", start, total, total, text, truncated=truncated)

    requested_end = max(start, int(page_end))
    end = min(total, requested_end, start + MAX_PDF_PAGES - 1)
    fetched = pdf_pages(path, start, end, ocr=ocr, helper=helper)
    pages = fetched["pages"]
    used_ocr = any(item["used_ocr"] for item in pages)
    total = max(total, fetched["total"])

    next_hint: str | None = None
    if end < total:
        next_end = min(total, end + MAX_PDF_PAGES)
        next_hint = f"page_start={end + 1}, page_end={next_end}"

    range_label = f"page {start:,}" if start == end else f"pages {start:,}-{end:,}"
    header = f"Document: {name} (PDF, {range_label} of {total:,})"
    if next_hint:
        header = f"{header}\nNext slice: {next_hint}"

    sections: list[str] = []
    for item in pages:
        tag = f"--- Page {item['page']:,} (OCR) ---" if item["used_ocr"] else f"--- Page {item['page']:,} ---"
        content = item["text"].strip() or words.DOC_NO_TEXT
        sections.append(f"{tag}\n{content}")
    raw_text = f"{header}\n\n" + "\n\n".join(sections) if sections else header
    text, truncated = _truncate_text(raw_text, max_chars)
    return DocumentSlice(
        format="pdf",
        unit_kind="page",
        start=start,
        end=end,
        total=total,
        text=text,
        next_hint=next_hint,
        used_ocr=used_ocr,
        truncated=truncated,
    )


def _slice_ooxml_units(
    path: str | os.PathLike[str],
    fmt: str,
    *,
    page_start: int,
    page_end: int,
    max_chars: int,
) -> DocumentSlice:
    name = os.path.basename(os.fspath(path))
    try:
        doc = ooxml_read.read_document(path)
    except OOXMLSafeError as exc:
        raise _safe_error(exc) from exc
    except OSError as exc:
        raise refused(exc) from exc

    is_slides = doc.unit_kind == "slide"
    step_limit = MAX_SLIDES if is_slides else MAX_DOC_PAGES
    label_cap = "Slide" if is_slides else "Page"
    label_low = "slide" if is_slides else "page"
    plural_low = "slides" if is_slides else "pages"
    total = len(doc.units)
    if total == 0:
        header = f"Document: {name} ({fmt.upper()}, 0 {plural_low})"
        text, truncated = _truncate_text(header, max_chars)
        return DocumentSlice(fmt, doc.unit_kind, 0, 0, 0, text, truncated=truncated)

    start = max(1, int(page_start))
    if start > total:
        header = f"Document: {name} ({fmt.upper()}, {total:,} {label_low if total == 1 else plural_low}; requested {label_low} {start:,} is past the end)"
        text, truncated = _truncate_text(header, max_chars)
        return DocumentSlice(fmt, doc.unit_kind, start, total, total, text, truncated=truncated)

    end = min(total, max(start, int(page_end)), start + step_limit - 1)
    next_hint: str | None = None
    if end < total:
        next_end = min(total, end + step_limit)
        next_hint = f"page_start={end + 1}, page_end={next_end}"

    range_label = f"{label_low} {start:,}" if start == end else f"{plural_low} {start:,}-{end:,}"
    header = f"Document: {name} ({fmt.upper()}, {range_label} of {total:,})"
    if next_hint:
        header = f"{header}\nNext slice: {next_hint}"

    sections: list[str] = []
    for unit in doc.units[start - 1 : end]:
        title_suffix = f": {unit.name}" if unit.name and not unit.text.startswith(unit.name) else ""
        parts = [f"--- {label_cap} {unit.index:,}{title_suffix} ---"]
        if unit.text:
            parts.append(unit.text)
        if unit.tables:
            parts.append(_format_tables(unit.tables))
        if unit.notes:
            parts.append(f"Notes:\n{unit.notes}")
        sections.append("\n".join(parts))

    raw_text = f"{header}\n\n" + "\n\n".join(sections)
    text, truncated = _truncate_text(raw_text, max_chars)
    return DocumentSlice(
        format=fmt,
        unit_kind=doc.unit_kind,
        start=start,
        end=end,
        total=total,
        text=text,
        next_hint=next_hint,
        truncated=truncated,
    )


def _slice_table(
    path: str | os.PathLike[str],
    fmt: str,
    *,
    sheet: str | None,
    row_start: int,
    row_end: int,
    max_chars: int,
) -> DocumentSlice:
    name = os.path.basename(os.fspath(path))
    start = max(1, int(row_start))
    requested_end = max(start, int(row_end))
    limit = min(requested_end - start + 1, MAX_ROWS)
    offset = start - 1
    try:
        if fmt in ("csv", "tsv"):
            csv_page = tables.read_table_page(path, sheet=sheet, offset=offset, limit=limit)
            sheet_name = csv_page.sheet
            sheet_names = tuple(csv_page.sheets)
            headers = csv_page.headers
            rows = csv_page.rows
            total_rows = csv_page.total_rows
            is_complete = csv_page.is_complete
        else:
            ox_page = ooxml_read.read_table_page(path, sheet=sheet, offset=offset, limit=limit)
            sheet_name = ox_page.sheet
            sheet_names = ox_page.sheets
            headers = ox_page.headers
            rows = ox_page.rows
            total_rows = ox_page.total_rows
            is_complete = ox_page.is_complete
    except OOXMLSafeError as exc:
        raise _safe_error(exc) from exc
    except ValueError as exc:
        raise Refused(404, words.TABLE_BAD_SHEET) from exc
    except OSError as exc:
        raise refused(exc) from exc

    end = offset + len(rows) if rows else 0
    total_label = f"{total_rows:,}" if is_complete else f"{total_rows:,}+"
    more_rows = (not is_complete) or (end < total_rows)
    next_hint: str | None = None
    if rows and more_rows:
        next_hint = f"row_start={end + 1}, row_end={end + MAX_ROWS}"
    elif not rows and start == 1 and not is_complete:
        next_hint = f"row_start=1, row_end={MAX_ROWS}"

    if rows:
        range_label = f"row {start:,}" if start == end else f"rows {start:,}-{end:,}"
        header = f"Table: {name} ({fmt.upper()}, sheet {sheet_name}, {range_label} of {total_label})"
    elif total_rows == 0 and not headers:
        header = f"Table: {name} ({fmt.upper()}, sheet {sheet_name}, 0 rows)"
    elif total_rows == 0:
        header = f"Table: {name} ({fmt.upper()}, sheet {sheet_name}, 0 data rows)"
    else:
        header = f"Table: {name} ({fmt.upper()}, sheet {sheet_name}, requested row {start:,} of {total_label})"
    if len(sheet_names) > 1:
        header = f"{header}\nSheets: {', '.join(sheet_names)}"
    if next_hint:
        header = f"{header}\nNext slice: {next_hint}"

    lines = [header]
    if headers:
        lines.append("Columns: " + "\t".join(headers))
    if rows:
        lines.append("")
        for idx, row in enumerate(rows, start=start):
            lines.append(f"{idx}\t" + "\t".join(row))
    elif total_rows == 0 and not headers:
        lines.append("")
        lines.append("This sheet is empty")

    text, truncated = _truncate_text("\n".join(lines), max_chars)
    return DocumentSlice(
        format=fmt,
        unit_kind="row",
        start=start if rows else 0,
        end=end,
        total=total_rows,
        text=text,
        sheet=sheet_name,
        sheets=sheet_names,
        next_hint=next_hint,
        truncated=truncated,
    )


def document_info(path: str | os.PathLike[str], *, helper: Path | None = None) -> DocumentInfo:
    """Returns structural metadata for PDF, Office, ODF, or CSV/TSV files."""
    fmt = document_format(path)
    if fmt is None:
        raise Refused(415, words.DOC_UNSUPPORTED)
    if fmt == "pdf":
        info = pdf_info(path, helper=helper)
        return DocumentInfo(
            format="pdf",
            unit_kind="page",
            pages=info["pages"],
            encrypted=info["encrypted"],
            title=info["title"],
        )
    if fmt in ("csv", "tsv"):
        page = tables.read_table_page(path, offset=0, limit=1)
        return DocumentInfo(
            format=fmt,
            unit_kind="row",
            sheets=(page.sheet,),
            rows=page.total_rows if page.is_complete else None,
            cols=page.total_cols,
        )
    try:
        if fmt in ("xlsx", "ods"):
            sheet_names = tuple(ooxml_read.list_sheets(path))
            if not sheet_names:
                return DocumentInfo(format=fmt, unit_kind="sheet", sheets=(), rows=0, cols=0)
            first = ooxml_read.read_table_page(path, sheet=sheet_names[0], offset=0, limit=1, max_scan_rows=0)
            return DocumentInfo(
                format=fmt,
                unit_kind="sheet",
                sheets=sheet_names,
                rows=first.total_rows if first.is_complete else None,
                cols=first.total_cols,
            )
        doc = ooxml_read.read_document(path)
    except OOXMLSafeError as exc:
        raise _safe_error(exc) from exc
    except OSError as exc:
        raise refused(exc) from exc
    if doc.unit_kind == "slide":
        return DocumentInfo(format=fmt, unit_kind="slide", slides=len(doc.units))
    return DocumentInfo(format=fmt, unit_kind="page", pages=len(doc.units))


def extract_document(
    path: str | os.PathLike[str],
    *,
    page_start: int = 1,
    page_end: int = 1,
    sheet: str | None = None,
    row_start: int = 1,
    row_end: int = 50,
    ocr: bool = False,
    max_chars: int = MAX_OUTPUT_CHARS,
    helper: Path | None = None,
) -> DocumentSlice:
    """Extracts a bounded slice from PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP, CSV, or TSV."""
    fmt = document_format(path)
    if fmt is None:
        raise Refused(415, words.DOC_UNSUPPORTED)
    if fmt == "pdf":
        return _slice_pdf(path, page_start=page_start, page_end=page_end, ocr=ocr, helper=helper, max_chars=max_chars)
    if fmt in ("docx", "pptx", "odt", "odp"):
        return _slice_ooxml_units(path, fmt, page_start=page_start, page_end=page_end, max_chars=max_chars)
    return _slice_table(path, fmt, sheet=sheet, row_start=row_start, row_end=row_end, max_chars=max_chars)
