"""Tests for stdlib `.docx` and `.pptx` writers."""

from __future__ import annotations

import os
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from hypergravity_server.docs.ooxml_read import read_document
from hypergravity_server.docs.ooxml_safe import Limits, OOXMLSafeError, local_name, open_safe_zip, validate_picture
from hypergravity_server.docs.ooxml_write_doc import EMU_PER_INCH, fit_picture_emu, picture_pixel_size, write_docx
from hypergravity_server.docs.ooxml_write_slides import _BOTTOM_MARGIN, _SLIDE_H, _TOP_NO_TITLE, write_pptx


def _png_bytes(width: int = 2, height: int = 1) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    scanlines = b"".join(b"\x00" + b"\x11\x22\x33" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(scanlines))
        + chunk(b"IEND", b"")
    )


def _jpeg_bytes(width: int = 240, height: int = 120) -> bytes:
    return b"\xff\xd8\xff\xc0" + struct.pack(">HBHH", 11, 8, height, width) + b"\x01\x01\x11\x00\xff\xd9"


def _gif_bytes(width: int = 300, height: int = 150) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00;"


def _webp_bytes(width: int = 160, height: int = 80) -> bytes:
    return (
        b"RIFF" + struct.pack("<I", 22) + b"WEBPVP8X" + struct.pack("<I", 10)
        + b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    )


def _bmp_bytes(width: int = 64, height: int = 32) -> bytes:
    return (
        b"BM" + struct.pack("<IHHI", 54, 0, 0, 54)
        + struct.pack("<IiiHH", 40, width, -height, 1, 24) + b"\x00" * 24
    )


def _check_all_xml_parts(path: Path) -> dict[str, bytes]:
    with open_safe_zip(path) as archive:
        out: dict[str, bytes] = {}
        for name in archive.names:
            raw = archive.read_bytes(name)
            out[name] = raw
            if name.endswith((".xml", ".rels")):
                archive.parse_xml(name)
        return out


def test_picture_pixel_sizes_and_aspect_fit() -> None:
    assert picture_pixel_size(_png_bytes(400, 200), "png") == (400, 200)
    assert picture_pixel_size(_jpeg_bytes(240, 120), "jpg") == (240, 120)
    assert picture_pixel_size(_gif_bytes(300, 150), "gif") == (300, 150)
    assert picture_pixel_size(_webp_bytes(160, 80), "webp") == (160, 80)
    assert picture_pixel_size(_bmp_bytes(64, 32), "bmp") == (64, 32)
    assert picture_pixel_size(b"\x89PNG\r\n\x1a\nstub", "png") is None

    png = _png_bytes(400, 200)
    cx, cy = fit_picture_emu(
        png, validate_picture(png), max_width_emu=4 * EMU_PER_INCH, max_height_emu=4 * EMU_PER_INCH
    )
    assert cx == 4 * EMU_PER_INCH
    assert cy == 2 * EMU_PER_INCH


def test_write_docx_full_roundtrip(tmp_path: Path) -> None:
    png = _png_bytes(320, 160)
    jpg = _jpeg_bytes(200, 100)
    out = tmp_path / "report.docx"
    write_docx(
        out,
        {
            "title": "Q3 Report & Notes",
            "blocks": [
                {"type": "heading", "level": 1, "text": "Summary"},
                {"type": "paragraph", "text": "Line 1\t<tag>\nLine 2\x00  "},
                {"type": "list", "ordered": False, "items": ["Alpha", "Beta"]},
                {"type": "list", "ordered": True, "items": ["One", "Two"]},
                {"type": "list", "ordered": True, "items": ["Restart"]},
                {"type": "table", "headers": ["Item", "Price"], "rows": [["Plan"], ["Addon", "$25"]]},
                {"type": "picture", "data": png, "alt": "Chart <1>", "width_inches": 3.0},
                {"type": "picture", "data": jpg, "alt": "Photo"},
            ],
        },
    )

    parts = _check_all_xml_parts(out)
    assert parts["word/media/image1.png"] == png
    assert parts["word/media/image2.jpg"] == jpg
    assert b"Q3 Report &amp; Notes" in parts["docProps/core.xml"]
    assert b'Extension="png" ContentType="image/png"' in parts["[Content_Types].xml"]
    assert b'Extension="jpg" ContentType="image/jpeg"' in parts["[Content_Types].xml"]
    with zipfile.ZipFile(out) as zf:
        assert zf.getinfo("word/media/image1.png").compress_type == zipfile.ZIP_STORED

    with open_safe_zip(out) as archive:
        doc_root = archive.parse_xml("word/document.xml")
        styles = [el.attrib for el in doc_root.iter() if local_name(el.tag) == "pStyle"]
        assert any(any(v == "Heading1" for v in s.values()) for s in styles)
        num_ids = [
            next(iter(el.attrib.values()))
            for el in doc_root.iter()
            if local_name(el.tag) == "numId"
        ]
        assert num_ids == ["1", "1", "2", "2", "3"]
        num_root = archive.parse_xml("word/numbering.xml")
        overrides = [el for el in num_root.iter() if local_name(el.tag) == "startOverride"]
        assert len(overrides) == 3

    doc = read_document(out)
    assert (doc.format, doc.unit_kind, len(doc.units)) == ("docx", "page", 1)
    assert "Summary" in doc.units[0].text
    assert "Line 1\t<tag>\nLine 2  " in doc.units[0].text
    assert "Alpha\nBeta\nOne\nTwo\nRestart" in doc.units[0].text
    assert doc.units[0].tables == ((("Item", "Price"), ("Plan", ""), ("Addon", "$25")),)


