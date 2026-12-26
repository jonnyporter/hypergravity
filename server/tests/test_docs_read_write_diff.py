"""Tests for document extraction slices, creation dispatcher, and scrubbed word diffs."""

from __future__ import annotations

import json
import os
import struct
import sys
import zipfile
import zlib
from pathlib import Path

import pytest

from hypergravity_server import words
from hypergravity_server.docs import create, diff, extract, ooxml_read
from hypergravity_server.docs.ooxml_safe import OOXMLSafeError
from hypergravity_server.docs.ooxml_write_doc import write_docx
from hypergravity_server.docs.ooxml_write_sheet import Sheet, write_xlsx
from hypergravity_server.docs.ooxml_write_slides import write_pptx
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.spots import Refused

_OFFICE_DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _png_bytes(width: int = 8, height: int = 4) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    scanlines = b"".join(b"\x00" + b"\x11\x22\x33" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(scanlines))
        + chunk(b"IEND", b"")
    )


def _write_zip(path: Path, files: dict[str, bytes | str]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, body in files.items():
            zf.writestr(name, body.encode("utf-8") if isinstance(body, str) else body)
    return path


def _make_fake_docs_helper(
    tmp_path: Path,
    script_name: str = "hypergravity-docs",
    *,
    log_path: Path | None = None,
) -> Path:
    """Writes an executable JSON-lines stand-in for `hypergravity-docs`."""
    script = tmp_path / script_name
    log_literal = repr(str(log_path)) if log_path is not None else "None"
    code = f"""#!{sys.executable}
import json, os, sys, time

LOG_PATH = {log_literal}
for line in sys.stdin:
    req = json.loads(line)
    rid = req["id"]
    action = req["do"]
    path = req.get("path", "")
    if "OPENAI_API_KEY" in os.environ or "HYPERGRAVITY_TOKEN" in os.environ:
        sys.stdout.write(json.dumps({{"id": rid, "error": "leaked env"}}) + "\\n")
        sys.stdout.flush()
        continue
    if action == "pdf_info" and path.endswith("hang.pdf"):
        time.sleep(5)
        continue
    if action == "pdf_info" and path.endswith("bad_id.pdf"):
        sys.stdout.write(json.dumps({{"id": True, "ok": {{"pages": 1, "encrypted": False}}}}) + "\\n")
        sys.stdout.flush()
        continue
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if LOG_PATH is not None:
        with open(LOG_PATH, "a", encoding="utf-8") as log_fh:
            log_fh.write(json.dumps({{"do": action, "path": os.path.basename(path)}}) + "\\n")
    if action == "pdf_pages" and path.endswith("hang_pages.pdf"):
        time.sleep(5)
        continue
    if action == "pdf_info":
        sys.stdout.write("not json noise\\n")
        sys.stdout.write(json.dumps({{"id": 999, "ok": {{"pages": 0}}}}) + "\\n")
        if data.get("encrypted"):
            reply = {{"id": rid, "ok": {{"pages": 0, "encrypted": True, "title": ""}}}}
        else:
            reply = {{"id": rid, "ok": {{"pages": len(data["pages"]), "encrypted": False, "title": data.get("title", "")}}}}
    elif action == "pdf_pages":
        if path.endswith("cold.pdf"):
            print(json.dumps({{"id": rid, "ocr_page": 1}}), flush=True)
            time.sleep(0.7)
        if data.get("encrypted"):
            reply = {{"id": rid, "error": "Password required", "why": "encrypted"}}
        else:
            start = req["start"]
            end = req["end"]
            ocr = bool(req.get("ocr"))
            items = []
            for num in range(start, min(end, len(data["pages"])) + 1):
                raw = data["pages"][num - 1]
                used_ocr = ocr or (0 < len(raw) < 20 and data.get("scan_short"))
                items.append({{"page": num, "text": raw, "used_ocr": used_ocr}})
            reply = {{"id": rid, "ok": {{"pages": items, "total": len(data["pages"])}}}}
    else:
        reply = {{"id": rid, "error": "unknown action"}}
    sys.stdout.write(json.dumps(reply) + "\\n")
    sys.stdout.flush()
"""
    script.write_text(code, encoding="utf-8")
    os.chmod(script, 0o755)
    return script


def _write_fake_pdf(path: Path, pages: list[str], *, title: str = "", encrypted: bool = False) -> Path:
    path.write_text(json.dumps({"pages": pages, "title": title, "encrypted": encrypted}), encoding="utf-8")
    return path


def _make_multipage_docx(path: Path, pages: list[str], *, table: tuple[tuple[str, str], ...] | None = None) -> Path:
    rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_OFFICE_DOC_REL}" Target="word/document.xml"/></Relationships>'
    chunks: list[str] = []
    for idx, text in enumerate(pages):
        prefix = '<w:pPr><w:pageBreakBefore/></w:pPr>' if idx > 0 else ""
        chunks.append(f'<w:p>{prefix}<w:r><w:t>{text}</w:t></w:r></w:p>')
        if idx == 0 and table:
            rows_xml = "".join(
                "<w:tr>"
                + "".join(f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>" for cell in row)
                + "</w:tr>"
                for row in table
            )
            chunks.append(f"<w:tbl>{rows_xml}</w:tbl>")
    doc = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(chunks)}</w:body></w:document>'
    )
    return _write_zip(path, {"_rels/.rels": rels, "word/document.xml": doc})


