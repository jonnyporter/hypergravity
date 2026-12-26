"""Dispatcher for creating new `.docx`, `.xlsx`, and `.pptx` files from validated specs."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

from .ooxml_safe import DEFAULT_LIMITS, Limits, OOXMLSafeError
from .ooxml_write_doc import (
    PackageBudget,
    _DOC_MAX_PIC_HEIGHT_EMU,
    _DOC_MAX_PIC_WIDTH_EMU,
    clean_xml_text,
    fit_picture_emu,
    normalize_table,
    optional_str,
    require_str,
    validate_picture_spec,
    write_docx,
)
from .ooxml_write_sheet import (
    Cell,
    CellValue,
    Sheet,
    _EXCEL_MAX_COLS,
    _EXCEL_MAX_ROWS,
    _check_xml_text,
    _encode_scalar,
    _normalize_formula,
    _validate_sheets,
    _validate_widths,
    write_xlsx,
)
from .ooxml_write_slides import _SLIDE_H, _SLIDE_W, write_pptx

SUPPORTED_KINDS = frozenset({"docx", "xlsx", "pptx"})

_RISKY_FORMULA_PREFIXES = ("=", "+", "-", "@")
_RISKY_FORMULA_KEYWORDS = re.compile(r"(?:DDEAUTO|DDE|HYPERLINK|WEBSERVICE|IMPORTDATA)", re.IGNORECASE)
_RISKY_FORMULA_EXPR = re.compile(
    r"(?:DDEAUTO|DDE|HYPERLINK|WEBSERVICE|IMPORTDATA|\||\[[^\[\]]+\]|(?<![A-Za-z])(?:CMD|CALL|EXEC|RTD|REGISTER)(?![A-Za-z]))",
    re.IGNORECASE,
)
_ALLOWED_CELL_KEYS = frozenset({"value", "formula", "number_format", "date", "datetime", "time"})
_ALLOWED_SHEET_KEYS = frozenset({"name", "rows", "column_widths"})
_ALLOWED_XLSX_SPEC_KEYS = frozenset({"sheets"})


@dataclass(frozen=True)
class CreateResult:
    """Result metadata returned after writing a new Office document."""

    path: Path
    kind: str
    summary: str
    at_stake: bool
    size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "kind": self.kind,
            "summary": self.summary,
            "at_stake": self.at_stake,
            "size": self.size,
        }


def _normalize_kind(kind: str) -> str:
    if not isinstance(kind, str):
        raise ValueError("Document kind must be 'docx', 'xlsx', or 'pptx'.")
    normalized = kind.strip().lower().lstrip(".")
    if normalized not in SUPPORTED_KINDS:
        raise ValueError(f"Unsupported document kind: {kind!r}. Expected docx, xlsx, or pptx.")
    return normalized


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Unsupported JSON constant: {token}")


def _parse_spec(spec: Mapping[str, Any] | str) -> Mapping[str, Any]:
    if isinstance(spec, str):
        try:
            parsed = json.loads(spec, parse_constant=_reject_json_constant)
        except ValueError as exc:
            raise ValueError(f"Invalid document spec JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("Document spec JSON must be an object.")
        return parsed
    if not isinstance(spec, Mapping):
        raise ValueError("Document spec must be an object.")
    return spec


def _is_risky_string_cell(text: str) -> bool:
    stripped = text.lstrip(" \t\r\n")
    if stripped.startswith(_RISKY_FORMULA_PREFIXES):
        return True
    return _RISKY_FORMULA_KEYWORDS.search(text) is not None


def _is_risky_formula_expr(formula: str) -> bool:
    return _RISKY_FORMULA_EXPR.search(formula) is not None


def _parse_column_widths(raw: Any) -> dict[int, float] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("column_widths must be a mapping of 1-based column index to width.")
    widths: dict[int, float] = {}
    for raw_key, raw_val in raw.items():
        if isinstance(raw_key, bool):
            raise ValueError(f"Invalid column index: {raw_key!r}")
        if isinstance(raw_key, int):
            col_idx = raw_key
        elif isinstance(raw_key, str) and raw_key.isascii() and raw_key.isdigit():
            col_idx = int(raw_key)
        else:
            raise ValueError(f"Invalid column index: {raw_key!r}")
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
            raise ValueError(f"Column width must be numeric: {raw_val!r}")
        widths[col_idx] = float(raw_val)
    return widths


def _parse_cell(raw: Any) -> tuple[CellValue, bool]:
    if isinstance(raw, Cell):
        risky = (
            (isinstance(raw.value, str) and _is_risky_string_cell(raw.value))
            or (isinstance(raw.formula, str) and _is_risky_formula_expr(raw.formula))
        )
        return raw, risky
    if isinstance(raw, Mapping):
        unknown = set(raw) - _ALLOWED_CELL_KEYS
        if unknown:
            bad = ", ".join(sorted(str(k) for k in unknown))
            raise ValueError(f"Unsupported cell keys: {bad}")
        temporal_keys = [key for key in ("date", "datetime", "time") if raw.get(key) is not None]
        if len(temporal_keys) > 1 or (temporal_keys and raw.get("value") is not None):
            raise ValueError("Cell must specify only one of value, date, datetime, or time.")
        number_format = raw.get("number_format")
        if number_format is not None and not isinstance(number_format, str):
            raise ValueError("number_format must be a string.")
        formula = raw.get("formula")
        if formula is not None and not isinstance(formula, str):
            raise ValueError("formula must be a string.")

        value: Any = raw.get("value")
        if temporal_keys:
            kind_key = temporal_keys[0]
            text = raw[kind_key]
            if not isinstance(text, str):
                raise ValueError(f"Cell {kind_key} must be an ISO string.")
            try:
                if kind_key == "date":
                    value = date.fromisoformat(text)
                elif kind_key == "datetime":
                    value = datetime.fromisoformat(text)
                else:
                    value = time.fromisoformat(text)
            except ValueError as exc:
                raise ValueError(f"Invalid ISO {kind_key}: {text!r}") from exc
        elif value is not None and not isinstance(value, (str, int, float, Decimal, bool, date, datetime, time)):
            raise ValueError(f"Unsupported cell value type: {type(value).__name__}")

        risky = (
            (isinstance(value, str) and _is_risky_string_cell(value))
            or (formula is not None and _is_risky_formula_expr(formula))
        )
        return Cell(value=value, formula=formula, number_format=number_format), risky

    if raw is None or isinstance(raw, (str, int, float, Decimal, bool, date, datetime, time)):
        return raw, isinstance(raw, str) and _is_risky_string_cell(raw)
    raise ValueError(f"Unsupported cell value type: {type(raw).__name__}")


def _validate_xlsx_sheets(sheets: list[Sheet], limits: Limits) -> None:
    _validate_sheets(sheets, limits)
    for sheet in sheets:
        _validate_widths(sheet.column_widths, limits)
        if len(sheet.rows) > _EXCEL_MAX_ROWS:
            raise ValueError(f"Sheet exceeds Excel's {_EXCEL_MAX_ROWS:,}-row limit.")
        if len(sheet.rows) > limits.max_rows:
            raise OOXMLSafeError("Sheet exceeds maximum row limit.", reason="size")
        for row in sheet.rows:
            if len(row) > _EXCEL_MAX_COLS:
                raise ValueError(f"Sheet exceeds Excel's {_EXCEL_MAX_COLS:,}-column limit.")
            if len(row) > limits.max_cols:
                raise OOXMLSafeError("Sheet exceeds maximum column limit.", reason="size")
            for raw_cell in row:
                cell = raw_cell if isinstance(raw_cell, Cell) else Cell(value=raw_cell)
                if cell.formula is not None:
                    _normalize_formula(cell.formula)
                if cell.number_format is not None:
                    if not isinstance(cell.number_format, str) or not cell.number_format.strip():
                        raise ValueError("Number format must be a non-empty string.")
                    _check_xml_text(cell.number_format, "number format")
                is_empty_plain = cell.formula is None and (
                    cell.value is None or (isinstance(cell.value, str) and cell.value == "")
                )
                if cell.value is not None and not is_empty_plain:
                    _encode_scalar(cell.value)


def _parse_xlsx_spec(spec: Mapping[str, Any], *, limits: Limits = DEFAULT_LIMITS) -> tuple[list[Sheet], bool]:
    unknown_top = set(spec) - _ALLOWED_XLSX_SPEC_KEYS
    if unknown_top:
        bad = ", ".join(sorted(str(k) for k in unknown_top))
        raise ValueError(f"Unsupported spreadsheet spec keys: {bad}")
    raw_sheets = spec.get("sheets")
    if not isinstance(raw_sheets, (list, tuple)) or not raw_sheets:
        raise ValueError("Spreadsheet spec must include a non-empty 'sheets' list.")
    sheets: list[Sheet] = []
    at_stake = False
    for raw_sheet in raw_sheets:
        if not isinstance(raw_sheet, Mapping):
            raise ValueError("Each sheet entry must be an object.")
        unknown_sheet = set(raw_sheet) - _ALLOWED_SHEET_KEYS
        if unknown_sheet:
            bad = ", ".join(sorted(str(k) for k in unknown_sheet))
            raise ValueError(f"Unsupported sheet keys: {bad}")
        name = raw_sheet.get("name")
        if not isinstance(name, str):
            raise ValueError("Sheet name must be a string.")
        raw_rows = raw_sheet.get("rows", ())
        if not isinstance(raw_rows, (list, tuple)):
            raise ValueError("Sheet rows must be a list of lists.")
        rows: list[list[CellValue]] = []
        for raw_row in raw_rows:
            if not isinstance(raw_row, (list, tuple)):
                raise ValueError("Each sheet row must be a list.")
            parsed_row: list[CellValue] = []
            for raw_cell in raw_row:
                cell, risky = _parse_cell(raw_cell)
                if risky:
                    at_stake = True
                parsed_row.append(cell)
            rows.append(parsed_row)
        widths = _parse_column_widths(raw_sheet.get("column_widths"))
        sheets.append(Sheet(name=name, rows=rows, column_widths=widths))
    _validate_xlsx_sheets(sheets, limits)
    return sheets, at_stake


def has_risky_spreadsheet_formula(spec: Mapping[str, Any] | str) -> bool:
    """Returns `True` when an `.xlsx` spec contains formula-like text or risky formulas."""
    _, at_stake = _parse_xlsx_spec(_parse_spec(spec))
    return at_stake


def _clean_title(raw: Any) -> str:
    title = optional_str(raw, "title")
    return clean_xml_text(title).strip() if title else ""


def _summarize_docx(spec: Mapping[str, Any], *, limits: Limits = DEFAULT_LIMITS) -> str:
    title = _clean_title(spec.get("title"))
    raw_blocks = spec.get("blocks", ())
    if not isinstance(raw_blocks, (list, tuple)):
        raise ValueError("Document blocks must be a list.")
    budget = PackageBudget(limits, base_entries=6)
    has_lists = False
    pic_count = 0
    counts: dict[str, int] = {}
    for block in raw_blocks:
        if not isinstance(block, Mapping):
            raise ValueError("Each document block must be a mapping.")
        kind = block.get("type")
        if kind == "heading":
            level = block.get("level", 1)
            if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= 6:
                raise ValueError("Heading level must be an integer from 1 to 6.")
            require_str(block.get("text"), "Heading text")
        elif kind == "paragraph":
            require_str(block.get("text"), "Paragraph text")
        elif kind == "list":
            ordered = block.get("ordered", False)
            if not isinstance(ordered, bool):
                raise ValueError("List ordered flag must be a boolean.")
            items = block.get("items")
            if not isinstance(items, (list, tuple)):
                raise ValueError("List items must be a list.")
            validated_items = [require_str(item, "List item") for item in items]
            if validated_items and not has_lists:
                has_lists = True
                budget.add("word/numbering.xml", 0)
        elif kind == "table":
            normalize_table(block)
        elif kind == "picture":
            data, info, _alt, w_in, h_in = validate_picture_spec(block, limits)
            pic_count += 1
            budget.add(f"word/media/image{pic_count}.{info.ext}", len(data))
            fit_picture_emu(
                data, info, max_width_emu=_DOC_MAX_PIC_WIDTH_EMU, max_height_emu=_DOC_MAX_PIC_HEIGHT_EMU,
                width_inches=w_in, height_inches=h_in,
            )
        else:
            raise ValueError(f"Unsupported document block type: {kind!r}")
        counts[kind] = counts.get(kind, 0) + 1
    parts = [f"{counts[key]} {key}" for key in sorted(counts)]
    heading = f"Word document “{title}”" if title else "Word document"
    return f"{heading}: {', '.join(parts)}" if parts else f"{heading}: empty"


def _summarize_pptx(spec: Mapping[str, Any], *, limits: Limits = DEFAULT_LIMITS) -> str:
    title = _clean_title(spec.get("title"))
    raw_slides = spec.get("slides", ())
    if not isinstance(raw_slides, (list, tuple)):
        raise ValueError("Presentation slides must be a list.")
    slides_input = list(raw_slides) if raw_slides else [{}]
    budget = PackageBudget(limits, base_entries=13)
    pic_count = 0
    notes_count = 0
    for slide_num, slide in enumerate(slides_input, start=1):
        if not isinstance(slide, Mapping):
            raise ValueError("Each slide must be a mapping.")
        optional_str(slide.get("title"), "Slide title")
        raw_points = slide.get("points", ())
        if not isinstance(raw_points, (list, tuple)):
            raise ValueError("Slide points must be a list.")
        for pt in raw_points:
            require_str(pt, "Slide point")
        if slide.get("table") is not None:
            normalize_table(slide["table"])
        raw_pics = slide.get("pictures", ())
        if not isinstance(raw_pics, (list, tuple)):
            raise ValueError("Slide pictures must be a list.")
        for item in raw_pics:
            data, info, _alt, w_in, h_in = validate_picture_spec(item, limits)
            pic_count += 1
            budget.add(f"ppt/media/image{pic_count}.{info.ext}", len(data))
            fit_picture_emu(
                data, info, max_width_emu=_SLIDE_W, max_height_emu=_SLIDE_H,
                width_inches=w_in, height_inches=h_in,
            )
        notes = clean_xml_text(optional_str(slide.get("notes"), "Slide notes") or "")
        if notes.strip():
            if not notes_count:
                budget.add("ppt/notesMasters/notesMaster1.xml", 0)
                budget.add("ppt/notesMasters/_rels/notesMaster1.xml.rels", 0)
            notes_count += 1
            budget.add(f"ppt/notesSlides/notesSlide{notes_count}.xml", 0)
            budget.add(f"ppt/notesSlides/_rels/notesSlide{notes_count}.xml.rels", 0)
        budget.add(f"ppt/slides/slide{slide_num}.xml", 0)
        budget.add(f"ppt/slides/_rels/slide{slide_num}.xml.rels", 0)
    heading = f"Presentation “{title}”" if title else "Presentation"
    count = len(slides_input)
    return f"{heading}: {count:,} {'slide' if count == 1 else 'slides'}"


def _summarize_xlsx(sheets: list[Sheet], at_stake: bool) -> str:
    items = [f"{sheet.name} ({len(sheet.rows):,} {'row' if len(sheet.rows) == 1 else 'rows'})" for sheet in sheets[:5]]
    if len(sheets) > 5:
        items.append(f"and {len(sheets) - 5:,} more")
    base = f"Spreadsheet: {', '.join(items)}"
    return f"{base} (contains formula-like text)" if at_stake else base


def summarize_document_spec(
    kind: str,
    spec: Mapping[str, Any] | str,
    *,
    limits: Limits = DEFAULT_LIMITS,
) -> str:
    """Validates a document spec and returns a short plain-text preview summary."""
    norm_kind = _normalize_kind(kind)
    parsed = _parse_spec(spec)
    if norm_kind == "docx":
        return _summarize_docx(parsed, limits=limits)
    if norm_kind == "pptx":
        return _summarize_pptx(parsed, limits=limits)
    sheets, at_stake = _parse_xlsx_spec(parsed, limits=limits)
    return _summarize_xlsx(sheets, at_stake)


def create_document(
    path: str | os.PathLike[str],
    kind: str,
    spec: Mapping[str, Any] | str,
    *,
    limits: Limits = DEFAULT_LIMITS,
) -> CreateResult:
    """Validates `spec` and writes a new `.docx`, `.xlsx`, or `.pptx` atomically."""
    norm_kind = _normalize_kind(kind)
    dest = Path(path)
    expected_ext = f".{norm_kind}"
    if dest.suffix.lower() != expected_ext:
        raise ValueError(f"File extension must be {expected_ext} for kind {norm_kind!r}.")
    if dest.is_symlink():
        raise OOXMLSafeError("Refusing to write through a symlink.", reason="path")
    if dest.is_dir():
        raise IsADirectoryError(f"Cannot overwrite directory: {dest}")

    parsed = _parse_spec(spec)
    at_stake = False
    if norm_kind == "docx":
        summary = _summarize_docx(parsed, limits=limits)
        written = write_docx(dest, parsed, limits=limits)
    elif norm_kind == "pptx":
        summary = _summarize_pptx(parsed, limits=limits)
        written = write_pptx(dest, parsed, limits=limits)
    else:
        sheets, at_stake = _parse_xlsx_spec(parsed, limits=limits)
        summary = _summarize_xlsx(sheets, at_stake)
        written = write_xlsx(dest, sheets, limits=limits)

    return CreateResult(
        path=written,
        kind=norm_kind,
        summary=summary,
        at_stake=at_stake,
        size=written.stat().st_size,
    )