def test_write_docx_empty_and_validation(tmp_path: Path) -> None:
    empty = tmp_path / "empty.docx"
    write_docx(empty, {})
    parts = _check_all_xml_parts(empty)
    assert "word/numbering.xml" not in parts
    assert read_document(empty).units[0].text == ""

    existing = tmp_path / "keep.docx"
    existing.write_bytes(b"original")
    with pytest.raises(OOXMLSafeError) as exc:
        write_docx(existing, {"blocks": [{"type": "picture", "data": b"<svg></svg>"}]})
    assert exc.value.reason == "picture"
    assert existing.read_bytes() == b"original"

    with pytest.raises(OOXMLSafeError) as exc:
        write_docx(existing, {"blocks": [{"type": "picture", "data": _png_bytes()}]}, limits=Limits(max_picture_bytes=8))
    assert exc.value.reason == "picture"

    for bad_spec in (
        {"blocks": [{"type": "unknown"}]},
        {"blocks": [{"type": "heading", "level": 7, "text": "x"}]},
        {"blocks": [{"type": "list", "items": "not-a-list"}]},
        {"blocks": [{"type": "table", "headers": [], "rows": []}]},
        {"blocks": [{"type": "picture", "data": _png_bytes(), "width_inches": -1}]},
    ):
        with pytest.raises(ValueError):
            write_docx(tmp_path / "bad.docx", bad_spec)

    link = tmp_path / "link.docx"
    link.symlink_to(existing)
    with pytest.raises(OOXMLSafeError) as exc:
        write_docx(link, {})
    assert exc.value.reason == "path"


def test_write_pptx_full_roundtrip(tmp_path: Path) -> None:
    png = _png_bytes(320, 160)
    webp = _webp_bytes(160, 80)
    out = tmp_path / "deck.pptx"
    write_pptx(
        out,
        {
            "title": "Q3 Deck",
            "slides": [
                {
                    "title": "Q3 Review",
                    "points": ["Growth 12%", "Line A\nLine B\x07"],
                    "table": {"headers": ["Q", "Rev"], "rows": [["Q3"], ["Q4", "1.6M"]]},
                    "pictures": [{"data": png, "alt": "Chart"}],
                    "notes": "First line\nSecond line",
                },
                {
                    "title": "Gallery",
                    "pictures": [{"data": webp, "alt": "Preview"}],
                },
            ],
        },
    )

    parts = _check_all_xml_parts(out)
    assert parts["ppt/media/image1.png"] == png
    assert parts["ppt/media/image2.webp"] == webp
    assert b"xml:space" not in parts["ppt/slides/slide1.xml"]
    assert "ppt/notesSlides/notesSlide1.xml" in parts
    assert "ppt/notesSlides/notesSlide2.xml" not in parts
    assert b"Q3 Deck" in parts["docProps/core.xml"]

    with zipfile.ZipFile(out) as zf:
        assert zf.getinfo("ppt/media/image1.png").compress_type == zipfile.ZIP_STORED

    with open_safe_zip(out) as archive:
        pres_root = archive.parse_xml("ppt/presentation.xml")
        sld_ids = [el.attrib["id"] for el in pres_root.iter() if local_name(el.tag) == "sldId"]
        assert sld_ids == ["256", "257"]
        slide1 = archive.parse_xml("ppt/slides/slide1.xml")
        tc = next(el for el in slide1.iter() if local_name(el.tag) == "tc")
        assert [local_name(child.tag) for child in tc] == ["txBody", "tcPr"]
        tc_pr = next(child for child in tc if local_name(child.tag) == "tcPr")
        child_tags = [local_name(child.tag) for child in tc_pr]
        assert child_tags.index("lnB") < child_tags.index("solidFill")

    deck = read_document(out)
    assert (deck.format, deck.unit_kind, len(deck.units)) == ("pptx", "slide", 2)
    assert deck.units[0].name == "Q3 Review"
    assert "Growth 12%" in deck.units[0].text
    assert "Line A\nLine B" in deck.units[0].text
    assert deck.units[0].tables == ((("Q", "Rev"), ("Q3", ""), ("Q4", "1.6M")),)
    assert deck.units[0].notes == "First line\nSecond line"
    assert deck.units[1].name == "Gallery"
    assert deck.units[1].notes == ""


