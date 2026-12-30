"""Tests for streaming CSV/TSV byte-offset paging and safe zip/tar readers."""

from __future__ import annotations

import io
import os
import random
import stat
import struct
import tarfile
import zipfile
from pathlib import Path

import pytest

from hypergravity_server import words
from hypergravity_server.docs import archives, tables
from hypergravity_server.files.spots import Refused


def _write_csv(path: Path, rows: int) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write("row,sku,region,price\n")
        for idx in range(rows):
            fh.write(f"{idx + 1},SKU-{idx:06d},EU,{idx * 1.25:.2f}\n")


def _patch_zip_cd_entry(data: bytes, target_name: bytes, *, compress_size: int | None = None, flag_bits: int | None = None) -> bytes:
    buf = bytearray(data)
    pos = 0
    while (cd := buf.find(b"PK\x01\x02", pos)) != -1:
        name_len = struct.unpack_from("<H", buf, cd + 28)[0]
        name = bytes(buf[cd + 46 : cd + 46 + name_len])
        if name == target_name:
            if compress_size is not None:
                struct.pack_into("<I", buf, cd + 20, compress_size)
            if flag_bits is not None:
                cur = struct.unpack_from("<H", buf, cd + 8)[0]
                struct.pack_into("<H", buf, cd + 8, cur | flag_bits)
            return bytes(buf)
        pos = cd + 46 + name_len
    raise AssertionError(f"Missing central directory entry {target_name!r}")


def test_csv_pages_200k_rows_without_full_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "prices.csv"
    _write_csv(path, 200_000)
    file_size = path.stat().st_size
    cache = tables.TableCache(stride=200)
    bytes_read = 0
    real_open = tables._open_regular

    def counting_open(target: str) -> tuple[io.BufferedReader, object]:
        fh, info = real_open(target)

        class CountingReader:
            def __getattr__(self, name: str) -> object:
                return getattr(fh, name)

            def read(self, size: int = -1) -> bytes:
                nonlocal bytes_read
                chunk = fh.read(size)
                bytes_read += len(chunk)
                return chunk

            def read1(self, size: int = -1) -> bytes:
                nonlocal bytes_read
                chunk = fh.read1(size)
                bytes_read += len(chunk)
                return chunk

        return CountingReader(), info  # type: ignore[return-value]

    monkeypatch.setattr(tables, "_open_regular", counting_open)
    first = tables.read_table_page(path, offset=0, limit=200, cache=cache)
    assert first.sheet == "prices.csv" and first.sheets == ["prices.csv"]
    assert first.headers == ["row", "sku", "region", "price"]
    assert len(first.rows) == 200 and first.rows[0] == ["1", "SKU-000000", "EU", "0.00"]
    assert first.rows[199] == ["200", "SKU-000199", "EU", "248.75"]
    assert first.is_complete is False and first.total_rows == 201 and first.total_cols == 4
    assert first.to_dict()["offset"] == 0 and first.to_dict()["total_rows"] == 201
    assert 0 < bytes_read < file_size // 10

    last = tables.read_table_page(path, offset=199_800, limit=200, cache=cache)
    assert last.is_complete is True and last.total_rows == 200_000
    assert last.rows[0] == ["199801", "SKU-199800", "EU", "249750.00"]
    assert last.rows[-1] == ["200000", "SKU-199999", "EU", "249998.75"]

    bytes_read = 0
    middle = tables.read_table_page(path, offset=100_000, limit=200, cache=cache)
    assert middle.rows[0] == ["100001", "SKU-100000", "EU", "125000.00"]
    assert middle.total_rows == 200_000 and middle.is_complete is True
    assert 0 < bytes_read < file_size // 20


