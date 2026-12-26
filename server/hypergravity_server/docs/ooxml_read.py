"""Read-only OOXML and OpenDocument text, table, and speaker-note reader using stdlib only."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass

from .ooxml_safe import (
    DEFAULT_LIMITS,
    Limits,
    OOXMLSafeError,
    SafeZip,
    check_odf_href,
    local_name,
    open_safe_zip,
    resolve_rel_target,
)

DEFAULT_MAX_CELL_CHARS = 2_000
_MAX_SHARED_STRING_CHARS = 32 * 1024 * 1024
_MAX_ODF_SPACES = 1_024
_KNOWN_FORMATS = frozenset({"docx", "xlsx", "pptx", "odt", "ods", "odp"})
_ODF_MIMES = {
    "application/vnd.oasis.opendocument.text": "odt",
    "application/vnd.oasis.opendocument.spreadsheet": "ods",
    "application/vnd.oasis.opendocument.presentation": "odp",
}
_SKIP_NOTES_CLASSES = frozenset({"page", "date-time", "header", "footer"})
_SKIP_PPTX_NOTES_TYPES = frozenset({"sldImg", "sldNum", "dt", "hdr", "ftr"})
_ODF_ROW_GROUPS = frozenset({"table-header-rows", "table-rows", "table-row-group"})
_PAGE_BREAK_TYPES = frozenset({"page"})
_FALSE_BOOLS = frozenset({"0", "false", "off"})


@dataclass(frozen=True)
class DocumentUnit:
    index: int
    name: str | None
    text: str
    tables: tuple[tuple[tuple[str, ...], ...], ...] = ()
    notes: str = ""


@dataclass(frozen=True)
class DocumentContent:
    format: str
    unit_kind: str
    units: tuple[DocumentUnit, ...]


@dataclass(frozen=True)
class TablePage:
    sheet: str
    sheets: tuple[str, ...]
    headers: list[str]
    rows: list[list[str]]
    total_rows: int
    total_cols: int
    offset: int
    is_complete: bool
    truncated_cells: int


def _attr(elem: ET.Element, name: str) -> str | None:
    if name in elem.attrib:
        return elem.attrib[name]
    suffix = "}" + name
    for key, value in elem.attrib.items():
        if key.endswith(suffix):
            return value
    return None


def _rel_id_attr(elem: ET.Element) -> str | None:
    for key, value in elem.attrib.items():
        if "relationships" in key and key.endswith("}id"):
            return value
    return elem.attrib.get("id")


def _rels_path_for(part_path: str) -> str:
    folder, _, filename = part_path.rpartition("/")
    return f"{folder}/_rels/{filename}.rels" if folder else f"_rels/{filename}.rels"


def _read_rels(archive: SafeZip, owner_part: str) -> dict[str, tuple[str, str]]:
    rels_path = _rels_path_for(owner_part)
    if (cached := archive.cached_rels(rels_path)) is not None:
        return cached
    if not archive.has(rels_path):
        return {}
    root = archive.parse_xml(rels_path)
    rels: dict[str, tuple[str, str]] = {}
    for elem in root.iter():
        if local_name(elem.tag) != "Relationship":
            continue
        rid = elem.attrib.get("Id")
        target = elem.attrib.get("Target") or ""
        rel_type = elem.attrib.get("Type") or ""
        if rid:
            rels[rid] = (rel_type, resolve_rel_target(rels_path, target))
    return rels


def _main_part(archive: SafeZip, fallback: str) -> str:
    for rel_type, target in _read_rels(archive, "").values():
        if rel_type.endswith("/officeDocument") and target and archive.has(target):
            return target
    if archive.has(fallback):
        return fallback
    raise OOXMLSafeError("Document is missing its main content part.", reason="corrupt")


def _parse_int(value: str | None, default: int = 1) -> int:
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if parsed >= 0 else default


def _clip(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def detect_format(path: str | os.PathLike[str], archive: SafeZip | None = None) -> str:
    """Identifies `.docx`, `.xlsx`, `.pptx`, `.odt`, `.ods`, or `.odp` from extension or contents."""
    ext = os.path.splitext(os.fspath(path))[1].lstrip(".").lower()
    if ext in _KNOWN_FORMATS:
        return ext
    if archive is None:
        with open_safe_zip(path) as opened:
            return detect_format(path, opened)
    if archive.has("mimetype"):
        mime = archive.read_bytes("mimetype", max_bytes=256).decode("utf-8", "ignore").strip()
        if mime in _ODF_MIMES:
            return _ODF_MIMES[mime]
    for marker, fmt in (
        ("word/document.xml", "docx"),
        ("xl/workbook.xml", "xlsx"),
        ("ppt/presentation.xml", "pptx"),
    ):
        if archive.has(marker):
            return fmt
    raise OOXMLSafeError("Unsupported document format.", reason="corrupt")


# ------------------------------------------------------------------ DOCX


def _docx_walk_paragraph(elem: ET.Element, out: list[str], pages: list[str]) -> None:
    tag = local_name(elem.tag)
    if tag in ("del", "delText", "instrText", "pPr"):
        return
    if tag == "t":
        out.append(elem.text or "")
        return
    if tag == "tab":
        out.append("\t")
        return
    if tag == "cr":
        out.append("\n")
        return
    if tag == "noBreakHyphen":
        out.append("-")
        return
    if tag == "br":
        if (_attr(elem, "type") or "") in _PAGE_BREAK_TYPES:
            pages.append("".join(out))
            out.clear()
        else:
            out.append("\n")
        return
    for child in elem:
        _docx_walk_paragraph(child, out, pages)


def _docx_paragraph_breaks(p_elem: ET.Element) -> tuple[bool, bool]:
    break_before = False
    break_after = False
    for child in p_elem:
        if local_name(child.tag) != "pPr":
            continue
        for prop in child:
            ptag = local_name(prop.tag)
            if ptag == "pageBreakBefore":
                val = (_attr(prop, "val") or "").lower()
                if val not in _FALSE_BOOLS:
                    break_before = True
            elif ptag == "sectPr":
                sect_type = next(
                    ((_attr(sub, "val") or "").lower() for sub in prop if local_name(sub.tag) == "type"),
                    "nextpage",
                )
                if sect_type != "continuous":
                    break_after = True
    return break_before, break_after


def _docx_table(tbl_elem: ET.Element) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for child in tbl_elem:
        if local_name(child.tag) != "tr":
            continue
        cells: list[str] = []
        for tc in child:
            if local_name(tc.tag) != "tc":
                continue
            parts: list[str] = []
            for item in tc:
                itag = local_name(item.tag)
                if itag == "p":
                    buf: list[str] = []
                    segs: list[str] = []
                    _docx_walk_paragraph(item, buf, segs)
                    segs.append("".join(buf))
                    parts.append("\n".join(segs))
                elif itag == "tbl":
                    nested = _docx_table(item)
                    parts.extend("\t".join(row) for row in nested)
            cells.append("\n".join(part for part in parts if part))
        rows.append(tuple(cells))
    return tuple(rows)


def _read_docx(archive: SafeZip) -> DocumentContent:
    root = archive.parse_xml(_main_part(archive, "word/document.xml"))
    body = next((elem for elem in root if local_name(elem.tag) == "body"), root)
    units: list[DocumentUnit] = []
    lines: list[str] = []
    tables: list[tuple[tuple[str, ...], ...]] = []

    def flush() -> None:
        if lines or tables:
            units.append(
                DocumentUnit(index=len(units) + 1, name=None, text="\n".join(lines), tables=tuple(tables))
            )
            lines.clear()
            tables.clear()

    def walk(container: ET.Element) -> None:
        for child in container:
            tag = local_name(child.tag)
            if tag == "p":
                break_before, break_after = _docx_paragraph_breaks(child)
                if break_before:
                    flush()
                buf: list[str] = []
                segs: list[str] = []
                _docx_walk_paragraph(child, buf, segs)
                segs.append("".join(buf))
                for idx, seg in enumerate(segs):
                    if idx > 0:
                        flush()
                    if seg:
                        lines.append(seg)
                if break_after:
                    flush()
            elif tag == "tbl":
                table = _docx_table(child)
                if table:
                    tables.append(table)
            elif tag == "sdt":
                for sub in child:
                    if local_name(sub.tag) == "sdtContent":
                        walk(sub)

    walk(body)
    flush()
    if not units:
        units.append(DocumentUnit(index=1, name=None, text=""))
    return DocumentContent(format="docx", unit_kind="page", units=tuple(units))


# ------------------------------------------------------------------ PPTX


def _pptx_paragraphs(tx_body: ET.Element) -> list[str]:
    paragraphs: list[str] = []
    for p in tx_body:
        if local_name(p.tag) != "p":
            continue
        buf: list[str] = []
        for elem in p.iter():
            tag = local_name(elem.tag)
            if tag == "t":
                buf.append(elem.text or "")
            elif tag == "br":
                buf.append("\n")
            elif tag == "tab":
                buf.append("\t")
        text = "".join(buf)
        if text:
            paragraphs.append(text)
    return paragraphs


def _pptx_placeholder_type(sp: ET.Element) -> str | None:
    for elem in sp.iter():
        if local_name(elem.tag) == "ph":
            return elem.attrib.get("type") or ""
    return None


def _pptx_table(tbl: ET.Element) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for child in tbl:
        if local_name(child.tag) != "tr":
            continue
        cells: list[str] = []
        for tc in child:
            if local_name(tc.tag) != "tc":
                continue
            tx = next((sub for sub in tc if local_name(sub.tag) == "txBody"), None)
            cells.append("\n".join(_pptx_paragraphs(tx)) if tx is not None else "")
        rows.append(tuple(cells))
    return tuple(rows)


def _pptx_notes(archive: SafeZip, slide_path: str) -> str:
    rels = _read_rels(archive, slide_path)
    lines: list[str] = []
    for rel_type, target in rels.values():
        if not rel_type.endswith("/notesSlide") or not target or not archive.has(target):
            continue
        root = archive.parse_xml(target)
        for sp in root.iter():
            if local_name(sp.tag) != "sp":
                continue
            ph_type = _pptx_placeholder_type(sp)
            if ph_type in _SKIP_PPTX_NOTES_TYPES:
                continue
            tx = next((sub for sub in sp if local_name(sub.tag) == "txBody"), None)
            if tx is not None:
                lines.extend(_pptx_paragraphs(tx))
    return "\n".join(lines)


def _read_pptx(archive: SafeZip) -> DocumentContent:
    pres_path = _main_part(archive, "ppt/presentation.xml")
    pres_root = archive.parse_xml(pres_path)
    pres_rels = _read_rels(archive, pres_path)
    slide_paths: list[str] = []
    for elem in pres_root.iter():
        if local_name(elem.tag) != "sldId":
            continue
        rid = _rel_id_attr(elem)
        if not rid or rid not in pres_rels:
            raise OOXMLSafeError("Presentation references a missing slide.", reason="corrupt")
        target = pres_rels[rid][1]
        if not target or not archive.has(target):
            raise OOXMLSafeError("Presentation references a missing slide.", reason="corrupt")
        slide_paths.append(target)

    units: list[DocumentUnit] = []
    for index, slide_path in enumerate(slide_paths, start=1):
        root = archive.parse_xml(slide_path)
        title: str | None = None
        lines: list[str] = []
        tables: list[tuple[tuple[str, ...], ...]] = []

        def walk(node: ET.Element) -> None:
            nonlocal title
            for child in node:
                tag = local_name(child.tag)
                if tag == "sp":
                    tx = next((sub for sub in child if local_name(sub.tag) == "txBody"), None)
                    if tx is None:
                        continue
                    paras = _pptx_paragraphs(tx)
                    if title is None and _pptx_placeholder_type(child) in ("title", "ctrTitle") and paras:
                        title = paras[0]
                    lines.extend(paras)
                elif tag == "graphicFrame":
                    for sub in child.iter():
                        if local_name(sub.tag) == "tbl":
                            table = _pptx_table(sub)
                            if table:
                                tables.append(table)
                            break
                elif tag == "grpSp":
                    walk(child)

        sp_tree = next((elem for elem in root.iter() if local_name(elem.tag) == "spTree"), None)
        if sp_tree is not None:
            walk(sp_tree)
        units.append(
            DocumentUnit(
                index=index,
                name=title,
                text="\n".join(lines),
                tables=tuple(tables),
                notes=_pptx_notes(archive, slide_path),
            )
        )
    return DocumentContent(format="pptx", unit_kind="slide", units=tuple(units))


# ------------------------------------------------------------------ XLSX


def _xlsx_col_index(ref: str, max_cols: int) -> int | None:
    col = 0
    saw_letter = False
    for ch in ref:
        if "A" <= ch <= "Z":
            col = col * 26 + (ord(ch) - 64)
            saw_letter = True
        elif "a" <= ch <= "z":
            col = col * 26 + (ord(ch) - 96)
            saw_letter = True
        else:
            break
        if col > max_cols:
            return max_cols
    return col - 1 if saw_letter else None


def _xlsx_rich_text(elem: ET.Element) -> str:
    parts: list[str] = []
    for child in elem:
        tag = local_name(child.tag)
        if tag == "t":
            parts.append(child.text or "")
        elif tag == "r":
            for sub in child:
                if local_name(sub.tag) == "t":
                    parts.append(sub.text or "")
    return "".join(parts)


def _xlsx_shared_strings(archive: SafeZip) -> list[str]:
    if not archive.has("xl/sharedStrings.xml"):
        return []
    strings: list[str] = []
    total_chars = 0
    root: ET.Element | None = None
    with closing(archive.iter_xml("xl/sharedStrings.xml")) as events:
        for event, elem in events:
            tag = local_name(elem.tag)
            if event == "start" and root is None:
                root = elem
            elif event == "end" and tag == "si":
                text = _xlsx_rich_text(elem)
                total_chars += len(text)
                if total_chars > _MAX_SHARED_STRING_CHARS:
                    raise OOXMLSafeError("Shared strings table exceeds size limit.", reason="size")
                strings.append(text)
                elem.clear()
                if root is not None:
                    root.remove(elem)
    return strings


def _xlsx_sheets(archive: SafeZip) -> list[tuple[str, str]]:
    wb_path = _main_part(archive, "xl/workbook.xml")
    wb_root = archive.parse_xml(wb_path)
    wb_rels = _read_rels(archive, wb_path)
    sheets: list[tuple[str, str]] = []
    for elem in wb_root.iter():
        if local_name(elem.tag) != "sheet":
            continue
        name = elem.attrib.get("name") or f"Sheet{len(sheets) + 1}"
        rid = _rel_id_attr(elem)
        target = wb_rels[rid][1] if rid and rid in wb_rels else ""
        if target and archive.has(target):
            sheets.append((name, target))
    return sheets


def _xlsx_cell_value(cell: ET.Element, shared: list[str]) -> str:
    cell_type = cell.attrib.get("t") or ""
    v_text: str | None = None
    f_text: str | None = None
    is_text: str | None = None
    for child in cell:
        tag = local_name(child.tag)
        if tag == "v":
            v_text = child.text or ""
        elif tag == "f":
            f_text = child.text or ""
        elif tag == "is":
            is_text = _xlsx_rich_text(child)
    if cell_type == "s":
        try:
            idx = int(v_text or "")
        except ValueError:
            return ""
        return shared[idx] if 0 <= idx < len(shared) else ""
    if cell_type == "inlineStr":
        return is_text or ""
    if cell_type == "b":
        return "TRUE" if v_text == "1" else "FALSE" if v_text == "0" else ""
    if v_text not in (None, ""):
        return v_text
    if f_text:
        return f_text if f_text.startswith("=") else f"={f_text}"
    return v_text or ""


def _resolve_sheet(sheets: list[tuple[str, str]], sheet: str | int | None) -> tuple[str, str]:
    if not sheets:
        raise ValueError("Workbook has no sheets.")
    if sheet is None or sheet == "":
        return sheets[0]
    if isinstance(sheet, int):
        if 0 <= sheet < len(sheets):
            return sheets[sheet]
        raise ValueError(f"Sheet index out of range: {sheet}")
    for name, target in sheets:
        if name == sheet:
            return name, target
    raise ValueError(f"Sheet not found: {sheet}")


def _stream_xlsx_rows(
    archive: SafeZip,
    sheet_path: str,
    shared: list[str],
    *,
    offset: int,
    limit: int,
    max_cell_chars: int,
    max_scan_rows: int | None,
) -> tuple[list[str], list[list[str]], int, int, bool, int]:
    """Streams an XLSX worksheet in O(1) memory, extracting only headers and the requested row page."""
    max_cols = archive.limits.max_cols
    headers: list[str] = []
    rows: list[list[str]] = []
    saw_header = False
    pending_empty = 0
    total_rows = 0
    total_cols = 0
    truncated_cells = 0
    is_complete = True
    sheet_data: ET.Element | None = None
    want_end = offset + limit
    skip_values = False
    row_col_cursor = 0

    def flush_pending_empty() -> None:
        nonlocal pending_empty, total_rows
        if not pending_empty:
            return
        gap_start = total_rows
        total_rows += pending_empty
        if offset < total_rows and gap_start < want_end:
            for _ in range(max(gap_start, offset), min(total_rows, want_end)):
                rows.append([])
        pending_empty = 0

    def record_row(values: list[str], is_empty: bool) -> bool:
        nonlocal saw_header, headers, pending_empty, total_rows, total_cols, truncated_cells
        if is_empty:
            if saw_header:
                pending_empty += 1
            return True
        if not saw_header:
            saw_header = True
            total_cols = max(total_cols, len(values))
            for val in values:
                clipped, was_cut = _clip(val, max_cell_chars)
                truncated_cells += int(was_cut)
                headers.append(clipped)
            return not (max_scan_rows == 0 and limit == 0)
        flush_pending_empty()
        data_idx = total_rows
        total_rows += 1
        total_cols = max(total_cols, len(values))
        if offset <= data_idx < want_end:
            clipped_row: list[str] = []
            for val in values:
                clipped, was_cut = _clip(val, max_cell_chars)
                truncated_cells += int(was_cut)
                clipped_row.append(clipped)
            rows.append(clipped_row)
        if max_scan_rows is not None and total_rows >= want_end and total_rows >= max_scan_rows:
            return False
        return True

    row_has_data = False
    row_max_col = 0
    with closing(archive.iter_xml(sheet_path)) as events:
        for event, elem in events:
            tag = local_name(elem.tag)
            if event == "start":
                if tag == "sheetData":
                    sheet_data = elem
                elif tag == "row":
                    next_idx = total_rows + pending_empty
                    skip_values = saw_header and (next_idx < offset or next_idx >= want_end)
                    row_col_cursor = 0
                    row_has_data = False
                    row_max_col = 0
                continue
            if tag == "c" and skip_values:
                ref = elem.attrib.get("r") or ""
                idx = _xlsx_col_index(ref, max_cols) if ref else row_col_cursor
                if idx is not None and idx < max_cols:
                    row_col_cursor = idx + 1
                    if _xlsx_cell_value(elem, shared) != "":
                        row_has_data = True
                        if idx + 1 > row_max_col:
                            row_max_col = idx + 1
                continue
            if tag != "row":
                continue
            if skip_values:
                elem.clear()
                if sheet_data is not None:
                    sheet_data.remove(elem)
                if not row_has_data:
                    pending_empty += 1
                    continue
                flush_pending_empty()
                total_rows += 1
                if row_max_col > total_cols:
                    total_cols = row_max_col
                if max_scan_rows is not None and total_rows >= want_end and total_rows >= max_scan_rows:
                    is_complete = False
                    break
                continue
            cells: dict[int, str] = {}
            max_idx = -1
            has_text = False
            cursor = 0
            for cell in elem:
                if local_name(cell.tag) != "c":
                    continue
                ref = cell.attrib.get("r") or ""
                idx = _xlsx_col_index(ref, max_cols) if ref else cursor
                if idx is None or idx >= max_cols:
                    continue
                cursor = idx + 1
                val = _xlsx_cell_value(cell, shared)
                if val != "":
                    cells[idx] = val
                    has_text = True
                    if idx > max_idx:
                        max_idx = idx
            elem.clear()
            if sheet_data is not None:
                sheet_data.remove(elem)
            values = [cells.get(i, "") for i in range(max_idx + 1)] if has_text else []
            if not record_row(values, not has_text):
                is_complete = False
                break

    if total_cols:
        if len(headers) < total_cols:
            headers.extend([""] * (total_cols - len(headers)))
        for row in rows:
            if len(row) < total_cols:
                row.extend([""] * (total_cols - len(row)))
    return headers, rows, total_rows, total_cols, is_complete, truncated_cells


# ------------------------------------------------------------------ ODF


def _odf_inline_text(elem: ET.Element, out: list[str]) -> None:
    check_odf_href(elem.tag, elem.attrib)
    tag = local_name(elem.tag)
    if tag == "s":
        count = min(_parse_int(_attr(elem, "c"), 1), _MAX_ODF_SPACES)
        out.append(" " * count)
        return
    if tag == "tab":
        out.append("\t")
        return
    if tag == "line-break":
        out.append("\n")
        return
    if elem.text:
        out.append(elem.text)
    for child in elem:
        _odf_inline_text(child, out)
        if child.tail:
            out.append(child.tail)


def _odf_para_text(elem: ET.Element) -> str:
    out: list[str] = []
    _odf_inline_text(elem, out)
    return "".join(out)


def _odf_cell_text(cell: ET.Element) -> str:
    check_odf_href(cell.tag, cell.attrib)
    parts: list[str] = []
    for child in cell:
        if local_name(child.tag) in ("p", "h"):
            parts.append(_odf_para_text(child))
    if parts:
        return "\n".join(parts)
    vtype = _attr(cell, "value-type") or ""
    if vtype in ("float", "currency", "percentage"):
        return _attr(cell, "value") or ""
    if vtype == "date":
        return _attr(cell, "date-value") or ""
    if vtype == "time":
        return _attr(cell, "time-value") or ""
    if vtype == "boolean":
        bval = _attr(cell, "boolean-value")
        return "TRUE" if bval == "true" else "FALSE" if bval == "false" else ""
    if vtype == "string":
        return _attr(cell, "string-value") or ""
    return ""


def _odf_row_cells(row_elem: ET.Element, max_cols: int, max_repeat: int) -> list[str]:
    cells: list[str] = []
    pending_empty = 0
    for child in row_elem:
        tag = local_name(child.tag)
        if tag not in ("table-cell", "covered-table-cell"):
            continue
        repeat = _parse_int(_attr(child, "number-columns-repeated"), 1)
        text = "" if tag == "covered-table-cell" else _odf_cell_text(child)
        if text == "":
            pending_empty += min(repeat, max_cols)
            continue
        if len(cells) + pending_empty >= max_cols:
            break
        if pending_empty:
            cells.extend([""] * pending_empty)
            pending_empty = 0
        count = min(repeat, max_repeat, max_cols - len(cells))
        cells.extend([text] * count)
    return cells


def _odf_table(table_elem: ET.Element, limits: Limits) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    pending_empty = 0

    def walk(container: ET.Element) -> None:
        nonlocal pending_empty
        for child in container:
            tag = local_name(child.tag)
            if tag in _ODF_ROW_GROUPS:
                walk(child)
                continue
            if tag != "table-row":
                continue
            repeat = _parse_int(_attr(child, "number-rows-repeated"), 1)
            cells = _odf_row_cells(child, limits.max_cols, limits.max_repeat)
            if not cells:
                if rows:
                    pending_empty += repeat
                continue
            if pending_empty > limits.max_repeat:
                raise OOXMLSafeError("Spreadsheet empty row gap exceeds limit.", reason="size")
            if repeat > limits.max_repeat:
                raise OOXMLSafeError("Spreadsheet row repeat exceeds limit.", reason="size")
            if len(rows) + pending_empty + repeat > limits.max_rows:
                raise OOXMLSafeError("Table exceeds maximum row limit.", reason="size")
            if pending_empty:
                rows.extend([()] * pending_empty)
                pending_empty = 0
            rows.extend([tuple(cells)] * repeat)

    walk(table_elem)
    return tuple(rows)


def _check_odf_styles(archive: SafeZip) -> None:
    if not archive.has("styles.xml"):
        return
    root = archive.parse_xml("styles.xml")
    for elem in root.iter():
        check_odf_href(elem.tag, elem.attrib)


def _odf_page_break_styles(archive: SafeZip) -> tuple[set[str], set[str]]:
    before: set[str] = set()
    after: set[str] = set()
    parents: dict[str, str] = {}
    for part in ("styles.xml", "content.xml"):
        if not archive.has(part):
            continue
        root = archive.parse_xml(part)
        for elem in root.iter():
            check_odf_href(elem.tag, elem.attrib)
        for style in root.iter():
            if local_name(style.tag) != "style":
                continue
            name = _attr(style, "name")
            if not name:
                continue
            parent = _attr(style, "parent-style-name")
            if parent:
                parents[name] = parent
            for prop in style:
                if local_name(prop.tag) != "paragraph-properties":
                    continue
                if _attr(prop, "break-before") == "page":
                    before.add(name)
                if _attr(prop, "break-after") == "page":
                    after.add(name)

    def expand(target: set[str]) -> set[str]:
        found = set(target)
        for name in list(parents):
            curr: str | None = name
            for _ in range(32):
                if curr is None:
                    break
                if curr in found:
                    found.add(name)
                    break
                curr = parents.get(curr)
        return found

    return expand(before), expand(after)


def _read_odt(archive: SafeZip) -> DocumentContent:
    break_before, break_after = _odf_page_break_styles(archive)
    root = archive.parse_xml("content.xml")
    for elem in root.iter():
        check_odf_href(elem.tag, elem.attrib)
    office_text = next((elem for elem in root.iter() if local_name(elem.tag) == "text"), root)
    units: list[DocumentUnit] = []
    lines: list[str] = []
    tables: list[tuple[tuple[str, ...], ...]] = []

    def flush() -> None:
        if lines or tables:
            units.append(
                DocumentUnit(index=len(units) + 1, name=None, text="\n".join(lines), tables=tuple(tables))
            )
            lines.clear()
            tables.clear()

    def walk(container: ET.Element) -> None:
        for child in container:
            tag = local_name(child.tag)
            if tag in ("p", "h"):
                style_name = _attr(child, "style-name") or ""
                if style_name in break_before:
                    flush()
                text = _odf_para_text(child)
                if text:
                    lines.append(text)
                if style_name in break_after:
                    flush()
            elif tag == "table":
                table = _odf_table(child, archive.limits)
                if table:
                    tables.append(table)
            elif tag in ("list", "list-item", "section"):
                walk(child)

    walk(office_text)
    flush()
    if not units:
        units.append(DocumentUnit(index=1, name=None, text=""))
    return DocumentContent(format="odt", unit_kind="page", units=tuple(units))


def _odp_text_box_lines(box: ET.Element) -> list[str]:
    lines: list[str] = []
    for child in box:
        tag = local_name(child.tag)
        if tag in ("p", "h"):
            text = _odf_para_text(child)
            if text:
                lines.append(text)
        elif tag in ("list", "list-item"):
            lines.extend(_odp_text_box_lines(child))
    return lines


def _read_odp(archive: SafeZip) -> DocumentContent:
    _check_odf_styles(archive)
    root = archive.parse_xml("content.xml")
    for elem in root.iter():
        check_odf_href(elem.tag, elem.attrib)
    pres = next((elem for elem in root.iter() if local_name(elem.tag) == "presentation"), root)
    units: list[DocumentUnit] = []
    for page in pres:
        if local_name(page.tag) != "page":
            continue
        title: str | None = None
        lines: list[str] = []
        tables: list[tuple[tuple[str, ...], ...]] = []
        notes: list[str] = []

        def walk(node: ET.Element, target_lines: list[str], *, in_notes: bool = False) -> None:
            nonlocal title
            for child in node:
                tag = local_name(child.tag)
                if tag == "notes" and not in_notes:
                    walk(child, notes, in_notes=True)
                elif tag == "frame":
                    cls = _attr(child, "class") or ""
                    if in_notes and cls in _SKIP_NOTES_CLASSES:
                        continue
                    for sub in child:
                        stag = local_name(sub.tag)
                        if stag == "text-box":
                            found = _odp_text_box_lines(sub)
                            if not in_notes and title is None and cls == "title" and found:
                                title = found[0]
                            target_lines.extend(found)
                        elif stag == "table" and not in_notes:
                            table = _odf_table(sub, archive.limits)
                            if table:
                                tables.append(table)
                elif tag == "g":
                    walk(child, target_lines, in_notes=in_notes)

        walk(page, lines)
        units.append(
            DocumentUnit(
                index=len(units) + 1,
                name=title,
                text="\n".join(lines),
                tables=tuple(tables),
                notes="\n".join(notes),
            )
        )
    return DocumentContent(format="odp", unit_kind="slide", units=tuple(units))


def _ods_sheets(archive: SafeZip) -> list[str]:
    _check_odf_styles(archive)
    names: list[str] = []
    stack: list[ET.Element] = []
    table_depth = 0
    with closing(archive.iter_xml("content.xml")) as events:
        for event, elem in events:
            tag = local_name(elem.tag)
            if event == "start":
                check_odf_href(elem.tag, elem.attrib)
                stack.append(elem)
                if tag == "table":
                    table_depth += 1
                    if table_depth == 1:
                        names.append(_attr(elem, "name") or f"Sheet{len(names) + 1}")
                continue
            stack.pop()
            if tag == "table":
                table_depth -= 1
                if table_depth == 0:
                    elem.clear()
                    if stack:
                        stack[-1].remove(elem)
            elif table_depth == 1 and (tag == "table-row" or tag in _ODF_ROW_GROUPS):
                elem.clear()
                if stack:
                    stack[-1].remove(elem)
    return names


def _stream_ods_rows(
    archive: SafeZip,
    target_sheet: str | int | None,
    *,
    offset: int,
    limit: int,
    max_cell_chars: int,
    max_scan_rows: int | None,
) -> tuple[str, tuple[str, ...], list[str], list[list[str]], int, int, bool, int]:
    _check_odf_styles(archive)
    sheets: list[str] = []
    headers: list[str] = []
    rows: list[list[str]] = []
    saw_header = False
    pending_empty = 0
    total_rows = 0
    total_cols = 0
    truncated_cells = 0
    is_complete = True
    selected_name = ""
    stack: list[ET.Element] = []
    table_depth = 0
    in_target = False
    want_end = offset + limit
    stopped_early = False

    def record(values: list[str], repeat: int) -> bool:
        nonlocal saw_header, headers, pending_empty, total_rows, total_cols, truncated_cells
        if not values:
            if saw_header:
                pending_empty += repeat
            return True
        if pending_empty > archive.limits.max_repeat:
            raise OOXMLSafeError("Spreadsheet empty row gap exceeds limit.", reason="size")
        if repeat > archive.limits.max_repeat:
            raise OOXMLSafeError("Spreadsheet row repeat exceeds limit.", reason="size")
        if pending_empty and saw_header:
            gap_start = total_rows
            total_rows += pending_empty
            if offset < total_rows and gap_start < want_end:
                for _ in range(max(gap_start, offset), min(total_rows, want_end)):
                    rows.append([])
            pending_empty = 0
        clipped_cache: tuple[list[str], int] | None = None

        def clipped_values() -> tuple[list[str], int]:
            nonlocal clipped_cache
            if clipped_cache is None:
                out: list[str] = []
                cuts = 0
                for val in values:
                    clipped, was_cut = _clip(val, max_cell_chars)
                    cuts += int(was_cut)
                    out.append(clipped)
                clipped_cache = (out, cuts)
            return clipped_cache

        remaining = repeat
        if not saw_header:
            saw_header = True
            total_cols = max(total_cols, len(values))
            hdr, cuts = clipped_values()
            headers.extend(hdr)
            truncated_cells += cuts
            remaining -= 1
            if remaining == 0 and max_scan_rows == 0 and limit == 0:
                return False
        if remaining > 0:
            start_idx = total_rows
            total_rows += remaining
            total_cols = max(total_cols, len(values))
            lo = max(start_idx, offset)
            hi = min(total_rows, want_end)
            if lo < hi:
                row_vals, cuts = clipped_values()
                for _ in range(lo, hi):
                    rows.append(list(row_vals))
                    truncated_cells += cuts
            if max_scan_rows is not None and total_rows >= want_end and total_rows >= max_scan_rows:
                return False
        return True

    with closing(archive.iter_xml("content.xml")) as events:
        for event, elem in events:
            tag = local_name(elem.tag)
            if event == "start":
                check_odf_href(elem.tag, elem.attrib)
                stack.append(elem)
                if tag == "table":
                    table_depth += 1
                    if table_depth == 1:
                        idx = len(sheets)
                        name = _attr(elem, "name") or f"Sheet{idx + 1}"
                        sheets.append(name)
                        if target_sheet is None or target_sheet == "":
                            in_target = idx == 0
                        elif isinstance(target_sheet, int):
                            in_target = idx == target_sheet
                        else:
                            in_target = name == target_sheet
                        if in_target:
                            selected_name = name
                continue
            stack.pop()
            if tag == "table-row" and table_depth == 1:
                if in_target and not stopped_early:
                    repeat = _parse_int(_attr(elem, "number-rows-repeated"), 1)
                    cells = _odf_row_cells(elem, archive.limits.max_cols, archive.limits.max_repeat)
                    if not record(cells, repeat):
                        is_complete = False
                        stopped_early = True
                elem.clear()
                if stack:
                    stack[-1].remove(elem)
            elif tag in _ODF_ROW_GROUPS and table_depth == 1:
                elem.clear()
                if stack:
                    stack[-1].remove(elem)
            elif tag == "table":
                table_depth -= 1
                if table_depth == 0:
                    in_target = False
                    elem.clear()
                    if stack:
                        stack[-1].remove(elem)

    if not selected_name:
        raise ValueError(f"Sheet not found: {target_sheet}")
    if total_cols:
        if len(headers) < total_cols:
            headers.extend([""] * (total_cols - len(headers)))
        for row in rows:
            if len(row) < total_cols:
                row.extend([""] * (total_cols - len(row)))
    return selected_name, tuple(sheets), headers, rows, total_rows, total_cols, is_complete, truncated_cells


# ------------------------------------------------------------------ Public API


def list_sheets(path: str | os.PathLike[str], *, limits: Limits = DEFAULT_LIMITS) -> list[str]:
    """Returns sheet names for an `.xlsx` or `.ods` workbook without loading cell data."""
    with open_safe_zip(path, limits=limits) as archive:
        fmt = detect_format(path, archive)
        if fmt == "xlsx":
            return [name for name, _ in _xlsx_sheets(archive)]
        if fmt == "ods":
            return _ods_sheets(archive)
        raise OOXMLSafeError("Document is not a spreadsheet.", reason="corrupt")


def read_table_page(
    path: str | os.PathLike[str],
    *,
    sheet: str | int | None = None,
    offset: int = 0,
    limit: int = 200,
    limits: Limits = DEFAULT_LIMITS,
    max_cell_chars: int = DEFAULT_MAX_CELL_CHARS,
    max_scan_rows: int | None = None,
) -> TablePage:
    """Streams one page of rows from an `.xlsx` or `.ods` sheet in constant memory."""
    if offset < 0 or limit < 0 or max_cell_chars < 0:
        raise ValueError("offset, limit, and max_cell_chars must be non-negative.")
    if max_scan_rows is not None and max_scan_rows < 0:
        raise ValueError("max_scan_rows must be non-negative.")
    with open_safe_zip(path, limits=limits) as archive:
        fmt = detect_format(path, archive)
        if fmt == "xlsx":
            sheets = _xlsx_sheets(archive)
            sheet_name, sheet_path = _resolve_sheet(sheets, sheet)
            shared = _xlsx_shared_strings(archive)
            headers, rows, total_rows, total_cols, is_complete, truncated = _stream_xlsx_rows(
                archive,
                sheet_path,
                shared,
                offset=offset,
                limit=limit,
                max_cell_chars=max_cell_chars,
                max_scan_rows=max_scan_rows,
            )
            return TablePage(
                sheet=sheet_name,
                sheets=tuple(name for name, _ in sheets),
                headers=headers,
                rows=rows,
                total_rows=total_rows,
                total_cols=total_cols,
                offset=offset,
                is_complete=is_complete,
                truncated_cells=truncated,
            )
        if fmt == "ods":
            sheet_name, sheet_names, headers, rows, total_rows, total_cols, is_complete, truncated = (
                _stream_ods_rows(
                    archive,
                    sheet,
                    offset=offset,
                    limit=limit,
                    max_cell_chars=max_cell_chars,
                    max_scan_rows=max_scan_rows,
                )
            )
            return TablePage(
                sheet=sheet_name,
                sheets=sheet_names,
                headers=headers,
                rows=rows,
                total_rows=total_rows,
                total_cols=total_cols,
                offset=offset,
                is_complete=is_complete,
                truncated_cells=truncated,
            )
        raise OOXMLSafeError("Document is not a spreadsheet.", reason="corrupt")


def iter_sheet_rows(
    path: str | os.PathLike[str],
    sheet: str | int | None = None,
    *,
    limits: Limits = DEFAULT_LIMITS,
    max_cell_chars: int = DEFAULT_MAX_CELL_CHARS,
) -> Iterator[list[str]]:
    """Yields rows one at a time (including header row) from an `.xlsx` or `.ods` sheet."""
    with open_safe_zip(path, limits=limits) as archive:
        fmt = detect_format(path, archive)
        if fmt == "xlsx":
            sheets = _xlsx_sheets(archive)
            _, sheet_path = _resolve_sheet(sheets, sheet)
            shared = _xlsx_shared_strings(archive)
            max_cols = archive.limits.max_cols
            sheet_data: ET.Element | None = None
            pending_empty = 0
            saw_row = False
            with closing(archive.iter_xml(sheet_path)) as events:
                for event, elem in events:
                    tag = local_name(elem.tag)
                    if event == "start":
                        if tag == "sheetData":
                            sheet_data = elem
                        continue
                    if tag != "row":
                        continue
                    cells: dict[int, str] = {}
                    max_idx = -1
                    has_text = False
                    cursor = 0
                    for cell in elem:
                        if local_name(cell.tag) != "c":
                            continue
                        ref = cell.attrib.get("r") or ""
                        idx = _xlsx_col_index(ref, max_cols) if ref else cursor
                        if idx is None or idx >= max_cols:
                            continue
                        cursor = idx + 1
                        val = _xlsx_cell_value(cell, shared)
                        if val != "":
                            cells[idx] = val[:max_cell_chars]
                            has_text = True
                            if idx > max_idx:
                                max_idx = idx
                    elem.clear()
                    if sheet_data is not None:
                        sheet_data.remove(elem)
                    if not has_text:
                        if saw_row:
                            pending_empty += 1
                        continue
                    if pending_empty:
                        for _ in range(pending_empty):
                            yield []
                        pending_empty = 0
                    saw_row = True
                    yield [cells.get(i, "") for i in range(max_idx + 1)]
        elif fmt == "ods":
            _check_odf_styles(archive)
            stack: list[ET.Element] = []
            table_depth = 0
            sheet_idx = -1
            in_target = False
            found = False
            pending_empty = 0
            saw_row = False
            with closing(archive.iter_xml("content.xml")) as events:
                for event, elem in events:
                    tag = local_name(elem.tag)
                    if event == "start":
                        check_odf_href(elem.tag, elem.attrib)
                        stack.append(elem)
                        if tag == "table":
                            table_depth += 1
                            if table_depth == 1:
                                sheet_idx += 1
                                name = _attr(elem, "name") or f"Sheet{sheet_idx + 1}"
                                if sheet is None or sheet == "":
                                    in_target = sheet_idx == 0
                                elif isinstance(sheet, int):
                                    in_target = sheet_idx == sheet
                                else:
                                    in_target = name == sheet
                                if in_target:
                                    found = True
                        continue
                    stack.pop()
                    if tag == "table-row" and table_depth == 1:
                        if in_target:
                            repeat = _parse_int(_attr(elem, "number-rows-repeated"), 1)
                            cells_list = [
                                text[:max_cell_chars]
                                for text in _odf_row_cells(elem, archive.limits.max_cols, archive.limits.max_repeat)
                            ]
                            if not cells_list:
                                if saw_row:
                                    pending_empty += repeat
                            else:
                                if pending_empty > archive.limits.max_repeat:
                                    raise OOXMLSafeError("Spreadsheet empty row gap exceeds limit.", reason="size")
                                if repeat > archive.limits.max_repeat:
                                    raise OOXMLSafeError("Spreadsheet row repeat exceeds limit.", reason="size")
                                if pending_empty:
                                    for _ in range(pending_empty):
                                        yield []
                                    pending_empty = 0
                                saw_row = True
                                for _ in range(repeat):
                                    yield list(cells_list)
                        elem.clear()
                        if stack:
                            stack[-1].remove(elem)
                    elif tag in _ODF_ROW_GROUPS and table_depth == 1:
                        elem.clear()
                        if stack:
                            stack[-1].remove(elem)
                    elif tag == "table":
                        table_depth -= 1
                        if table_depth == 0:
                            in_target = False
                            elem.clear()
                            if stack:
                                stack[-1].remove(elem)
            if not found:
                raise ValueError(f"Sheet not found: {sheet}")
        else:
            raise OOXMLSafeError("Document is not a spreadsheet.", reason="corrupt")


def _read_spreadsheet_summary(
    path: str | os.PathLike[str],
    fmt: str,
    *,
    limits: Limits,
    max_sheet_rows: int,
    max_cell_chars: int,
) -> DocumentContent:
    sheet_names = list_sheets(path, limits=limits)
    units: list[DocumentUnit] = []
    for index, name in enumerate(sheet_names, start=1):
        rows: list[tuple[str, ...]] = []
        with closing(iter_sheet_rows(path, name, limits=limits, max_cell_chars=max_cell_chars)) as stream:
            for row in stream:
                rows.append(tuple(row))
                if len(rows) >= max_sheet_rows:
                    break
        text = "\n".join("\t".join(row) for row in rows)
        units.append(
            DocumentUnit(index=index, name=name, text=text, tables=(tuple(rows),) if rows else ())
        )
    return DocumentContent(format=fmt, unit_kind="sheet", units=tuple(units))


def read_document(
    path: str | os.PathLike[str],
    *,
    limits: Limits = DEFAULT_LIMITS,
    max_sheet_rows: int = 200,
    max_cell_chars: int = DEFAULT_MAX_CELL_CHARS,
) -> DocumentContent:
    """Reads text by page, slide, or sheet along with tables and speaker notes."""
    with open_safe_zip(path, limits=limits) as archive:
        fmt = detect_format(path, archive)
        if fmt == "docx":
            return _read_docx(archive)
        if fmt == "pptx":
            return _read_pptx(archive)
        if fmt == "odt":
            return _read_odt(archive)
        if fmt == "odp":
            return _read_odp(archive)
    if fmt in ("xlsx", "ods"):
        return _read_spreadsheet_summary(
            path, fmt, limits=limits, max_sheet_rows=max_sheet_rows, max_cell_chars=max_cell_chars
        )
    raise OOXMLSafeError("Unsupported document format.", reason="corrupt")
