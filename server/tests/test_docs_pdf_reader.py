"""The reader for PDFs that Windows and Linux use in place of PDFKit, with files that are written here by hand."""

from __future__ import annotations

import json
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.docs import extract
from hypergravity_server.docs.pdf_reader import seeing, work
from hypergravity_server.docs.pdf_reader.fonts import letter_of
from hypergravity_server.docs.pdf_reader.objects import Document, Reader, Stream

FONT = b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"
LONG_ENOUGH = b"These are enough letters for a page"


def pdf(*objects: bytes, extra: bytes = b"") -> bytes:
    """The objects from number 1 on. The first one is the catalog."""
    out, places = bytearray(b"%PDF-1.7\n"), []
    for number, one in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, one)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % place for place in places)
    return bytes(out + b"trailer\n<</Size %d/Root 1 0 R%s>>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, extra, start))


def stream(data: bytes, about: bytes = b"") -> bytes:
    return b"<</Length %d%s>>\nstream\n%s\nendstream" % (len(data), about, data)


def one_page(content: bytes, *more: bytes, about: bytes = b"", font: bytes = FONT, extra: bytes = b"") -> bytes:
    return pdf(
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1/Resources<</Font<</F1 5 0 R>>/XObject<</X 6 0 R>>>>>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R>>",
        stream(content, about), font, *more, extra=extra,
    )  # fmt: skip


def ask(path: Path, do: str = "pdf_pages", **more: Any) -> dict[str, Any]:
    return work.Work().answer(json.dumps({"id": 7, "do": do, "path": str(path), **more}).encode())


def text(tmp_path: Path, data: bytes, monkeypatch: pytest.MonkeyPatch) -> str:
    def nobody(*_: Any, **__: Any) -> str:
        raise seeing.CannotSee

    monkeypatch.setattr(work, "read_picture", nobody)
    (tmp_path / "a.pdf").write_bytes(data)
    return ask(tmp_path / "a.pdf")["ok"]["pages"][0]["text"]


def test_words_lines_and_columns_stay_apart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    content = (
        b"BT /F1 12 Tf 50 700 Td [(Quar) 15 (terly) -300 (report)] TJ 0 -20 Td (caf\\351 \\223ok\\224 \\(1\\)) Tj "
        b"1 0 0 1 50 640 Tm (SKU) Tj 1 0 0 1 200 640 Tm (Price) Tj ET\n"
        b"BI /W 1 /H 1 /BPC 8 ID \x00(Tj) EI q BT /F1 12 Tf 50 600 Td (After a picture) Tj ET Q"
    )
    assert text(tmp_path, one_page(content), monkeypatch) == "Quarterly report\ncafé “ok” (1)\nSKU\tPrice\nAfter a picture"


def test_packed_and_repeated_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    content = b"BT /F1 12 Tf 50 700 Td (Packed) Tj ET /X Do /X Do"
    form = stream(b"BT /F1 12 Tf 50 650 Td (In a form) Tj ET /X Do", b"/Type/XObject/Subtype/Form")
    found = text(tmp_path, one_page(zlib.compress(content), form, about=b"/Filter/FlateDecode"), monkeypatch)
    assert found.startswith("Packed\nIn a form\n")


def test_letters_come_from_the_font(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    meaning = b"1 begincodespacerange <0000> <ffff> endcodespacerange 1 beginbfchar <0003> <D83DDE00> endbfchar 1 beginbfrange <0010> <0012> <0430> endbfrange"
    font = (
        b"<</Type/Font/Subtype/Type0/Encoding/Identity-H/ToUnicode 6 0 R"
        b"/DescendantFonts[<</Type/Font/Subtype/CIDFontType2/DW 500/W[16[600 600] 18 18 700]>>]>>"
    )
    assert text(tmp_path, one_page(b"BT /F1 12 Tf 50 700 Td <0010001100120003> Tj ET", stream(meaning), font=font), monkeypatch) == "абв😀"
    small = b"<</Type/Font/Subtype/Type1/BaseFont/X/Encoding<</Differences[1/Eacute/fi 3/uni20AC/alpha]>>>>"
    assert text(tmp_path, one_page(b"BT /F1 12 Tf 50 700 Td (\\001\\002\\003\\004) Tj ET", font=small), monkeypatch) == "Éfi€α"
    assert [letter_of(name) for name in ("Zcaron", "f_i", "a.alt", "u1F600", "nothing-known")] == ["Ž", "fi", "a", "😀", ""]


def test_newer_files_keep_objects_in_streams(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inside = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
              b"<</Type/Page/Parent 2 0 R/Contents 5 0 R/Resources<</Font<</F1 4 0 R>>>>>>", FONT]  # fmt: skip
    heads, body = b"", b""
    for number, one in enumerate(inside, 1):
        heads += b"%d %d " % (number, len(body))
        body += one + b" "
    out, places = bytearray(b"%PDF-1.7\n"), {}
    for number, one in ((5, stream(b"BT /F1 12 Tf 9 9 Td (Newer) Tj ET")),
                        (6, stream(zlib.compress(heads + body), b"/Type/ObjStm/N 4/First %d/Filter/FlateDecode" % len(heads)))):  # fmt: skip
        places[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, one)
    rows = [bytes([2, 0, 6, index]) for index in range(4)] + [bytes([1, *places[n].to_bytes(2, "big"), 0]) for n in (5, 6)]
    # Each row is written as the difference to the one above it.
    packed, above = b"", bytes(4)
    for row in rows:
        packed += b"\x02" + bytes((one - up) % 256 for one, up in zip(row, above, strict=True))
        above = row
    start = len(out)
    about = b"/Type/XRef/Size 7/Index[1 6]/W[1 2 1]/Root 1 0 R/Filter/FlateDecode/DecodeParms<</Predictor 12/Columns 4>>"
    out += b"7 0 obj\n%s\nendobj\nstartxref\n%d\n%%%%EOF" % (stream(zlib.compress(packed), about), start)
    whole = Document.read(bytes(out))
    assert whole.about["Size"] == 7 and len(whole.pages()) == 1
    assert text(tmp_path, bytes(out), monkeypatch) == "Newer"
    # Cut off, as after a broken download. It goes through all of it then.
    assert text(tmp_path, bytes(out[:start]), monkeypatch) == "Newer"


def test_other_ways_to_pack() -> None:
    def unpacked(name: str, data: bytes) -> bytes:
        return Stream({"Filter": name}, data).data()

    assert unpacked("LZWDecode", bytes([0x80, 0x0B, 0x60, 0x50, 0x22, 0x0C, 0x0C, 0x85, 0x01])) == b"-----A---B"
    assert unpacked("ASCIIHexDecode", b"48 65 6C6C 6f>") == b"Hello"
    assert unpacked("ASCII85Decode", b"<~87cURDZ~>") == b"Hello"
    assert unpacked("RunLengthDecode", bytes([1, 65, 66, 254, 67, 128])) == b"ABCCC"
    assert unpacked("DCTDecode", b"picture") == b""
    assert Reader(b"<</A(\\101\\\nb(c))/B#20C -.5/D[1 0 R null true]>>").value()["A"] == b"Ab(c)"


def test_what_the_mac_says_about_files_it_cannot_read(tmp_path: Path) -> None:
    good = one_page(b"BT /F1 12 Tf 50 700 Td (%s) Tj ET" % LONG_ENOUGH, extra=b"/Info<</Title(\xfe\xff\x00\xdc)>>")
    path = tmp_path / "a.pdf"
    path.write_bytes(good)
    assert ask(path, "pdf_info") == {"id": 7, "ok": {"pages": 1, "encrypted": False, "title": "Ü"}}
    assert ask(path, start=1, end=9)["ok"] == {"pages": [{"page": 1, "text": LONG_ENOUGH.decode(), "used_ocr": False}], "total": 1}
    assert [ask(path, **pages)["why"] for pages in ({"start": 2}, {"start": 1, "end": 51}, {"start": -1})] == ["invalid", "limit", "invalid"]
    assert ask(path, "delete")["why"] == "invalid"
    assert work.Work().answer(b"no json") == {"id": 0, "why": "invalid"}
    path.write_bytes(one_page(b"", extra=b"/Encrypt<</Filter/Standard>>"))
    assert ask(path, "pdf_info")["ok"] == {"pages": 0, "encrypted": True}
    assert ask(path)["why"] == "encrypted"
    for broken in (b"", b"no pdf", b"%PDF-1.7\nnothing in here", b"%PDF-1.4\n1 0 obj\n<</Type/Catalog/Pages 1 0 R>>\nendobj\n" + b"[" * 5000):
        path.write_bytes(broken)
        assert ask(path)["why"] == "unreadable"
    assert ask(tmp_path)["why"] == ask(tmp_path / "missing.pdf")["why"] == "unreadable"


def test_scans_are_read_as_pictures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "scan.pdf"
    path.write_bytes(one_page(b"BT /F1 12 Tf 50 700 Td (p. 4) Tj ET"))
    seen: list[Any] = []

    def read_picture(name: str, page: int | None = None, *, patience: float) -> str:
        seen.append((name, page, patience))
        return "Invoice 4711"

    monkeypatch.setattr(work, "read_picture", read_picture)
    assert ask(path, progress=True)["ok"]["pages"] == [{"page": 1, "text": "Invoice 4711", "used_ocr": True}]
    assert json.loads(capfd.readouterr().out) == {"id": 7, "ocr_page": 1}
    assert seen == [(str(path), 1, 180.0)]

    def nobody(*_: Any, **__: Any) -> str:
        raise seeing.CannotSee

    monkeypatch.setattr(work, "read_picture", nobody)
    assert ask(path)["ok"]["pages"] == [{"page": 1, "text": "p. 4", "used_ocr": False}]
    assert ask(path, "ocr_image")["why"] == "ocr"

    def slow(*_: Any, **__: Any) -> str:
        raise TimeoutError

    monkeypatch.setattr(work, "read_picture", slow)
    assert ask(path)["why"] == "timeout"


@pytest.mark.skipif(sys.platform == "darwin", reason="A Mac reads PDFs with its own parts")
def test_a_pdf_opens_without_anything_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HYPERGRAVITY_DOCS", raising=False)
    path = tmp_path / "Übersicht 1.pdf"
    path.write_bytes(one_page(b"BT /F1 12 Tf 50 700 Td (%s) Tj ET" % LONG_ENOUGH))
    assert extract.pdf_info(path)["pages"] == 1
    assert LONG_ENOUGH.decode() in extract.extract_document(path).text


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows reads pictures by itself")
def test_windows_reads_a_scan(tmp_path: Path) -> None:
    path = tmp_path / "scan.pdf"
    # Drawn with a font of a reader and then hidden from the text: the page is all there is to go by.
    path.write_bytes(one_page(b"BT /F1 48 Tf 50 600 Td (Invoice 4711) Tj ET"))
    start = Path(work.__file__).with_name("start.py")
    asked = json.dumps({"id": 1, "do": "pdf_pages", "path": str(path), "ocr": True}).encode() + b"\n"
    done = subprocess.run([sys.executable, "-I", "-S", "-B", str(start)], input=asked, capture_output=True, check=True, timeout=60)
    answer = json.loads(done.stdout)
    if answer.get("why") == "ocr":
        pytest.skip("No language of this account can be read from pictures")
    assert answer["ok"]["pages"] == [{"page": 1, "text": "Invoice 4711", "used_ocr": True}]
