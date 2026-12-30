"""Stdlib-only `.docx` writer and shared OOXML packaging helpers."""

from __future__ import annotations

import math
import os
import re
import stat
import struct
import tempfile
import zipfile
import zlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from ..platform import at
from .ooxml_safe import DEFAULT_LIMITS, Limits, OOXMLSafeError, PictureInfo, validate_picture

EMU_PER_INCH = 914_400
_DOC_TEXT_WIDTH_DXA = 9_360
_DOC_MAX_PIC_WIDTH_EMU = 6 * EMU_PER_INCH
_DOC_MAX_PIC_HEIGHT_EMU = 8 * EMU_PER_INCH
_DEFAULT_PIC_WIDTH_EMU = 4 * EMU_PER_INCH
_DEFAULT_PIC_HEIGHT_EMU = 3 * EMU_PER_INCH
_EMU_PER_PX = EMU_PER_INCH // 96
_XML_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_INVALID_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_JPEG_SOF_MARKERS = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
})
_HEADING_STYLE_SIZES = ((1, 32, 240), (2, 26, 200), (3, 24, 160), (4, 22, 120), (5, 22, 100), (6, 20, 80))

CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
REL_OFFICE_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
REL_CORE_PROPS = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
REL_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
_REL_STYLES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
_REL_NUMBERING = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering"
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"


def clean_xml_text(text: str) -> str:
    return _INVALID_XML_CHARS.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def xml_text(value: str) -> str:
    return escape(clean_xml_text(value))


def xml_attr(value: str) -> str:
    return quoteattr(clean_xml_text(value))


def require_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string.")
    return value


def optional_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return require_str(value, name)


def _optional_inches(value: Any, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive number.")
    try:
        num = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} is too large.") from exc
    if not math.isfinite(num) or num <= 0 or not math.isfinite(num * EMU_PER_INCH):
        raise ValueError(f"{name} must be a positive finite number.")
    return num


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    pos, length = 2, len(data)
    while pos < length:
        while pos < length and data[pos] == 0xFF:
            pos += 1
        if pos >= length:
            return None
        marker = data[pos]
        pos += 1
        if marker in (0xD9, 0xDA):
            return None
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            continue
        if pos + 2 > length:
            return None
        seg_len = struct.unpack_from(">H", data, pos)[0]
        if seg_len < 2 or pos + seg_len > length:
            return None
        if marker in _JPEG_SOF_MARKERS and seg_len >= 7:
            height, width = struct.unpack_from(">HH", data, pos + 3)
            return (width, height) if width > 0 and height > 0 else None
        pos += seg_len
    return None