def test_write_pptx_empty_no_notes_and_bad_picture(tmp_path: Path) -> None:
    empty = tmp_path / "blank.pptx"
    write_pptx(empty, {})
    parts = _check_all_xml_parts(empty)
    assert "ppt/notesMasters/notesMaster1.xml" not in parts
    assert len(read_document(empty).units) == 1

    with pytest.raises(OOXMLSafeError) as exc:
        write_pptx(tmp_path / "bad.pptx", {"slides": [{"pictures": [{"data": b"nope"}]}]})
    assert exc.value.reason == "picture"
    assert not (tmp_path / "bad.pptx").exists()


def test_repetitive_xml_stays_readable_under_ratio_limit(tmp_path: Path) -> None:
    doc_para = tmp_path / "para.docx"
    write_docx(doc_para, {"blocks": [{"type": "paragraph", "text": "a" * 50_000}]})
    assert read_document(doc_para).units[0].text == "a" * 50_000

    doc_tbl = tmp_path / "tbl.docx"
    rows = [["0"] * 10 for _ in range(200)]
    write_docx(doc_tbl, {"blocks": [{"type": "table", "headers": ["A"] * 10, "rows": rows}]})
    assert len(read_document(doc_tbl).units[0].tables[0]) == 201

    deck = tmp_path / "tbl.pptx"
    write_pptx(deck, {"slides": [{"table": {"headers": ["H"] * 10, "rows": [["-"] * 10 for _ in range(50)]}}]})
    assert len(read_document(deck).units[0].tables[0]) == 51


def test_empty_headers_list_omits_header_row(tmp_path: Path) -> None:
    doc_out = tmp_path / "nohdr.docx"
    write_docx(doc_out, {"blocks": [{"type": "table", "headers": [], "rows": [["Item", "$10"], ["Addon", "$25"]]}]})
    assert read_document(doc_out).units[0].tables == ((("Item", "$10"), ("Addon", "$25")),)
    with open_safe_zip(doc_out) as archive:
        doc_xml = archive.read_bytes("word/document.xml")
        assert b"tblHeader" not in doc_xml
        assert b"F2F2F2" not in doc_xml

    deck_out = tmp_path / "nohdr.pptx"
    write_pptx(deck_out, {"slides": [{"table": {"headers": [], "rows": [["Q3", "1.4M"]]}}]})
    assert read_document(deck_out).units[0].tables == ((("Q3", "1.4M"),),)
    with open_safe_zip(deck_out) as archive:
        assert b"F2F2F2" not in archive.read_bytes("ppt/slides/slide1.xml")


def test_picture_huge_inches_rejected(tmp_path: Path) -> None:
    png = _png_bytes(4, 4)
    for bad_w in (1e303, 10**400):
        with pytest.raises(ValueError):
            write_docx(tmp_path / "huge.docx", {"blocks": [{"type": "picture", "data": png, "width_inches": bad_w}]})

    tall = _png_bytes(1, 2000)
    with pytest.raises(ValueError):
        fit_picture_emu(
            tall,
            validate_picture(tall),
            max_width_emu=4 * EMU_PER_INCH,
            max_height_emu=4 * EMU_PER_INCH,
            width_inches=1e300,
        )


