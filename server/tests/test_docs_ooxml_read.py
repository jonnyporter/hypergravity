"""Tests for safe ZIP/XML guards and OOXML/OpenDocument reading."""

from __future__ import annotations

import io
import stat
import struct
import tracemalloc
import zipfile
from pathlib import Path

import pytest

from hypergravity_server.docs.ooxml_read import (
    detect_format,
    iter_sheet_rows,
    list_sheets,
    read_document,
    read_table_page,
)
from hypergravity_server.docs.ooxml_safe import (
    Limits,
    OOXMLSafeError,
    _GuardedStream,
    check_xml_bytes,
    open_safe_zip,
    parse_xml_bytes,
    validate_picture,
)

_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
_WORKSHEET_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
_SLIDE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
_NOTES_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
_REL_ATTR_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _write_zip(path: Path, files: dict[str, bytes | str], *, compression: int = zipfile.ZIP_DEFLATED) -> Path:
    with zipfile.ZipFile(path, "w", compression=compression) as zf:
        for name, data in files.items():
            zf.writestr(name, data.encode("utf-8") if isinstance(data, str) else data)
    return path


def _make_docx(path: Path) -> Path:
    rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_OFFICE_DOC_REL}" Target="word/document.xml"/></Relationships>'
    doc = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:r><w:t>First page</w:t></w:r><w:del><w:r><w:delText>Deleted</w:delText></w:r></w:del>'
        '<w:r><w:instrText>PAGE</w:instrText></w:r><w:r><w:tab/><w:t>done</w:t></w:r></w:p>'
        '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Item</w:t></w:r></w:p></w:tc>'
        '<w:tc><w:p><w:r><w:t>Price</w:t></w:r></w:p></w:tc></w:tr>'
        '<w:tr><w:tc><w:p><w:r><w:t>Plan</w:t></w:r></w:p></w:tc>'
        '<w:tc><w:p><w:r><w:t>$120</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        '<w:p><w:r><w:t>Before</w:t></w:r><w:r><w:br w:type="page"/></w:r><w:r><w:t>Second page</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:pageBreakBefore/></w:pPr><w:r><w:t>Third page</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:sectPr><w:type w:val="nextPage"/></w:sectPr></w:pPr><w:r><w:t>End third</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>Fourth page</w:t></w:r></w:p>'
        '<w:sectPr><w:type w:val="nextPage"/></w:sectPr>'
        '</w:body></w:document>'
    )
    return _write_zip(path, {"_rels/.rels": rels, "word/document.xml": doc})


def _make_pptx(path: Path) -> Path:
    root_rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_OFFICE_DOC_REL}" Target="ppt/presentation.xml"/></Relationships>'
    pres = (
        f'<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="{_REL_ATTR_NS}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/><p:sldId id="257" r:id="rId2"/></p:sldIdLst>'
        '</p:presentation>'
    )
    pres_rels = (
        f'<Relationships xmlns="{_RELS_NS}">'
        f'<Relationship Id="rId1" Type="{_SLIDE_REL}" Target="slides/slide1.xml"/>'
        f'<Relationship Id="rId2" Type="{_SLIDE_REL}" Target="slides/slide2.xml"/>'
        '</Relationships>'
    )
    slide1 = (
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<p:cSld><p:spTree>'
        '<p:sp><p:nvSpPr><p:nvPr><p:ph type="ctrTitle"/></p:nvPr></p:nvSpPr>'
        '<p:txBody><a:p><a:r><a:t>Q3 Review</a:t></a:r></a:p></p:txBody></p:sp>'
        '<p:grpSp><p:sp><p:txBody><a:p><a:r><a:t>Grouped point</a:t></a:r></a:p></p:txBody></p:sp></p:grpSp>'
        '<p:graphicFrame><a:tbl>'
        '<a:tr><a:tc><a:txBody><a:p><a:r><a:t>Q</a:t></a:r></a:p></a:txBody></a:tc>'
        '<a:tc><a:txBody><a:p><a:r><a:t>Rev</a:t></a:r></a:p></a:txBody></a:tc></a:tr>'
        '<a:tr><a:tc><a:txBody><a:p><a:r><a:t>Q3</a:t></a:r></a:p></a:txBody></a:tc>'
        '<a:tc><a:txBody><a:p><a:r><a:t>1.4M</a:t></a:r></a:p></a:txBody></a:tc></a:tr>'
        '</a:tbl></p:graphicFrame>'
        '</p:spTree></p:cSld></p:sld>'
    )
    slide1_rels = (
        f'<Relationships xmlns="{_RELS_NS}">'
        f'<Relationship Id="rId1" Type="{_NOTES_REL}" Target="../notesSlides/notesSlide1.xml"/>'
        '</Relationships>'
    )
    notes1 = (
        '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<p:cSld><p:spTree>'
        '<p:sp><p:nvSpPr><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
        '<p:txBody><a:p><a:r><a:t>Mention growth target</a:t></a:r></a:p></p:txBody></p:sp>'
        '<p:sp><p:nvSpPr><p:nvPr><p:ph type="sldNum"/></p:nvPr></p:nvSpPr>'
        '<p:txBody><a:p><a:r><a:t>1</a:t></a:r></a:p></p:txBody></p:sp>'
        '</p:spTree></p:cSld></p:notes>'
    )
    slide2 = (
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<p:cSld><p:spTree>'
        '<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        '<p:txBody><a:p><a:r><a:t>Next Steps</a:t></a:r></a:p></p:txBody></p:sp>'
        '</p:spTree></p:cSld></p:sld>'
    )
    return _write_zip(
        path,
        {
            "_rels/.rels": root_rels,
            "ppt/presentation.xml": pres,
            "ppt/_rels/presentation.xml.rels": pres_rels,
            "ppt/slides/slide1.xml": slide1,
            "ppt/slides/_rels/slide1.xml.rels": slide1_rels,
            "ppt/notesSlides/notesSlide1.xml": notes1,
            "ppt/slides/slide2.xml": slide2,
        },
    )