def _make_odf_samples(tmp_path: Path) -> tuple[Path, Path, Path]:
    odt = _write_zip(
        tmp_path / "notes.odt",
        {
            "mimetype": "application/vnd.oasis.opendocument.text",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
                'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
                'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0">'
                '<office:automatic-styles><style:style style:name="PB" style:family="paragraph">'
                '<style:paragraph-properties fo:break-before="page"/></style:style></office:automatic-styles>'
                '<office:body><office:text>'
                '<text:p>ODT page one</text:p>'
                '<text:p text:style-name="PB">ODT page two</text:p>'
                '</office:text></office:body></office:document-content>'
            ),
        },
    )
    ods = _write_zip(
        tmp_path / "sheet.ods",
        {
            "mimetype": "application/vnd.oasis.opendocument.spreadsheet",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                '<office:body><office:spreadsheet>'
                '<table:table table:name="Prices">'
                '<table:table-row><table:table-cell><text:p>SKU</text:p></table:table-cell>'
                '<table:table-cell><text:p>Price</text:p></table:table-cell></table:table-row>'
                '<table:table-row><table:table-cell><text:p>A-1</text:p></table:table-cell>'
                '<table:table-cell><text:p>120.00</text:p></table:table-cell></table:table-row>'
                '</table:table></office:spreadsheet></office:body></office:document-content>'
            ),
        },
    )
    odp = _write_zip(
        tmp_path / "deck.odp",
        {
            "mimetype": "application/vnd.oasis.opendocument.presentation",
            "content.xml": (
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
                'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                '<office:body><office:presentation><draw:page>'
                '<draw:frame presentation:class="title"><draw:text-box><text:p>Intro</text:p></draw:text-box></draw:frame>'
                '<presentation:notes><draw:frame presentation:class="notes"><draw:text-box>'
                '<text:p>Keep it brief</text:p></draw:text-box></draw:frame></presentation:notes>'
                '</draw:page></office:presentation></office:body></office:document-content>'
            ),
        },
    )
    return odt, ods, odp


async def test_cold_scan_extends_only_the_default_page_deadline(tmp_path, monkeypatch):
    import asyncio

    program = _make_fake_docs_helper(tmp_path)
    pdf = _write_fake_pdf(tmp_path / "cold.pdf", ["scan"])
    monkeypatch.setattr(extract, "_PDF_PAGE_TIMEOUT", 0.4)
    monkeypatch.setattr(extract, "_PDF_TIMEOUT_SLACK", 0)
    updates = []

    async def status(line):
        updates.append(line)

    result = await extract.with_ocr_status(
        asyncio.to_thread(extract.pdf_pages, pdf, 1, 1, helper=program), status
    )
    assert result["pages"][0]["text"] == "scan"
    assert updates == [words.running_ocr(1, None)]
    with pytest.raises(Refused) as timeout:
        extract.pdf_pages(pdf, 1, 1, helper=program, timeout=0.4)
    assert timeout.value.status == 504
    assert extract._FIRST_OCR_TIMEOUT == 180


