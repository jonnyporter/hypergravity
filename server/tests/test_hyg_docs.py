"""`hyg doc` commands against a real helper, an older 404 helper, and fake desks."""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from hypergravity_server import words as texts
from hypergravity_server.docs.ooxml_write_sheet import Sheet, write_xlsx
from hypergravity_server.docs.ooxml_write_slides import write_pptx
from hypergravity_server.hyg import docs
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem
from hypergravity_server.hyg.screen import Screen

SERVER_DIR = Path(__file__).resolve().parents[1]
TEST_PATH = f"{Path(shutil.which('git') or '/usr/bin/git').parent}:/usr/bin:/bin:/usr/sbin:/sbin"
_OFFICE_DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_fake_docs_helper(
    path: Path, *, log_path: Path | None = None, pid_path: Path | None = None
) -> Path:
    log_lit = repr(str(log_path)) if log_path is not None else "None"
    pid_lit = repr(str(pid_path)) if pid_path is not None else "None"
    path.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        f"log_file = {log_lit}\n"
        f"pid_file = {pid_lit}\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    rid, action, target = req['id'], req['do'], req.get('path', '')\n"
        "    if log_file:\n"
        "        with open(log_file, 'a', encoding='utf-8') as lf:\n"
        "            lf.write(json.dumps({'do': action, 'name': os.path.basename(target)}) + '\\n')\n"
        "    if (action == 'pdf_info' and target.endswith('slow_info.pdf')) or (action == 'pdf_pages' and target.endswith('slow_pages.pdf')):\n"
        "        if pid_file:\n"
        "            with open(pid_file, 'w', encoding='utf-8') as pf:\n"
        "                pf.write(str(os.getpid()))\n"
        "        time.sleep(30)\n"
        "    with open(target, 'r', encoding='utf-8') as fh:\n"
        "        data = json.load(fh)\n"
        "    if action == 'pdf_info':\n"
        "        if data.get('encrypted'):\n"
        "            reply = {'id': rid, 'ok': {'pages': 0, 'encrypted': True, 'title': ''}}\n"
        "        else:\n"
        "            reply = {'id': rid, 'ok': {'pages': len(data['pages']), 'encrypted': False, 'title': data.get('title', '')}}\n"
        "    elif action == 'pdf_pages':\n"
        "        if data.get('scan'):\n"
        "            if req.get('progress'):\n"
        "                print(json.dumps({'id': rid, 'ocr_page': req['start']}), flush=True)\n"
        "            time.sleep(1.25)\n"
        "        if data.get('encrypted'):\n"
        "            reply = {'id': rid, 'error': 'Password required', 'why': 'encrypted'}\n"
        "        else:\n"
        "            items = [\n"
        "                {'page': n, 'text': data['pages'][n - 1], 'used_ocr': False}\n"
        "                for n in range(req['start'], min(req['end'], len(data['pages'])) + 1)\n"
        "            ]\n"
        "            reply = {'id': rid, 'ok': {'pages': items, 'total': len(data['pages'])}}\n"
        "    else:\n"
        "        reply = {'id': rid, 'error': 'unsupported'}\n"
        "    sys.stdout.write(json.dumps(reply) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