def _make_xlsx(path: Path) -> Path:
    root_rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_OFFICE_DOC_REL}" Target="xl/workbook.xml"/></Relationships>'
    wb = (
        f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{_REL_ATTR_NS}">'
        '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/>'
        '<sheet name="Prices" sheetId="2" r:id="rId2"/></sheets></workbook>'
    )
    wb_rels = (
        f'<Relationships xmlns="{_RELS_NS}">'
        f'<Relationship Id="rId1" Type="{_WORKSHEET_REL}" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{_WORKSHEET_REL}" Target="worksheets/sheet2.xml"/>'
        '</Relationships>'
    )
    shared = (
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<si><r><t xml:space="preserve">Hello </t></r><r><t>world</t></r><rPh><t>skip</t></rPh></si>'
        '<si><t>A-104</t></si>'
        '</sst>'
    )
    sheet1 = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Name</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>Flag</t></is></c>'
        '<c r="C1" t="inlineStr"><is><t>Note</t></is></c></row>'
        '<row r="2"><c r="A2" t="s"><v>0</v></c><c r="B2" t="b"><v>1</v></c>'
        '<c r="C2"><f>1+2</f></c></row>'
        '<row r="3"><c r="A3" t="inlineStr"><is><t>' + "x" * 25 + '</t></is></c>'
        '<c r="C3" t="e"><v>#DIV/0!</v></c></row>'
        '</sheetData></worksheet>'
    )
    sheet2 = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>SKU</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>Price</t></is></c></row>'
        '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2"><v>145.00</v></c></row>'
        '</sheetData></worksheet>'
    )
    return _write_zip(
        path,
        {
            "_rels/.rels": root_rels,
            "xl/workbook.xml": wb,
            "xl/_rels/workbook.xml.rels": wb_rels,
            "xl/sharedStrings.xml": shared,
            "xl/worksheets/sheet1.xml": sheet1,
            "xl/worksheets/sheet2.xml": sheet2,
        },
    )