def test_pdf_helper_slicing_ocr_env_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _make_fake_docs_helper(tmp_path)
    monkeypatch.setenv("HYPERGRAVITY_DOCS", str(helper))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("HYPERGRAVITY_TOKEN", "internal-token")
    assert extract.find_docs_helper() == helper

    pdf = _write_fake_pdf(
        tmp_path / "report.pdf",
        [f"Page {i} text" if i != 2 else "" for i in range(1, 11)],
        title="Annual Report",
    )
    info = extract.document_info(pdf)
    assert info.format == "pdf" and info.pages == 10 and info.title == "Annual Report" and not info.encrypted

    first = extract.extract_document(pdf, page_start=1, page_end=10)
    assert (first.start, first.end, first.total) == (1, 3, 10)
    assert first.next_hint == "page_start=4, page_end=6"
    assert "pages 1-3 of 10" in first.text
    assert words.DOC_NO_TEXT in first.text
    assert "Page 4 text" not in first.text

    ocr_slice = extract.extract_document(pdf, page_start=2, page_end=3, ocr=True)
    assert ocr_slice.used_ocr is True and "(OCR)" in ocr_slice.text

    past = extract.extract_document(pdf, page_start=15, page_end=20)
    assert past.next_hint is None and "past the end" in past.text

    encrypted = _write_fake_pdf(tmp_path / "locked.pdf", ["secret"], encrypted=True)
    with pytest.raises(Refused) as enc_exc:
        extract.extract_document(encrypted)
    assert enc_exc.value.status == 400 and enc_exc.value.detail == words.DOC_ENCRYPTED

    # Encrypted Office archive reports the generic file message rather than PDF wording.
    enc_buf = tmp_path / "locked.docx"
    with zipfile.ZipFile(enc_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"<w:document/>")
    raw_docx = bytearray(enc_buf.read_bytes())
    lfh = raw_docx.index(b"PK\x03\x04")
    cd = raw_docx.rindex(b"PK\x01\x02")
    raw_docx[lfh + 6 : lfh + 8] = struct.pack("<H", 0x1)
    raw_docx[cd + 8 : cd + 10] = struct.pack("<H", 0x1)
    enc_buf.write_bytes(raw_docx)
    for call in (extract.extract_document, extract.document_info):
        with pytest.raises(Refused) as office_enc:
            call(enc_buf)
        assert office_enc.value.status == 400
        assert office_enc.value.detail == words.DOC_FILE_ENCRYPTED
        assert "PDF" not in office_enc.value.detail

    link = tmp_path / "link.pdf"
    link.symlink_to(pdf)
    with pytest.raises(Refused) as link_exc:
        extract.extract_document(link)
    assert link_exc.value.status == 403

    bad_id = _write_fake_pdf(tmp_path / "bad_id.pdf", ["x"])
    with pytest.raises(Refused) as bad_exc:
        extract.extract_document(bad_id)
    assert bad_exc.value.status == 500 and bad_exc.value.detail == words.DOC_HELPER_FAILED

    hang = _write_fake_pdf(tmp_path / "hang.pdf", ["x"])
    monkeypatch.setattr(extract, "_PDF_INFO_TIMEOUT", 0.2)
    with pytest.raises(Refused) as timeout_exc:
        extract.extract_document(hang)
    assert timeout_exc.value.status == 504 and timeout_exc.value.detail == words.DOC_HELPER_TIMEOUT

    monkeypatch.setenv("HYPERGRAVITY_DOCS", str(tmp_path / "missing-docs"))
    assert extract.find_docs_helper() is None
    with pytest.raises(Refused) as missing_exc:
        extract.extract_document(pdf)
    assert missing_exc.value.status == 503 and missing_exc.value.detail == words.NO_DOCS_HELPER


