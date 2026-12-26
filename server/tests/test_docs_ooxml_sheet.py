"""Tests for the stdlib OOXML `.xlsx` writer."""

from __future__ import annotations

import errno
import io
import math
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from hypergravity_server.docs.ooxml_read import (
    detect_format,
    iter_sheet_rows,
    list_sheets,
    read_document,
    read_table_page,
)
from hypergravity_server.docs.ooxml_safe import Limits, OOXMLSafeError, local_name, open_safe_zip
from hypergravity_server.docs.ooxml_write_sheet import (
    FORMAT_CURRENCY,
    FORMAT_DATE,
    FORMAT_DATETIME,
    FORMAT_DECIMAL,
    FORMAT_PERCENT,
    FORMAT_PERCENT_DECIMAL,
    FORMAT_TIME,
    Cell,
    Sheet,
    column_letter,
    excel_serial,
    write_xlsx,
    write_xlsx_bytes,
)

_NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _parse_parts(data: bytes) -> tuple[dict[str, ET.Element], list[str]]:
    with open_safe_zip(io.BytesIO(data)) as archive:
        names = list(archive.names)
        parsed = {name: archive.parse_xml(name) for name in names if name.endswith(".xml") or name.endswith(".rels")}
        return parsed, names


def _styles_maps(styles: ET.Element) -> tuple[dict[int, str], list[ET.Element]]:
    custom = {
        int(el.attrib["numFmtId"]): el.attrib["formatCode"]
        for el in styles.findall("s:numFmts/s:numFmt", _NS)
    }
    xfs = styles.findall("s:cellXfs/s:xf", _NS)
    return custom, xfs


def test_column_letter_and_excel_serial_boundaries() -> None:
    assert [column_letter(i) for i in (1, 26, 27, 52, 53, 702, 703, 16_384)] == [
        "A", "Z", "AA", "AZ", "BA", "ZZ", "AAA", "XFD",
    ]
    for bad in (0, -1, 16_385, True, "1"):
        with pytest.raises(ValueError):
            column_letter(bad)  # type: ignore[arg-type]

    assert excel_serial(date(1900, 1, 1)) == 1.0
    assert excel_serial(date(1900, 2, 28)) == 59.0
    assert excel_serial(date(1900, 3, 1)) == 61.0
    assert excel_serial(date(2000, 1, 1)) == 36_526.0
    assert excel_serial(date(2026, 12, 26)) == 46_382.0
    assert excel_serial(datetime(2026, 12, 26, 12, 0, 0)) == 46_382.5
    assert excel_serial(datetime(2026, 12, 26, 14, 0, 0, tzinfo=timezone(timedelta(hours=2)))) == 46_382.5
    assert excel_serial(time(6, 0, 0)) == 0.25

    with pytest.raises(ValueError):
        excel_serial(date(1899, 12, 31))
    with pytest.raises(ValueError):
        excel_serial(time(9, 0, 0, tzinfo=timezone.utc))


