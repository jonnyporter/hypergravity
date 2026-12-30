"""OOXML `.xlsx` writer using Python stdlib `zipfile` and `xml.etree.ElementTree` only."""

from __future__ import annotations

import errno
import io
import math
import os
import re
import stat
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import BinaryIO

from ..platform import at
from .ooxml_safe import DEFAULT_LIMITS, Limits, OOXMLSafeError

_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_ATTR_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_OFFICE_DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
_WORKSHEET_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
_STYLES_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"

_CT_RELS = "application/vnd.openxmlformats-package.relationships+xml"
_CT_XML = "application/xml"
_CT_WORKBOOK = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
_CT_STYLES = "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
_CT_WORKSHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"

FORMAT_GENERAL = "General"
FORMAT_INTEGER = "#,##0"
FORMAT_DECIMAL = "#,##0.00"
FORMAT_CURRENCY = "$#,##0.00"
FORMAT_PERCENT = "0%"
FORMAT_PERCENT_DECIMAL = "0.00%"
FORMAT_DATE = "yyyy-mm-dd"
FORMAT_DATETIME = "yyyy-mm-dd hh:mm:ss"
FORMAT_TIME = "hh:mm:ss"
FORMAT_TEXT = "@"

_BUILTIN_NUM_FMTS: dict[str, int] = {
    "General": 0,
    "0": 1,
    "0.00": 2,
    "#,##0": 3,
    "#,##0.00": 4,
    "0%": 9,
    "0.00%": 10,
    "0.00E+00": 11,
    "# ?/?": 12,
    "# ??/??": 13,
    "mm-dd-yy": 14,
    "d-mmm-yy": 15,
    "d-mmm": 16,
    "mmm-yy": 17,
    "h:mm AM/PM": 18,
    "h:mm:ss AM/PM": 19,
    "h:mm": 20,
    "h:mm:ss": 21,
    "m/d/yy h:mm": 22,
    "#,##0 ;(#,##0)": 37,
    "#,##0 ;[Red](#,##0)": 38,
    "#,##0.00;(#,##0.00)": 39,
    "#,##0.00;[Red](#,##0.00)": 40,
    "mm:ss": 45,
    "[h]:mm:ss": 46,
    "mmss.0": 47,
    "##0.0E+0": 48,
    "@": 49,
}

_FIRST_CUSTOM_NUM_FMT = 164
_EXCEL_MAX_ROWS = 1_048_576
_EXCEL_MAX_COLS = 16_384
_MAX_COL_WIDTH = 255.0
_MAX_SHEET_NAME = 31
# Excel's 1900 date system keeps the fake 1900-02-29 slot for compatibility.
_EXCEL_EPOCH = date(1899, 12, 30)
_LOTUS_CUTOFF = date(1900, 3, 1)
_MIN_EXCEL_DATE = date(1900, 1, 1)
_SECONDS_PER_DAY = 86_400.0
_INVALID_XML_CHAR = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_BAD_SHEET_CHARS = re.compile(r"[\\/?*\[\]:]")
_XML_DECL = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)
_FIXED_PARTS = 5

Scalar = str | int | float | Decimal | bool | date | datetime | time | None


@dataclass(frozen=True)
class Cell:
    """One cell with an optional scalar value, formula (leading `=` optional), and number format."""

    value: Scalar = None
    formula: str | None = None
    number_format: str | None = None


CellValue = Cell | Scalar


@dataclass(frozen=True)
class Sheet:
    """One worksheet definition with rows and optional 1-based column widths."""

    name: str
    rows: Sequence[Sequence[CellValue]] = ()
    column_widths: Mapping[int, float] | None = None


def column_letter(index: int) -> str:
    """Converts a 1-based column index into an Excel column label (1 -> 'A')."""
    if isinstance(index, bool) or not isinstance(index, int) or index < 1 or index > _EXCEL_MAX_COLS:
        raise ValueError(f"Column index out of range: {index}")
    letters: list[str] = []
    current = index
    while current > 0:
        current, rem = divmod(current - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters))