def test_extract_ooxml_odf_csv_slices_and_truncation(tmp_path: Path) -> None:
    docx = _make_multipage_docx(
        tmp_path / "report.docx",
        [f"Doc page {i}" for i in range(1, 6)],
        table=(("Item", "Price"), ("Plan", "$120")),
    )
    doc_info = extract.document_info(docx)
    assert doc_info.format == "docx" and doc_info.pages == 5
    doc_slice = extract.extract_document(docx, page_start=1, page_end=5)
    assert (doc_slice.start, doc_slice.end, doc_slice.total) == (1, 3, 5)
    assert doc_slice.next_hint == "page_start=4, page_end=5"
    assert "Item\tPrice" in doc_slice.text and "Doc page 4" not in doc_slice.text
    tail_slice = extract.extract_document(docx, page_start=4, page_end=5)
    assert (tail_slice.start, tail_slice.end) == (4, 5) and tail_slice.next_hint is None

    pptx = tmp_path / "deck.pptx"
    write_pptx(
        pptx,
        {
            "slides": [
                {"title": f"Slide {i}", "points": [f"Point {i}"], "notes": f"Note {i}"}
                for i in range(1, 8)
            ]
        },
    )
    assert extract.document_info(pptx).slides == 7
    slide_slice = extract.extract_document(pptx, page_start=1, page_end=7)
    assert (slide_slice.start, slide_slice.end, slide_slice.total) == (1, 5, 7)
    assert slide_slice.next_hint == "page_start=6, page_end=7"
    assert "Point 1" in slide_slice.text and "Note 1" in slide_slice.text and "Point 6" not in slide_slice.text

    xlsx = tmp_path / "prices.xlsx"
    write_xlsx(xlsx, [Sheet(name="Prices", rows=[["Row", "Val"]] + [[i, f"V{i}"] for i in range(1, 251)])])
    xls_info = extract.document_info(xlsx)
    assert xls_info.format == "xlsx" and xls_info.sheets == ("Prices",) and xls_info.cols == 2
    xls_slice = extract.extract_document(xlsx, sheet="Prices", row_start=1, row_end=300)
    assert (xls_slice.start, xls_slice.end, xls_slice.total) == (1, 200, 250)
    assert xls_slice.next_hint == "row_start=201, row_end=400"
    assert "Columns: Row\tVal" in xls_slice.text
    with pytest.raises(Refused) as bad_sheet:
        extract.extract_document(xlsx, sheet="Nope")
    assert bad_sheet.value.status == 404 and bad_sheet.value.detail == words.TABLE_BAD_SHEET

    odt, ods, odp = _make_odf_samples(tmp_path)
    assert "ODT page one" in extract.extract_document(odt, page_start=1, page_end=1).text
    assert "A-1\t120.00" in extract.extract_document(ods, sheet="Prices", row_start=1, row_end=5).text
    odp_slice = extract.extract_document(odp, page_start=1, page_end=1)
    assert "Intro" in odp_slice.text and "Keep it brief" in odp_slice.text

    csv_path = tmp_path / "items.csv"
    csv_path.write_text("id,name\n" + "".join(f"{i},item{i}\n" for i in range(1, 251)), encoding="utf-8")
    csv_slice = extract.extract_document(csv_path, row_start=1, row_end=250)
    assert (csv_slice.start, csv_slice.end) == (1, 200)
    assert "201+" in csv_slice.text and csv_slice.next_hint == "row_start=201, row_end=400"

    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_bytes(b"")
    assert "This sheet is empty" in extract.extract_document(empty_csv).text

    big_doc = _make_multipage_docx(tmp_path / "big.docx", ["word " * 200])
    capped = extract.extract_document(big_doc, max_chars=250)
    assert capped.truncated is True and len(capped.text) <= 250

    for name in ("legacy.doc", "archive.zip", "blob.xyz"):
        p = tmp_path / name
        p.write_bytes(b"data")
        with pytest.raises(Refused) as unsup:
            extract.extract_document(p)
        assert unsup.value.status == 415 and unsup.value.detail == words.DOC_UNSUPPORTED