def picture_pixel_size(data: bytes, ext: str) -> tuple[int, int] | None:
    """Reads pixel width and height from image headers without decoding pixels."""
    size = len(data)
    if ext == "png" and size >= 24 and data[12:16] == b"IHDR":
        width, height = struct.unpack_from(">II", data, 16)
    elif ext == "gif" and size >= 10:
        width, height = struct.unpack_from("<HH", data, 6)
    elif ext == "bmp" and size >= 26:
        dib = struct.unpack_from("<I", data, 14)[0]
        if dib == 12:
            width, height = struct.unpack_from("<HH", data, 18)
        elif dib >= 40:
            width, raw_h = struct.unpack_from("<ii", data, 18)
            height = abs(raw_h)
        else:
            return None
    elif ext == "webp" and size >= 25:
        chunk = data[12:16]
        if chunk == b"VP8X" and size >= 30:
            width = 1 + int.from_bytes(data[24:27], "little")
            height = 1 + int.from_bytes(data[27:30], "little")
        elif chunk == b"VP8L" and data[20] == 0x2F:
            bits = struct.unpack_from("<I", data, 21)[0]
            width, height = (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        elif chunk == b"VP8 " and size >= 30 and data[23:26] == b"\x9d\x01\x2a":
            width = struct.unpack_from("<H", data, 26)[0] & 0x3FFF
            height = struct.unpack_from("<H", data, 28)[0] & 0x3FFF
        else:
            return None
    elif ext == "jpg":
        return _jpeg_size(data)
    else:
        return None
    return (width, height) if width > 0 and height > 0 else None


def fit_picture_emu(
    data: bytes,
    info: PictureInfo,
    *,
    max_width_emu: int,
    max_height_emu: int,
    width_inches: float | None = None,
    height_inches: float | None = None,
) -> tuple[int, int]:
    """Computes aspect-preserving EMU dimensions clamped inside the target box."""
    px = picture_pixel_size(data, info.ext)
    if px is not None:
        base_w, base_h = px[0] * _EMU_PER_PX, px[1] * _EMU_PER_PX
    else:
        base_w, base_h = _DEFAULT_PIC_WIDTH_EMU, _DEFAULT_PIC_HEIGHT_EMU
    if width_inches is not None and height_inches is not None:
        cx, cy = width_inches * EMU_PER_INCH, height_inches * EMU_PER_INCH
    elif width_inches is not None:
        cx = width_inches * EMU_PER_INCH
        cy = cx * (base_h / base_w)
    elif height_inches is not None:
        cy = height_inches * EMU_PER_INCH
        cx = cy * (base_w / base_h)
    else:
        cx, cy = float(base_w), float(base_h)
    if not (math.isfinite(cx) and math.isfinite(cy)) or cx <= 0 or cy <= 0:
        raise ValueError("Picture dimensions are out of range.")
    scale = min(1.0, max_width_emu / cx, max_height_emu / cy)
    return max(1, int(round(cx * scale))), max(1, int(round(cy * scale)))


def validate_picture_spec(item: Any, limits: Limits) -> tuple[bytes, PictureInfo, str, float | None, float | None]:
    if not isinstance(item, Mapping):
        raise ValueError("Picture entry must be a mapping.")
    raw = item.get("data")
    if not isinstance(raw, (bytes, bytearray)):
        raise OOXMLSafeError("Picture data must be raw bytes.", reason="picture")
    data = bytes(raw)
    info = validate_picture(data, max_bytes=limits.max_picture_bytes)
    alt = optional_str(item.get("alt"), "Picture alt") or ""
    return data, info, alt, _optional_inches(item.get("width_inches"), "width_inches"), _optional_inches(item.get("height_inches"), "height_inches")


def normalize_table(table: Any) -> tuple[list[str] | None, list[list[str]], int]:
    if not isinstance(table, Mapping):
        raise ValueError("Table must be a mapping.")
    raw_headers = table.get("headers")
    headers: list[str] | None = None
    if raw_headers is not None:
        if not isinstance(raw_headers, (list, tuple)):
            raise ValueError("Table headers must be a list.")
        headers = [require_str(cell, "Table header") for cell in raw_headers] or None
    raw_rows = table.get("rows", ())
    if not isinstance(raw_rows, (list, tuple)):
        raise ValueError("Table rows must be a list.")
    rows: list[list[str]] = []
    for row in raw_rows:
        if not isinstance(row, (list, tuple)):
            raise ValueError("Each table row must be a list.")
        rows.append([require_str(cell, "Table cell") for cell in row])
    col_count = max([len(headers) if headers else 0, *(len(row) for row in rows)], default=0)
    if col_count == 0:
        raise ValueError("Table must have at least one non-empty row or header.")
    if headers is not None and len(headers) < col_count:
        headers.extend([""] * (col_count - len(headers)))
    for row in rows:
        if len(row) < col_count:
            row.extend([""] * (col_count - len(row)))
    return headers, rows, col_count


def xml_bytes(body: str) -> bytes:
    return (_XML_HEADER + body).encode("utf-8")


def rels_xml(entries: list[tuple[str, str, str]]) -> bytes:
    items = "".join(
        f'<Relationship Id={xml_attr(rid)} Type={xml_attr(rel_type)} Target={xml_attr(target)}/>'
        for rid, rel_type, target in entries
    )
    return xml_bytes(f'<Relationships xmlns="{RELS_NS}">{items}</Relationships>')


def content_types_xml(media_types: dict[str, str], overrides: list[tuple[str, str]]) -> bytes:
    defaults = [
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
    ]
    for ext in sorted(media_types):
        defaults.append(f'<Default Extension={xml_attr(ext)} ContentType={xml_attr(media_types[ext])}/>')
    ov = "".join(f'<Override PartName={xml_attr(part)} ContentType={xml_attr(ctype)}/>' for part, ctype in overrides)
    return xml_bytes(f'<Types xmlns="{CT_NS}">{"".join(defaults)}{ov}</Types>')


def core_props_xml(title: str | None) -> bytes:
    cleaned = clean_xml_text(title) if title else ""
    title_el = f"<dc:title>{escape(cleaned)}</dc:title>" if cleaned.strip() else ""
    return xml_bytes(
        '<cp:coreProperties '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">{title_el}</cp:coreProperties>'
    )


class PackageBudget:
    """Tracks running entry count and uncompressed bytes to fail before buffering large specs."""

    def __init__(self, limits: Limits, base_entries: int) -> None:
        self._limits = limits
        self.entries = base_entries
        self.bytes = 0
        if self.entries > limits.max_entries:
            raise OOXMLSafeError("Archive exceeds member count limit.", reason="entries")

    def add(self, name: str, size: int) -> None:
        if size > self._limits.max_member_bytes:
            raise OOXMLSafeError(f"Archive member exceeds size limit: {name}", reason="size")
        self.entries += 1
        if self.entries > self._limits.max_entries:
            raise OOXMLSafeError("Archive exceeds member count limit.", reason="entries")
        self.bytes += size
        if self.bytes > self._limits.max_total_bytes:
            raise OOXMLSafeError("Archive exceeds total uncompressed size limit.", reason="size")


def _pick_compress_type(data: bytes, compress_type: int, max_ratio: float) -> int:
    # Store members whose deflate ratio would trip ooxml_safe's ratio guard on read.
    if compress_type != zipfile.ZIP_DEFLATED or max_ratio < 1.0 or len(data) < max_ratio:
        return compress_type
    comp = zlib.compressobj(level=zlib.Z_DEFAULT_COMPRESSION, wbits=-zlib.MAX_WBITS)
    compressed = comp.compress(data) + comp.flush()
    if len(compressed) == 0 or len(data) > len(compressed) * max_ratio:
        return zipfile.ZIP_STORED
    return compress_type


def write_ooxml_zip(
    path: str | os.PathLike[str],
    parts: list[tuple[str, bytes, int]],
    *,
    limits: Limits = DEFAULT_LIMITS,
) -> Path:
    """Validates package limits and writes ZIP parts atomically without following symlinks."""
    if len(parts) > limits.max_entries:
        raise OOXMLSafeError("Archive exceeds member count limit.", reason="entries")
    total = 0
    for name, data, _ in parts:
        size = len(data)
        if size > limits.max_member_bytes:
            raise OOXMLSafeError(f"Archive member exceeds size limit: {name}", reason="size")
        if name.endswith((".xml", ".rels")) and size > limits.max_xml_bytes:
            raise OOXMLSafeError(f"XML part exceeds size limit: {name}", reason="size")
        total += size
        if total > limits.max_total_bytes:
            raise OOXMLSafeError("Archive exceeds total uncompressed size limit.", reason="size")
    dest = Path(path)
    if dest.is_symlink():
        raise OOXMLSafeError("Refusing to write through a symlink.", reason="path")
    if dest.is_dir():
        raise IsADirectoryError(f"Cannot overwrite directory: {dest}")
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".hg-ooxml-", suffix=".tmp")
    try:
        tmp_file = os.fdopen(fd, "wb")
        fd = -1
        with tmp_file, zipfile.ZipFile(tmp_file, "w") as zf:
            for name, data, compress_type in parts:
                chosen = _pick_compress_type(data, compress_type, limits.max_ratio)
                info = zipfile.ZipInfo(name)
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                zf.writestr(info, data, compress_type=chosen)
        at.replace(tmp_name, dest)
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return dest


