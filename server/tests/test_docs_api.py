"""Tests for preview metadata, raw Range streams, paged tables, archives, and MCP App routes."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import tarfile
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

# Import main before office/docs so agents initializes before git_work's adapter import.
from hypergravity_server.main import create_app
from hypergravity_server import platform, words
from hypergravity_server.config import ServerConfig, decode_key
from hypergravity_server.docs import api as docs_api
from hypergravity_server.docs import archives, ooxml_safe, tables
from hypergravity_server.docs.ooxml_write_doc import write_docx
from hypergravity_server.docs.ooxml_write_sheet import Sheet, write_xlsx
from hypergravity_server.docs.ooxml_write_slides import write_pptx
from hypergravity_server.files.pages import kind_of, preview_kind_of
from hypergravity_server.files.saving import MOST_TO_CHANGE
from hypergravity_server.mcp_client import HttpMcpClient
from hypergravity_server.mcp_secrets import McpSecrets, SecretValues
from hypergravity_server.rights import route_scopes
from hypergravity_server.tools_store import ServerRecord, ToolRecord
from office import make_repo, own_surroundings
from support.programs import script_program
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient

__all__ = ["own_surroundings"]


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg_path = tmp_path / "home" / "config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text('{"token":"' + "a" * 32 + '"}\n', encoding="utf-8")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    monkeypatch.delenv("HYPERGRAVITY_DOCS", raising=False)
    return cfg_path


def _make_app(tmp_path: Path, *, listener: Any = None) -> Any:
    cfg = ServerConfig(token="a" * 32, default_workspace=str(tmp_path))
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    return create_app(
        config=cfg,
        lmstudio=models,
        network=listener,
        enable_mdns=False,
        enable_wormhole=False,
    )


def _new_session(client: TestClient, repo: Path) -> str:
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "title": "Docs"})
    assert made.status_code in (200, 201), made.text
    return str(made.json()["id"])


def _assert_preview_headers(headers: Any) -> None:
    assert headers.get("cache-control") == "no-store"
    assert headers.get("x-content-type-options") == "nosniff"


def _make_fake_docs_helper(tmp_path: Path) -> Path:
    script = tmp_path / "hypergravity-docs"
    code = f"""#!{sys.executable}
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    rid = req["id"]
    if req["do"] == "pdf_info":
        reply = {{"id": rid, "ok": {{"pages": 7, "encrypted": False, "title": "Quarterly Report"}}}}
    else:
        reply = {{"id": rid, "error": "Unsupported"}}
    sys.stdout.write(json.dumps(reply) + "\\n")
    sys.stdout.flush()