def test_csv_chunk_boundaries_large_cells_cache_atomicity_and_delimiter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tables.TableCache(stride=2)

    # Split escaped "" inside a quoted cell across the 64 KB scan chunk boundary.
    quoted_boundary = tmp_path / "quoted_boundary.csv"
    header = b"h1,h2\n"
    pad = tables._CHUNK_BYTES - len(header) - 2
    quoted_boundary.write_bytes(header + b'"' + (b"a" * pad) + b'""tail",ok\n"r2","line1\nline2"\n')
    qpage = tables.read_table_page(quoted_boundary, offset=0, limit=10, cache=cache)
    assert qpage.total_rows == 2 and qpage.is_complete is True
    assert len(qpage.rows[0][0]) == tables.MAX_CELL_CHARS and qpage.truncated_cells == 1
    assert qpage.rows[0][1] == "ok" and qpage.rows[1] == ["r2", "line1\nline2"]

    # Split \r\n across both the 64 KB scan chunk boundary and the 8 KB text read chunk boundary.
    crlf_boundary = tmp_path / "crlf_boundary.csv"
    crlf_boundary.write_bytes(
        header
        + (b"y" * (tables._READ_CHUNK_CHARS - 1))
        + b"\r\n"
        + (b"z" * (tables._CHUNK_BYTES - len(header) - tables._READ_CHUNK_CHARS - 2))
        + b"\r\nr3,done\n"
    )
    cpage = tables.read_table_page(crlf_boundary, offset=0, limit=10, cache=cache)
    assert cpage.total_rows == 3 and cpage.rows[2] == ["r3", "done"]

    # Header and data cell larger than Python's default 128 KB csv field_size_limit truncate cleanly.
    huge_cell = tmp_path / "huge_cell.csv"
    with huge_cell.open("w", encoding="utf-8", newline="") as fh:
        fh.write("h" * 150_000 + ",col2\n")
        for idx in range(300):
            fh.write(f"{idx},ok\n")
        fh.write("300," + ("m" * 150_000) + "\n")
    first = tables.read_table_page(huge_cell, offset=0, limit=200, cache=cache)
    assert len(first.headers[0]) == tables.MAX_CELL_CHARS and first.truncated_cells == 0
    second = tables.read_table_page(huge_cell, offset=200, limit=200, cache=cache)
    assert len(second.rows[100][1]) == tables.MAX_CELL_CHARS and second.truncated_cells == 1

    # A late NUL byte must not leave partially mutated checkpoints or row counts in cache.
    bad_late = tmp_path / "bad_late.csv"
    with monkeypatch.context() as mp:
        mp.setattr(tables, "_CHUNK_BYTES", 2048)
        row_bytes = b"1,abcdefghij\n"  # 13 bytes per row (~157 rows per 2 KB chunk)
        bad_late.write_bytes(b"id,val\n" + row_bytes * 900 + b"9,bad\x00row\n")
        bad_cache = tables.TableCache(stride=200)
        ok_page = tables.read_table_page(bad_late, offset=0, limit=200, cache=bad_cache)
        assert ok_page.total_rows == 201 and ok_page.is_complete is False
        with pytest.raises(Refused) as first_fail:
            tables.read_table_page(bad_late, offset=800, limit=200, cache=bad_cache)
        assert first_fail.value.status == 400 and first_fail.value.detail == words.DOC_UNREADABLE
        cached_entry = bad_cache.get((os.path.abspath(bad_late), tables._stamp_version(bad_late.stat()), ","))
        assert cached_entry is not None and cached_entry.indexed_rows == 201
        advances = 0
        real_advance = tables._advance_index

        def counting_advance(*args: object, **kwargs: object) -> None:
            nonlocal advances
            advances += 1
            real_advance(*args, **kwargs)  # type: ignore[arg-type]

        mp.setattr(tables, "_advance_index", counting_advance)
        mid_page = tables.read_table_page(bad_late, offset=200, limit=150, cache=bad_cache)
        assert advances == 1 and mid_page.total_rows == 351 and mid_page.rows[0] == ["1", "abcdefghij"]

    # Overridden delimiters keep their own cache entry instead of rebuilding on every call.
    semi = tmp_path / "semi.csv"
    semi.write_text("a;b\n" + "".join(f"{i};v{i}\n" for i in range(10)), encoding="utf-8")
    semi_cache = tables.TableCache(stride=2)
    builds = 0
    real_build = tables._build_index

    def counting_build(*args: object, **kwargs: object) -> object:
        nonlocal builds
        builds += 1
        return real_build(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(tables, "_build_index", counting_build)
    tables.read_table_page(semi, offset=0, limit=5, cache=semi_cache)
    assert builds == 1
    p1 = tables.read_table_page(semi, offset=0, limit=5, delimiter=";", cache=semi_cache)
    assert builds == 2 and p1.headers == ["a", "b"] and p1.rows[0] == ["0", "v0"]
    p2 = tables.read_table_page(semi, offset=5, limit=5, delimiter=";", cache=semi_cache)
    assert builds == 2 and p2.rows[0] == ["5", "v5"]


def test_csv_and_tsv_edge_cases(tmp_path: Path) -> None:
    cache = tables.TableCache(stride=2)
    quoted = tmp_path / "quoted.csv"
    quoted.write_bytes(
        b'\xef\xbb\xbfname,note\r\n"a","line1\nline2"\r\n"b","with ""quotes"""\r"c","' + (b"x" * 2500) + b'"\r\n'
    )
    page = tables.read_table_page(quoted, offset=0, limit=1000, cache=cache)
    assert page.headers == ["name", "note"]
    assert page.rows[0] == ["a", "line1\nline2"]
    assert page.rows[1] == ["b", 'with "quotes"']
    assert len(page.rows[2][1]) == tables.MAX_CELL_CHARS and page.truncated_cells == 1
    assert page.total_rows == 3 and page.is_complete is True

    tsv = tmp_path / "items.tsv"
    tsv.write_text("id\tlabel\n1\talpha\n2\tbeta\n3\tgamma\n", encoding="utf-8")
    assert tables.read_table_page(tsv, offset=1, limit=2, cache=cache).rows == [["2", "beta"], ["3", "gamma"]]
    tsv.write_text("id\tlabel\n1\tupdated\n", encoding="utf-8")
    assert tables.read_table_page(tsv, offset=0, limit=10, version="v2", cache=cache).rows == [["1", "updated"]]

    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    empty_page = tables.read_table_page(empty, cache=cache)
    assert empty_page.headers == [] and empty_page.rows == [] and empty_page.is_complete is True

    with pytest.raises(Refused) as bad_sheet:
        tables.read_table_page(tsv, sheet="Other", cache=cache)
    assert bad_sheet.value.status == 404 and bad_sheet.value.detail == words.TABLE_BAD_SHEET


def test_table_rejects_limit_cap_symlinks_and_binary(tmp_path: Path) -> None:
    path = tmp_path / "wide.csv"
    _write_csv(path, 600)
    assert len(tables.read_table_page(path, offset=0, limit=9999, cache=tables.TableCache()).rows) == tables.MAX_PAGE_LIMIT

    link = tmp_path / "link.csv"
    link.symlink_to(path)
    with pytest.raises(Refused) as refused_link:
        tables.read_table_page(link, cache=tables.TableCache())
    assert refused_link.value.status == 403

    binary = tmp_path / "fake.csv"
    binary.write_bytes(b"a,b\n1\x00,2\n")
    with pytest.raises(Refused) as refused_bin:
        tables.read_table_page(binary, cache=tables.TableCache())
    assert refused_bin.value.status == 400 and refused_bin.value.detail == words.DOC_UNREADABLE


def _as_named(name: str) -> zipfile.ZipInfo:
    """Python writes "/" for every backslash on Windows. Others do not."""
    info = zipfile.ZipInfo(name)
    info.filename, info.compress_type = name, zipfile.ZIP_DEFLATED
    return info


def test_zip_lists_safely_and_blocks_unsafe_entries_and_methods(tmp_path: Path) -> None:
    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("notes/readme.txt", "hello world\n")
        zf.writestr("app/.env", "API_KEY=sk_live_secret123456\nPORT=3000\n")
        for name, body in (
            (r"app\.env.local", "API_KEY=sk_live_secret123456\n"),
            (r"app\.envrc", "export TOKEN=sk_live_secret123456\neval secret_cmd\n"),
            (r"app\id_rsa", "PRIVATE KEY BODY\n"),
            (r"app\.npmrc", "//registry.example.com/:_authToken=secret\n"),
            (r"app\credentials.json", '{"token": "secret"}\n'),
            (r"app\secrets.yaml", "api_key: secret\n"),
        ):
            zf.writestr(_as_named(name), body)
        zf.writestr("pic.bin", b"\x89PNG\x00\x01\x02")
        zf.writestr("../escape.txt", "nope")
        zf.writestr(_as_named(r"..\win_escape.txt"), "nope")
        zf.writestr("/etc/passwd", "nope")
        zf.writestr("safe-dir/", b"")
        link = zipfile.ZipInfo("evil-link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link, "/etc/passwd")
        link_dir = zipfile.ZipInfo("evil-dir/")
        link_dir.create_system = 3
        link_dir.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link_dir, "/etc")
        zf.writestr("bomb.txt", b"0" * (200 * 1024))
        zf.writestr(zipfile.ZipInfo("stored.txt"), b"stored text\n", compress_type=zipfile.ZIP_STORED)
        zf.writestr("bz.txt", b"bzip text\n", compress_type=zipfile.ZIP_BZIP2)
        zf.writestr("xz.txt", b"lzma text\n", compress_type=zipfile.ZIP_LZMA)

    listing = archives.list_archive(archive)
    by_path = {item.path: item for item in listing.entries}
    assert listing.format == "zip" and listing.is_complete is True
    assert by_path["../escape.txt"].unsafe_reason == "path"
    assert by_path[r"..\win_escape.txt"].unsafe_reason == "path"
    assert by_path["/etc/passwd"].unsafe_reason == "path"
    assert by_path["evil-link"].unsafe_reason == "symlink"
    assert by_path["evil-dir/"].unsafe_reason == "symlink"
    assert by_path["bomb.txt"].unsafe_reason == "bomb"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["bundle.zip"]

    assert archives.read_archive_entry(archive, "notes/readme.txt").text == "hello world\n"
    assert archives.read_archive_entry(archive, "stored.txt").text == "stored text\n"
    assert archives.read_archive_entry(archive, "bz.txt").text == "bzip text\n"
    assert archives.read_archive_entry(archive, "xz.txt").text == "lzma text\n"

    for name in (
        "app/.env", r"app\.env.local", r"app\.envrc", r"app\id_rsa",
        r"app\.npmrc", r"app\credentials.json", r"app\secrets.yaml",
    ):  # fmt: skip
        entry = archives.read_archive_entry(archive, name)
        assert entry.is_redacted is True, name
        assert "sk_live_secret123456" not in entry.text and "secret_cmd" not in entry.text, name

    with pytest.raises(Refused) as evil_dir_exc:
        archives.read_archive_entry(archive, "evil-dir/")
    assert evil_dir_exc.value.status == 400 and evil_dir_exc.value.detail == words.ARCHIVE_ENTRY_UNSAFE

    with pytest.raises(Refused) as safe_dir_exc:
        archives.read_archive_entry(archive, "safe-dir/")
    assert safe_dir_exc.value.status == 400 and safe_dir_exc.value.detail == words.NOT_A_FILE

    for unsafe, status in (
        ("../escape.txt", 400), (r"..\win_escape.txt", 400), ("evil-link", 400), ("bomb.txt", 413), ("pic.bin", 400)
    ):
        with pytest.raises(Refused) as exc:
            archives.read_archive_entry(archive, unsafe)
        assert exc.value.status == status, unsafe


def test_zip_spoofed_compress_size_encrypted_and_duplicates(tmp_path: Path) -> None:
    # Small zip with central-directory compress_size patched to hide a 1,000:1 deflate bomb.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.txt", b"0" * 200_000)
    spoofed = tmp_path / "spoofed.zip"
    spoofed.write_bytes(_patch_zip_cd_entry(buf.getvalue(), b"a.txt", compress_size=5000))
    assert archives.list_archive(spoofed).entries[0].unsafe_reason == "bomb"
    with pytest.raises(Refused) as exc:
        archives.read_archive_entry(spoofed, "a.txt")
    assert exc.value.status == 413 and exc.value.detail == words.ARCHIVE_ENTRY_TOO_LARGE

    # Decoy pads archive_size above 5,000 so only real decompressed-ratio measurement stops a.txt.
    decoy_buf = io.BytesIO()
    with zipfile.ZipFile(decoy_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("decoy.bin", random.Random(0).randbytes(50 * 1024))
        zf.writestr("a.txt", b"0" * 200_000)
    decoy_zip = tmp_path / "decoy.zip"
    decoy_zip.write_bytes(_patch_zip_cd_entry(decoy_buf.getvalue(), b"a.txt", compress_size=5000))
    with pytest.raises(Refused) as decoy_exc:
        archives.read_archive_entry(decoy_zip, "a.txt")
    assert decoy_exc.value.status == 413 and decoy_exc.value.detail == words.ARCHIVE_ENTRY_TOO_LARGE

    # ZIP_STORED with mismatched compress_size is rejected.
    stored_buf = io.BytesIO()
    with zipfile.ZipFile(stored_buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("s.txt", b"hello world")
    stored_bad = tmp_path / "stored_bad.zip"
    stored_bad.write_bytes(_patch_zip_cd_entry(stored_buf.getvalue(), b"s.txt", compress_size=5))
    with pytest.raises(Refused) as stored_exc:
        archives.read_archive_entry(stored_bad, "s.txt")
    assert stored_exc.value.status == 413

    # Encrypted flag is surfaced in listing and rejected with ARCHIVE_ENTRY_ENCRYPTED.
    enc_buf = io.BytesIO()
    with zipfile.ZipFile(enc_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("secret.txt", b"hello")
    enc_zip = tmp_path / "enc.zip"
    enc_zip.write_bytes(_patch_zip_cd_entry(enc_buf.getvalue(), b"secret.txt", flag_bits=0x1))
    assert archives.list_archive(enc_zip).entries[0].unsafe_reason == "encrypted"
    with pytest.raises(Refused) as enc_exc:
        archives.read_archive_entry(enc_zip, "secret.txt")
    assert enc_exc.value.status == 400 and enc_exc.value.detail == words.ARCHIVE_ENTRY_ENCRYPTED

    # Duplicate member with a later symlink is refused.
    dup = tmp_path / "dup.zip"
    with zipfile.ZipFile(dup, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("readme.txt", "hello")
        sym = zipfile.ZipInfo("readme.txt")
        sym.create_system = 3
        sym.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(sym, "/etc/passwd")
    with pytest.raises(Refused) as dup_exc:
        archives.read_archive_entry(dup, "readme.txt")
    assert dup_exc.value.status == 400 and dup_exc.value.detail == words.ARCHIVE_ENTRY_UNSAFE


@pytest.mark.parametrize("name, mode, fmt", [
    ("bundle.tar", "w", "tar"),
    ("bundle.tar.gz", "w:gz", "tar.gz"),
    ("bundle.tgz", "w:gz", "tar.gz"),
    ("bundle.tar.bz2", "w:bz2", "tar.bz2"),
    ("bundle.tar.xz", "w:xz", "tar.xz"),
])  # fmt: skip
def test_tar_variants_list_and_block_unsafe_members(tmp_path: Path, name: str, mode: str, fmt: str) -> None:
    archive = tmp_path / name
    with tarfile.open(archive, mode) as tf:  # type: ignore[call-overload]
        payload = b"hello from tar\n"
        info = tarfile.TarInfo("dir/hello.txt")
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))

        secret = b"API_KEY=sk_live_secret123456\n"
        sinfo = tarfile.TarInfo(r"app\.env.local")
        sinfo.size = len(secret)
        tf.addfile(sinfo, io.BytesIO(secret))

        traversal = tarfile.TarInfo("../outside.txt")
        traversal.size = 4
        tf.addfile(traversal, io.BytesIO(b"nope"))

        sym = tarfile.TarInfo("link.txt")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)

        hard = tarfile.TarInfo("hard.txt")
        hard.type = tarfile.LNKTYPE
        hard.linkname = "dir/hello.txt"
        tf.addfile(hard)

        fifo = tarfile.TarInfo("pipe")
        fifo.type = tarfile.FIFOTYPE
        tf.addfile(fifo)

    listing = archives.list_archive(archive)
    by_path = {item.path: item for item in listing.entries}
    assert listing.format == fmt and listing.is_complete is True
    assert by_path["dir/hello.txt"].is_safe is True
    assert by_path["../outside.txt"].unsafe_reason == "path"
    assert by_path["link.txt"].unsafe_reason == "symlink"
    assert by_path["hard.txt"].unsafe_reason == "link"
    assert by_path["pipe"].unsafe_reason == "special"
    assert archives.read_archive_entry(archive, "dir/hello.txt").text == "hello from tar\n"

    redacted = archives.read_archive_entry(archive, r"app\.env.local")
    assert redacted.is_redacted is True and "sk_live_secret123456" not in redacted.text

    for unsafe in ("link.txt", "hard.txt", "pipe"):
        with pytest.raises(Refused) as exc:
            archives.read_archive_entry(archive, unsafe)
        assert exc.value.status == 400 and exc.value.detail == words.ARCHIVE_ENTRY_UNSAFE


@pytest.mark.parametrize("name, mode", [
    ("bomb.tar.gz", "w:gz"),
    ("bomb.tar.bz2", "w:bz2"),
    ("bomb.tar.xz", "w:xz"),
])  # fmt: skip
def test_tar_bombs_under_entry_limit_and_stream_cap(tmp_path: Path, name: str, mode: str) -> None:
    # 200 KB is below MAX_ENTRY_BYTES (256 KB), so only the 100:1 bomb guard rejects it.
    bomb = tmp_path / name
    with tarfile.open(bomb, mode) as tf:  # type: ignore[call-overload]
        data = b"0" * (200 * 1024)
        info = tarfile.TarInfo("small_bomb.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    listing = archives.list_archive(bomb)
    assert listing.entries[0].is_safe is False and listing.entries[0].unsafe_reason == "bomb"
    assert listing.is_complete is False
    with pytest.raises(Refused) as exc:
        archives.read_archive_entry(bomb, "small_bomb.txt")
    assert exc.value.status == 413 and exc.value.detail == words.ARCHIVE_ENTRY_TOO_LARGE


def test_tar_stream_bomb_duplicates_archive_cap_and_unsupported_formats(tmp_path: Path) -> None:
    # Each member is small enough to pass per-member ratio checks, while total stream exceeds _BoundedStream limit.
    stream_bomb = tmp_path / "split.tar.gz"
    with tarfile.open(stream_bomb, "w:gz") as tf:
        data = b"0" * (30 * 1024)
        for idx in range(40):
            info = tarfile.TarInfo(f"p{idx}.txt")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    with pytest.raises(Refused) as sb_list:
        archives.list_archive(stream_bomb)
    assert sb_list.value.status == 413 and sb_list.value.detail == words.ARCHIVE_ENTRY_TOO_LARGE
    with pytest.raises(Refused) as sb_read:
        archives.read_archive_entry(stream_bomb, "missing.txt")
    assert sb_read.value.status == 413 and sb_read.value.detail == words.ARCHIVE_ENTRY_TOO_LARGE

    # Duplicate tar entries: later symlink or oversized member must still refuse.
    dup = tmp_path / "dup.tar"
    with tarfile.open(dup, "w") as tf:
        first = tarfile.TarInfo("readme.txt")
        first.size = 5
        tf.addfile(first, io.BytesIO(b"hello"))
        second = tarfile.TarInfo("readme.txt")
        second.type = tarfile.SYMTYPE
        second.linkname = "/etc/passwd"
        tf.addfile(second)
    with pytest.raises(Refused) as dup_exc:
        archives.read_archive_entry(dup, "readme.txt")
    assert dup_exc.value.status == 400 and dup_exc.value.detail == words.ARCHIVE_ENTRY_UNSAFE

    dup_big = tmp_path / "dup_big.tar"
    with tarfile.open(dup_big, "w") as tf:
        first = tarfile.TarInfo("readme.txt")
        first.size = 5
        tf.addfile(first, io.BytesIO(b"hello"))
        second = tarfile.TarInfo("readme.txt")
        big = b"x" * (archives.MAX_ENTRY_BYTES + 10)
        second.size = len(big)
        tf.addfile(second, io.BytesIO(big))
    with pytest.raises(Refused) as big_exc:
        archives.read_archive_entry(dup_big, "readme.txt")
    assert big_exc.value.status == 413 and big_exc.value.detail == words.ARCHIVE_ENTRY_TOO_LARGE

    many = tmp_path / "many.zip"
    with zipfile.ZipFile(many, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx in range(archives.MAX_ARCHIVE_ENTRIES + 5):
            zf.writestr(f"f{idx}.txt", b"a")
    capped = archives.list_archive(many, offset=9900, limit=200)
    assert capped.total_entries == archives.MAX_ARCHIVE_ENTRIES and capped.is_complete is False
    assert len(capped.entries) == 100

    rar = tmp_path / "old.rar"
    rar.write_bytes(b"Rar!")
    with pytest.raises(Refused) as unsupported:
        archives.list_archive(rar)
    assert unsupported.value.status == 415 and unsupported.value.detail == words.ARCHIVE_UNSUPPORTED