def _word_runs(text: str, *, bold: bool = False) -> str:
    rpr = "<w:rPr><w:b/><w:bCs/></w:rPr>" if bold else ""
    parts: list[str] = []
    lines = clean_xml_text(text).split("\n")
    for line_idx, line in enumerate(lines):
        if line_idx:
            parts.append("<w:br/>")
        segs = line.split("\t")
        for seg_idx, seg in enumerate(segs):
            if seg_idx:
                parts.append("<w:tab/>")
            if seg:
                parts.append(f'<w:t xml:space="preserve">{escape(seg)}</w:t>')
    return f"<w:r>{rpr}{''.join(parts)}</w:r>" if parts else ""


def _word_paragraph(text: str, *, style: str | None = None, num_id: int | None = None, bold: bool = False) -> str:
    ppr_parts: list[str] = []
    if style:
        ppr_parts.append(f'<w:pStyle w:val={xml_attr(style)}/>')
    if num_id is not None:
        ppr_parts.append(f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num_id}"/></w:numPr>')
    ppr = f"<w:pPr>{''.join(ppr_parts)}</w:pPr>" if ppr_parts else ""
    return f"<w:p>{ppr}{_word_runs(text, bold=bold)}</w:p>"


def _word_table(headers: list[str] | None, rows: list[list[str]], col_count: int) -> str:
    base_w = _DOC_TEXT_WIDTH_DXA // col_count
    widths = [base_w] * col_count
    widths[-1] += _DOC_TEXT_WIDTH_DXA - base_w * col_count
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)

    def render_row(cells: list[str], *, is_header: bool) -> str:
        trpr = "<w:trPr><w:tblHeader/></w:trPr>" if is_header else ""
        shd = '<w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/>' if is_header else ""
        tcs = "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shd}</w:tcPr>'
            f"{_word_paragraph(cell, bold=is_header)}</w:tc>"
            for w, cell in zip(widths, cells)
        )
        return f"<w:tr>{trpr}{tcs}</w:tr>"

    tr_xml = ([render_row(headers, is_header=True)] if headers is not None else []) + [
        render_row(row, is_header=False) for row in rows
    ]
    return (
        '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/>'
        f'<w:tblW w:w="{_DOC_TEXT_WIDTH_DXA}" w:type="dxa"/>'
        '<w:tblLayout w:type="fixed"/></w:tblPr>'
        f'<w:tblGrid>{grid}</w:tblGrid>{"".join(tr_xml)}</w:tbl>'
    )