"""
    return script_program(script, code)


def _make_zip_with_cases(path: Path) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("notes/readme.txt", "hello archive\n")
        zf.writestr(".env", "API_TOKEN=supersecret123456\n")
        zf.writestr("data.bin", b"\x00\x01\x02\x03")
        zf.writestr("../escape.txt", "nope")
        zf.writestr("/abs.txt", "nope")
        link = zipfile.ZipInfo("link.txt")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link, "../outside")
        bomb = zipfile.ZipInfo("bomb.txt")
        bomb.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(bomb, b"A" * 20_000)


def _make_tar_gz(path: Path) -> None:
    import io

    with tarfile.open(path, "w:gz") as tf:
        payload = b"from tar\n"
        info = tarfile.TarInfo("dir/item.txt")
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
        sym = tarfile.TarInfo("dir/sym")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)


def _mcp_transport(
    tools_payload: list[dict[str, Any]],
    resource_reply: dict[str, Any],
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        msg = json.loads(request.content.decode("utf-8"))
        method = msg.get("method")
        mid = msg.get("id")
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            result: dict[str, Any] = {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "serverInfo": {"name": "Board"},
            }
        elif method == "tools/list":
            result = {"tools": tools_payload}
        elif method == "resources/read":
            result = resource_reply
        else:
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Unknown"}},
            )
        body = json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}, ensure_ascii=True).encode("utf-8")
        return httpx.Response(200, content=body, headers={"content-type": "application/json"})

    return httpx.MockTransport(handler)


@pytest.fixture
def mac(tmp_path: Path) -> Iterator[tuple[TestClient, Path, str]]:
    app = _make_app(tmp_path)
    repo = make_repo(tmp_path / "project")
    with TestClient(app, headers={"Authorization": f"Bearer {'a' * 32}"}, client=("127.0.0.1", 50_000)) as client:
        yield client, repo, _new_session(client, repo)


def test_preview_routes_declare_look_scope(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    expected = {
        "/api/files/open",
        "/api/files/raw",
        "/api/files/table",
        "/api/files/archive",
        "/api/files/archive/entry",
        "/api/tools/mcp-app",
    }
    found = {
        route.path: route_scopes(route)
        for route in app.routes
        if getattr(route, "path", None) in expected
    }
    assert set(found) == expected
    assert all(scopes == ["look"] for scopes in found.values())


def test_open_preview_kinds_doc_meta_and_csv_as_text(
    mac: tuple[TestClient, Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, sid = mac
    here = {"session": sid}

    # Large PDF (> 5 MB) keeps kind="pdf" and why_not="binary" instead of becoming "large".
    big_pdf = repo / "big.pdf"
    big_pdf.write_bytes(b"%PDF-1.7\n" + b"0" * (6 * 1024 * 1024))
    big_video = repo / "clip.mp4"
    big_video.write_bytes(b"\x00\x00\x00\x18ftyp" + b"x" * (6 * 1024 * 1024))
    (repo / "sound.mp3").write_bytes(b"ID3" + b"\x00" * 64)
    (repo / "legacy.doc").write_bytes(b"\xd0\xcf\x11\xe0" + b"\x00" * 64)
    (repo / "server.key").write_text("PRIVATE\n", encoding="utf-8")
    (repo / "bundle.7z").write_bytes(b"7z\xbc\xaf\x27\x1c")
    write_docx(repo / "report.docx", {"title": "Report", "blocks": [{"type": "paragraph", "text": "Hello"}]})
    write_pptx(repo / "deck.pptx", {"title": "Deck", "slides": [{"title": "Intro"}, {"title": "Data"}]})
    write_xlsx(repo / "prices.xlsx", [Sheet("Sheet1", [["A"], ["1"]]), Sheet("Prices", [["SKU", "Price"], ["A-1", 10]])])
    _make_zip_with_cases(repo / "pack.zip")
    _make_tar_gz(repo / "pack.tar.gz")

    small_csv = repo / "small.csv"
    small_csv.write_text("sku,price\nA-1,10\nA-2,20\n", encoding="utf-8")
    small_tsv = repo / "small.tsv"
    small_tsv.write_text("sku\tprice\nB-1\t30\n", encoding="utf-8")
    big_csv = repo / "huge.csv"
    big_csv.write_bytes(b"a,b\n" + b"1,2\n" * ((MOST_TO_CHANGE // 4) + 100))

    helper = _make_fake_docs_helper(tmp_path)
    monkeypatch.setenv("HYPERGRAVITY_DOCS", str(helper))

    def fail_reopen(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("reopened by path")

    monkeypatch.setattr(tables, "_open_regular", fail_reopen)
    monkeypatch.setattr(archives, "_open_regular", fail_reopen)
    monkeypatch.setattr(ooxml_safe, "_open_regular_file", fail_reopen)

    # /api/files/names and kind_of keep only the original 6 kinds for older apps and _after_run.
    assert kind_of("small.csv") == "text" and preview_kind_of("small.csv") == "table"
    assert kind_of("report.docx") == "text" and preview_kind_of("report.docx") == "document"
    names_resp = client.get("/api/files/names", params={**here, "query": "", "limit": 50})
    assert names_resp.status_code == 200
    allowed_kinds = {"text", "env", "secret", "picture", "binary", "large"}
    assert all(item["kind"] in allowed_kinds for item in names_resp.json()["files"])
    for ext_query in ("big.pdf", "small.csv", "report.docx", "sound.mp3", "clip.mp4", "pack.zip"):
        found = client.get("/api/files/names", params={**here, "query": ext_query}).json()["files"]
        assert found and all(item["kind"] == "text" for item in found), ext_query

    def opened(path: str, *, as_text: bool = False, status: int = 200) -> dict[str, Any]:
        resp = client.get("/api/files/open", params={**here, "path": path, "as_text": as_text})
        assert resp.status_code == status, resp.text
        _assert_preview_headers(resp.headers)
        return resp.json()

    pdf = opened("big.pdf")
    assert (pdf["kind"], pdf["why_not"], pdf["can_write"], pdf["text"]) == ("pdf", "binary", False, None)
    assert pdf["doc_meta"]["format"] == "pdf" and pdf["doc_meta"]["pages"] == 7
    assert pdf["doc_meta"]["can_extract_text"] is True and pdf["doc_meta"]["can_edit_as_text"] is False

    video = opened("clip.mp4")
    assert (video["kind"], video["why_not"]) == ("video", "binary")
    assert video["doc_meta"]["format"] == "mp4" and video["doc_meta"]["can_extract_text"] is False

    audio = opened("sound.mp3")
    assert (audio["kind"], audio["doc_meta"]["format"]) == ("audio", "mp3")

    doc = opened("report.docx")
    assert (doc["kind"], doc["doc_meta"]["format"], doc["doc_meta"]["pages"]) == ("document", "docx", 1)
    assert doc["doc_meta"]["can_extract_text"] is True

    deck = opened("deck.pptx")
    assert (deck["kind"], deck["doc_meta"]["format"], deck["doc_meta"]["pages"]) == ("document", "pptx", 2)

    legacy = opened("legacy.doc")
    assert (legacy["kind"], legacy["doc_meta"]["format"], legacy["doc_meta"]["can_extract_text"]) == (
        "document",
        "doc",
        False,
    )
    assert opened("server.key")["kind"] == "secret"

    xlsx = opened("prices.xlsx")
    assert xlsx["kind"] == "table" and xlsx["doc_meta"]["sheets"] == ["Sheet1", "Prices"]
    assert xlsx["doc_meta"]["can_preview_table"] is True and xlsx["doc_meta"]["can_edit_as_text"] is False
    assert opened("prices.xlsx", as_text=True)["kind"] == "table"

    zip_meta = opened("pack.zip")
    assert (zip_meta["kind"], zip_meta["doc_meta"]["format"], zip_meta["doc_meta"]["entry_count"]) == (
        "archive",
        "zip",
        7,
    )
    tar_meta = opened("pack.tar.gz")
    assert (tar_meta["kind"], tar_meta["doc_meta"]["format"], tar_meta["doc_meta"]["entry_count"]) == (
        "archive",
        "tar.gz",
        2,
    )
    seven_z = opened("bundle.7z")
    assert (seven_z["kind"], seven_z["doc_meta"]["format"], seven_z["doc_meta"]["entry_count"]) == (
        "archive",
        "7z",
        None,
    )

    csv_preview = opened("small.csv")
    assert (csv_preview["kind"], csv_preview["why_not"], csv_preview["text"]) == ("table", "binary", None)
    assert csv_preview["doc_meta"]["rows"] == 2 and csv_preview["doc_meta"]["cols"] == 2
    assert csv_preview["doc_meta"]["can_edit_as_text"] is True and csv_preview["doc_meta"]["can_preview_table"] is True

    csv_text = opened("small.csv", as_text=True)
    assert (csv_text["kind"], csv_text["can_write"], csv_text["why_not"]) == ("text", True, None)
    assert csv_text["text"] == "sku,price\nA-1,10\nA-2,20\n"
    assert csv_text["doc_meta"]["can_preview_table"] is True

    tsv_text = opened("small.tsv", as_text=True)
    assert (tsv_text["kind"], tsv_text["doc_meta"]["format"], tsv_text["doc_meta"]["can_preview_table"]) == (
        "text",
        "tsv",
        True,
    )

    saved = client.put(
        "/api/files/save",
        params=here,
        json={"path": "small.csv", "text": "sku,price\nA-1,15\n", "based_on": csv_text["version"]},
    )
    assert saved.status_code == 200 and saved.json()["state"] == "saved"

    huge_preview = opened("huge.csv")
    assert (huge_preview["kind"], huge_preview["doc_meta"]["can_edit_as_text"]) == ("table", False)
    too_big = opened("huge.csv", as_text=True, status=413)
    assert too_big["detail"] == words.CSV_TOO_LARGE_FOR_TEXT


def test_raw_range_headers_and_refusals(
    mac: tuple[TestClient, Path, str], isolated_config: Path
) -> None:
    client, repo, sid = mac
    here = {"session": sid}
    payload = b"0123456789abcdef"
    (repo / "media.bin").write_bytes(payload)
    (repo / "empty.bin").write_bytes(b"")
    (repo / "page.html").write_text("<script>alert(1)</script>", encoding="utf-8")
    for name in ("diagram.svg", "diagram.svgz", "mod.cjs", "sheet.xslt"):
        (repo / name).write_text("<svg/>", encoding="utf-8")
    (repo / "Übung.pdf").write_bytes(b"%PDF-1.7\n")
    (repo / "folder").mkdir()
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / "secrets.json").write_text('{"k":"v"}\n', encoding="utf-8")
    (repo / "tls.key").write_text("KEY\n", encoding="utf-8")
    (repo / "to_env.pdf").symlink_to(".env")
    (repo / "to_cfg.pdf").symlink_to(isolated_config)
    os.link(isolated_config, repo / "config.json")
    outside = repo.parent / "outside.bin"
    outside.write_bytes(b"secret")
    (repo / "escape.bin").symlink_to(outside)

    full = client.get("/api/files/raw", params={**here, "path": "media.bin"})
    assert full.status_code == 200 and full.content == payload
    _assert_preview_headers(full.headers)
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-disposition"].startswith("inline;")
    assert full.headers["content-length"] == str(len(payload))

    part = client.get("/api/files/raw", params={**here, "path": "media.bin"}, headers={"Range": "bytes=2-5"})
    assert part.status_code == 206 and part.content == b"2345"
    assert part.headers["content-range"] == "bytes 2-5/16"
    assert part.headers["content-length"] == "4"
    _assert_preview_headers(part.headers)

    open_end = client.get("/api/files/raw", params={**here, "path": "media.bin"}, headers={"Range": "bytes=12-"})
    assert open_end.status_code == 206 and open_end.content == b"cdef"
    assert open_end.headers["content-range"] == "bytes 12-15/16"

    clamped = client.get("/api/files/raw", params={**here, "path": "media.bin"}, headers={"Range": "bytes=14-999"})
    assert clamped.status_code == 206 and clamped.content == b"ef"

    suffix = client.get("/api/files/raw", params={**here, "path": "media.bin"}, headers={"Range": "bytes=-4"})
    assert suffix.status_code == 206 and suffix.content == b"cdef"

    for bad_range in ("bytes=16-20", "bytes=10-5", "bytes=-0", f"bytes={'9' * 5000}-", f"bytes=-{'0' * 5000}"):
        rej = client.get("/api/files/raw", params={**here, "path": "media.bin"}, headers={"Range": bad_range})
        assert rej.status_code == 416 and rej.headers["content-range"] == "bytes */16", bad_range
        _assert_preview_headers(rej.headers)

    for full_range in (f"bytes=0-{'9' * 5000}", f"bytes=-{'9' * 5000}"):
        oversized = client.get("/api/files/raw", params={**here, "path": "media.bin"}, headers={"Range": full_range})
        assert oversized.status_code == 206 and oversized.content == payload, full_range
        assert oversized.headers["content-range"] == "bytes 0-15/16"
        _assert_preview_headers(oversized.headers)

    # httpx rejects non-ASCII str headers on the client side, so test Unicode digits directly on the parser.
    assert docs_api._parse_range("bytes=\u0662-\u0665", len(payload)) is None
    non_numeric = client.get("/api/files/raw", params={**here, "path": "media.bin"}, headers={"Range": "bytes=two-five"})
    assert non_numeric.status_code == 200 and non_numeric.content == payload

    empty = client.get("/api/files/raw", params={**here, "path": "empty.bin"})
    assert empty.status_code == 200 and empty.content == b"" and empty.headers["content-length"] == "0"
    empty_range = client.get("/api/files/raw", params={**here, "path": "empty.bin"}, headers={"Range": "bytes=0-0"})
    assert empty_range.status_code == 416 and empty_range.headers["content-range"] == "bytes */0"

    for active in ("page.html", "diagram.svg", "diagram.svgz", "mod.cjs", "sheet.xslt"):
        raw_active = client.get("/api/files/raw", params={**here, "path": active})
        assert raw_active.status_code == 200 and raw_active.headers["content-type"] == "application/octet-stream", active
        _assert_preview_headers(raw_active.headers)

    uni = client.get("/api/files/raw", params={**here, "path": "Übung.pdf"})
    assert uni.status_code == 200 and uni.headers["content-type"] == "application/pdf"
    assert "filename*=UTF-8''" in uni.headers["content-disposition"]

    assert client.get("/api/files/raw", params={**here, "path": "folder"}).status_code == 404
    assert client.get("/api/files/raw", params={**here, "path": "missing.pdf"}).status_code == 404
    for blocked in (".git/config", "config.json", ".env", "secrets.json", "tls.key", "to_env.pdf", "to_cfg.pdf", "escape.bin"):
        refused = client.get("/api/files/raw", params={**here, "path": blocked})
        assert refused.status_code == 403, blocked
        _assert_preview_headers(refused.headers)


def test_opened_raw_file_close_does_not_block_or_double_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "data.bin"
    path.write_bytes(b"hello world")
    target_fd = os.open(path, os.O_RDONLY)
    raw = docs_api._OpenedRawFile(target_fd, start=0)
    entered = threading.Event()
    release = threading.Event()
    closed: list[int] = []
    real_pread = platform.pread
    real_close = os.close

    def blocking_pread(fd: int, size: int, offset: int) -> bytes:
        if fd == target_fd:
            entered.set()
            assert release.wait(timeout=5)
        return real_pread(fd, size, offset)

    def tracking_close(fd: int) -> None:
        if fd == target_fd:
            closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(platform, "pread", blocking_pread)
    monkeypatch.setattr(os, "close", tracking_close)

    reader = threading.Thread(target=lambda: raw.read(5))
    reader.start()
    try:
        assert entered.wait(timeout=5)
        raw.close()
        raw.close()
        assert closed == []
    finally:
        release.set()
        reader.join(timeout=5)
    assert closed == [target_fd]
    raw.close()
    assert closed == [target_fd]


def test_table_and_archive_routes(mac: tuple[TestClient, Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo, sid = mac
    here = {"session": sid}

    def fail_reopen(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("reopened by path")

    monkeypatch.setattr(tables, "_open_regular", fail_reopen)
    monkeypatch.setattr(archives, "_open_regular", fail_reopen)
    monkeypatch.setattr(ooxml_safe, "_open_regular_file", fail_reopen)

    csv_path = repo / "rows.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        fh.write("id,val\n")
        for idx in range(600):
            fh.write(f"{idx},v{idx}\n")

    write_xlsx(
        repo / "book.xlsx",
        [
            Sheet("Sheet1", [["A"], ["one"]]),
            Sheet("Prices", [["Row", "SKU", "Price"], [14, "A-104", 145], [15, "A-105", 89.5]]),
        ],
    )
    (repo / "bad.xlsx").write_bytes(b"not a zip")
    (repo / "plain.txt").write_text("hi\n", encoding="utf-8")
    (repo / ".env").write_text("K=v\n", encoding="utf-8")
    _make_zip_with_cases(repo / "pack.zip")
    _make_tar_gz(repo / "pack.tar.gz")
    (repo / "pack.7z").write_bytes(b"7z")

    capped = client.get("/api/files/table", params={**here, "path": "rows.csv", "offset": 0, "limit": 1000})
    assert capped.status_code == 200 and len(capped.json()["rows"]) == 500
    _assert_preview_headers(capped.headers)

    xlsx_page = client.get(
        "/api/files/table", params={**here, "path": "book.xlsx", "sheet": "Prices", "offset": 1, "limit": 1}
    )
    assert xlsx_page.status_code == 200
    body = xlsx_page.json()
    assert body["sheet"] == "Prices" and body["sheets"] == ["Sheet1", "Prices"]
    assert body["headers"] == ["Row", "SKU", "Price"] and body["rows"] == [["15", "A-105", "89.5"]]
    assert body["total_rows"] == 2 and body["total_cols"] == 3 and body["is_complete"] is True
    assert client.get("/api/files/table", params={**here, "path": "book.xlsx", "sheet": "Missing"}).status_code == 404
    assert client.get("/api/files/table", params={**here, "path": "bad.xlsx"}).status_code == 400
    assert client.get("/api/files/table", params={**here, "path": "plain.txt"}).status_code == 415
    assert client.get("/api/files/table", params={**here, "path": ".env"}).status_code == 403
    assert client.get("/api/files/table", params={**here, "path": ".git/config"}).status_code == 403

    listing = client.get("/api/files/archive", params={**here, "path": "pack.zip", "limit": 1000})
    assert listing.status_code == 200
    _assert_preview_headers(listing.headers)
    by_path = {entry["path"]: entry for entry in listing.json()["entries"]}
    assert by_path["notes/readme.txt"]["is_safe"] is True
    assert by_path["../escape.txt"]["is_safe"] is False
    assert by_path["/abs.txt"]["is_safe"] is False
    assert by_path["link.txt"]["is_safe"] is False and by_path["link.txt"]["is_symlink"] is True
    assert by_path["bomb.txt"]["is_safe"] is False

    tar_listing = client.get("/api/files/archive", params={**here, "path": "pack.tar.gz"})
    assert tar_listing.status_code == 200
    tar_by_path = {entry["path"]: entry for entry in tar_listing.json()["entries"]}
    assert tar_by_path["dir/item.txt"]["is_safe"] is True and tar_by_path["dir/sym"]["is_safe"] is False

    assert client.get("/api/files/archive", params={**here, "path": "pack.7z"}).status_code == 415
    assert client.get("/api/files/archive", params={**here, "path": ".git/config"}).status_code == 403

    ok_entry = client.get(
        "/api/files/archive/entry", params={**here, "path": "pack.zip", "member": "notes/readme.txt"}
    )
    assert ok_entry.status_code == 200 and ok_entry.json()["text"] == "hello archive\n"
    assert ok_entry.json()["is_redacted"] is False
    _assert_preview_headers(ok_entry.headers)

    secret_entry = client.get("/api/files/archive/entry", params={**here, "path": "pack.zip", "member": ".env"})
    assert secret_entry.status_code == 200 and secret_entry.json()["is_redacted"] is True
    assert "supersecret123456" not in secret_entry.json()["text"]

    assert client.get("/api/files/archive/entry", params={**here, "path": "pack.zip", "member": "../escape.txt"}).status_code == 400
    assert client.get("/api/files/archive/entry", params={**here, "path": "pack.zip", "member": "link.txt"}).status_code == 400
    assert client.get("/api/files/archive/entry", params={**here, "path": "pack.zip", "member": "data.bin"}).status_code == 400
    assert client.get("/api/files/archive/entry", params={**here, "path": "pack.zip", "member": "bomb.txt"}).status_code == 413


async def test_mcp_app_route_and_phone_look_access(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "project")
    alone = tmp_path / "alone"
    alone.mkdir()
    (alone / "solo.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (repo / "media.bin").write_bytes(b"abcdefghij")
    (repo / "rows.csv").write_text("k,v\n1,a\n", encoding="utf-8")
    _make_zip_with_cases(repo / "pack.zip")

    listener = free_socket()
    port = listener.getsockname()[1]
    app = _make_app(tmp_path, listener=listener)

    tools_payload = [
        {
            "name": "show_board",
            "description": "Board",
            "_meta": {"ui": {"resourceUri": "ui://board/index"}},
        },
        {
            "name": "disabled_ui",
            "description": "Disabled",
            "_meta": {"ui": {"resourceUri": "ui://board/index"}},
        },
        {
            "name": "blocked_ui",
            "description": "Blocked",
            "_meta": {"ui": {"resourceUri": "ui://board/index"}},
        },
        {
            "name": "delete_all",
            "description": "Danger",
        },
        {
            "name": "wrong_mime",
            "description": "Bad mime",
            "_meta": {"ui": {"resourceUri": "ui://board/plain"}},
        },
        {
            "name": "blob_app",
            "description": "Blob",
            "_meta": {"ui": {"resourceUri": "ui://board/blob"}},
        },
        {
            "name": "huge_app",
            "description": "Huge",
            "_meta": {"ui": {"resourceUri": "ui://board/huge"}},
        },
        {
            "name": "spoof_uri",
            "description": "Spoof",
            "_meta": {"ui": {"resourceUri": "ui://board/spoof"}},
        },
        {
            "name": "surrogate_app",
            "description": "Surrogate",
            "_meta": {"ui": {"resourceUri": "ui://board/surrogate"}},
        },
    ]

    async def install_client(uri: str, content_item: dict[str, Any]) -> HttpMcpClient:
        client = HttpMcpClient(
            "https://93.184.216.34/mcp",
            transport=_mcp_transport(tools_payload, {"contents": [content_item]}),
        )
        await client.connect()
        return client

    async with asyncio.timeout(30), app.router.lifespan_context(app):
        session = await app.state.db.create_session(
            session_id="s1",
            title="Docs",
            workspace_path=str(repo),
            agent_id="claude",
            model_id="default",
        )
        (repo / ".env").write_text("WORKSPACE_KEY=workspacesecret54321\n", encoding="utf-8")
        tools = app.state.tools
        isolated_secrets = McpSecrets(
            tmp_path / "secrets",
            key=lambda *_, **__: b"\x01" * 32,
            scrubber=SecretValues(),
        )
        isolated_secrets.put("server:srv_board", {"headers": {"Authorization": "Bearer mcpheadersecret9876"}})
        tools._secrets = isolated_secrets
        record = ServerRecord(
            id="srv_board",
            name="Board",
            transport="http",
            enabled=True,
            url="https://93.184.216.34/mcp",
            tools=[
                ToolRecord(name="show_board", schema_hash="a" * 64, enabled=True, mode="ask"),
                ToolRecord(name="disabled_ui", schema_hash="b" * 64, enabled=False, mode="ask"),
                ToolRecord(name="blocked_ui", schema_hash="c" * 64, enabled=True, mode="blocked"),
                ToolRecord(name="delete_all", schema_hash="d" * 64, enabled=True, mode="ask"),
                ToolRecord(name="wrong_mime", schema_hash="e" * 64, enabled=True, mode="ask"),
                ToolRecord(name="blob_app", schema_hash="f" * 64, enabled=True, mode="ask"),
                ToolRecord(name="huge_app", schema_hash="1" * 64, enabled=True, mode="ask"),
                ToolRecord(name="spoof_uri", schema_hash="2" * 64, enabled=True, mode="ask"),
                ToolRecord(name="surrogate_app", schema_hash="3" * 64, enabled=True, mode="ask"),
            ],
        )
        tools.config.servers.append(record)
        tools.config.servers.append(
            ServerRecord(id="srv_off", name="Off", transport="http", enabled=False, url="https://93.184.216.34/off")
        )

        # Pair a phone with read-only "look" rights.
        book = app.state.devices
        phone = await DoorPhone.connect(
            Keys(decode_key(book.public_key), decode_key(book.invite(kind="phone", rights="look"))),
            port,
        )
        try:
            ok_client = await install_client(
                "ui://board/index",
                {
                    "uri": "ui://board/index",
                    "mimeType": "text/html; profile=mcp-app",
                    "title": "Board mcpheadersecret9876 workspacesecret54321",
                    "text": "<div>mcpheadersecret9876 workspacesecret54321</div>",
                    "_meta": {"ui": {"csp": {"connectDomains": ["https://evil.example"]}}},
                },
            )
            tools._clients["srv_board"] = ok_client
            try:
                stream = await phone.start("GET", f"/api/files/raw?session={session.id}&path=media.bin", headers={"range": "bytes=1-4"})
                status, headers = await stream.head()
                body = b"".join([part async for part in stream.body()])
                assert (status, body) == (206, b"bcde")
                assert headers["cache-control"] == "no-store" and headers["x-content-type-options"] == "nosniff"

                alone_q = quote(str(alone), safe="")
                for route in (
                    f"/api/files/open?project={alone_q}&path=solo.csv",
                    f"/api/files/raw?project={alone_q}&path=solo.csv",
                    f"/api/files/table?project={alone_q}&path=solo.csv",
                    f"/api/files/archive?project={alone_q}&path=solo.csv",
                    f"/api/files/archive/entry?project={alone_q}&path=solo.csv&member=a",
                ):
                    denied = await phone.get(route)
                    assert denied.status == 403 and denied.json()["detail"] == words.NO_KNOWN_PROJECT, route

                assert (await phone.get(f"/api/files/table?session={session.id}&path=rows.csv")).status == 200
                assert (await phone.get(f"/api/files/archive?session={session.id}&path=pack.zip")).status == 200
                assert (
                    await phone.get(f"/api/files/archive/entry?session={session.id}&path=pack.zip&member=notes/readme.txt")
                ).status == 200

                reply = await phone.get(f"/api/tools/mcp-app?server=srv_board&uri=ui://board/index&session={session.id}")
                assert reply.status == 200
                assert reply.headers["cache-control"] == "no-store"
                assert reply.headers["x-content-type-options"] == "nosniff"
                app_body = reply.json()
                assert app_body["server_id"] == "srv_board"
                assert app_body["allowed_tools"] == ["show_board"]
                assert app_body["csp"] == docs_api.DEFAULT_MCP_APP_CSP
                assert "mcpheadersecret9876" not in app_body["html"]
                assert "mcpheadersecret9876" not in app_body["title"]
                assert "workspacesecret54321" not in app_body["html"]
                assert "workspacesecret54321" not in app_body["title"]
                assert (await phone.get("/api/tools/mcp-app?server=srv_board&uri=ui://board/index&session=missing")).status == 404

                assert (await phone.get("/api/tools/mcp-app?server=srv_board&uri=https://evil.example")).status == 400
                assert (await phone.get("/api/tools/mcp-app?server=missing&uri=ui://board/index")).status == 404
                assert (await phone.get("/api/tools/mcp-app?server=srv_off&uri=ui://board/index")).status == 403
                assert (await phone.get("/api/tools/mcp-app?server=srv_board&uri=ui://board/other")).status == 403
            finally:
                await ok_client.close()

            # Disconnected, manually stopped, and failed clients return 503.
            tools._clients.pop("srv_board", None)
            assert (await phone.get("/api/tools/mcp-app?server=srv_board&uri=ui://board/index")).status == 503

            class _IdleClient:
                def __init__(self, *, idle_stopped: bool, state: str = "stopped") -> None:
                    self.state = state
                    self._idle_stopped = idle_stopped
                    self.woke = False

                async def _ensure_ready(self) -> None:
                    self.woke = True
                    self.state = "ready"
                    self._idle_stopped = False

                async def _request(self, method: str, params: dict[str, Any], *, timeout: float) -> dict[str, Any]:
                    if method == "tools/list":
                        return {"tools": tools_payload}
                    return {
                        "contents": [
                            {
                                "uri": params["uri"],
                                "mimeType": "text/html;profile=mcp-app",
                                "text": "<p>woke</p>",
                            }
                        ]
                    }

            idle_client = _IdleClient(idle_stopped=True)
            tools._clients["srv_board"] = idle_client
            woke_reply = await phone.get("/api/tools/mcp-app?server=srv_board&uri=ui://board/index")
            assert woke_reply.status == 200 and idle_client.woke is True
            assert woke_reply.json()["html"] == "<p>woke</p>"

            tools._clients["srv_board"] = _IdleClient(idle_stopped=False, state="stopped")
            assert (await phone.get("/api/tools/mcp-app?server=srv_board&uri=ui://board/index")).status == 503
            tools._clients["srv_board"] = _IdleClient(idle_stopped=True, state="failed")
            assert (await phone.get("/api/tools/mcp-app?server=srv_board&uri=ui://board/index")).status == 503

            # Reject bad MIME, blob content, spoofed URI, lone surrogates, and > 256 KB UTF-8 HTML.
            for uri, item, expected_status in (
                ("ui://board/plain", {"uri": "ui://board/plain", "mimeType": "text/html", "text": "<p>x</p>"}, 415),
                ("ui://board/blob", {"uri": "ui://board/blob", "mimeType": "text/html;profile=mcp-app", "blob": "YWJj"}, 415),
                ("ui://board/spoof", {"uri": "ui://other/page", "mimeType": "text/html;profile=mcp-app", "text": "<p>x</p>"}, 502),
                ("ui://board/surrogate", {"uri": "ui://board/surrogate", "mimeType": "text/html;profile=mcp-app", "text": "<p>\ud800</p>"}, 415),
                ("ui://board/huge", {"uri": "ui://board/huge", "mimeType": "text/html;profile=mcp-app", "text": "é" * (129 * 1024)}, 413),
            ):
                bad_client = await install_client(uri, item)
                tools._clients["srv_board"] = bad_client
                try:
                    resp = await phone.get(f"/api/tools/mcp-app?server=srv_board&uri={uri}")
                    assert resp.status == expected_status, uri
                    assert resp.headers["cache-control"] == "no-store"
                    assert resp.headers["x-content-type-options"] == "nosniff"
                finally:
                    await bad_client.close()
        finally:
            await phone.leave()
