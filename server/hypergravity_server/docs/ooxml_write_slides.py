"""Stdlib-only `.pptx` writer for titles, points, tables, raw validated pictures, and notes."""

from __future__ import annotations

import math
import os
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .ooxml_safe import DEFAULT_LIMITS, Limits, PictureInfo
from .ooxml_write_doc import (
    PackageBudget,
    REL_CORE_PROPS,
    REL_IMAGE,
    REL_OFFICE_DOC,
    clean_xml_text,
    content_types_xml,
    core_props_xml,
    fit_picture_emu,
    normalize_table,
    optional_str,
    rels_xml,
    require_str,
    validate_picture_spec,
    write_ooxml_zip,
    xml_attr,
    xml_bytes,
    xml_text,
)

_SLIDE_W, _SLIDE_H = 12_192_000, 6_858_000
_MARGIN_X, _BOTTOM_MARGIN, _GAP = 685_800, 457_200, 274_320
_TITLE_Y, _TITLE_H = 457_200, 822_960
_TOP_NO_TITLE, _TOP_WITH_TITLE = 685_800, 1_463_040
_CONTENT_W = _SLIDE_W - 2 * _MARGIN_X

_P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_SLIDE_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
_REL_SLIDE_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
_REL_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
_REL_NOTES_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster"
_REL_NOTES_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
_REL_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
_REL_PRES_PROPS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps"
_REL_VIEW_PROPS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps"
_REL_TABLE_STYLES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles"
_EMPTY_SP_TREE = (
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
    '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
)
_CLR_MAP = (
    'bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
    'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" '
    'hlink="hlink" folHlink="folHlink"'
)


def _draw_runs(text: str, *, size: int, bold: bool = False, color: str = "111111") -> str:
    b_attr = ' b="1"' if bold else ""
    rpr = f'<a:rPr lang="en-US" sz="{size}"{b_attr}><a:solidFill><a:srgbClr val="{color}"/></a:solidFill></a:rPr>'
    parts: list[str] = []
    for idx, line in enumerate(clean_xml_text(text).split("\n")):
        if idx:
            parts.append(f'<a:br>{rpr}</a:br>')
        if line:
            parts.append(f"<a:r>{rpr}<a:t>{xml_text(line)}</a:t></a:r>")
    return "".join(parts)


def _draw_para(text: str, *, size: int, bold: bool = False, bullet: bool = False, space_after: int = 800, color: str = "111111") -> str:
    if bullet:
        ppr = f'<a:pPr marL="342900" indent="-228600"><a:spcAft><a:spcPts val="{space_after}"/></a:spcAft><a:buChar char="\u2022"/></a:pPr>'
    else:
        ppr = f'<a:pPr><a:spcAft><a:spcPts val="{space_after}"/></a:spcAft></a:pPr>' if space_after else ""
    return f'<a:p>{ppr}{_draw_runs(text, size=size, bold=bold, color=color)}<a:endParaRPr lang="en-US" sz="{size}"/></a:p>'


def _shape(shape_id: int, name: str, x: int, y: int, cx: int, cy: int, paras: str, *, placeholder: str = "") -> str:
    if placeholder:
        c_nv_sp = '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        nv_pr = f"<p:nvPr>{placeholder}</p:nvPr>"
    else:
        c_nv_sp = '<p:cNvSpPr txBox="1"/>'
        nv_pr = "<p:nvPr/>"
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name={xml_attr(name)}/>{c_nv_sp}{nv_pr}</p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>"
    )