def excel_serial(value: date | datetime | time) -> float:
    """Converts a date, datetime (aware values converted to UTC), or naive time to an Excel 1900 serial."""
    if isinstance(value, datetime):
        naive = value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo is not None else value
        days = _date_serial(naive.date())
        seconds = (
            naive.hour * 3600
            + naive.minute * 60
            + naive.second
            + naive.microsecond / 1_000_000
        )
        return float(days) if seconds == 0 else days + seconds / _SECONDS_PER_DAY
    if isinstance(value, time):
        if value.tzinfo is not None:
            raise ValueError("Time values must not include a timezone offset.")
        seconds = (
            value.hour * 3600
            + value.minute * 60
            + value.second
            + value.microsecond / 1_000_000
        )
        return seconds / _SECONDS_PER_DAY
    return float(_date_serial(value))


def _date_serial(value: date) -> int:
    if value < _MIN_EXCEL_DATE:
        raise ValueError("Dates before 1900-01-01 are not supported in Excel spreadsheets.")
    days = (value - _EXCEL_EPOCH).days
    return days - 1 if value < _LOTUS_CUTOFF else days


def _check_xml_text(text: str, label: str) -> None:
    if _INVALID_XML_CHAR.search(text):
        raise ValueError(f"Unsupported control character in {label}.")


def _needs_space_preserve(text: str) -> bool:
    return text != text.strip() or "\n" in text or "\r" in text or "\t" in text


def _normalize_formula(raw: str) -> str:
    if not isinstance(raw, str):
        raise TypeError(f"Formula must be a string, got {type(raw).__name__}.")
    _check_xml_text(raw, "formula")
    body = raw.strip()
    if body.startswith("="):
        body = body[1:].strip()
    if not body or body.startswith("="):
        raise ValueError("Formula is empty or invalid.")
    return body


def _validate_sheets(sheets: Sequence[Sheet], limits: Limits) -> None:
    if not sheets:
        raise ValueError("Workbook must have at least one sheet.")
    if len(sheets) + _FIXED_PARTS > limits.max_entries:
        raise OOXMLSafeError("Workbook exceeds member count limit.", reason="entries")
    seen: set[str] = set()
    for sheet in sheets:
        name = sheet.name
        if not isinstance(name, str) or not name or not name.strip():
            raise ValueError("Sheet name must not be empty.")
        _check_xml_text(name, "sheet name")
        if any(ord(ch) < 0x20 for ch in name):
            raise ValueError(f"Sheet name contains control characters: {name!r}")
        if len(name.encode("utf-16-le")) // 2 > _MAX_SHEET_NAME:
            raise ValueError(f"Sheet name exceeds {_MAX_SHEET_NAME} UTF-16 code units: {name}")
        if _BAD_SHEET_CHARS.search(name):
            raise ValueError(f"Sheet name contains forbidden characters: {name}")
        if name.startswith("'") or name.endswith("'"):
            raise ValueError(f"Sheet name must not start or end with an apostrophe: {name}")
        key = name.casefold()
        if key == "history":
            raise ValueError("Sheet name 'History' is reserved by Excel.")
        if key in seen:
            raise ValueError(f"Duplicate sheet name: {name}")
        seen.add(key)