class DocsHome:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.port = _free_port()
        helper_bin = _write_fake_docs_helper(root / "hypergravity-docs")
        pythonpath = os.environ.get("PYTHONPATH")
        paths = [str(SERVER_DIR), *(pythonpath.split(os.pathsep) if pythonpath else [])]
        self.env = {
            "PATH": TEST_PATH,
            "SHELL": "/bin/false",
            "HOME": str(root),
            "TERM": "dumb",
            "LANG": "en_US.UTF-8",
            "PYTHONPATH": os.pathsep.join(dict.fromkeys(paths)),
            "HYPERGRAVITY_CONFIG": str(root / "config.json"),
            "HYPERGRAVITY_DB": str(root / "helper.db"),
            "HYPERGRAVITY_ENGINE": "none",
            "HYPERGRAVITY_DOCS": str(helper_bin),
            "HYPERGRAVITY_AGENTS_IN": str(root / "programs"),
            "HYPERGRAVITY_HOST": "127.0.0.1",
            "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
            "HYPERGRAVITY_DISABLE_MDNS": "1",
            "HYPERGRAVITY_LM_STUDIO_URL": "http://127.0.0.1:9",
        }
        helper_log = root / "helper.log"
        with helper_log.open("wb") as out:
            self._proc = subprocess.Popen(
                [sys.executable, "-m", "hypergravity_server.cli", "--app-owned", "--no-lms-autostart", "--port", str(self.port)],
                env=self.env, cwd=root, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
            )
        end = time.monotonic() + 30
        while time.monotonic() < end:
            if (code := self._proc.poll()) is not None:
                raise AssertionError(f"helper exited with {code}:\n{helper_log.read_text(errors='replace')}")
            try:
                if httpx.get(f"http://127.0.0.1:{self.port}/health", timeout=1, trust_env=False).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.05)
        self.close()
        raise AssertionError(f"helper timed out:\n{helper_log.read_text(errors='replace')}")

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(5)

    def api(self, method: str, path: str, **more: Any) -> Any:
        token = json.loads((self.root / "config.json").read_text(encoding="utf-8"))["token"]
        return httpx.request(
            method, f"http://127.0.0.1:{self.port}{path}",
            headers={"Authorization": f"Bearer {token}"}, timeout=20, trust_env=False, **more,
        ).json()

    def hyg(self, folder: Path, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", *args],
            env={**self.env, **(extra_env or {})}, cwd=folder, text=True, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=40, start_new_session=True,
        )


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[DocsHome]:
    made = DocsHome(tmp_path_factory.mktemp("hyg_docs").resolve())
    yield made
    made.close()


class _FakeMac:
    def __init__(self, responses: dict[tuple[str, str], Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, Any]] = []

    async def get(self, path: str, **more: Any) -> Any:
        self.calls.append(("GET", path, more.get("params")))
        value = self.responses[("GET", path)]
        if isinstance(value, Exception):
            raise value
        return value