def test_create_dispatcher_and_formula_flags(tmp_path: Path) -> None:
    png = _png_bytes()
    doc_out = tmp_path / "brief.docx"
    doc_res = create.create_document(
        doc_out,
        "docx",
        {
            "title": "Plan",
            "blocks": [
                {"type": "heading", "level": 1, "text": "Overview"},
                {"type": "paragraph", "text": "Body text"},
                {"type": "list", "items": ["One", "Two"]},
                {"type": "table", "headers": ["K", "V"], "rows": [["A", "1"]]},
                {"type": "picture", "data": png, "alt": "Logo"},
            ],
        },
    )
    assert doc_res.kind == "docx" and doc_res.at_stake is False and doc_res.size > 0
    assert "Word document “Plan”" in doc_res.summary
    assert "Overview" in extract.extract_document(doc_out).text

    deck_out = tmp_path / "talk.pptx"
    deck_res = create.create_document(
        deck_out,
        "pptx",
        {
            "title": "Q4",
            "slides": [
                {
                    "title": "Summary",
                    "points": ["Up 12%"],
                    "table": {"headers": ["Q"], "rows": [["Q4"]]},
                    "pictures": [{"data": png, "alt": "Chart"}],
                    "notes": "Speak clearly",
                }
            ],
        },
    )
    assert deck_res.kind == "pptx" and "1 slide" in deck_res.summary
    deck_text = extract.extract_document(deck_out).text
    assert "Up 12%" in deck_text and "Speak clearly" in deck_text

    sheet_spec = json.dumps({
        "sheets": [
            {
                "name": "Prices",
                "column_widths": {"1": 18, "2": 14.5},
                "rows": [
                    ["SKU", "Qty", "Price", "Margin", "Updated", "At", "Open", "Total"],
                    [
                        "A-104",
                        -2,
                        {"value": -14.5, "number_format": "$#,##0.00"},
                        {"value": 0.25, "number_format": "0%"},
                        {"date": "2026-12-26"},
                        {"time": "09:30:00"},
                        {"datetime": "2026-12-26T12:00:00Z"},
                        {"formula": "=B2*C2", "number_format": "#,##0.00"},
                    ],
                ],
            }
        ]
    })
    sheet_out = tmp_path / "prices.xlsx"
    sheet_res = create.create_document(sheet_out, "xlsx", sheet_spec)
    assert sheet_res.kind == "xlsx" and sheet_res.at_stake is False
    assert "Prices (2 rows)" in sheet_res.summary
    parsed = ooxml_read.read_table_page(sheet_out, sheet="Prices")
    assert parsed.headers == ["SKU", "Qty", "Price", "Margin", "Updated", "At", "Open", "Total"]
    assert parsed.rows[0][7] == "=B2*C2"

    # String formula prefixes and risky keywords flag at_stake; numeric negatives do not.
    assert create.has_risky_spreadsheet_formula({"sheets": [{"name": "S", "rows": [[-10, -0.5, "ok", "2026-01-01"]]}]}) is False
    for risky_val in (
        "=1+1",
        " \t\r\n+cmd|calc",
        "-42",
        "@SUM(1,2)",
        "prefix dde link",
        "DDEAUTO ref",
        "click HYPERLINK here",
        "call webservice",
        "use ImportData",
    ):
        assert create.has_risky_spreadsheet_formula({"sheets": [{"name": "S", "rows": [[risky_val]]}]}) is True, risky_val
    assert create.has_risky_spreadsheet_formula(
        {"sheets": [{"name": "S", "rows": [[{"formula": '=HYPERLINK("https://example.com")'}]]}]}
    ) is True
    for risky_formula in (
        "=CMD|' /C calc'!A0",
        "=CALL('user32','MessageBoxA')",
        "=EXEC('calc.exe')",
        "=RTD('prog','','topic')",
        "=REGISTER('libc.so','x')",
        "=[evil.xlsx]Sheet1!A1",
    ):
        assert create.has_risky_spreadsheet_formula(
            {"sheets": [{"name": "S", "rows": [[{"formula": risky_formula}]]}]}
        ) is True, risky_formula
        assert create.has_risky_spreadsheet_formula(
            {"sheets": [{"name": "S", "rows": [[create.Cell(formula=risky_formula)]]}]}
        ) is True, risky_formula
    assert create.has_risky_spreadsheet_formula(
        {"sheets": [{"name": "S", "rows": [[{"formula": "=B2*C2"}, create.Cell(formula="=SUM(B2:B3)")]]}]}
    ) is False
    risky_out = tmp_path / "risky.xlsx"
    risky_res = create.create_document(risky_out, "xlsx", {"sheets": [{"name": "S", "rows": [["=1+1"]]}]})
    assert risky_res.at_stake is True and "formula-like text" in risky_res.summary
    pipe_res = create.create_document(
        tmp_path / "pipe.xlsx",
        "xlsx",
        {"sheets": [{"name": "S", "rows": [[{"formula": "=CMD|' /C calc'!A0"}]]}]},
    )
    assert pipe_res.at_stake is True and "formula-like text" in pipe_res.summary

    # summarize_document_spec enforces the same validation and title cleaning as create_document.
    for bad_kind, bad_spec in (
        ("docx", {"blocks": [{"type": "bogus"}]}),
        ("docx", {"blocks": [{"type": "heading", "level": 7, "text": "x"}]}),
        ("pptx", {"slides": ["not-a-dict"]}),
        ("pptx", {"slides": [{"pictures": [{"data": b"nope"}]}]}),
        ("xlsx", {"sheets": [{"name": "a/b", "rows": [[float("nan")]], "column_widths": {"0": 999}}]}),
        ("xlsx", '{"sheets": [{"name": "S", "rows": [[NaN]]}]}'),
        ("xlsx", '{"sheets": [{"name": "S", "rows": [[Infinity]]}]}'),
        ("xlsx", {"sheets": [{"name": "S", "rows": [[{"formula": "=="}]]}]}),
        ("xlsx", {"sheets": [{"name": "S", "rows": [[{"date": "1899-12-31"}]]}]}),
        ("xlsx", {"sheets": [{"name": "S", "rows": [[{"value": 1, "number_format": " "}]]}]}),
    ):
        with pytest.raises((ValueError, OOXMLSafeError)):
            create.summarize_document_spec(bad_kind, bad_spec)
    assert create.summarize_document_spec("docx", {"title": "\x00"}) == "Word document: empty"
    assert create.summarize_document_spec("pptx", {"title": "\x00"}) == "Presentation: 1 slide"
    assert create.summarize_document_spec("xlsx", {"sheets": [{"name": "S", "rows": [[1]]}]}) == "Spreadsheet: S (1 row)"

    # Validation and path guards leave existing files untouched.
    keep = tmp_path / "keep.xlsx"
    keep.write_bytes(b"orig")
    with pytest.raises(ValueError):
        create.create_document(keep, "xlsx", {"sheets": []})
    assert keep.read_bytes() == b"orig"
    with pytest.raises(ValueError):
        create.create_document(tmp_path / "wrong.sh", "docx", {})
    with pytest.raises(ValueError):
        create.create_document(tmp_path / "bad.docx", "pdf", {})
    with pytest.raises(ValueError):
        create.create_document(tmp_path / "bad.xlsx", "xlsx", "[1, 2]")
    with pytest.raises(ValueError):
        create.create_document(tmp_path / "bad2.xlsx", "xlsx", {"sheets": [{"name": "S", "extra": 1}]})
    link = tmp_path / "sym.xlsx"
    link.symlink_to(keep)
    with pytest.raises(OOXMLSafeError) as sym_exc:
        create.create_document(link, "xlsx", {"sheets": [{"name": "S"}]})
    assert sym_exc.value.reason == "path"