def _word_picture(rid: str, doc_id: int, member_name: str, alt: str, cx: int, cy: int) -> str:
    descr = xml_attr(alt)
    return (
        "<w:p><w:r><w:drawing>"
        '<wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{cx}" cy="{cy}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        f'<wp:docPr id="{doc_id}" name="Picture {doc_id}" descr={descr}/>'
        '<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        "<pic:pic><pic:nvPicPr>"
        f'<pic:cNvPr id="{doc_id}" name={xml_attr(member_name)} descr={descr}/>'
        "<pic:cNvPicPr/></pic:nvPicPr>"
        f'<pic:blipFill><a:blip r:embed={xml_attr(rid)}/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        "</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"
    )


def _word_styles_xml() -> bytes:
    headings = "".join(
        f'<w:style w:type="paragraph" w:styleId="Heading{lvl}"><w:name w:val="heading {lvl}"/>'
        '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
        f'<w:pPr><w:keepNext/><w:spacing w:before="{before}" w:after="80"/><w:outlineLvl w:val="{lvl - 1}"/></w:pPr>'
        f'<w:rPr><w:b/><w:bCs/><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/></w:rPr></w:style>'
        for lvl, sz, before in _HEADING_STYLE_SIZES
    )
    border = "".join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="BFBFBF"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    return xml_bytes(
        f'<w:styles xmlns:w="{_W_NS}">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
        '<w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr></w:rPrDefault>'
        '<w:pPrDefault><w:pPr><w:spacing w:after="160" w:line="259" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
        "</w:docDefaults>"
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
        f"{headings}"
        '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/>'
        '<w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:ind w:left="720"/></w:pPr></w:style>'
        f'<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/>'
        f"<w:tblPr><w:tblBorders>{border}</w:tblBorders></w:tblPr></w:style></w:styles>"
    )


def _word_numbering_xml(list_abstract_ids: list[int]) -> bytes:
    abstracts = (
        '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
        '<w:numFmt w:val="bullet"/><w:lvlText w:val="\u2022"/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
        '<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
        '<w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
    )
    nums = "".join(
        f'<w:num w:numId="{num_id}"><w:abstractNumId w:val="{abs_id}"/>'
        '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'
        for num_id, abs_id in enumerate(list_abstract_ids, start=1)
    )
    return xml_bytes(f'<w:numbering xmlns:w="{_W_NS}">{abstracts}{nums}</w:numbering>')