def _desk(mac: _FakeMac, *argv: str, folder: str | None = None) -> tuple[Desk, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    full_argv = ["doc", *argv]
    if folder is not None:
        full_argv.extend(["-C", folder])
    _, args, _ = read(full_argv)
    return Desk(mac, Screen(out=out, err=err), None, args), out, err  # type: ignore[arg-type]


def _make_multipage_docx(path: Path, pages: list[str]) -> None:
    rels = f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="{_OFFICE_DOC_REL}" Target="word/document.xml"/></Relationships>'
    chunks = [
        f'<w:p>{"<w:pPr><w:pageBreakBefore/></w:pPr>" if idx else ""}<w:r><w:t>{text}</w:t></w:r></w:p>'
        for idx, text in enumerate(pages)
    ]
    body = f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{"".join(chunks)}</w:body></w:document>'
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", body)


def _make_sample_files(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.pdf").write_text(
        json.dumps({"title": "Q4", "pages": ["Page one text", "Page two \x1b[31m\u202e text", "Page three"]}),
        encoding="utf-8",
    )
    (folder / "locked.pdf").write_text(json.dumps({"encrypted": True, "pages": []}), encoding="utf-8")
    _make_multipage_docx(folder / "memo.docx", ["First section", "Second section"])
    write_pptx(
        folder / "deck.pptx",
        {
            "title": "Deck",
            "slides": [
                {"title": "Intro", "points": ["One"]},
                {"title": "Results", "points": ["Two"], "notes": "Speak softly"},
            ],
        },
    )
    write_xlsx(
        folder / "prices.xlsx",
        [
            Sheet("Sheet1", [["SKU", "Price"], ["A-1", 10], ["A-2", 20]]),
            Sheet("Notes", [["Note"], ["Draft"]]),
        ],
    )
    (folder / "rows.csv").write_text(
        "sku,price\nA-1,10\nA-2,20\x1b[31m\u202e\nA-3,30\n",
        encoding="utf-8",
    )
    (folder / "injected.csv").write_text(
        'sku,note\nA-1,"ok\n99\tFAKE\tinjected"\n',
        encoding="utf-8",
    )
    (folder / "headers_only.csv").write_text("sku,price\n", encoding="utf-8")
    (folder / "empty.csv").write_text("", encoding="utf-8")
    with zipfile.ZipFile(folder / "pack.zip", "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("readme.txt", "hello")
        zf.writestr("notes.md", "world")
    (folder / "plain.txt").write_text("just text\n", encoding="utf-8")
    (folder / "blob.bin").write_bytes(b"\x00\x01\x02\x03")
    (folder / ".env").write_text("API_KEY=topsecretvalue999\n", encoding="utf-8")
    (folder / "server.key").write_text("PRIVATEKEY999\n", encoding="utf-8")
    (folder / "link_env.pdf").symlink_to(".env")


def test_info_and_read_all_supported_formats(home: DocsHome) -> None:
    proj = home.root / "project"
    _make_sample_files(proj)
    (proj / "sub").mkdir()
    outside = home.root / "outside.pdf"
    outside.write_text(json.dumps({"pages": ["Outside secret"]}), encoding="utf-8")
    (proj / "escape.pdf").symlink_to(outside)

    # Info: PDF, DOCX, PPTX, XLSX, CSV, ZIP, plain text, binary, and standalone absolute path.
    pdf_info = home.hyg(proj, "doc", "info", "report.pdf")
    assert pdf_info.returncode == 0, pdf_info.stderr
    assert "report.pdf" in pdf_info.stdout and "PDF" in pdf_info.stdout and "3 pages" in pdf_info.stdout

    pdf_info_json = home.hyg(proj, "doc", "info", "report.pdf", "--json")
    assert pdf_info_json.returncode == 0, pdf_info_json.stderr
    parsed_pdf = json.loads(pdf_info_json.stdout)
    assert parsed_pdf["path"] == "report.pdf" and parsed_pdf["kind"] == "pdf"
    assert parsed_pdf["doc_meta"]["pages"] == 3 and parsed_pdf["doc_meta"]["can_extract_text"] is True

    docx_info = home.hyg(proj, "doc", "info", "memo.docx")
    assert docx_info.returncode == 0 and "2 pages" in docx_info.stdout

    deck_info = home.hyg(proj, "doc", "info", "deck.pptx")
    assert deck_info.returncode == 0 and "2 slides" in deck_info.stdout

    xlsx_info = home.hyg(proj, "doc", "info", "prices.xlsx")
    assert xlsx_info.returncode == 0 and "2 sheets" in xlsx_info.stdout and "Sheets: Sheet1, Notes" in xlsx_info.stdout

    csv_info = home.hyg(proj, "doc", "info", "rows.csv")
    assert csv_info.returncode == 0 and "3 rows" in csv_info.stdout and "2 columns" in csv_info.stdout

    zip_info = home.hyg(proj, "doc", "info", "pack.zip")
    assert zip_info.returncode == 0 and "2 items" in zip_info.stdout

    txt_info = home.hyg(proj, "doc", "info", "plain.txt", "--json")
    assert txt_info.returncode == 0
    assert json.loads(txt_info.stdout)["kind"] == "text" and "doc_meta" not in json.loads(txt_info.stdout)

    bin_info = home.hyg(proj, "doc", "info", "blob.bin")
    assert bin_info.returncode == 0 and "blob.bin" in bin_info.stdout

    standalone = home.hyg(home.root, "doc", "info", str(outside), "--json")
    assert standalone.returncode == 0, standalone.stderr
    assert json.loads(standalone.stdout)["doc_meta"]["pages"] == 1

    # Read: PDF page (with terminal/bidi escaping), DOCX page, PPTX slide, CSV rows, empty CSV, XLSX rows, subfolder.
    pdf_read = home.hyg(proj, "doc", "read", "report.pdf", "--page", "2")
    assert pdf_read.returncode == 0, pdf_read.stderr
    assert "Page 2" in pdf_read.stdout and "Page two" in pdf_read.stdout
    assert "\x1b" not in pdf_read.stdout and "\u202e" not in pdf_read.stdout and "\\u202e" in pdf_read.stdout

    pdf_read_json = home.hyg(proj, "doc", "read", "report.pdf", "--page", "1", "--json")
    assert pdf_read_json.returncode == 0
    pdf_slice = json.loads(pdf_read_json.stdout)
    assert pdf_slice["path"] == "report.pdf" and pdf_slice["start"] == 1 and pdf_slice["total"] == 3
    assert "Page one text" in pdf_slice["text"]

    docx_read = home.hyg(proj, "doc", "read", "memo.docx", "--page", "2")
    assert docx_read.returncode == 0 and "Second section" in docx_read.stdout

    pptx_read = home.hyg(proj, "doc", "read", "deck.pptx", "--page", "2")
    assert pptx_read.returncode == 0 and "Results" in pptx_read.stdout and "Speak softly" in pptx_read.stdout

    csv_read = home.hyg(proj, "doc", "read", "rows.csv", "--rows", "2:3")
    assert csv_read.returncode == 0, csv_read.stderr
    assert "rows 2 to 3 of 3" in csv_read.stdout and "A-2" in csv_read.stdout and "A-3" in csv_read.stdout
    assert "\x1b" not in csv_read.stdout and "\u202e" not in csv_read.stdout and "\\u202e" in csv_read.stdout

    csv_json = home.hyg(proj, "doc", "read", "rows.csv", "--rows", "2:3", "--json")
    assert csv_json.returncode == 0
    table_payload = json.loads(csv_json.stdout)
    assert table_payload["headers"] == ["sku", "price"]
    assert table_payload["offset"] == 1 and table_payload["total_rows"] == 3 and len(table_payload["rows"]) == 2

    past_end = home.hyg(proj, "doc", "read", "rows.csv", "--rows", "50:60")
    assert past_end.returncode == 0 and hyg_words.doc_no_rows_from(50) in past_end.stdout

    empty_csv = home.hyg(proj, "doc", "read", "empty.csv")
    assert empty_csv.returncode == 0 and hyg_words.DOC_SHEET_EMPTY in empty_csv.stdout

    headers_only = home.hyg(proj, "doc", "read", "headers_only.csv")
    assert headers_only.returncode == 0, headers_only.stderr
    assert "0 data rows" in headers_only.stdout
    assert "row\tsku\tprice" in headers_only.stdout
    assert hyg_words.DOC_SHEET_EMPTY not in headers_only.stdout

    injected = home.hyg(proj, "doc", "read", "injected.csv", "--rows", "1:1")
    assert injected.returncode == 0, injected.stderr
    injected_lines = injected.stdout.splitlines()
    row_lines = [line for line in injected_lines if line.startswith("1\t")]
    assert row_lines == ["1\tA-1\tok\\n99\\tFAKE\\tinjected"]
    assert not any(line.startswith("99\t") for line in injected_lines)
    injected_json = home.hyg(proj, "doc", "read", "injected.csv", "--rows", "1:1", "--json")
    assert injected_json.returncode == 0
    assert json.loads(injected_json.stdout)["rows"] == [["A-1", "ok\n99\tFAKE\tinjected"]]

    xlsx_read = home.hyg(proj, "doc", "read", "prices.xlsx", "--rows", "1:2")
    assert xlsx_read.returncode == 0 and "A-1" in xlsx_read.stdout and "Sheets: Sheet1, Notes" in xlsx_read.stdout

    from_sub = home.hyg(proj / "sub", "doc", "read", "-C", str(proj), "report.pdf", "--page", "3")
    assert from_sub.returncode == 0 and "Page three" in from_sub.stdout

    # Refusals and mismatches exit 1 without leaking secrets.
    for argv, expected in (
        (["doc", "info", ".env"], hyg_words.DOC_SECRET_REFUSED),
        (["doc", "read", ".env"], hyg_words.DOC_SECRET_REFUSED),
        (["doc", "info", "server.key"], hyg_words.DOC_SECRET_REFUSED),
        (["doc", "info", "link_env.pdf"], hyg_words.DOC_SECRET_REFUSED),
        (["doc", "info", "escape.pdf"], texts.FILE_LEADS_OUT),
        (["doc", "info", "-C", str(proj), "../outside.pdf"], texts.FILE_LEADS_OUT),
        (["doc", "info", "missing.pdf"], texts.NO_SUCH_FILE),
        (["doc", "read", "locked.pdf", "--page", "1"], texts.DOC_ENCRYPTED),
        (["doc", "read", "pack.zip"], texts.DOC_UNSUPPORTED),
        (["doc", "read", "plain.txt"], texts.DOC_UNSUPPORTED),
        (["doc", "read", "blob.bin"], texts.DOC_UNSUPPORTED),
        (["doc", "read", "rows.csv", "--page", "1"], hyg_words.DOC_PAGE_ONLY_DOCUMENT),
        (["doc", "read", "report.pdf", "--rows", "1:2"], hyg_words.DOC_ROWS_ONLY_TABLE),
    ):
        done = home.hyg(proj, *argv)
        assert done.returncode == 1, (argv, done.stdout, done.stderr)
        assert expected in done.stderr, (argv, done.stderr)
        assert "topsecretvalue999" not in done.stdout + done.stderr
        assert "PRIVATEKEY999" not in done.stdout + done.stderr


def test_known_project_paths_and_tilde_refusals(home: DocsHome) -> None:
    proj = home.root / "scoped_proj"
    _make_sample_files(proj)
    (proj / "sub").mkdir()
    outside_dir = home.root / "outside_dir"
    outside_dir.mkdir()
    outside_pdf = outside_dir / "other.pdf"
    outside_pdf.write_text(json.dumps({"pages": ["Outside text"]}), encoding="utf-8")
    beside_pdf = home.root / "other.pdf"
    beside_pdf.write_text(json.dumps({"pages": ["Beside text"]}), encoding="utf-8")
    (proj / "escape_dir").symlink_to(outside_dir)
    (proj / "escape.pdf").symlink_to(outside_pdf)
    (proj / "~").mkdir()
    (proj / "~" / "other.pdf").write_text(json.dumps({"pages": ["Decoy tilde"]}), encoding="utf-8")
    home.api("POST", "/api/sessions", json={"workspace_path": str(proj), "title": "Scoped"})

    # Absolute directory-symlink and `..` paths under a known project are rejected, not reopened as standalone.
    for target in (proj / "escape_dir" / "other.pdf", Path(f"{proj}/sub/../other.pdf")):
        res = home.hyg(home.root, "doc", "info", str(target))
        assert res.returncode == 1, (target, res.stdout, res.stderr)
        assert texts.FILE_LEADS_OUT in res.stderr, (target, res.stderr)

    # `-C` with `~/other.pdf` expands `~` instead of looking up `proj/~/other.pdf`.
    tilde = home.hyg(proj, "doc", "info", "-C", str(proj), "~/other.pdf")
    assert tilde.returncode == 1, (tilde.stdout, tilde.stderr)
    assert texts.FILE_LEADS_OUT in tilde.stderr and "Decoy tilde" not in tilde.stdout + tilde.stderr

    # Relative `..` from a project subfolder works when staying inside the project, and still refuses escapes.
    rel_info = home.hyg(proj / "sub", "doc", "info", "../report.pdf")
    assert rel_info.returncode == 0 and "report.pdf" in rel_info.stdout, rel_info.stderr
    rel_read = home.hyg(proj / "sub", "doc", "read", "../report.pdf", "--page", "1")
    assert rel_read.returncode == 0 and "Page one text" in rel_read.stdout, rel_read.stderr
    for escaped in ("../../other.pdf", "../escape.pdf", "../escape_dir/other.pdf"):
        denied = home.hyg(proj / "sub", "doc", "info", escaped)
        assert denied.returncode == 1 and texts.FILE_LEADS_OUT in denied.stderr, (escaped, denied.stderr)


def test_pdf_skips_extra_info_and_sigint_stops_helper(home: DocsHome, tmp_path: Path) -> None:
    proj = home.root / "pdf_cancel"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "report.pdf").write_text(json.dumps({"pages": ["One", "Two"]}), encoding="utf-8")
    (proj / "slow_pages.pdf").write_text(json.dumps({"pages": ["Slow"]}), encoding="utf-8")

    # `/api/files/open` already returned `pages: 2`, so `hyg doc read` calls only `pdf_pages`.
    log_path = tmp_path / "pdf_calls.jsonl"
    logged_bin = _write_fake_docs_helper(tmp_path / "logged-docs", log_path=log_path)
    done = home.hyg(proj, "doc", "read", "report.pdf", "--page", "2", extra_env={"HYPERGRAVITY_DOCS": str(logged_bin)})
    assert done.returncode == 0 and "Two" in done.stdout, done.stderr
    actions = [json.loads(line)["do"] for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert actions == ["pdf_pages"], actions

    # SIGINT stops the spawned `hypergravity-docs` process group promptly and exits 130.
    pid_path = tmp_path / "slow.pid"
    slow_bin = _write_fake_docs_helper(tmp_path / "slow-docs", pid_path=pid_path)
    proc = subprocess.Popen(
        [sys.executable, "-m", "hypergravity_server.hyg", "doc", "read", "slow_pages.pdf", "--page", "1"],
        env={**home.env, "HYPERGRAVITY_DOCS": str(slow_bin)}, cwd=proj,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True,
    )
    child_pid: int | None = None
    try:
        deadline = time.monotonic() + 15
        while not pid_path.exists() and time.monotonic() < deadline:
            assert proc.poll() is None, proc.stderr.read() if proc.stderr else ""
            time.sleep(0.05)
        assert pid_path.exists(), "fake docs helper did not start"
        child_pid = int(pid_path.read_text(encoding="utf-8").strip())
        t0 = time.monotonic()
        proc.send_signal(signal.SIGINT)
        _, err = proc.communicate(timeout=5)
        elapsed = time.monotonic() - t0
        assert proc.returncode == 130, (proc.returncode, err)
        assert elapsed < 5, elapsed
        end = time.monotonic() + 3
        while time.monotonic() < end:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                child_pid = None
                break
            time.sleep(0.05)
        assert child_pid is None, f"docs helper PID {child_pid} still alive"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)
        if child_pid is not None:
            try:
                os.killpg(child_pid, signal.SIGKILL)
            except OSError:
                pass


def test_older_helper_404_and_missing_doc_meta(home: DocsHome, tmp_path: Path) -> None:
    mode: list[str] = ["open_404"]
    seen: list[str] = []

    class OldHelper(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            path = urlsplit(self.path).path
            seen.append(path)
            if path == "/health":
                code, payload = 200, {"server_id": "old"}
            elif path == "/api/sessions":
                code, payload = 200, {"sessions": []}
            elif path == "/api/projects":
                code, payload = 200, {"projects": []}
            elif mode[0] == "open_404":
                code, payload = 404, {"detail": "Not Found"}
            elif mode[0] == "table_404":
                if path == "/api/files/open":
                    code, payload = 200, {"path": "rows.csv", "kind": "table", "size": 10, "doc_meta": {"format": "csv"}}
                else:
                    code, payload = 404, {"detail": "Not Found"}
            elif mode[0] == "no_meta":
                code, payload = 200, {"path": "report.pdf", "kind": "binary", "size": 100}
            else:
                code, payload = 404, {"detail": "Not Found"}
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            self._reply()

        def log_message(self, *_: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), OldHelper)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({"token": "t" * 32, "server_id": "old", "port": server.server_port}))
        env = {**home.env, "HYPERGRAVITY_CONFIG": str(cfg), "HYPERGRAVITY_DB": str(tmp_path / "old.db")}
        for current, argv, expected_route in (
            ("open_404", ["doc", "info", "report.pdf"], "/api/files/open"),
            ("open_404", ["doc", "read", "report.pdf", "--page", "1"], "/api/files/open"),
            ("table_404", ["doc", "read", "rows.csv", "--rows", "1:2"], "/api/files/table"),
            ("no_meta", ["doc", "info", "report.pdf"], "/api/files/open"),
        ):
            mode[0] = current
            seen.clear()
            done = subprocess.run(
                [sys.executable, "-m", "hypergravity_server.hyg", *argv],
                env=env, cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20,
            )
            assert done.returncode == 1, (current, argv)
            assert hyg_words.UPDATE_FOR_DOCS in done.stderr, (current, argv, done.stderr)
            assert expected_route in seen, (current, argv, seen)
    finally:
        server.shutdown()
        server.server_close()