def test_pptx_many_pictures_and_long_tables_stay_on_slide(tmp_path: Path) -> None:
    png = _png_bytes(100, 100)
    deck_pics = tmp_path / "pics.pptx"
    write_pptx(
        deck_pics,
        {
            "slides": [
                {"title": "With text", "points": ["A"], "pictures": [{"data": png}] * 21},
                {"pictures": [{"data": png}] * 37},
            ]
        },
    )
    with open_safe_zip(deck_pics) as archive:
        for slide_name in ("ppt/slides/slide1.xml", "ppt/slides/slide2.xml"):
            root = archive.parse_xml(slide_name)
            pics = [el for el in root.iter() if local_name(el.tag) == "pic"]
            assert pics
            for pic in pics:
                xfrm = next(el for el in pic.iter() if local_name(el.tag) == "xfrm")
                off = next(el for el in xfrm if local_name(el.tag) == "off")
                ext = next(el for el in xfrm if local_name(el.tag) == "ext")
                x, y = int(off.attrib["x"]), int(off.attrib["y"])
                cx, cy = int(ext.attrib["cx"]), int(ext.attrib["cy"])
                assert cx > 100_000 and cy > 100_000
                assert x >= 0 and y >= 0 and y + cy <= _SLIDE_H - _BOTTOM_MARGIN

    deck_tbl = tmp_path / "longtbl.pptx"
    write_pptx(
        deck_tbl,
        {
            "slides": [
                {"title": "T", "points": ["P"], "table": {"headers": ["C"], "rows": [["v"] for _ in range(20)]}},
                {"table": {"rows": [["v"] for _ in range(30)]}},
            ]
        },
    )
    with open_safe_zip(deck_tbl) as archive:
        for slide_name in ("ppt/slides/slide1.xml", "ppt/slides/slide2.xml"):
            root = archive.parse_xml(slide_name)
            gf = next(el for el in root.iter() if local_name(el.tag) == "graphicFrame")
            xfrm = next(el for el in gf if local_name(el.tag) == "xfrm")
            off = next(el for el in xfrm if local_name(el.tag) == "off")
            ext = next(el for el in xfrm if local_name(el.tag) == "ext")
            assert int(off.attrib["y"]) + int(ext.attrib["cy"]) <= _SLIDE_H - _BOTTOM_MARGIN


def test_control_only_title_and_notes_treated_as_absent(tmp_path: Path) -> None:
    doc_out = tmp_path / "ctrl.docx"
    write_docx(doc_out, {"title": "\x00"})
    assert b"<dc:title>" not in _check_all_xml_parts(doc_out)["docProps/core.xml"]

    deck_out = tmp_path / "ctrl.pptx"
    write_pptx(deck_out, {"slides": [{"title": "\x00", "points": ["A"], "notes": "\x07\n\x00"}]})
    parts = _check_all_xml_parts(deck_out)
    assert "ppt/notesSlides/notesSlide1.xml" not in parts
    assert "ppt/notesMasters/notesMaster1.xml" not in parts
    with open_safe_zip(deck_out) as archive:
        root = archive.parse_xml("ppt/slides/slide1.xml")
        assert not any(local_name(el.tag) == "ph" for el in root.iter())
        sp = next(el for el in root.iter() if local_name(el.tag) == "sp")
        off = next(el for el in sp.iter() if local_name(el.tag) == "off")
        assert int(off.attrib["y"]) == _TOP_NO_TITLE


def test_budget_fails_early_and_temp_cleaned_on_fdopen_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    png = _png_bytes(4, 4)
    # Trailing invalid block/picture must never be reached when entry/byte budget trips first.
    with pytest.raises(OOXMLSafeError) as exc:
        write_docx(
            tmp_path / "many.docx",
            {"blocks": [{"type": "picture", "data": png}] * 5 + [{"type": "unknown"}]},
            limits=Limits(max_entries=10),
        )
    assert exc.value.reason == "entries"

    with pytest.raises(OOXMLSafeError) as exc:
        write_docx(
            tmp_path / "big.docx",
            {"blocks": [{"type": "picture", "data": png}] * 5 + [{"type": "unknown"}]},
            limits=Limits(max_total_bytes=len(png) * 2),
        )
    assert exc.value.reason == "size"

    with pytest.raises(OOXMLSafeError) as exc:
        write_pptx(
            tmp_path / "many.pptx",
            {"slides": [{"pictures": [{"data": png}] * 5 + [{"data": b"bad"}]}]},
            limits=Limits(max_entries=17),
        )
    assert exc.value.reason == "entries"

    captured: list[int] = []

    def fail_fdopen(fd: int, mode: str) -> None:
        captured.append(fd)
        raise OSError("fdopen failed")

    monkeypatch.setattr(os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        write_docx(tmp_path / "leak.docx", {})
    assert len(captured) == 1
    with pytest.raises(OSError):
        os.fstat(captured[0])
    assert list(tmp_path.glob(".hg-ooxml-*.tmp")) == []