def test_zip_limits_ratio_entries_and_lying_header(tmp_path: Path) -> None:
    bomb = _write_zip(tmp_path / "bomb.xlsx", {"a.xml": b"A" * 200_000})
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(bomb)
    assert exc.value.reason == "ratio"

    empty_ratio = _write_zip(tmp_path / "ok.zip", {"a.xml": b"hello world " * 100})
    with open_safe_zip(empty_ratio) as archive:
        assert archive.read_bytes("a.xml").startswith(b"hello world ")

    many = _write_zip(tmp_path / "many.zip", {f"f{i}.xml": "<x/>" for i in range(6)})
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(many, limits=Limits(max_entries=5))
    assert exc.value.reason == "entries"

    total = _write_zip(tmp_path / "total.zip", {"a.xml": "1" * 600, "b.xml": "2" * 600}, compression=zipfile.ZIP_STORED)
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(total, limits=Limits(max_total_bytes=1_000))
    assert exc.value.reason == "size"

    member = _write_zip(tmp_path / "member.zip", {"a.xml": "1" * 600}, compression=zipfile.ZIP_STORED)
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(member, limits=Limits(max_member_bytes=500))
    assert exc.value.reason == "size"

    # Central directory lies about file_size; reading the archive rejects it.
    payload = bytes((i * 73 ^ (i >> 3)) & 0xFF for i in range(4_000))
    raw_buf = io.BytesIO()
    with zipfile.ZipFile(raw_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.bin", payload)
    raw = bytearray(raw_buf.getvalue())
    cd = raw.rindex(b"PK\x01\x02")
    raw[cd + 24 : cd + 28] = struct.pack("<I", 10)
    with open_safe_zip(io.BytesIO(raw), limits=Limits(max_member_bytes=1_000)) as archive:
        with pytest.raises(OOXMLSafeError) as exc:
            archive.read_bytes("a.bin")
        assert exc.value.reason in ("size", "corrupt")

    # _GuardedStream stops on actual byte count and zero compress_size even if ZipExtFile does not.
    with open_safe_zip(empty_ratio) as archive:
        lie = zipfile.ZipInfo("lie.bin")
        lie.file_size = 10
        lie.compress_size = 2_000
        with pytest.raises(OOXMLSafeError) as exc:
            _GuardedStream(io.BytesIO(b"x" * 2_000), lie, archive, max_bytes=1_000).read(-1)
        assert exc.value.reason == "size"

        zero = zipfile.ZipInfo("zero.bin")
        zero.file_size = 0
        zero.compress_size = 0
        with pytest.raises(OOXMLSafeError) as exc:
            _GuardedStream(io.BytesIO(b"x"), zero, archive, max_bytes=1_000).read(-1)
        assert exc.value.reason == "ratio"


def test_zip_rejects_paths_symlinks_duplicates_and_encryption(tmp_path: Path) -> None:
    for bad_name in ("../evil.xml", "/abs.xml", "dir\\evil.xml", "./x.xml"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            named = zipfile.ZipInfo(bad_name)
            # Python writes "/" for every backslash on Windows. Others do not.
            named.filename = bad_name
            zf.writestr(named, b"<x/>")
        with pytest.raises(OOXMLSafeError) as exc:
            open_safe_zip(io.BytesIO(buf.getvalue()))
        assert exc.value.reason == "path"

    sym_buf = io.BytesIO()
    with zipfile.ZipFile(sym_buf, "w") as zf:
        info = zipfile.ZipInfo("link.xml")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, b"target.xml")
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(io.BytesIO(sym_buf.getvalue()))
    assert exc.value.reason == "symlink"

    dup_buf = io.BytesIO()
    with zipfile.ZipFile(dup_buf, "w") as zf:
        zf.writestr("word/document.xml", b"<a/>")
        zf.writestr("WORD/document.xml", b"<b/>")
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(io.BytesIO(dup_buf.getvalue()))
    assert exc.value.reason == "duplicate"

    enc_buf = io.BytesIO()
    with zipfile.ZipFile(enc_buf, "w") as zf:
        zf.writestr("a.xml", b"<a/>")
    enc_raw = bytearray(enc_buf.getvalue())
    lfh = enc_raw.index(b"PK\x03\x04")
    cd = enc_raw.rindex(b"PK\x01\x02")
    enc_raw[lfh + 6 : lfh + 8] = struct.pack("<H", 0x1)
    enc_raw[cd + 8 : cd + 10] = struct.pack("<H", 0x1)
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(io.BytesIO(enc_raw))
    assert exc.value.reason == "encrypted"

    # Symlink file path on disk is not followed.
    target = _make_docx(tmp_path / "real.docx")
    link = tmp_path / "alias.docx"
    link.symlink_to(target)
    with pytest.raises(OSError):
        open_safe_zip(link)


def test_xml_guards_reject_dtd_entity_depth_and_encoding() -> None:
    samples = [
        (b'<!DOCTYPE root SYSTEM "http://evil"><root/>', "dtd"),
        (b"<!doctype root><root/>", "dtd"),
        (b"\xff\xfe" + '<!DOCTYPE root><root/>'.encode("utf-16-le"), "dtd"),
        (b"\xfe\xff" + '<!DOCTYPE root><root/>'.encode("utf-16-be"), "dtd"),
        ('<!DOCTYPE root><root/>'.encode("utf-16-le"), "dtd"),
        (b'<?xml version="1.0"?><!ENTITY x "boom"><root/>', "entity"),
        (b'<?xml version="1.0" encoding="utf-7"?><root/>', "encoding"),
    ]
    for data, expected in samples:
        with pytest.raises(OOXMLSafeError) as exc:
            check_xml_bytes(data)
        assert exc.value.reason == expected

    # Attribute named encoding inside body is not mistaken for an XML prolog declaration.
    elem = parse_xml_bytes(b'<root encoding="custom">ok</root>')
    assert elem.text == "ok"

    deep = (b"<a>" * 10) + b"x" + (b"</a>" * 10)
    with pytest.raises(OOXMLSafeError) as exc:
        parse_xml_bytes(deep, limits=Limits(max_xml_depth=5))
    assert exc.value.reason == "depth"


def test_streamed_entity_and_depth_rejected_in_xlsx(tmp_path: Path) -> None:
    # Put <!ENTITY across a 16 KB chunk boundary.
    head = "<worksheet><sheetData><row><!--"
    pad = "a" * (16 * 1024 - len(head) - 3)
    evil_sheet = f'{head}{pad}<!ENTITY x "1">--></row></sheetData></worksheet>'
    wb = '<workbook><sheets><sheet name="S1" r:id="rId1" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/></sheets></workbook>'
    wb_rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_WORKSHEET_REL}" Target="worksheets/sheet1.xml"/></Relationships>'
    path = _write_zip(
        tmp_path / "entity.xlsx",
        {"xl/workbook.xml": wb, "xl/_rels/workbook.xml.rels": wb_rels, "xl/worksheets/sheet1.xml": evil_sheet},
        compression=zipfile.ZIP_STORED,
    )
    with pytest.raises(OOXMLSafeError) as exc:
        read_table_page(path)
    assert exc.value.reason == "entity"

    deep_sheet = "<worksheet>" + "<a>" * 20 + "</a>" * 20 + "</worksheet>"
    deep_path = _write_zip(
        tmp_path / "deep.xlsx",
        {"xl/workbook.xml": wb, "xl/_rels/workbook.xml.rels": wb_rels, "xl/worksheets/sheet1.xml": deep_sheet},
    )
    with pytest.raises(OOXMLSafeError) as exc:
        read_table_page(deep_path, limits=Limits(max_xml_depth=8))
    assert exc.value.reason == "depth"