def test_xlsx_values_formulas_formats_dates_percent_and_widths(tmp_path: Path) -> None:
    sheets = [
        Sheet(
            name="Prices",
            column_widths={3: 14.5, 1: 22, 2: 12},
            rows=[
                ["Item", "Qty", "Price", "Margin", "Updated", "At", "Active", "Total", "FormulaTxt", "Cached", "Flag"],
                [
                    "  Plan <A> & \"B\"\nLine 2",
                    2,
                    Cell(145.5, number_format=FORMAT_CURRENCY),
                    Cell(0.25, number_format=FORMAT_PERCENT),
                    date(2026, 12, 26),
                    datetime(2026, 12, 26, 12, 0, 0),
                    True,
                    Cell(formula="=B2*C2", number_format="#,##0.00"),
                    "=SUM(B2:B3)",
                    Cell(formula='A2&"!"', value="ok"),
                    Cell(formula="B2>1", value=True),
                ],
                [
                    "Widget",
                    Decimal("3.50"),
                    Cell(-0.0, number_format=FORMAT_DECIMAL),
                    Cell(0.125, number_format="0.0%"),
                    Cell(date(2026, 1, 15), number_format="mmm-yy"),
                    time(6, 0, 0),
                    False,
                    Cell(formula="SUM(B2:B3)", value=5.5, number_format=FORMAT_PERCENT_DECIMAL),
                    None,
                    Cell(value=None, number_format=FORMAT_PERCENT),
                    "",
                ],
                [],
                ["After gap", 1],
                [None, ""],
            ],
        ),
        Sheet(name="Empty"),
    ]

    path = write_xlsx(tmp_path / "report.xlsx", sheets)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["report.xlsx"]
    assert detect_format(path) == "xlsx"
    assert list_sheets(path) == ["Prices", "Empty"]

    parts, names = _parse_parts(path.read_bytes())
    assert set(names) == {
        "[Content_Types].xml",
        "_rels/.rels",
        "xl/workbook.xml",
        "xl/_rels/workbook.xml.rels",
        "xl/styles.xml",
        "xl/worksheets/sheet1.xml",
        "xl/worksheets/sheet2.xml",
    }

    assert parts["xl/workbook.xml"].find("s:workbookPr", _NS).attrib["date1904"] == "0"  # type: ignore[union-attr]
    assert parts["xl/workbook.xml"].find("s:calcPr", _NS).attrib["fullCalcOnLoad"] == "1"  # type: ignore[union-attr]
    styles = parts["xl/styles.xml"]
    assert [local_name(child.tag) for child in styles] == [
        "numFmts", "fonts", "fills", "borders", "cellStyleXfs", "cellXfs", "cellStyles", "dxfs", "tableStyles",
    ]
    fills = styles.findall("s:fills/s:fill/s:patternFill", _NS)
    assert [f.attrib["patternType"] for f in fills] == ["none", "gray125"]
    custom_fmts, xfs = _styles_maps(styles)
    assert set(custom_fmts.values()) == {
        FORMAT_CURRENCY, FORMAT_DATE, FORMAT_DATETIME, "0.0%", FORMAT_TIME,
    }
    assert all(fmt_id >= 164 for fmt_id in custom_fmts)
    xf_num_fmts = {int(xf.attrib["numFmtId"]) for xf in xfs}
    assert {0, 4, 9, 10, 17}.issubset(xf_num_fmts)
    assert len(xfs) == len(xf_num_fmts)

    ws1 = parts["xl/worksheets/sheet1.xml"]
    assert [local_name(child.tag) for child in ws1] == [
        "dimension", "sheetViews", "sheetFormatPr", "cols", "sheetData",
    ]
    assert ws1.find("s:dimension", _NS).attrib["ref"] == "A1:K5"  # type: ignore[union-attr]
    cols = [(int(c.attrib["min"]), int(c.attrib["max"]), c.attrib["width"], c.attrib["customWidth"]) for c in ws1.findall("s:cols/s:col", _NS)]
    assert cols == [(1, 1, "22", "1"), (2, 2, "12", "1"), (3, 3, "14.5", "1")]

    cells = {el.attrib["r"]: el for el in ws1.findall("s:sheetData/s:row/s:c", _NS)}
    a2_t = cells["A2"].find("s:is/s:t", _NS)
    assert cells["A2"].attrib["t"] == "inlineStr"
    assert a2_t is not None and a2_t.attrib["{http://www.w3.org/XML/1998/namespace}space"] == "preserve"
    assert a2_t.text == '  Plan <A> & "B"\nLine 2'
    assert cells["I2"].attrib["t"] == "inlineStr"
    assert cells["I2"].find("s:f", _NS) is None
    assert cells["I2"].find("s:is/s:t", _NS).text == "=SUM(B2:B3)"  # type: ignore[union-attr]
    assert cells["C3"].find("s:v", _NS).text == "0"  # type: ignore[union-attr]
    assert cells["B3"].find("s:v", _NS).text == "3.50"  # type: ignore[union-attr]
    assert cells["E2"].find("s:v", _NS).text == "46382"  # type: ignore[union-attr]
    assert cells["F2"].find("s:v", _NS).text == "46382.5"  # type: ignore[union-attr]
    assert cells["F3"].find("s:v", _NS).text == "0.25"  # type: ignore[union-attr]
    assert cells["H2"].find("s:f", _NS).text == "B2*C2"  # type: ignore[union-attr]
    assert cells["H2"].find("s:v", _NS) is None
    assert cells["J2"].attrib["t"] == "str"
    assert cells["J2"].find("s:v", _NS).text == "ok"  # type: ignore[union-attr]
    assert cells["K2"].attrib["t"] == "b"
    assert cells["K2"].find("s:v", _NS).text == "1"  # type: ignore[union-attr]
    assert "J3" in cells and cells["J3"].find("s:v", _NS) is None
    assert int(xfs[int(cells["D2"].attrib["s"])].attrib["numFmtId"]) == 9
    assert int(xfs[int(cells["H3"].attrib["s"])].attrib["numFmtId"]) == 10
    assert int(xfs[int(cells["E3"].attrib["s"])].attrib["numFmtId"]) == 17

    # Row 4 is kept as an empty row element; trailing row 6 is omitted.
    rows_attr = [r.attrib["r"] for r in ws1.findall("s:sheetData/s:row", _NS)]
    assert rows_attr == ["1", "2", "3", "4", "5"]

    ws2 = parts["xl/worksheets/sheet2.xml"]
    assert ws2.find("s:dimension", _NS).attrib["ref"] == "A1"  # type: ignore[union-attr]
    assert ws2.find("s:cols", _NS) is None

    page = read_table_page(path, sheet="Prices")
    assert page.headers[0] == "Item"
    assert page.rows[0][6] == "TRUE"
    assert page.rows[0][7] == "=B2*C2"
    assert page.rows[0][8] == "=SUM(B2:B3)"
    assert page.rows[0][9] == "ok"
    assert page.rows[1][6] == "FALSE"
    assert page.rows[1][7] == "5.5"
    assert page.rows[2] == [""] * 11
    assert page.rows[3][:2] == ["After gap", "1"]
    assert page.total_rows == 4

    empty_page = read_table_page(path, sheet="Empty")
    assert (empty_page.headers, empty_page.rows, empty_page.total_rows) == ([], [], 0)
    assert list(iter_sheet_rows(path, sheet="Empty")) == []
    assert read_document(path).format == "xlsx"