class _StyleBook:
    """Deduplicates Excel number formats and cellXf entries across a workbook."""

    def __init__(self) -> None:
        self._custom_fmts: list[tuple[int, str]] = []
        self._fmt_ids: dict[str, int] = dict(_BUILTIN_NUM_FMTS)
        self._xf_index: dict[int, int] = {0: 0}
        self._xfs: list[int] = [0]

    def style_index(self, number_format: str | None) -> int:
        if number_format is None:
            return 0
        if not isinstance(number_format, str) or not number_format.strip():
            raise ValueError("Number format must be a non-empty string.")
        _check_xml_text(number_format, "number format")
        fmt_id = self._fmt_ids.get(number_format)
        if fmt_id is None:
            fmt_id = _FIRST_CUSTOM_NUM_FMT + len(self._custom_fmts)
            self._fmt_ids[number_format] = fmt_id
            self._custom_fmts.append((fmt_id, number_format))
        existing = self._xf_index.get(fmt_id)
        if existing is not None:
            return existing
        index = len(self._xfs)
        self._xfs.append(fmt_id)
        self._xf_index[fmt_id] = index
        return index

    def to_xml(self) -> ET.Element:
        root = ET.Element("styleSheet", {"xmlns": _SHEET_NS})
        if self._custom_fmts:
            num_fmts = ET.SubElement(root, "numFmts", {"count": str(len(self._custom_fmts))})
            for fmt_id, code in self._custom_fmts:
                ET.SubElement(num_fmts, "numFmt", {"numFmtId": str(fmt_id), "formatCode": code})
        fonts = ET.SubElement(root, "fonts", {"count": "1"})
        font = ET.SubElement(fonts, "font")
        ET.SubElement(font, "sz", {"val": "11"})
        ET.SubElement(font, "name", {"val": "Calibri"})
        # Excel requires both none (0) and gray125 (1) base fills in styles.xml.
        fills = ET.SubElement(root, "fills", {"count": "2"})
        ET.SubElement(ET.SubElement(fills, "fill"), "patternFill", {"patternType": "none"})
        ET.SubElement(ET.SubElement(fills, "fill"), "patternFill", {"patternType": "gray125"})
        borders = ET.SubElement(root, "borders", {"count": "1"})
        border = ET.SubElement(borders, "border")
        for side in ("left", "right", "top", "bottom", "diagonal"):
            ET.SubElement(border, side)
        style_xfs = ET.SubElement(root, "cellStyleXfs", {"count": "1"})
        ET.SubElement(style_xfs, "xf", {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0"})
        cell_xfs = ET.SubElement(root, "cellXfs", {"count": str(len(self._xfs))})
        for fmt_id in self._xfs:
            attrs = {"numFmtId": str(fmt_id), "fontId": "0", "fillId": "0", "borderId": "0", "xfId": "0"}
            if fmt_id != 0:
                attrs["applyNumberFormat"] = "1"
            ET.SubElement(cell_xfs, "xf", attrs)
        cell_styles = ET.SubElement(root, "cellStyles", {"count": "1"})
        ET.SubElement(cell_styles, "cellStyle", {"name": "Normal", "xfId": "0", "builtinId": "0"})
        ET.SubElement(root, "dxfs", {"count": "0"})
        ET.SubElement(root, "tableStyles", {"count": "0"})
        return root


def _encode_scalar(value: Scalar) -> tuple[str, str | None, str | None]:
    if isinstance(value, bool):
        return ("1" if value else "0"), "b", None
    if isinstance(value, int):
        return str(value), None, None
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Numeric cell value must be finite.")
        return ("0" if value == 0.0 else repr(value)), None, None
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Numeric cell value must be finite.")
        return ("0" if value == 0 else str(value)), None, None
    if isinstance(value, datetime):
        serial = excel_serial(value)
        return (str(int(serial)) if serial.is_integer() else repr(serial)), None, FORMAT_DATETIME
    if isinstance(value, date):
        return str(int(excel_serial(value))), None, FORMAT_DATE
    if isinstance(value, time):
        serial = excel_serial(value)
        return ("0" if serial == 0.0 else repr(serial)), None, FORMAT_TIME
    if isinstance(value, str):
        _check_xml_text(value, "cell text")
        return value, "inlineStr", None
    raise TypeError(f"Unsupported cell value type: {type(value).__name__}")


def _build_cell(raw: CellValue, ref: str, styles: _StyleBook) -> tuple[ET.Element | None, bool]:
    cell = raw if isinstance(raw, Cell) else Cell(value=raw)
    if cell.formula is not None:
        formula = _normalize_formula(cell.formula)
        encoded: str | None = None
        val_type: str | None = None
        default_fmt: str | None = None
        if cell.value is not None:
            encoded, val_type, default_fmt = _encode_scalar(cell.value)
            if val_type == "inlineStr":
                val_type = "str"
        chosen_fmt = cell.number_format if cell.number_format is not None else default_fmt
        style_idx = styles.style_index(chosen_fmt)
        attrs = {"r": ref}
        if style_idx != 0:
            attrs["s"] = str(style_idx)
        if val_type is not None:
            attrs["t"] = val_type
        elem = ET.Element("c", attrs)
        f_el = ET.SubElement(elem, "f")
        f_el.text = formula
        if encoded is not None:
            v_el = ET.SubElement(elem, "v")
            v_el.text = encoded
        return elem, cell.value is None

    if cell.value is None or (isinstance(cell.value, str) and cell.value == ""):
        if cell.number_format is None:
            return None, False
        style_idx = styles.style_index(cell.number_format)
        attrs = {"r": ref}
        if style_idx != 0:
            attrs["s"] = str(style_idx)
        return ET.Element("c", attrs), False

    encoded, val_type, default_fmt = _encode_scalar(cell.value)
    chosen_fmt = cell.number_format if cell.number_format is not None else default_fmt
    style_idx = styles.style_index(chosen_fmt)
    attrs = {"r": ref}
    if style_idx != 0:
        attrs["s"] = str(style_idx)
    if val_type is not None:
        attrs["t"] = val_type
    elem = ET.Element("c", attrs)
    if val_type == "inlineStr":
        t_el = ET.SubElement(ET.SubElement(elem, "is"), "t")
        if _needs_space_preserve(encoded):
            t_el.set("xml:space", "preserve")
        t_el.text = encoded
    else:
        v_el = ET.SubElement(elem, "v")
        v_el.text = encoded
    return elem, False


def _validate_widths(widths: Mapping[int, float] | None, limits: Limits) -> list[tuple[int, str]]:
    if not widths:
        return []
    entries: list[tuple[int, str]] = []
    for col_idx, width in widths.items():
        if isinstance(col_idx, bool) or not isinstance(col_idx, int) or col_idx < 1 or col_idx > _EXCEL_MAX_COLS:
            raise ValueError(f"Column width index out of range: {col_idx}")
        if col_idx > limits.max_cols:
            raise OOXMLSafeError("Column index exceeds limit.", reason="size")
        if isinstance(width, bool) or not isinstance(width, (int, float)):
            raise ValueError(f"Column width must be numeric: {width!r}")
        num = float(width)
        if not math.isfinite(num) or num <= 0 or num > _MAX_COL_WIDTH:
            raise ValueError(f"Column width must be between 0 and {_MAX_COL_WIDTH:g}: {width}")
        formatted = str(width) if isinstance(width, int) else (str(int(num)) if num.is_integer() else repr(num))
        entries.append((col_idx, formatted))
    entries.sort(key=lambda item: item[0])
    return entries


def _build_worksheet(sheet: Sheet, styles: _StyleBook, limits: Limits) -> tuple[ET.Element, bool]:
    widths = _validate_widths(sheet.column_widths, limits)
    sheet_data = ET.Element("sheetData")
    pending_empty_start = 0
    pending_empty_count = 0
    max_col = 0
    last_non_empty = 0
    needs_calc = False

    for row_idx, row in enumerate(sheet.rows, start=1):
        if row_idx > _EXCEL_MAX_ROWS:
            raise ValueError(f"Sheet exceeds Excel's {_EXCEL_MAX_ROWS:,}-row limit.")
        if row_idx > limits.max_rows:
            raise OOXMLSafeError("Sheet exceeds maximum row limit.", reason="size")
        if len(row) > _EXCEL_MAX_COLS:
            raise ValueError(f"Sheet exceeds Excel's {_EXCEL_MAX_COLS:,}-column limit.")
        if len(row) > limits.max_cols:
            raise OOXMLSafeError("Sheet exceeds maximum column limit.", reason="size")
        row_el = ET.Element("row", {"r": str(row_idx)})
        for col_idx, raw_cell in enumerate(row, start=1):
            cell_el, cell_needs_calc = _build_cell(raw_cell, f"{column_letter(col_idx)}{row_idx}", styles)
            if cell_needs_calc:
                needs_calc = True
            if cell_el is not None:
                row_el.append(cell_el)
                if col_idx > max_col:
                    max_col = col_idx
        if len(row_el):
            if pending_empty_count:
                for empty_idx in range(pending_empty_start, pending_empty_start + pending_empty_count):
                    ET.SubElement(sheet_data, "row", {"r": str(empty_idx)})
                pending_empty_count = 0
            sheet_data.append(row_el)
            last_non_empty = row_idx
        else:
            if not pending_empty_count:
                pending_empty_start = row_idx
            pending_empty_count += 1

    root = ET.Element("worksheet", {"xmlns": _SHEET_NS})
    dim_ref = f"A1:{column_letter(max_col)}{last_non_empty}" if last_non_empty else "A1"
    ET.SubElement(root, "dimension", {"ref": dim_ref})
    sheet_views = ET.SubElement(root, "sheetViews")
    ET.SubElement(sheet_views, "sheetView", {"workbookViewId": "0"})
    ET.SubElement(root, "sheetFormatPr", {"defaultRowHeight": "15"})
    if widths:
        cols_el = ET.SubElement(root, "cols")
        for col_idx, width_str in widths:
            col_s = str(col_idx)
            ET.SubElement(cols_el, "col", {"min": col_s, "max": col_s, "width": width_str, "customWidth": "1"})
    root.append(sheet_data)
    return root, needs_calc


def _build_content_types(sheet_count: int) -> ET.Element:
    root = ET.Element("Types", {"xmlns": _CT_NS})
    ET.SubElement(root, "Default", {"Extension": "rels", "ContentType": _CT_RELS})
    ET.SubElement(root, "Default", {"Extension": "xml", "ContentType": _CT_XML})
    ET.SubElement(root, "Override", {"PartName": "/xl/workbook.xml", "ContentType": _CT_WORKBOOK})
    ET.SubElement(root, "Override", {"PartName": "/xl/styles.xml", "ContentType": _CT_STYLES})
    for idx in range(1, sheet_count + 1):
        ET.SubElement(
            root,
            "Override",
            {"PartName": f"/xl/worksheets/sheet{idx}.xml", "ContentType": _CT_WORKSHEET},
        )
    return root


def _build_root_rels() -> ET.Element:
    root = ET.Element("Relationships", {"xmlns": _RELS_NS})
    ET.SubElement(root, "Relationship", {"Id": "rId1", "Type": _OFFICE_DOC_REL, "Target": "xl/workbook.xml"})
    return root


def _build_workbook(sheets: Sequence[Sheet], *, needs_calc: bool = False) -> ET.Element:
    root = ET.Element("workbook", {"xmlns": _SHEET_NS, "xmlns:r": _REL_ATTR_NS})
    ET.SubElement(root, "workbookPr", {"date1904": "0"})
    sheets_el = ET.SubElement(root, "sheets")
    for idx, sheet in enumerate(sheets, start=1):
        ET.SubElement(sheets_el, "sheet", {"name": sheet.name, "sheetId": str(idx), "r:id": f"rId{idx}"})
    if needs_calc:
        ET.SubElement(root, "calcPr", {"fullCalcOnLoad": "1"})
    return root


def _build_workbook_rels(sheet_count: int) -> ET.Element:
    root = ET.Element("Relationships", {"xmlns": _RELS_NS})
    for idx in range(1, sheet_count + 1):
        ET.SubElement(
            root,
            "Relationship",
            {"Id": f"rId{idx}", "Type": _WORKSHEET_REL, "Target": f"worksheets/sheet{idx}.xml"},
        )
    ET.SubElement(
        root,
        "Relationship",
        {"Id": f"rId{sheet_count + 1}", "Type": _STYLES_REL, "Target": "styles.xml"},
    )
    return root


def _serialize(root: ET.Element, limits: Limits) -> bytes:
    data = _XML_DECL + ET.tostring(root, encoding="utf-8", xml_declaration=False)
    # XML 1.0 normalizes raw CR bytes in element text unless escaped as a character reference.
    data = data.replace(b"\r", b"&#13;")
    if len(data) > limits.max_xml_bytes:
        raise OOXMLSafeError("XML part exceeds size limit.", reason="size")
    return data


def _compressed_length(payload: bytes) -> int:
    compressor = zlib.compressobj(level=6, wbits=-zlib.MAX_WBITS)
    return len(compressor.compress(payload)) + len(compressor.flush())


def _write_zip(dest: BinaryIO, sheets: Sequence[Sheet], *, limits: Limits) -> None:
    styles = _StyleBook()
    total_bytes = 0

    def serialize_counted(root: ET.Element) -> bytes:
        nonlocal total_bytes
        payload = _serialize(root, limits)
        total_bytes += len(payload)
        if total_bytes > limits.max_total_bytes:
            raise OOXMLSafeError("Workbook exceeds total uncompressed size limit.", reason="size")
        return payload

    content_types = serialize_counted(_build_content_types(len(sheets)))
    root_rels = serialize_counted(_build_root_rels())
    workbook_rels = serialize_counted(_build_workbook_rels(len(sheets)))

    # Serialize each worksheet right away so DOM trees are dropped before building the next sheet.
    sheet_parts: list[tuple[str, bytes]] = []
    needs_calc = False
    for idx, sheet in enumerate(sheets, start=1):
        sheet_root, sheet_needs_calc = _build_worksheet(sheet, styles, limits)
        if sheet_needs_calc:
            needs_calc = True
        sheet_payload = serialize_counted(sheet_root)
        del sheet_root
        sheet_parts.append((f"xl/worksheets/sheet{idx}.xml", sheet_payload))

    workbook = serialize_counted(_build_workbook(sheets, needs_calc=needs_calc))
    styles_xml = serialize_counted(styles.to_xml())
    parts = [
        ("[Content_Types].xml", content_types),
        ("_rels/.rels", root_rels),
        ("xl/workbook.xml", workbook),
        ("xl/_rels/workbook.xml.rels", workbook_rels),
        ("xl/styles.xml", styles_xml),
        *sheet_parts,
    ]

    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, payload in parts:
            info = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
            compressed_len = _compressed_length(payload)
            # Fall back to ZIP_STORED when deflate would exceed the reader's ratio cap.
            if len(payload) > 0 and (compressed_len == 0 or len(payload) > compressed_len * limits.max_ratio):
                info.compress_type = zipfile.ZIP_STORED
            else:
                info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            zf.writestr(info, payload)


def write_xlsx_bytes(sheets: Sequence[Sheet], *, limits: Limits = DEFAULT_LIMITS) -> bytes:
    """Builds a valid `.xlsx` workbook in memory and returns its bytes."""
    _validate_sheets(sheets, limits)
    buf = io.BytesIO()
    _write_zip(buf, sheets, limits=limits)
    return buf.getvalue()


def write_xlsx(
    path: str | os.PathLike[str],
    sheets: Sequence[Sheet],
    *,
    limits: Limits = DEFAULT_LIMITS,
) -> Path:
    """Writes a valid `.xlsx` workbook atomically via a sibling temp file."""
    _validate_sheets(sheets, limits)
    target = Path(path)
    if os.path.islink(target):
        raise OSError(errno.ELOOP, "Refusing to write to a symlink.", os.fspath(target))
    if target.is_dir():
        raise IsADirectoryError(errno.EISDIR, "Target path is a directory.", os.fspath(target))
    fd, tmp_name = tempfile.mkstemp(prefix=".hg-xlsx-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            _write_zip(fh, sheets, limits=limits)
            fh.flush()
            os.fsync(fh.fileno())
        at.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target