def test_external_relationships_and_odf_href_rejected(tmp_path: Path) -> None:
    cases = [
        (f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="r1" Type="x" Target="http://evil/a" TargetMode="External"/></Relationships>', "external_ref"),
        (f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="r1" Type="x" Target="https://evil/a"/></Relationships>', "external_ref"),
        (f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="r1" Type="x" Target="file:///etc/passwd"/></Relationships>', "external_ref"),
        (f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="r1" Type="x" Target="../../../etc/passwd"/></Relationships>', "path"),
    ]
    for i, (rels, reason) in enumerate(cases):
        path = _write_zip(tmp_path / f"rel{i}.docx", {"word/_rels/document.xml.rels": rels})
        with pytest.raises(OOXMLSafeError) as exc:
            open_safe_zip(path)
        assert exc.value.reason == reason

    odt = _write_zip(
        tmp_path / "ext.odt",
        {
            "mimetype": "application/vnd.oasis.opendocument.text",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
                'xmlns:xlink="http://www.w3.org/1999/xlink">'
                '<office:body><office:text><draw:image xlink:href="http://evil/pixel.png"/></office:text></office:body>'
                '</office:document-content>'
            ),
        },
    )
    with pytest.raises(OOXMLSafeError) as exc:
        read_document(odt)
    assert exc.value.reason == "external_ref"


def test_validate_picture_magic_bytes_and_size() -> None:
    assert validate_picture(b"\x89PNG\r\n\x1a\nxxxx").ext == "png"
    assert validate_picture(b"\xff\xd8\xff\xe0xxxx").content_type == "image/jpeg"
    assert validate_picture(b"GIF89axxxx").ext == "gif"
    assert validate_picture(b"RIFF1234WEBPxxxx").ext == "webp"
    assert validate_picture(b"BMxxxx").ext == "bmp"
    for bad in (b"", b"<svg></svg>", b"not an image"):
        with pytest.raises(OOXMLSafeError) as exc:
            validate_picture(bad)
        assert exc.value.reason == "picture"
    with pytest.raises(OOXMLSafeError) as exc:
        validate_picture(b"\x89PNG\r\n\x1a\n" + b"0" * 20, max_bytes=16)
    assert exc.value.reason == "picture"


def test_read_docx_pages_and_tables(tmp_path: Path) -> None:
    doc = read_document(_make_docx(tmp_path / "sample.docx"))
    assert (doc.format, doc.unit_kind, len(doc.units)) == ("docx", "page", 4)
    assert doc.units[0].text == "First page\tdone\nBefore"
    assert doc.units[0].tables == ((("Item", "Price"), ("Plan", "$120")),)
    assert doc.units[1].text == "Second page"
    assert doc.units[2].text == "Third page\nEnd third"
    assert doc.units[3].text == "Fourth page"


def test_read_pptx_slides_tables_and_notes(tmp_path: Path) -> None:
    doc = read_document(_make_pptx(tmp_path / "deck.pptx"))
    assert (doc.format, doc.unit_kind, len(doc.units)) == ("pptx", "slide", 2)
    assert doc.units[0].name == "Q3 Review"
    assert doc.units[0].text == "Q3 Review\nGrouped point"
    assert doc.units[0].tables == ((("Q", "Rev"), ("Q3", "1.4M")),)
    assert doc.units[0].notes == "Mention growth target"
    assert doc.units[1].name == "Next Steps"
    assert doc.units[1].notes == ""


def test_read_xlsx_sheets_types_truncation_and_summary(tmp_path: Path) -> None:
    path = _make_xlsx(tmp_path / "book.xlsx")
    assert list_sheets(path) == ["Sheet1", "Prices"]
    page = read_table_page(path, sheet="Sheet1", offset=0, limit=10, max_cell_chars=10)
    assert page.sheet == "Sheet1"
    assert page.sheets == ("Sheet1", "Prices")
    assert page.headers == ["Name", "Flag", "Note"]
    assert page.rows == [
        ["Hello worl", "TRUE", "=1+2"],
        ["xxxxxxxxxx", "", "#DIV/0!"],
    ]
    assert (page.total_rows, page.total_cols, page.is_complete, page.truncated_cells) == (2, 3, True, 2)

    prices = read_table_page(path, sheet="Prices")
    assert prices.headers == ["SKU", "Price"]
    assert prices.rows == [["A-104", "145.00"]]

    doc = read_document(path)
    assert (doc.format, doc.unit_kind) == ("xlsx", "sheet")
    assert [u.name for u in doc.units] == ["Sheet1", "Prices"]
    assert doc.units[1].tables == ((("SKU", "Price"), ("A-104", "145.00")),)


def test_read_odf_odt_ods_odp_and_detect_format(tmp_path: Path) -> None:
    odt = _write_zip(
        tmp_path / "notes.odt",
        {
            "mimetype": "application/vnd.oasis.opendocument.text",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
                'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0">'
                '<office:automatic-styles><style:style style:name="PBreak" style:family="paragraph">'
                '<style:paragraph-properties fo:break-before="page"/></style:style></office:automatic-styles>'
                '<office:body><office:text>'
                '<text:h>Intro<text:s text:c="2"/>here</text:h>'
                '<text:list><text:list-item><text:p>Bullet</text:p></text:list-item></text:list>'
                '<table:table><table:table-row><table:table-cell><text:p>A</text:p></table:table-cell>'
                '<table:table-cell><text:p>B</text:p></table:table-cell></table:table-row></table:table>'
                '<text:p text:style-name="PBreak">Page<text:tab/>two</text:p>'
                '</office:text></office:body></office:document-content>'
            ),
        },
    )
    odt_doc = read_document(odt)
    assert (odt_doc.format, odt_doc.unit_kind, len(odt_doc.units)) == ("odt", "page", 2)
    assert odt_doc.units[0].text == "Intro  here\nBullet"
    assert odt_doc.units[0].tables == ((("A", "B"),),)
    assert odt_doc.units[1].text == "Page\ttwo"

    ods = _write_zip(
        tmp_path / "sheet.zip",
        {
            "mimetype": "application/vnd.oasis.opendocument.spreadsheet",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                '<office:body><office:spreadsheet>'
                '<table:table table:name="Main">'
                '<table:table-row><table:table-cell><text:p>Item</text:p></table:table-cell>'
                '<table:table-cell><text:p>Qty</text:p></table:table-cell></table:table-row>'
                '<table:table-row><table:table-cell><text:p>Pen</text:p></table:table-cell>'
                '<table:table-cell office:value-type="float" office:value="7"/></table:table-row>'
                '<table:table-row table:number-rows-repeated="50"><table:table-cell/></table:table-row>'
                '</table:table></office:spreadsheet></office:body></office:document-content>'
            ),
        },
    )
    assert detect_format(ods) == "ods"
    assert list_sheets(ods) == ["Main"]
    ods_page = read_table_page(ods)
    assert ods_page.headers == ["Item", "Qty"]
    assert ods_page.rows == [["Pen", "7"]]
    assert ods_page.total_rows == 1
    assert list(iter_sheet_rows(ods)) == [["Item", "Qty"], ["Pen", "7"]]

    odp = _write_zip(
        tmp_path / "talk.odp",
        {
            "mimetype": "application/vnd.oasis.opendocument.presentation",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
                'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0">'
                '<office:body><office:presentation><draw:page>'
                '<draw:frame presentation:class="title"><draw:text-box><text:p>Opening</text:p></draw:text-box></draw:frame>'
                '<draw:frame><table:table><table:table-row><table:table-cell><text:p>X</text:p></table:table-cell></table:table-row></table:table></draw:frame>'
                '<presentation:notes>'
                '<draw:frame presentation:class="notes"><draw:text-box><text:p>Speak slowly</text:p></draw:text-box></draw:frame>'
                '<draw:frame presentation:class="page"><draw:text-box><text:p>1</text:p></draw:text-box></draw:frame>'
                '</presentation:notes>'
                '</draw:page></office:presentation></office:body></office:document-content>'
            ),
        },
    )
    odp_doc = read_document(odp)
    assert (odp_doc.format, odp_doc.unit_kind, len(odp_doc.units)) == ("odp", "slide", 1)
    assert odp_doc.units[0].name == "Opening"
    assert odp_doc.units[0].tables == ((("X",),),)
    assert odp_doc.units[0].notes == "Speak slowly"