def test_diff_documents_formats_cap_and_scrub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    helper = _make_fake_docs_helper(tmp_path)
    pdf_old = _write_fake_pdf(tmp_path / "old.pdf", ["Intro", "Keep", "Total is $120 today"])
    pdf_new = _write_fake_pdf(tmp_path / "new.pdf", ["Intro", "Keep", "Total is $145 today", "Appendix"])
    pdf_diff = diff.diff_document_paths(pdf_old, pdf_new, helper=helper)
    assert pdf_diff.lines == ["Page 3: changed “$120” to “$145”", "Page 4: added"]
    assert pdf_diff.more_count == 0
    assert pdf_diff.to_dict() == {"doc_diff": pdf_diff.lines, "doc_diff_more": 0}

    enc_pdf = _write_fake_pdf(tmp_path / "enc.pdf", ["secret"], encrypted=True)
    enc_diff = diff.diff_document_paths(pdf_old, enc_pdf, helper=helper)
    assert enc_diff.lines == [words.DOC_DIFF_UNCOMPARABLE] and enc_diff.more_count == 0

    # PDFs past the 50-page comparison cap report uncomparable pages instead of empty diff.
    long_old = _write_fake_pdf(tmp_path / "long_old.pdf", [f"p{i}" for i in range(1, 56)])
    long_new = _write_fake_pdf(tmp_path / "long_new.pdf", [f"p{i}" if i != 55 else "changed" for i in range(1, 56)])
    long_diff = diff.diff_document_paths(long_old, long_new, helper=helper)
    assert long_diff.lines == [words.DOC_DIFF_UNCOMPARABLE] and long_diff.more_count == 0

    # One-sided PDF diffs use pdf_info only and never invoke pdf_pages.
    log_file = tmp_path / "helper.log"
    log_helper = _make_fake_docs_helper(tmp_path, "hypergravity-docs-log", log_path=log_file)
    added_pdf_diff = diff.diff_document_paths(None, long_new, helper=log_helper)
    assert len(added_pdf_diff.lines) == 20 and added_pdf_diff.more_count == 35
    actions = [json.loads(line)["do"] for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert actions == ["pdf_info"]

    # Two-file PDF diffs honor the bounded interactive timeout.
    hang_a = _write_fake_pdf(tmp_path / "a_hang_pages.pdf", [f"p{i}" for i in range(1, 51)])
    hang_b = _write_fake_pdf(tmp_path / "b_hang_pages.pdf", [f"q{i}" for i in range(1, 51)])
    monkeypatch.setattr(diff, "_PDF_DIFF_TIMEOUT", 0.25)
    timed_diff = diff.diff_document_paths(hang_a, hang_b, helper=helper)
    assert timed_diff.lines == [words.DOC_DIFF_UNCOMPARABLE] and timed_diff.more_count == 0

    docx_old = _make_multipage_docx(tmp_path / "v1.docx", ["Rate is $120"], table=(("Plan", "Cost"), ("Pro", "$10")))
    docx_new = _make_multipage_docx(tmp_path / "v2.docx", ["Rate is $145"], table=(("Plan", "Cost"), ("Pro", "$15")))
    docx_diff = diff.diff_document_paths(docx_old, docx_new)
    assert docx_diff.lines == ["Page 1: changed “$120” to “$145”", "Page 1: changed “$10” to “$15”"]

    pptx_old = tmp_path / "d1.pptx"
    pptx_new = tmp_path / "d2.pptx"
    write_pptx(pptx_old, {"slides": [{"title": "Opening", "points": ["Draft copy"], "notes": "Old note"}, {"title": "Old title"}]})
    write_pptx(pptx_new, {"slides": [{"title": "Opening", "points": ["Final copy"], "notes": "New note"}, {"title": "New title"}]})
    deck_diff = diff.diff_document_paths(pptx_old, pptx_new)
    assert deck_diff.lines == [
        "Slide 1: changed “Draft” to “Final”",
        "Slide 1: speaker notes changed",
        "Slide 2: title changed",
    ]

    # Exact spreadsheet row/cell diff via in-memory revision bytes.
    sheet_old = tmp_path / "p1.xlsx"
    sheet_new = tmp_path / "p2.xlsx"
    base_rows = [["SKU", "Price"]] + [[f"A-{i}", "100.00"] for i in range(2, 16)]
    base_rows[13][1] = "120.00"
    new_rows = [list(r) for r in base_rows]
    new_rows[13][1] = "145.00"
    write_xlsx(sheet_old, [Sheet(name="Prices", rows=base_rows)])
    write_xlsx(sheet_new, [Sheet(name="Prices", rows=new_rows), Sheet(name="Notes", rows=[["Added"]])])
    raw_old, raw_new = sheet_old.read_bytes(), sheet_new.read_bytes()
    assert diff.diff_document_bytes(raw_old, raw_old, path="pricing.xlsx").lines == []
    xls_diff = diff.diff_document_bytes(raw_old, raw_new, path="pricing.xlsx")
    assert xls_diff.lines == ["Sheet Prices, row 14: B14 changed “120.00” to “145.00”", "Sheet Notes: added"]

    csv_old = tmp_path / "c1.csv"
    csv_new = tmp_path / "c2.csv"
    csv_old.write_text("id,val\n1,10\n2,ok\n", encoding="utf-8")
    csv_new.write_text("id,val\n1,20\n2, ok \n", encoding="utf-8")
    assert diff.diff_document_paths(csv_old, csv_new).lines == ["Row 2: B2 changed “10” to “20”", "Row 3: B3 changed"]

    # Cap at 20 lines and count remaining changes in more_count.
    many_old = _make_multipage_docx(tmp_path / "m1.docx", [f"old {i}" for i in range(25)])
    many_new = _make_multipage_docx(tmp_path / "m2.docx", [f"new {i}" for i in range(25)])
    many_diff = diff.diff_document_paths(many_old, many_new)
    assert len(many_diff.lines) == diff.MAX_DIFF_LINES == 20
    assert many_diff.more_count == 5

    # Scrub both learned .env values and unlearned token patterns before truncating snippets.
    values = Values()
    secret_a = "projValSecretAlpha1234567890"
    secret_b = "projValSecretBravo9876543210"
    values.learn(".env", f"API_SECRET={secret_a}\nOTHER_SECRET={secret_b}\n")
    pad = "x" * 70
    sec_old = tmp_path / "s1.docx"
    sec_new = tmp_path / "s2.docx"
    write_docx(
        sec_old,
        {
            "blocks": [
                {"type": "paragraph", "text": f"Start {pad} {secret_a}"},
                {"type": "paragraph", "text": "Token sk_live_unlearned1234567890"},
            ]
        },
    )
    write_docx(
        sec_new,
        {
            "blocks": [
                {"type": "paragraph", "text": f"Start {pad} {secret_b}"},
                {"type": "paragraph", "text": "Token sk_live_replaced9876543210"},
            ]
        },
    )
    scrubbed = diff.diff_document_paths(sec_old, sec_new, scrub=values.out_of)
    joined = "\n".join(scrubbed.lines)
    assert secret_a not in joined and secret_b not in joined
    assert "sk_live_unlearned" not in joined and "sk_live_replaced" not in joined
    assert scrubbed.lines == ["Page 1: changed “(hidden: API_SECRET)” to “(hidden: OTHER_SECRET)”"]

    # Same-label secret rotation and unlearned-only token changes collapse to a plain changed line.
    same_values = Values()
    same_values.learn(".env", f"API_SECRET={secret_a}\nAPI_SECRET={secret_b}\n")
    same_scrubbed = diff.diff_document_paths(sec_old, sec_new, scrub=same_values.out_of)
    assert same_scrubbed.lines == ["Page 1: changed"]

    # Default scrubber also strips unlearned tokens, URL query secrets, spaced assignments, and literal (hidden: ...).
    unlearned = diff.diff_document_paths(
        _make_multipage_docx(tmp_path / "u1.docx", ["Key is plain"]),
        _make_multipage_docx(tmp_path / "u2.docx", ["Key is sk_live_secretvalue9999"]),
    )
    assert "sk_live_secretvalue9999" not in unlearned.lines[0]
    literal_hidden = diff.diff_document_paths(
        _make_multipage_docx(tmp_path / "h1.docx", ["Note: ok"]),
        _make_multipage_docx(tmp_path / "h2.docx", ["Note: (hidden: sk_live_secretvalue9999)"]),
    )
    assert literal_hidden.lines == ["Page 1: changed “ok” to “(hidden: ...)”"]
    literal_hidden_with_scrubber = diff.diff_document_paths(
        _make_multipage_docx(tmp_path / "h3.docx", [f"Note: (hidden: sk_live_secretvalue9999) and {secret_a}"]),
        _make_multipage_docx(tmp_path / "h4.docx", [f"Note: (hidden: sk_live_secretvalue9999) and {secret_b}"]),
        scrub=values.out_of,
    )
    assert "sk_live_secretvalue9999" not in "\n".join(literal_hidden_with_scrubber.lines)
    assert "(hidden: API_SECRET)" in literal_hidden_with_scrubber.lines[0]
    assert "(hidden: OTHER_SECRET)" in literal_hidden_with_scrubber.lines[0]
    extra_secrets = diff.diff_document_paths(
        _make_multipage_docx(tmp_path / "q1.docx", ["URL: none", "Cfg: none"]),
        _make_multipage_docx(tmp_path / "q2.docx", ["URL: https://example.com/?api_key=abc123def456", "Cfg: API_SECRET = supersecret"]),
    )
    assert extra_secrets.lines == [
        "Page 1: changed “none” to “https://example.com/?api_key=...”",
        "Page 2: changed “none” to “API_SECRET = ...”",
    ]
    assert diff.diff_document_bytes(b"bad1", b"bad2", path="broken.docx").lines == [words.DOC_DIFF_UNCOMPARABLE]
    assert diff.diff_document_bytes(b"a", b"b", path="file.bin").lines == [words.DOC_DIFF_UNCOMPARABLE]

    # Symlinks are refused before comparing bytes even when target content matches.
    sym_docx = tmp_path / "sym_same.docx"
    sym_docx.symlink_to(docx_new)
    assert diff.diff_document_paths(sym_docx, docx_new).lines == [words.DOC_DIFF_UNCOMPARABLE]
    assert diff.diff_document_paths(docx_new, sym_docx).lines == [words.DOC_DIFF_UNCOMPARABLE]

    # Added and removed files.
    assert diff.diff_document_paths(None, docx_new).lines == ["Page 1: added"]
    assert diff.diff_document_paths(docx_old, None).lines == ["Page 1: removed"]

    odt, ods, odp = _make_odf_samples(tmp_path)
    assert diff.diff_document_paths(None, odt).lines == ["Page 1: added", "Page 2: added"]
    assert diff.diff_document_paths(None, ods).lines == ["Sheet Prices: added"]
    assert diff.diff_document_paths(None, odp).lines == ["Slide 1: added"]