def write_docx(
    path: str | os.PathLike[str],
    spec: Mapping[str, Any],
    *,
    limits: Limits = DEFAULT_LIMITS,
) -> Path:
    """Writes a `.docx` file with headings, paragraphs, lists, tables, and raw validated pictures."""
    if not isinstance(spec, Mapping):
        raise ValueError("Document spec must be a mapping.")
    title = optional_str(spec.get("title"), "title")
    raw_blocks = spec.get("blocks", ())
    if not isinstance(raw_blocks, (list, tuple)):
        raise ValueError("Document blocks must be a list.")

    body_xml: list[str] = []
    list_abstract_ids: list[int] = []
    doc_rels: list[tuple[str, str, str]] = [("rId1", _REL_STYLES, "styles.xml")]
    media_parts: list[tuple[str, bytes, int]] = []
    media_types: dict[str, str] = {}
    pic_count = 0
    budget = PackageBudget(limits, base_entries=6)

    for block in raw_blocks:
        if not isinstance(block, Mapping):
            raise ValueError("Each document block must be a mapping.")
        kind = block.get("type")
        if kind == "heading":
            level = block.get("level", 1)
            if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= 6:
                raise ValueError("Heading level must be an integer from 1 to 6.")
            body_xml.append(_word_paragraph(require_str(block.get("text"), "Heading text"), style=f"Heading{level}"))
        elif kind == "paragraph":
            body_xml.append(_word_paragraph(require_str(block.get("text"), "Paragraph text")))
        elif kind == "list":
            ordered = block.get("ordered", False)
            if not isinstance(ordered, bool):
                raise ValueError("List ordered flag must be a boolean.")
            items = block.get("items")
            if not isinstance(items, (list, tuple)):
                raise ValueError("List items must be a list.")
            validated_items = [require_str(item, "List item") for item in items]
            if not validated_items:
                continue
            if not list_abstract_ids:
                budget.add("word/numbering.xml", 0)
            list_abstract_ids.append(1 if ordered else 0)
            num_id = len(list_abstract_ids)
            for item in validated_items:
                body_xml.append(_word_paragraph(item, style="ListParagraph", num_id=num_id))
        elif kind == "table":
            headers, rows, col_count = normalize_table(block)
            body_xml.append(_word_table(headers, rows, col_count))
        elif kind == "picture":
            data, info, alt, w_in, h_in = validate_picture_spec(block, limits)
            pic_count += 1
            member_name = f"image{pic_count}.{info.ext}"
            budget.add(f"word/media/{member_name}", len(data))
            rid = f"rIdImg{pic_count}"
            cx, cy = fit_picture_emu(
                data, info, max_width_emu=_DOC_MAX_PIC_WIDTH_EMU, max_height_emu=_DOC_MAX_PIC_HEIGHT_EMU,
                width_inches=w_in, height_inches=h_in,
            )
            doc_rels.append((rid, REL_IMAGE, f"media/{member_name}"))
            media_types[info.ext] = info.content_type
            media_parts.append((f"word/media/{member_name}", data, zipfile.ZIP_STORED))
            body_xml.append(_word_picture(rid, pic_count, member_name, alt, cx, cy))
        else:
            raise ValueError(f"Unsupported document block type: {kind!r}")

    if not body_xml:
        body_xml.append("<w:p/>")

    overrides = [
        ("/word/document.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),
        ("/word/styles.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"),
        ("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml"),
    ]
    parts: list[tuple[str, bytes, int]] = [
        ("_rels/.rels", rels_xml([("rId1", REL_OFFICE_DOC, "word/document.xml"), ("rId2", REL_CORE_PROPS, "docProps/core.xml")]), zipfile.ZIP_DEFLATED),
        ("docProps/core.xml", core_props_xml(title), zipfile.ZIP_DEFLATED),
        ("word/styles.xml", _word_styles_xml(), zipfile.ZIP_DEFLATED),
    ]
    if list_abstract_ids:
        doc_rels.append(("rId2", _REL_NUMBERING, "numbering.xml"))
        overrides.append(("/word/numbering.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"))
        parts.append(("word/numbering.xml", _word_numbering_xml(list_abstract_ids), zipfile.ZIP_DEFLATED))

    doc_xml = xml_bytes(
        f'<w:document xmlns:w="{_W_NS}" xmlns:r="{_R_NS}" xmlns:wp="{_WP_NS}" '
        f'xmlns:a="{_A_NS}" xmlns:pic="{_PIC_NS}"><w:body>{"".join(body_xml)}'
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
        'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>'
    )
    parts.insert(0, ("[Content_Types].xml", content_types_xml(media_types, overrides), zipfile.ZIP_DEFLATED))
    parts.append(("word/_rels/document.xml.rels", rels_xml(doc_rels), zipfile.ZIP_DEFLATED))
    parts.append(("word/document.xml", doc_xml, zipfile.ZIP_DEFLATED))
    parts.extend(media_parts)
    return write_ooxml_zip(path, parts, limits=limits)