def test_stream_200k_row_xlsx(tmp_path: Path) -> None:
    path = tmp_path / "huge.xlsx"
    root_rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_OFFICE_DOC_REL}" Target="xl/workbook.xml"/></Relationships>'
    wb = (
        f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{_REL_ATTR_NS}">'
        '<sheets><sheet name="Prices" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wb_rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_WORKSHEET_REL}" Target="worksheets/sheet1.xml"/></Relationships>'
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", wb)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        with zf.open("xl/worksheets/sheet1.xml", "w") as out:
            out.write(
                b'<?xml version="1.0" encoding="UTF-8"?>'
                b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                b'<row r="1"><c r="A1" t="inlineStr"><is><t>Row</t></is></c>'
                b'<c r="B1" t="inlineStr"><is><t>SKU</t></is></c>'
                b'<c r="C1" t="inlineStr"><is><t>Price</t></is></c></row>'
            )
            batch: list[str] = []
            for i in range(1, 200_001):
                r = i + 1
                batch.append(
                    f'<row r="{r}"><c r="A{r}"><v>{i}</v></c>'
                    f'<c r="B{r}" t="inlineStr"><is><t>SKU-{i % 997:03d}</t></is></c>'
                    f'<c r="C{r}"><v>{i % 500}.50</v></c></row>'
                )
                if len(batch) == 1_000:
                    out.write("".join(batch).encode("utf-8"))
                    batch.clear()
            if batch:
                out.write("".join(batch).encode("utf-8"))
            out.write(b"</sheetData></worksheet>")

    tracemalloc.start()
    try:
        page = read_table_page(path, sheet="Prices", offset=199_990, limit=5)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert page.headers == ["Row", "SKU", "Price"]
    assert page.total_rows == 200_000
    assert page.total_cols == 3
    assert page.offset == 199_990
    assert page.is_complete is True
    assert page.rows[0] == ["199991", f"SKU-{199_991 % 997:03d}", f"{199_991 % 500}.50"]
    assert page.rows[4] == ["199995", f"SKU-{199_995 % 997:03d}", f"{199_995 % 500}.50"]
    assert peak < 10 * 1024 * 1024


def test_forged_compress_size_and_overlap_rejected() -> None:
    payload = b"\x00" * 1_500_000
    raw_buf = io.BytesIO()
    with zipfile.ZipFile(raw_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.bin", payload)
    raw = bytearray(raw_buf.getvalue())
    cd_pos = raw.rindex(b"PK\x01\x02")
    eocd_pos = raw.rindex(b"PK\x05\x06")
    pad = b"\x00" * 20_000
    forged = raw[:cd_pos] + pad + raw[cd_pos:]
    new_cd = cd_pos + len(pad)
    new_eocd = eocd_pos + len(pad)
    orig_csize = struct.unpack_from("<I", forged, new_cd + 20)[0]
    forged[new_cd + 20 : new_cd + 24] = struct.pack("<I", orig_csize + len(pad))
    forged[new_eocd + 16 : new_eocd + 20] = struct.pack("<I", new_cd)
    with open_safe_zip(io.BytesIO(forged)) as archive:
        with pytest.raises(OOXMLSafeError) as exc:
            archive.read_bytes("bomb.bin")
        assert exc.value.reason == "ratio"

    ov_buf = io.BytesIO()
    with zipfile.ZipFile(ov_buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("a.xml", b"<a/>")
        zf.writestr("b.xml", b"<b/>")
    ov = bytearray(ov_buf.getvalue())
    cd2 = ov.rindex(b"PK\x01\x02")
    ov[cd2 + 42 : cd2 + 46] = struct.pack("<I", 0)
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(io.BytesIO(ov))
    assert exc.value.reason == "corrupt"


def test_odf_row_groups_nested_tables_and_row_limits(tmp_path: Path) -> None:
    ods = _write_zip(
        tmp_path / "grouped.ods",
        {
            "mimetype": "application/vnd.oasis.opendocument.spreadsheet",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                '<office:body><office:spreadsheet>'
                '<table:table table:name="Grouped">'
                '<table:table-header-rows>'
                '<table:table-row><table:table-cell><text:p>Col</text:p></table:table-cell></table:table-row>'
                '</table:table-header-rows>'
                '<table:table-rows><table:table-row-group>'
                '<table:table-row><table:table-cell><text:p>Outer</text:p>'
                '<table:table><table:table-row><table:table-cell><text:p>Inner</text:p></table:table-cell></table:table-row></table:table>'
                '</table:table-cell></table:table-row>'
                '<table:table-row table:number-rows-repeated="1000">'
                '<table:table-cell><text:p>Rep</text:p></table:table-cell></table:table-row>'
                '</table:table-row-group></table:table-rows>'
                '</table:table></office:spreadsheet></office:body></office:document-content>'
            ),
        },
    )
    assert list_sheets(ods) == ["Grouped"]
    page = read_table_page(ods, offset=0, limit=3)
    assert page.headers == ["Col"]
    assert page.rows == [["Outer"], ["Rep"], ["Rep"]]
    assert page.total_rows == 1_001
    streamed = list(iter_sheet_rows(ods))
    assert streamed[:3] == [["Col"], ["Outer"], ["Rep"]]
    assert len(streamed) == 1_002

    odt = _write_zip(
        tmp_path / "grouped.odt",
        {
            "mimetype": "application/vnd.oasis.opendocument.text",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                '<office:body><office:text><table:table>'
                '<table:table-header-rows><table:table-row><table:table-cell><text:p>H</text:p></table:table-cell></table:table-row></table:table-header-rows>'
                '<table:table-row-group><table:table-row><table:table-cell><text:p>V</text:p></table:table-cell></table:table-row></table:table-row-group>'
                '</table:table></office:text></office:body></office:document-content>'
            ),
        },
    )
    assert read_document(odt).units[0].tables == ((("H",), ("V",)),)

    bomb_odt = _write_zip(
        tmp_path / "manyrows.odt",
        {
            "mimetype": "application/vnd.oasis.opendocument.text",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                '<office:body><office:text><table:table>'
                + '<table:table-row table:number-rows-repeated="30"><table:table-cell><text:p>R</text:p></table:table-cell></table:table-row>' * 3
                + '</table:table></office:text></office:body></office:document-content>'
            ),
        },
    )
    with pytest.raises(OOXMLSafeError) as exc:
        read_document(bomb_odt, limits=Limits(max_rows=50))
    assert exc.value.reason == "size"