def test_builtin_only_workbook_omits_numfmts_and_deduplicates_styles() -> None:
    data = write_xlsx_bytes([
        Sheet(name="Summary", rows=[[Cell(0.5, number_format=FORMAT_PERCENT), Cell(0.25, number_format=FORMAT_PERCENT)]]),
    ])
    parts, _ = _parse_parts(data)
    assert parts["xl/workbook.xml"].find("s:calcPr", _NS) is None
    styles = parts["xl/styles.xml"]
    assert styles.find("s:numFmts", _NS) is None
    assert len(styles.findall("s:cellXfs/s:xf", _NS)) == 2


def test_highly_compressible_sheet_cr_roundtrip_and_trailing_empty(tmp_path: Path) -> None:
    big = "A" * 200_000
    data = write_xlsx_bytes([Sheet(name="S", rows=[[big]])])
    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        assert zf.getinfo("xl/worksheets/sheet1.xml").compress_type == zipfile.ZIP_STORED
    path = tmp_path / "big.xlsx"
    path.write_bytes(data)
    assert list_sheets(path) == ["S"]
    page = read_table_page(path, sheet="S")
    assert (page.headers, page.truncated_cells, page.total_cols) == (["A" * 2_000], 1, 1)
    assert read_document(path).format == "xlsx"
    parts, _ = _parse_parts(data)
    assert parts["xl/worksheets/sheet1.xml"].find("s:sheetData/s:row/s:c/s:is/s:t", _NS).text == big  # type: ignore[union-attr]

    cr_path = tmp_path / "cr.xlsx"
    write_xlsx(cr_path, [Sheet(name="S", rows=[["Header"], ["a\r\nb"], ["c\rd"]] + [[]] * 200)])
    cr_page = read_table_page(cr_path, sheet="S")
    assert cr_page.rows == [["a\r\nb"], ["c\rd"]]
    assert cr_page.total_rows == 2
    cr_parts, _ = _parse_parts(cr_path.read_bytes())
    assert [r.attrib["r"] for r in cr_parts["xl/worksheets/sheet1.xml"].findall("s:sheetData/s:row", _NS)] == [
        "1", "2", "3",
    ]