def _slide_table(shape_id: int, x: int, y: int, cx: int, cy: int, headers: list[str] | None, rows: list[list[str]], col_count: int) -> str:
    total_rows = len(rows) + (1 if headers is not None else 0)
    row_h = max(1, min(457_200, cy // total_rows))
    tbl_h = row_h * total_rows
    base_w = cx // col_count
    widths = [base_w] * col_count
    widths[-1] += cx - base_w * col_count
    grid = "".join(f'<a:gridCol w="{w}"/>' for w in widths)
    ln = "".join(
        f'<a:{side} w="12700"><a:solidFill><a:srgbClr val="BFBFBF"/></a:solidFill></a:{side}>'
        for side in ("lnL", "lnR", "lnT", "lnB")
    )

    def render_row(cells: list[str], *, is_header: bool) -> str:
        fill = '<a:solidFill><a:srgbClr val="F2F2F2"/></a:solidFill>' if is_header else "<a:noFill/>"
        tcs = "".join(
            "<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>"
            f'{_draw_para(cell, size=1400, bold=is_header, space_after=0)}</a:txBody>'
            f"<a:tcPr>{ln}{fill}</a:tcPr></a:tc>"
            for cell in cells
        )
        return f'<a:tr h="{row_h}">{tcs}</a:tr>'

    tr_xml = ([render_row(headers, is_header=True)] if headers is not None else []) + [
        render_row(row, is_header=False) for row in rows
    ]
    return (
        f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{shape_id}" name="Table {shape_id}"/>'
        '<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/>'
        f'</p:nvGraphicFramePr><p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{tbl_h}"/></p:xfrm>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        f'<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>{grid}</a:tblGrid>{"".join(tr_xml)}</a:tbl>'
        "</a:graphicData></a:graphic></p:graphicFrame>"
    )


def _slide_picture(shape_id: int, rid: str, member_name: str, alt: str, x: int, y: int, cx: int, cy: int) -> str:
    descr = xml_attr(alt)
    return (
        "<p:pic><p:nvPicPr>"
        f'<p:cNvPr id="{shape_id}" name={xml_attr(member_name)} descr={descr}/>'
        '<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:embed={xml_attr(rid)}/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
    )


def _theme_xml() -> bytes:
    clr_entries = (
        ("dk1", '<a:sysClr val="windowText" lastClr="000000"/>'),
        ("lt1", '<a:sysClr val="window" lastClr="FFFFFF"/>'),
        ("dk2", '<a:srgbClr val="1F2937"/>'),
        ("lt2", '<a:srgbClr val="F3F4F6"/>'),
        ("accent1", '<a:srgbClr val="4F46E5"/>'),
        ("accent2", '<a:srgbClr val="0EA5E9"/>'),
        ("accent3", '<a:srgbClr val="10B981"/>'),
        ("accent4", '<a:srgbClr val="F59E0B"/>'),
        ("accent5", '<a:srgbClr val="EF4444"/>'),
        ("accent6", '<a:srgbClr val="6B7280"/>'),
        ("hlink", '<a:srgbClr val="2563EB"/>'),
        ("folHlink", '<a:srgbClr val="7C3AED"/>'),
    )
    clr = "".join(f"<a:{k}>{v}</a:{k}>" for k, v in clr_entries)
    fill_list = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>' * 3
    ln_list = '<a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>' * 3
    fx_list = "<a:effectStyle><a:effectLst/></a:effectStyle>" * 3
    return xml_bytes(
        f'<a:theme xmlns:a="{_A_NS}" name="Default"><a:themeElements>'
        f'<a:clrScheme name="Default">{clr}</a:clrScheme>'
        '<a:fontScheme name="Default">'
        '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
        '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
        "</a:fontScheme>"
        f'<a:fmtScheme name="Default"><a:fillStyleLst>{fill_list}</a:fillStyleLst>'
        f"<a:lnStyleLst>{ln_list}</a:lnStyleLst><a:effectStyleLst>{fx_list}</a:effectStyleLst>"
        f"<a:bgFillStyleLst>{fill_list}</a:bgFillStyleLst></a:fmtScheme>"
        "</a:themeElements></a:theme>"
    )


def _slide_master_xml() -> bytes:
    return xml_bytes(
        f'<p:sldMaster xmlns:a="{_A_NS}" xmlns:r="{_R_NS}" xmlns:p="{_P_NS}">'
        '<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
        f"<p:spTree>{_EMPTY_SP_TREE}</p:spTree></p:cSld>"
        f"<p:clrMap {_CLR_MAP}/>"
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
        '<p:txStyles><p:titleStyle><a:lvl1pPr><a:defRPr sz="2800" b="1"/></a:lvl1pPr></p:titleStyle>'
        '<p:bodyStyle><a:lvl1pPr><a:defRPr sz="1800"/></a:lvl1pPr></p:bodyStyle>'
        '<p:otherStyle><a:defPPr><a:defRPr sz="1400"/></a:defPPr></p:otherStyle></p:txStyles></p:sldMaster>'
    )


def _slide_layout_xml() -> bytes:
    return xml_bytes(
        f'<p:sldLayout xmlns:a="{_A_NS}" xmlns:r="{_R_NS}" xmlns:p="{_P_NS}" type="blank" preserve="1">'
        f'<p:cSld name="Blank"><p:spTree>{_EMPTY_SP_TREE}</p:spTree></p:cSld>'
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
    )


def _notes_master_xml() -> bytes:
    return xml_bytes(
        f'<p:notesMaster xmlns:a="{_A_NS}" xmlns:r="{_R_NS}" xmlns:p="{_P_NS}">'
        f"<p:cSld><p:spTree>{_EMPTY_SP_TREE}</p:spTree></p:cSld>"
        f"<p:clrMap {_CLR_MAP}/>"
        '<p:notesStyle><a:lvl1pPr><a:defRPr sz="1200"/></a:lvl1pPr></p:notesStyle></p:notesMaster>'
    )


def _notes_slide_xml(notes: str, slide_num: int) -> bytes:
    sld_img = (
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="685800" y="685800"/><a:ext cx="5486400" cy="3086100"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:sp>'
    )
    paras = "".join(
        _draw_para(line, size=1200, space_after=0) for line in clean_xml_text(notes).split("\n")
    )
    body = _shape(3, "Notes Placeholder", 685_800, 4_114_800, 5_486_400, 4_114_800, paras, placeholder='<p:ph type="body" idx="1"/>')
    num = _shape(
        4, "Slide Number", 3_886_200, 8_686_800, 2_286_000, 365_760,
        _draw_para(str(slide_num), size=1000, space_after=0),
        placeholder='<p:ph type="sldNum" sz="quarter" idx="10"/>',
    )
    return xml_bytes(
        f'<p:notes xmlns:a="{_A_NS}" xmlns:r="{_R_NS}" xmlns:p="{_P_NS}">'
        f"<p:cSld><p:spTree>{_EMPTY_SP_TREE}{sld_img}{body}{num}</p:spTree></p:cSld>"
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>"
    )


def _place_pictures(
    pics: list[tuple[bytes, PictureInfo, str, float | None, float | None]],
    area: tuple[int, int, int, int],
    *,
    vertical: bool,
) -> list[tuple[int, int, int, int, tuple[bytes, PictureInfo, str]]]:
    if not pics:
        return []
    ax, ay, aw, ah = area
    count = len(pics)
    if count == 1:
        cols, rows = 1, 1
    elif vertical and count <= 2:
        cols, rows = 1, count
    elif not vertical and count <= 3:
        cols, rows = count, 1
    else:
        ratio = aw / max(1, ah)
        cols = min(count, max(2, math.ceil(math.sqrt(count * ratio))))
        rows = math.ceil(count / cols)
    gap_x = min(_GAP, aw // (cols * 4)) if cols > 1 else 0
    gap_y = min(_GAP, ah // (rows * 4)) if rows > 1 else 0
    slot_w = max(1, (aw - gap_x * (cols - 1)) // cols)
    slot_h = max(1, (ah - gap_y * (rows - 1)) // rows)
    placed: list[tuple[int, int, int, int, tuple[bytes, PictureInfo, str]]] = []
    for idx, (data, info, alt, w_in, h_in) in enumerate(pics):
        row, col = divmod(idx, cols)
        cx, cy = fit_picture_emu(data, info, max_width_emu=slot_w, max_height_emu=slot_h, width_inches=w_in, height_inches=h_in)
        sx = ax + col * (slot_w + gap_x) + (slot_w - cx) // 2
        sy = ay + row * (slot_h + gap_y) + (slot_h - cy) // 2
        placed.append((sx, sy, cx, cy, (data, info, alt)))
    return placed


def write_pptx(
    path: str | os.PathLike[str],
    spec: Mapping[str, Any],
    *,
    limits: Limits = DEFAULT_LIMITS,
) -> Path:
    """Writes a `.pptx` deck with titles, points, optional tables, raw pictures, and speaker notes."""
    if not isinstance(spec, Mapping):
        raise ValueError("Presentation spec must be a mapping.")
    title = optional_str(spec.get("title"), "title")
    raw_slides = spec.get("slides", ())
    if not isinstance(raw_slides, (list, tuple)):
        raise ValueError("Presentation slides must be a list.")
    slides_input = list(raw_slides) if raw_slides else [{}]

    overrides = [
        ("/ppt/presentation.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
        ("/ppt/slideMasters/slideMaster1.xml", "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"),
        ("/ppt/slideLayouts/slideLayout1.xml", "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"),
        ("/ppt/theme/theme1.xml", "application/vnd.openxmlformats-officedocument.theme+xml"),
        ("/ppt/presProps.xml", "application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"),
        ("/ppt/viewProps.xml", "application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"),
        ("/ppt/tableStyles.xml", "application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"),
        ("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml"),
    ]
    pres_rels = [
        ("rId1", _REL_SLIDE_MASTER, "slideMasters/slideMaster1.xml"),
        ("rId2", _REL_PRES_PROPS, "presProps.xml"),
        ("rId3", _REL_VIEW_PROPS, "viewProps.xml"),
        ("rId4", _REL_THEME, "theme/theme1.xml"),
        ("rId5", _REL_TABLE_STYLES, "tableStyles.xml"),
    ]
    parts: list[tuple[str, bytes, int]] = [
        ("_rels/.rels", rels_xml([("rId1", REL_OFFICE_DOC, "ppt/presentation.xml"), ("rId2", REL_CORE_PROPS, "docProps/core.xml")]), zipfile.ZIP_DEFLATED),
        ("docProps/core.xml", core_props_xml(title), zipfile.ZIP_DEFLATED),
        ("ppt/presProps.xml", xml_bytes(f'<p:presentationPr xmlns:p="{_P_NS}"/>'), zipfile.ZIP_DEFLATED),
        ("ppt/viewProps.xml", xml_bytes(f'<p:viewPr xmlns:p="{_P_NS}"/>'), zipfile.ZIP_DEFLATED),
        ("ppt/tableStyles.xml", xml_bytes(f'<a:tblStyleLst xmlns:a="{_A_NS}" def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>'), zipfile.ZIP_DEFLATED),
        ("ppt/theme/theme1.xml", _theme_xml(), zipfile.ZIP_DEFLATED),
        ("ppt/slideMasters/slideMaster1.xml", _slide_master_xml(), zipfile.ZIP_DEFLATED),
        ("ppt/slideMasters/_rels/slideMaster1.xml.rels", rels_xml([("rId1", _REL_SLIDE_LAYOUT, "../slideLayouts/slideLayout1.xml"), ("rId2", _REL_THEME, "../theme/theme1.xml")]), zipfile.ZIP_DEFLATED),
        ("ppt/slideLayouts/slideLayout1.xml", _slide_layout_xml(), zipfile.ZIP_DEFLATED),
        ("ppt/slideLayouts/_rels/slideLayout1.xml.rels", rels_xml([("rId1", _REL_SLIDE_MASTER, "../slideMasters/slideMaster1.xml")]), zipfile.ZIP_DEFLATED),
    ]
    media_types: dict[str, str] = {}
    sld_ids: list[str] = []
    pic_count = 0
    notes_count = 0
    next_pres_rid = 6
    budget = PackageBudget(limits, base_entries=13)

    for slide_num, slide in enumerate(slides_input, start=1):
        if not isinstance(slide, Mapping):
            raise ValueError("Each slide must be a mapping.")
        raw_slide_title = optional_str(slide.get("title"), "Slide title")
        slide_title = clean_xml_text(raw_slide_title) if raw_slide_title else ""
        if not slide_title.strip():
            slide_title = ""
        raw_points = slide.get("points", ())
        if not isinstance(raw_points, (list, tuple)):
            raise ValueError("Slide points must be a list.")
        points = [require_str(pt, "Slide point") for pt in raw_points]
        table = normalize_table(slide["table"]) if slide.get("table") is not None else None
        raw_pics = slide.get("pictures", ())
        if not isinstance(raw_pics, (list, tuple)):
            raise ValueError("Slide pictures must be a list.")
        pics: list[tuple[bytes, PictureInfo, str, float | None, float | None]] = []
        for item in raw_pics:
            pic = validate_picture_spec(item, limits)
            budget.add(f"ppt/media/image{pic_count + len(pics) + 1}.{pic[1].ext}", len(pic[0]))
            pics.append(pic)
        notes = clean_xml_text(optional_str(slide.get("notes"), "Slide notes") or "")

        shapes: list[str] = []
        shape_id = 2
        if slide_title:
            shapes.append(_shape(
                shape_id, "Title", _MARGIN_X, _TITLE_Y, _CONTENT_W, _TITLE_H,
                _draw_para(slide_title, size=2800, bold=True, space_after=0),
                placeholder='<p:ph type="title"/>',
            ))
            shape_id += 1

        content_y = _TOP_WITH_TITLE if slide_title else _TOP_NO_TITLE
        content_h = _SLIDE_H - _BOTTOM_MARGIN - content_y
        has_text = bool(points or table)
        if has_text and pics:
            text_w = int(_CONTENT_W * 0.56) - _GAP // 2
            pic_area = (_MARGIN_X + text_w + _GAP, content_y, _CONTENT_W - text_w - _GAP, content_h)
        else:
            text_w = _CONTENT_W
            pic_area = (_MARGIN_X, content_y, _CONTENT_W, content_h)

        if points and table:
            pts_h = int(content_h * 0.42) - _GAP // 2
            tbl_y = content_y + pts_h + _GAP
            tbl_h = content_h - pts_h - _GAP
            shapes.append(_shape(shape_id, "Points", _MARGIN_X, content_y, text_w, pts_h, "".join(_draw_para(pt, size=1800, bullet=True) for pt in points)))
            shape_id += 1
            shapes.append(_slide_table(shape_id, _MARGIN_X, tbl_y, text_w, tbl_h, *table))
            shape_id += 1
        elif points:
            shapes.append(_shape(shape_id, "Points", _MARGIN_X, content_y, text_w, content_h, "".join(_draw_para(pt, size=1800, bullet=True) for pt in points)))
            shape_id += 1
        elif table:
            shapes.append(_slide_table(shape_id, _MARGIN_X, content_y, text_w, content_h, *table))
            shape_id += 1

        slide_rels: list[tuple[str, str, str]] = [("rId1", _REL_SLIDE_LAYOUT, "../slideLayouts/slideLayout1.xml")]
        for x, y, cx, cy, (data, info, alt) in _place_pictures(pics, pic_area, vertical=has_text):
            pic_count += 1
            member_name = f"image{pic_count}.{info.ext}"
            rid = f"rIdImg{pic_count}"
            media_types[info.ext] = info.content_type
            slide_rels.append((rid, REL_IMAGE, f"../media/{member_name}"))
            parts.append((f"ppt/media/{member_name}", data, zipfile.ZIP_STORED))
            shapes.append(_slide_picture(shape_id, rid, member_name, alt, x, y, cx, cy))
            shape_id += 1

        if notes.strip():
            if not notes_count:
                budget.add("ppt/notesMasters/notesMaster1.xml", 0)
                budget.add("ppt/notesMasters/_rels/notesMaster1.xml.rels", 0)
            notes_count += 1
            notes_path = f"ppt/notesSlides/notesSlide{notes_count}.xml"
            notes_rels_path = f"ppt/notesSlides/_rels/notesSlide{notes_count}.xml.rels"
            notes_xml = _notes_slide_xml(notes, slide_num)
            notes_rels_xml = rels_xml([
                ("rId1", _REL_NOTES_MASTER, "../notesMasters/notesMaster1.xml"),
                ("rId2", _REL_SLIDE, f"../slides/slide{slide_num}.xml"),
            ])
            budget.add(notes_path, len(notes_xml))
            budget.add(notes_rels_path, len(notes_rels_xml))
            slide_rels.append(("rIdNotes", _REL_NOTES_SLIDE, f"../notesSlides/notesSlide{notes_count}.xml"))
            overrides.append((f"/{notes_path}", "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"))
            parts.append((notes_path, notes_xml, zipfile.ZIP_DEFLATED))
            parts.append((notes_rels_path, notes_rels_xml, zipfile.ZIP_DEFLATED))

        slide_rid = f"rId{next_pres_rid}"
        next_pres_rid += 1
        pres_rels.append((slide_rid, _REL_SLIDE, f"slides/slide{slide_num}.xml"))
        sld_ids.append(f'<p:sldId id="{255 + slide_num}" r:id="{slide_rid}"/>')
        slide_path = f"ppt/slides/slide{slide_num}.xml"
        slide_rels_path = f"ppt/slides/_rels/slide{slide_num}.xml.rels"
        slide_xml = xml_bytes(f'<p:sld xmlns:a="{_A_NS}" xmlns:r="{_R_NS}" xmlns:p="{_P_NS}"><p:cSld><p:spTree>{_EMPTY_SP_TREE}{"".join(shapes)}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')
        slide_rels_xml = rels_xml(slide_rels)
        budget.add(slide_path, len(slide_xml))
        budget.add(slide_rels_path, len(slide_rels_xml))
        overrides.append((f"/{slide_path}", "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"))
        parts.append((slide_path, slide_xml, zipfile.ZIP_DEFLATED))
        parts.append((slide_rels_path, slide_rels_xml, zipfile.ZIP_DEFLATED))

    notes_master_lst = ""
    if notes_count:
        nm_rid = f"rId{next_pres_rid}"
        pres_rels.append((nm_rid, _REL_NOTES_MASTER, "notesMasters/notesMaster1.xml"))
        notes_master_lst = f'<p:notesMasterIdLst><p:notesMasterId r:id="{nm_rid}"/></p:notesMasterIdLst>'
        overrides.append(("/ppt/notesMasters/notesMaster1.xml", "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"))
        parts.append(("ppt/notesMasters/notesMaster1.xml", _notes_master_xml(), zipfile.ZIP_DEFLATED))
        parts.append(("ppt/notesMasters/_rels/notesMaster1.xml.rels", rels_xml([("rId1", _REL_THEME, "../theme/theme1.xml")]), zipfile.ZIP_DEFLATED))

    pres_xml = xml_bytes(
        f'<p:presentation xmlns:a="{_A_NS}" xmlns:r="{_R_NS}" xmlns:p="{_P_NS}">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f'{notes_master_lst}<p:sldIdLst>{"".join(sld_ids)}</p:sldIdLst>'
        f'<p:sldSz cx="{_SLIDE_W}" cy="{_SLIDE_H}"/><p:notesSz cx="6858000" cy="9144000"/>'
        "<p:defaultTextStyle><a:defPPr/></p:defaultTextStyle></p:presentation>"
    )
    parts.insert(0, ("[Content_Types].xml", content_types_xml(media_types, overrides), zipfile.ZIP_DEFLATED))
    parts.append(("ppt/_rels/presentation.xml.rels", rels_xml(pres_rels), zipfile.ZIP_DEFLATED))
    parts.append(("ppt/presentation.xml", pres_xml, zipfile.ZIP_DEFLATED))
    return write_ooxml_zip(path, parts, limits=limits)