def test_xlsx_gap_and_skipped_empty_cell_consistency(tmp_path: Path) -> None:
    root_rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_OFFICE_DOC_REL}" Target="xl/workbook.xml"/></Relationships>'
    wb = (
        f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{_REL_ATTR_NS}">'
        '<sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wb_rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_WORKSHEET_REL}" Target="worksheets/sheet1.xml"/></Relationships>'
    gap_sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>H</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>x</t></is></c></row>'
        '<row r="3"/>'
        '<row r="4"><c r="A4" t="inlineStr"><is><t>y</t></is></c></row>'
        '</sheetData></worksheet>'
    )
    gap_path = _write_zip(
        tmp_path / "gap.xlsx",
        {"_rels/.rels": root_rels, "xl/workbook.xml": wb, "xl/_rels/workbook.xml.rels": wb_rels, "xl/worksheets/sheet1.xml": gap_sheet},
    )
    p1 = read_table_page(gap_path, offset=0, limit=2)
    assert (p1.rows, p1.total_rows) == ([["x"], [""]], 3)
    p2 = read_table_page(gap_path, offset=1, limit=1)
    assert (p2.rows, p2.total_rows) == ([[""]], 3)

    shared = '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t/></si></sst>'
    pretty_sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>H</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>x</t></is></c></row>'
        '<row r="3">\n  <c r="E3">\n    <v></v>\n  </c>\n'
        '  <c r="F3" t="s"><v>0</v></c>\n'
        '  <c r="G3" t="s"><v>99</v></c>\n'
        '  <c r="H3" t="b"><v>2</v></c>\n'
        '  <c r="I3" t="inlineStr"><is><rPh><t>skip</t></rPh></is></c>\n'
        '  <c r="J3"><is><t>ignored</t></is></c>\n'
        '</row></sheetData></worksheet>'
    )
    pretty_path = _write_zip(
        tmp_path / "pretty.xlsx",
        {
            "_rels/.rels": root_rels,
            "xl/workbook.xml": wb,
            "xl/_rels/workbook.xml.rels": wb_rels,
            "xl/sharedStrings.xml": shared,
            "xl/worksheets/sheet1.xml": pretty_sheet,
        },
    )
    for offset, limit in ((0, 10), (0, 1), (10, 10)):
        page = read_table_page(pretty_path, offset=offset, limit=limit)
        assert (page.total_rows, page.total_cols) == (1, 1)


