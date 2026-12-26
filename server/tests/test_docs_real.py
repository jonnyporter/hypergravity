"""Exercise the packaged protocol through the same Python code as document tools."""
import json
from pathlib import Path
import subprocess

import pytest

from hypergravity_server import words
from hypergravity_server.docs import extract
from hypergravity_server.files.spots import Refused

BUILD = Path(__file__).resolve().parents[2] / "docs-helper/.build"
BIN = next((p for folder in ("debug", "release", "out/Products/Debug", "out/Products/Release")
            if (p := BUILD / folder / "hypergravity-docs").is_file()), None)
pytestmark = pytest.mark.skipif(BIN is None, reason="Run swift build in docs-helper on macOS first")


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("documents")
    # Use Core Graphics so the scan contains no hidden text layer.
    script = folder / "fixtures.swift"
    script.write_text(r"""
import Foundation
import CoreText
import ImageIO

var rect = CGRect(x: 0, y: 0, width: 900, height: 240)
func draw(_ ctx: CGContext, _ text: String) {
    ctx.setFillColor(gray: 1, alpha: 1)
    ctx.fill(rect)
    ctx.setFillColor(gray: 0, alpha: 1)
    ctx.textPosition = CGPoint(x: 48, y: 90)
    let attrs = [NSAttributedString.Key(kCTFontAttributeName as String):
                 CTFontCreateWithName("Helvetica" as CFString, 44, nil)]
    CTLineDraw(CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attrs)), ctx)
}
let bitmap = CGContext(data: nil, width: 900, height: 240, bitsPerComponent: 8, bytesPerRow: 0,
                       space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
draw(bitmap, "MOUNTAIN RIVER")
let image = bitmap.makeImage()!
let png = CGImageDestinationCreateWithURL(URL(fileURLWithPath: "scan.png") as CFURL,
                                          "public.png" as CFString, 1, nil)!
CGImageDestinationAddImage(png, image, nil)
precondition(CGImageDestinationFinalize(png))
for (name, count) in [("many", 300), ("scan", 1), ("locked", 1)] {
    let options: [CFString: Any] = name == "locked"
        ? [kCGPDFContextUserPassword: "test", kCGPDFContextOwnerPassword: "owner"] : [:]
    let ctx = CGContext(URL(fileURLWithPath: name + ".pdf") as CFURL, mediaBox: &rect,
                        options as CFDictionary)!
    for i in 1...count {
        ctx.beginPDFPage(nil)
        if name == "scan" { ctx.draw(image, in: rect) }
        else { draw(ctx, "Quarterly inventory report \(i)") }
        ctx.endPDFPage()
    }
    ctx.closePDF()
}
""")
    subprocess.run(["swift", str(script)], cwd=folder, check=True, timeout=120)
    return folder


def test_slice_and_last_page(files):
    path = files / "many.pdf"
    result = extract.extract_document(path, page_start=2, page_end=300, helper=BIN)
    assert (result.start, result.end, result.total) == (2, 4, 300)
    assert not result.used_ocr
    for n in range(2, 5):
        assert f"inventory report {n}" in result.text
    assert "report 300" in extract.extract_document(path, page_start=300, helper=BIN).text


def test_scanned_page_and_picture(files):
    scan = extract.extract_document(files / "scan.pdf", helper=BIN)
    assert scan.used_ocr and "MOUNTAIN" in scan.text.upper()
    image = extract._call_docs_helper({"do": "ocr_image", "path": str(files / "scan.png")},
                                      helper=BIN, timeout=195)
    assert "RIVER" in image["text"].upper()


def test_password_and_broken(files):
    path = files / "locked.pdf"
    assert extract.pdf_info(path, helper=BIN)["encrypted"]
    with pytest.raises(Refused) as error:
        extract.extract_document(path, helper=BIN)
    assert error.value.detail == words.DOC_ENCRYPTED
    broken = files / "broken.pdf"
    for data in (b"", b"%PDF-1.4\nbroken"):
        broken.write_bytes(data)
        with pytest.raises(Refused) as error:
            extract.pdf_info(broken, helper=BIN)
        assert error.value.status == 400
        assert broken.read_bytes() == data


def test_multiple_requests_and_eof(files):
    request = json.dumps({"id": 9, "do": "pdf_info", "path": str(files / "many.pdf")})
    output = subprocess.check_output([BIN], input="bad\n" + request + "\n" + request,
                                     text=True, timeout=35)
    bad, first, second = map(json.loads, output.splitlines())
    assert bad["why"] == "invalid"
    assert first == second and first["id"] == 9 and first["ok"]["pages"] == 300


def test_timeout_keeps_pipelined_requests_and_cold_scan_gets_more_time(files):
    if "debug" not in str(BIN).lower():
        pytest.skip("The accelerated watchdog clock is available only in a debug build")
    import os
    # Shorten the warm watchdog and insert the same delay on both recognition calls.
    # The first fits the cold budget. The second must time out without losing request 3.
    requests = [
        {"id": n, "do": "pdf_pages", "path": str(files / "scan.pdf"), "progress": True}
        for n in (1, 2)
    ] + [{"id": 3, "do": "pdf_info", "path": str(files / "many.pdf")}]
    result = subprocess.run([BIN], input="".join(json.dumps(r) + "\n" for r in requests),
                            env={**os.environ, "HG_DOCS_TEST_CLOCK": "1"}, timeout=200,
                            stdout=subprocess.PIPE, text=True, check=True)
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    assert [r["id"] for r in replies if "ocr_page" in r] == [1, 2]
    first, second, third = [r for r in replies if "ocr_page" not in r]
    assert first["id"] == 1 and "MOUNTAIN" in first["ok"]["pages"][0]["text"].upper()
    assert second == {"id": 2, "why": "timeout"}
    assert third["id"] == 3 and third["ok"]["pages"] == 300