async def test_unit_older_helper_responses_and_missing_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old_err = HygProblem(docs._OLD_HELPER)
    base = {("GET", "/api/sessions"): {"sessions": []}, ("GET", "/api/projects"): {"projects": []}}

    # Older helper returning 404 on /api/files/open or /api/files/table.
    for failing_route in ("/api/files/open", "/api/files/table"):
        responses = {
            **base,
            ("GET", "/api/files/open"): {"path": "rows.csv", "kind": "table", "size": 10, "doc_meta": {"format": "csv"}},
            ("GET", failing_route): old_err,
        }
        desk, _, _ = _desk(_FakeMac(responses), "read", "rows.csv", "--rows", "1:2")
        with pytest.raises(HygProblem, match=hyg_words.UPDATE_FOR_DOCS):
            await docs.doc(desk)

    # Pre-d6 helper returning 200 without doc_meta for document and CSV files.
    for path, kind in (("report.pdf", "binary"), ("rows.csv", "text")):
        mac = _FakeMac({**base, ("GET", "/api/files/open"): {"path": path, "kind": kind, "size": 100}})
        with pytest.raises(HygProblem, match=hyg_words.UPDATE_FOR_DOCS):
            await docs.doc(_desk(mac, "info", path)[0])

    # Malformed session entries missing `id` are skipped instead of raising KeyError.
    malformed_mac = _FakeMac({
        ("GET", "/api/sessions"): {
            "sessions": [
                {"workspace_path": str(tmp_path), "copy_of": str(tmp_path.parent)},
                {"id": 123, "workspace_path": str(tmp_path), "copy_of": str(tmp_path.parent)},
            ],
        },
        ("GET", "/api/projects"): {"projects": []},
        ("GET", "/api/files/open"): {"path": "report.pdf", "kind": "pdf", "doc_meta": {}},
    })
    malformed_desk, out, _ = _desk(malformed_mac, "info", "report.pdf", folder=str(tmp_path))
    assert await docs.doc(malformed_desk) == 0
    assert "report.pdf" in out.getvalue()

    # Empty doc_meta on read falls back to document format detection, while explicit false stays refused.
    log_path = tmp_path / "unit_pdf.jsonl"
    pid_path = tmp_path / "unit_slow.pid"
    helper_bin = _write_fake_docs_helper(tmp_path / "hypergravity-docs", log_path=log_path, pid_path=pid_path)
    monkeypatch.setenv("HYPERGRAVITY_DOCS", str(helper_bin))
    (tmp_path / "report.pdf").write_text(json.dumps({"pages": ["Fallback page"]}), encoding="utf-8")
    (tmp_path / "slow_info.pdf").write_text(json.dumps({"pages": ["Slow"]}), encoding="utf-8")

    sparse_read_mac = _FakeMac({**base, ("GET", "/api/files/open"): {"path": "report.pdf", "kind": "pdf", "doc_meta": {}}})
    sparse_desk, sparse_out, _ = _desk(sparse_read_mac, "read", "report.pdf", "--page", "1", folder=str(tmp_path))
    assert await docs.doc(sparse_desk) == 0
    assert "Fallback page" in sparse_out.getvalue()

    explicit_false_mac = _FakeMac({
        **base,
        ("GET", "/api/files/open"): {"path": "report.pdf", "kind": "pdf", "doc_meta": {"can_extract_text": False}},
    })
    with pytest.raises(HygProblem, match=texts.DOC_UNSUPPORTED):
        await docs.doc(_desk(explicit_false_mac, "read", "report.pdf", "--page", "1", folder=str(tmp_path))[0])

    # Cancelling during pdf_info terminates the helper promptly and never calls pdf_pages.
    log_path.write_text("", encoding="utf-8")
    slow_mac = _FakeMac({**base, ("GET", "/api/files/open"): {"path": "slow_info.pdf", "kind": "pdf", "doc_meta": {}}})
    slow_desk, _, _ = _desk(slow_mac, "read", "slow_info.pdf", "--page", "1", folder=str(tmp_path))
    task = asyncio.create_task(docs.doc(slow_desk))
    deadline = time.monotonic() + 10
    while not pid_path.exists() and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert pid_path.exists()
    slow_pid = int(pid_path.read_text(encoding="utf-8").strip())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    logged = [json.loads(line)["do"] for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert logged == ["pdf_info"], logged
    end = time.monotonic() + 3
    while time.monotonic() < end:
        try:
            os.kill(slow_pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.05)
    else:
        pytest.fail(f"pdf_info helper PID {slow_pid} still alive")

    # Over-limit --rows sends limit=500, offset=0 and warns on stderr while keeping stdout valid JSON.
    many_mac = _FakeMac({
        **base,
        ("GET", "/api/files/open"): {"path": "rows.csv", "kind": "table", "doc_meta": {"format": "csv"}},
        ("GET", "/api/files/table"): {
            "sheet": "rows.csv", "sheets": ["rows.csv"], "headers": ["a"], "rows": [["1"]],
            "total_rows": 600, "total_cols": 1, "offset": 0, "is_complete": True, "truncated_cells": 0,
        },
    })
    many_desk, many_out, many_err = _desk(many_mac, "read", "rows.csv", "--rows", "1:600", "--json")
    assert await docs.doc(many_desk) == 0
    assert many_mac.calls[-1][0] == "GET" and many_mac.calls[-1][1] == "/api/files/table"
    assert many_mac.calls[-1][2]["offset"] == 0 and many_mac.calls[-1][2]["limit"] == 500
    assert json.loads(many_out.getvalue())["total_rows"] == 600
    assert hyg_words.doc_rows_capped(500) in many_err.getvalue()


async def test_argument_validation_and_help(home: DocsHome) -> None:
    assert read(["doc", "info", "a.pdf"])[0] == "doc"
    assert read(["doc", "read", "a.csv", "--rows", "2:5", "--json"])[1].rows == "2:5"
    bad_cases = (
        ["doc"],
        ["doc", "unknown", "a.pdf"],
        ["doc", "info"],
        ["doc", "info", ""],
        ["doc", "info", "a.pdf", "b.pdf"],
        ["doc", "info", "a.pdf", "--page", "1"],
        ["doc", "info", "a.csv", "--rows", "1:5"],
        ["doc", "read", "a.pdf", "--page", "1", "--rows", "1:5"],
        ["doc", "read", "a.pdf", "--page", "0"],
        ["doc", "read", "a.pdf", "--page", "-1"],
        ["doc", "read", "a.pdf", "--page", "abc"],
        ["doc", "read", "a.pdf", "--page", "1.5"],
        ["doc", "read", "a.pdf", "--page", "\u0661"],
        ["doc", "read", "a.csv", "--rows", "0:5"],
        ["doc", "read", "a.csv", "--rows", "5:2"],
        ["doc", "read", "a.csv", "--rows", "1"],
        ["doc", "read", "a.csv", "--rows", "1:"],
        ["doc", "read", "a.csv", "--rows", "a:b"],
        ["doc", "read", "a.csv", "--rows=-1:5"],
    )
    for bad in bad_cases:
        mac = _FakeMac({})
        desk, _, _ = _desk(mac, *bad[1:])
        with pytest.raises(HygProblem):
            await docs.doc(desk)
        assert mac.calls == [], bad

    for bad in (["doc"], ["doc", "read", "a.pdf", "--page", "0"], ["doc", "read", "a.csv", "--rows", "5:2"]):
        done = home.hyg(home.root, *bad)
        assert done.returncode == 1, (bad, done.stderr)

    for line in hyg_words.HELP_WITH_FILES.splitlines():
        assert len(line) <= 80, line
    helped = home.hyg(home.root, "help", "all")
    assert helped.returncode == 0
    assert "hyg doc info FILE" in helped.stdout
    assert "hyg doc read FILE [--page N | --rows A:B]" in helped.stdout


async def test_first_scan_extends_terminal_page_deadline(tmp_path, monkeypatch):
    helper = _write_fake_docs_helper(tmp_path / "hypergravity-docs")
    monkeypatch.setenv("HYPERGRAVITY_DOCS", str(helper))
    monkeypatch.setattr(docs.extract, "_PDF_PAGE_TIMEOUT", 1.0)
    monkeypatch.setattr(docs.extract, "_PDF_TIMEOUT_SLACK", 0.0)
    pdf = tmp_path / "scan.pdf"
    pdf.write_text(json.dumps({"pages": ["Recovered"], "scan": True}))
    page = await docs._read_pdf_async(str(pdf), 1, 1)
    assert "Recovered" in page.text