def test_extra_external_ref_prolog_and_rels_budget(tmp_path: Path) -> None:
    encoded_rel = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="r1" Type="x" Target="%20http://evil/a"/></Relationships>'
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(_write_zip(tmp_path / "encrel.docx", {"word/_rels/document.xml.rels": encoded_rel}))
    assert exc.value.reason == "external_ref"

    manifest = (
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">'
        '<manifest:file-entry manifest:full-path="http://evil/x.png" manifest:media-type="image/png"/>'
        '</manifest:manifest>'
    )
    with pytest.raises(OOXMLSafeError) as exc:
        open_safe_zip(_write_zip(tmp_path / "man.odt", {"META-INF/manifest.xml": manifest}))
    assert exc.value.reason == "external_ref"

    odt_styles = _write_zip(
        tmp_path / "styles.odt",
        {
            "mimetype": "application/vnd.oasis.opendocument.text",
            "styles.xml": (
                '<office:document-styles xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
                'xmlns:xlink="http://www.w3.org/1999/xlink">'
                '<draw:image xlink:href="http://evil/pixel.png"/></office:document-styles>'
            ),
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0">'
                '<office:body><office:text/></office:body></office:document-content>'
            ),
        },
    )
    with pytest.raises(OOXMLSafeError) as exc:
        read_document(odt_styles)
    assert exc.value.reason == "external_ref"

    ods_sheet2 = _write_zip(
        tmp_path / "s2.ods",
        {
            "mimetype": "application/vnd.oasis.opendocument.spreadsheet",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
                'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
                'xmlns:xlink="http://www.w3.org/1999/xlink">'
                '<office:body><office:spreadsheet>'
                '<table:table table:name="A"><table:table-row><table:table-cell><text:p>ok</text:p></table:table-cell></table:table-row></table:table>'
                '<table:table table:name="B"><table:table-row><table:table-cell><draw:image xlink:href="%20http://evil/p.png"/></table:table-cell></table:table-row></table:table>'
                '</office:spreadsheet></office:body></office:document-content>'
            ),
        },
    )
    with pytest.raises(OOXMLSafeError) as exc:
        list(iter_sheet_rows(ods_sheet2, sheet=0))
    assert exc.value.reason == "external_ref"

    for enc in (b"utf-7", b"windows-1252"):
        with pytest.raises(OOXMLSafeError) as exc:
            check_xml_bytes(b'<?xml version="1.0"' + b" " * 512 + b'encoding="' + enc + b'"?><root/>')
        assert exc.value.reason == "encoding"
    with pytest.raises(OOXMLSafeError) as exc:
        check_xml_bytes(b'<?xml version="1.0"' + b" " * 600)
    assert exc.value.reason == "encoding"

    rels_base = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_OFFICE_DOC_REL}" Target="word/document.xml"/></Relationships>'
    rels_padded = rels_base + "<!--" + "x" * (400 - len(rels_base) - 7) + "-->"
    doc_base = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>ok</w:t></w:r></w:p></w:body></w:document>'
    doc_padded = doc_base + "<!--" + "y" * (500 - len(doc_base) - 7) + "-->"
    budget_doc = _write_zip(
        tmp_path / "budget.docx",
        {"_rels/.rels": rels_padded, "word/document.xml": doc_padded},
    )
    assert read_document(budget_doc, limits=Limits(max_total_bytes=1_000)).units[0].text == "ok"