def test_validation_limits_and_atomic_write(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        write_xlsx_bytes([])

    for bad_name in (
        "", "   ", "a" * 32, "\U0001f4ca" * 20, "Q1\nSales", "Q1\rSales", "Q1\tSales",
        "a/b", "a\\b", "a?b", "a*b", "a[b]", "a:b", "'lead", "trail'", "history",
    ):
        with pytest.raises(ValueError):
            write_xlsx_bytes([Sheet(name=bad_name)])

    with pytest.raises(ValueError):
        write_xlsx_bytes([Sheet(name="Data"), Sheet(name="data")])

    for bad_formula in ("", "   ", "=", "  =  ", "==A1", "A1\x00", "A1\ufffe"):
        with pytest.raises(ValueError):
            write_xlsx_bytes([Sheet(name="S", rows=[[Cell(formula=bad_formula)]])])

    for bad_num in (math.nan, math.inf, -math.inf, Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(ValueError):
            write_xlsx_bytes([Sheet(name="S", rows=[[bad_num]])])

    for bad_text in ("a\x00b", "a\x07b", "a\ud800b", "a\ufffeb", "a\uffffb"):
        with pytest.raises(ValueError):
            write_xlsx_bytes([Sheet(name="S", rows=[[bad_text]])])

    with pytest.raises(ValueError):
        write_xlsx_bytes([Sheet(name="S", rows=[[Cell(1, number_format="0\uffff")]])])

    with pytest.raises(TypeError):
        write_xlsx_bytes([Sheet(name="S", rows=[[object()]])])  # type: ignore[list-item]

    for bad_widths in (
        {0: 10}, {True: 10}, {"1": 10, 2: 12}, {1: 0}, {1: -5}, {1: 256}, {1: math.inf}, {1: True},
    ):
        with pytest.raises(ValueError):
            write_xlsx_bytes([Sheet(name="S", column_widths=bad_widths)])  # type: ignore[arg-type]

    with pytest.raises(OOXMLSafeError) as exc:
        write_xlsx_bytes([Sheet(name="S", rows=[[1, 2, 3]])], limits=Limits(max_cols=2))
    assert exc.value.reason == "size"

    with pytest.raises(OOXMLSafeError) as exc:
        write_xlsx_bytes([Sheet(name="S", rows=[[i] for i in range(10)])], limits=Limits(max_rows=5))
    assert exc.value.reason == "size"

    with pytest.raises(OOXMLSafeError) as exc:
        write_xlsx_bytes([Sheet(name="A"), Sheet(name="B")], limits=Limits(max_entries=6))
    assert exc.value.reason == "entries"

    with pytest.raises(OOXMLSafeError) as exc:
        write_xlsx_bytes([Sheet(name="S", rows=[["x" * 100]])], limits=Limits(max_xml_bytes=80))
    assert exc.value.reason == "size"

    # Sheet 1 fails serialization before sheet 2 is built.
    with pytest.raises(OOXMLSafeError) as exc:
        write_xlsx_bytes(
            [Sheet(name="Big", rows=[["x" * 1_500]]), Sheet(name="Bad", rows=[[math.nan]])],
            limits=Limits(max_xml_bytes=1_000),
        )
    assert exc.value.reason == "size"

    target = tmp_path / "keep.xlsx"
    target.write_bytes(b"original")
    with pytest.raises(ValueError):
        write_xlsx(target, [Sheet(name="S", rows=[[math.nan]])])
    assert target.read_bytes() == b"original"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.xlsx"]

    write_xlsx(target, [Sheet(name="New", rows=[["updated"]])])
    assert list_sheets(target) == ["New"]
    assert read_table_page(target).headers == ["updated"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.xlsx"]

    long_target = tmp_path / ("a" * 245 + ".xlsx")
    write_xlsx(long_target, [Sheet(name="Long", rows=[["ok"]])])
    assert read_table_page(long_target).headers == ["ok"]

    link = tmp_path / "alias.xlsx"
    link.symlink_to(target)
    with pytest.raises(OSError) as link_exc:
        write_xlsx(link, [Sheet(name="S")])
    assert link_exc.value.errno == errno.ELOOP
    assert list_sheets(target) == ["New"]
