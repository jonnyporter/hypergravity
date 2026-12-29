"""Tests for `hyg widget` and `hyg link` against a real helper, an older 404 helper, and mock desks."""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import httpx
import pytest
from test_hyg_files import Home, make_fake_open

from hypergravity_server import words as texts
from hypergravity_server.hyg import commands as c
from hypergravity_server.hyg import link as link_mod
from hypergravity_server.hyg import widget as widget_mod
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.mac import APP_ID, HygProblem, Mac
from hypergravity_server.hyg.screen import Screen


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Home]:
    made = Home(tmp_path_factory.mktemp("hyg_glance").resolve())
    yield made
    made.close()


def _create_session(home: Home, folder: Path, title: str) -> dict[str, Any]:
    return dict(home.api("POST", "/api/sessions", json={"workspace_path": str(folder), "title": title}))


def _run_mock(
    handler: Any,
    argv: list[str],
    cwd: Path,
    *,
    folder_explicit: bool = False,
) -> tuple[int, str, str]:
    _, args, action = read(argv)
    if folder_explicit:
        args.folder = str(cwd)
    out, err = io.StringIO(), io.StringIO()
    screen = Screen(out=out, err=err)

    async def go() -> int:
        client = httpx.AsyncClient(base_url="http://127.0.0.1", transport=httpx.MockTransport(handler))
        async with Mac("http://127.0.0.1", "tok", client=client) as mac:
            return await action(c.Desk(mac, screen, None, args))  # type: ignore[arg-type]

    code = asyncio.run(go())
    return code, out.getvalue(), err.getvalue()


def test_help_and_widget_lifecycle_all_four_forms(home: Home) -> None:
    assert "hyg widget ls" in HELP
    assert "hyg widget set" in HELP
    assert "hyg widget rm" in HELP
    assert "hyg link [SESSION]" in HELP

    folder = home.folder("widgets")
    secret = "widgetCliSecret998877"
    (folder / ".env").write_text(f"API_SECRET={secret}\n", encoding="utf-8")
    _create_session(home, folder, "Widget project")

    empty = home.hyg(folder, "widget", "ls")
    assert empty.returncode == 0, empty.stderr
    assert empty.stdout.strip() == hyg_words.WIDGET_NONE

    empty_json = home.hyg(folder, "widget", "ls", "--json")
    assert empty_json.returncode == 0, empty_json.stderr
    assert json.loads(empty_json.stdout) == []

    # 1. metric form (also verifies .env secret scrubbing).
    m = home.hyg(
        folder, "widget", "set", "m-1",
        "--form", "metric",
        "--title", f"Check {secret}",
        "--value", "42 passing",
        "--note", "all green",
        "--by", "BuildBot",
        "--json",
    )
    assert m.returncode == 0, m.stderr
    m_row = json.loads(m.stdout)
    assert m_row["slot"] == "m-1"
    assert m_row["form"] == "metric"
    assert m_row["value"] == "42 passing"
    assert m_row["note"] == "all green"
    assert m_row["by"] == "BuildBot"
    assert secret not in m.stdout
    assert "(hidden: API_SECRET)" in m_row["title"]

    # 2. progress form with custom expiry.
    p = home.hyg(
        folder, "widget", "set", "route-migration",
        "--form", "progress",
        "--title", "Route migration",
        "--value", "12 of 18",
        "--progress", "0.67",
        "--note", "6 left in api/",
        "--expires", "3600",
        "--json",
    )
    assert p.returncode == 0, p.stderr
    p_row = json.loads(p.stdout)
    assert p_row["form"] == "progress"
    assert p_row["progress"] == pytest.approx(0.67)
    assert p_row["by"] == "hyg"
    assert p_row["expires_at"] == p_row["updated_at"] + 3600

    # 3. list form with multiple --item entries.
    lst = home.hyg(
        folder, "widget", "set", "checks-1",
        "--form", "list",
        "--title", "Checks",
        "--item", "API=ok",
        "--item", "Rate=a=b",
        "--item", "Empty=",
        "--json",
    )
    assert lst.returncode == 0, lst.stderr
    lst_row = json.loads(lst.stdout)
    assert lst_row["form"] == "list"
    assert lst_row["items"] == [
        {"label": "API", "value": "ok"},
        {"label": "Rate", "value": "a=b"},
        {"label": "Empty", "value": ""},
    ]

    # 4. status form.
    st = home.hyg(
        folder, "widget", "set", "nightly-check",
        "--form", "status",
        "--title", "Nightly",
        "--status", "ready",
        "--note", "2 drafts waiting",
    )
    assert st.returncode == 0, st.stderr
    assert "nightly-check" in st.stdout
    assert "ready" in st.stdout
    assert "2 drafts waiting" in st.stdout

    # List all 4 in plain text and JSON.
    listed = home.hyg(folder, "widget", "ls")
    assert listed.returncode == 0, listed.stderr
    for expected in (
        "m-1", "42 passing", "by BuildBot",
        "route-migration", "12 of 18 (67%)",
        "checks-1", "API ok, Rate a=b",
        "nightly-check", "Nightly: ready, 2 drafts waiting",
    ):
        assert expected in listed.stdout, listed.stdout

    listed_default = home.hyg(folder, "widget")
    assert listed_default.returncode == 0
    assert listed_default.stdout == listed.stdout

    listed_json = json.loads(home.hyg(folder, "widget", "ls", "--json").stdout)
    assert {row["slot"] for row in listed_json} == {"m-1", "route-migration", "checks-1", "nightly-check"}

    # Rate limit on immediate update of an existing slot -> exit 1 with WIDGET_TOO_FAST.
    too_fast = home.hyg(
        folder, "widget", "set", "nightly-check",
        "--form", "status", "--title", "Nightly", "--status", "done",
    )
    assert too_fast.returncode == 1
    assert texts.WIDGET_TOO_FAST in too_fast.stderr

    # Fill remaining 2 slots; 7th fails with 409 WIDGET_TOO_FULL.
    assert home.hyg(folder, "widget", "set", "slot-5", "--form", "metric", "--title", "Five", "--value", "5").returncode == 0
    assert home.hyg(folder, "widget", "set", "slot-6", "--form", "metric", "--title", "Six", "--value", "6").returncode == 0
    full = home.hyg(folder, "widget", "set", "slot-7", "--form", "metric", "--title", "Seven", "--value", "7")
    assert full.returncode == 1
    assert texts.WIDGET_TOO_FULL in full.stderr

    # Remove frees a slot; removing a missing slot exits 1 without the update message.
    assert home.hyg(folder, "widget", "rm", "slot-6").returncode == 3
    removed = home.hyg(folder, "widget", "rm", "slot-6", "--yes")
    assert removed.returncode == 0, removed.stderr
    assert removed.stdout.strip() == hyg_words.widget_removed("slot-6")

    missing = home.hyg(folder, "widget", "rm", "--yes", "slot-6")
    assert missing.returncode == 1
    assert "Widget not found." in missing.stderr
    assert hyg_words.UPDATE_FOR_WIDGETS not in missing.stderr

    rm_json = home.hyg(folder, "widget", "rm", "--yes", "slot-5", "--json")
    assert rm_json.returncode == 0, rm_json.stderr
    assert json.loads(rm_json.stdout) == {"deleted": True, "slot": "slot-5"}

    assert home.hyg(folder, "widget", "set", "slot-7", "--form", "metric", "--title", "Seven", "--value", "7").returncode == 0


def test_widget_validation_errors_exit_1(home: Home) -> None:
    folder = home.folder("widget-bad")
    cases = [
        (["widget", "unknown"], hyg_words.WIDGET_USAGE),
        (["widget", "ls", "extra"], hyg_words.WIDGET_USAGE),
        (["widget", "ls", "--form", "metric"], hyg_words.WIDGET_USAGE),
        (["widget", "set"], hyg_words.WIDGET_SET_USAGE),
        (["widget", "set", "s1"], texts.WIDGET_BAD_FORM),
        (["widget", "rm"], hyg_words.WIDGET_RM_USAGE),
        (["widget", "rm", "a", "b"], hyg_words.WIDGET_RM_USAGE),
        (["widget", "rm", "Bad Slot"], texts.WIDGET_BAD_FORM),
        (["widget", "rm", "s1", "--title", "x"], hyg_words.WIDGET_USAGE),
        (["widget", "set", "Bad", "--form", "metric", "--title", "T", "--value", "1"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "html", "--title", "T", "--value", "1"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "metric", "--title", "  ", "--value", "1"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "metric", "--title", "T"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "metric", "--title", "T", "--value", "1", "--status", "ready"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "progress", "--title", "T", "--value", "1"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "progress", "--title", "T", "--value", "1", "--progress", "1.5"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "progress", "--title", "T", "--value", "1", "--progress", "-0.1"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "progress", "--title", "T", "--value", "1", "--progress", "nan"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "list", "--title", "T", "--item", "noequals"], hyg_words.WIDGET_ITEM_USAGE),
        (["widget", "set", "s1", "--form", "list", "--title", "T", "--note", "nope"], texts.WIDGET_BAD_FORM),
        (
            ["widget", "set", "s1", "--form", "list", "--title", "T",
             "--item", "a=1", "--item", "b=2", "--item", "c=3", "--item", "d=4", "--item", "e=5"],
            texts.WIDGET_BAD_FORM,
        ),
        (["widget", "set", "s1", "--form", "status", "--title", "T", "--status", "bogus"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "status", "--title", "T", "--status", "ready", "--value", "1"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "metric", "--title", "T", "--value", "1", "--expires", "0"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "metric", "--title", "T", "--value", "1", "--expires", "-5"], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "metric", "--title", "T", "--value", "1", "--expires", "9" * 5000], texts.WIDGET_BAD_FORM),
        (["widget", "set", "s1", "--form", "metric", "--title", "T", "--value", "1", "--by", "system"], texts.WIDGET_BAD_BY),
        (["widget", "set", "s1", "--form", "metric", "--title", "T", "--value", "1", "--by", "\uff4d\uff41\uff43"], texts.WIDGET_BAD_BY),
        (["widget", "set", "s1", "--form", "metric", "--title", "T", "--value", "1", "--by", "hyper\u202egravity"], texts.WIDGET_BAD_BY),
    ]
    for argv, expected in cases:
        done = home.hyg(folder, *argv)
        assert done.returncode == 1, f"{argv}: rc={done.returncode} stderr={done.stderr}"
        assert expected in done.stderr, f"{argv}: {done.stderr!r}"
        assert "Traceback" not in done.stderr, f"{argv}: {done.stderr!r}"


def test_widget_scrubbing_omitted_and_relative_project_and_dash_values(home: Home, tmp_path: Path) -> None:
    repo = home.folder("scrub-repo")
    sub = repo / "sub"
    sub.mkdir()
    secret = "cobalt-tiger-pw-42"
    (repo / ".env").write_text(f"API_SECRET={secret}\n", encoding="utf-8")
    _create_session(home, repo, "Scrub project")

    def run_and_remove(cwd: Path, slot: str, *extra: str) -> dict[str, Any]:
        done = home.hyg(cwd, "widget", "set", slot, *extra, "--json")
        assert done.returncode == 0, done.stderr
        try:
            assert secret not in done.stdout
            return dict(json.loads(done.stdout))
        finally:
            assert home.hyg(cwd, "widget", "rm", "--yes", slot).returncode == 0

    # Separate non-home cwd with no --project/-C/--session must still scrub all known sessions.
    other = tmp_path / "outside-cwd"
    other.mkdir()
    omitted = run_and_remove(
        other, "scrub-omit",
        "--form", "metric", "--title", f"Check {secret}", "--value", "ok",
    )
    assert "(hidden: API_SECRET)" in omitted["title"]

    # Relative --project "." and "./sub" resolve against the caller's cwd, not the helper's cwd.
    for slot, proj_arg in (("scrub-dot", "."), ("scrub-sub", "./sub")):
        rel = run_and_remove(
            repo, slot,
            "--form", "metric", "--title", f"Check {secret}", "--value", "ok",
            "--project", proj_arg,
        )
        assert "(hidden: API_SECRET)" in rel["title"]

    # Leading-dash text values stay attached to their flags instead of failing argparse with exit 2.
    dm_row = run_and_remove(
        repo, "delta-m",
        "--form", "metric", "--title", "Delta", "--value", "-5%", "--note", "-3 left",
    )
    assert dm_row["value"] == "-5%"
    assert dm_row["note"] == "-3 left"

    dl_row = run_and_remove(
        repo, "delta-l",
        "--form", "list", "--title", "Delta", "--item", "-1=fail",
    )
    assert dl_row["items"] == [{"label": "-1", "value": "fail"}]


def test_bad_syntax_fails_before_launching_app(home: Home, tmp_path: Path) -> None:
    fake_open, log = make_fake_open(tmp_path)
    cold_env = {
        **home.env,
        "HYPERGRAVITY_CONFIG": str(tmp_path / "missing-config.json"),
        "HYPERGRAVITY_DB": str(tmp_path / "missing.db"),
        "HYPERGRAVITY_OPEN": str(fake_open),
    }
    cases = [
        (["link", "--file", "../etc/passwd"], hyg_words.LINK_BAD_FILE_PATH),
        (["widget", "set", "Bad", "--form", "html", "--title", "T", "--value", "1"], texts.WIDGET_BAD_FORM),
    ]
    for argv, expected in cases:
        done = subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", *argv],
            env=cold_env, cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10,
        )
        assert done.returncode == 1, f"{argv}: rc={done.returncode} stderr={done.stderr}"
        assert expected in done.stderr, f"{argv}: {done.stderr!r}"
        assert not log.exists(), f"{argv} attempted to launch the app"


def test_widget_older_helper_404_shows_update_message(home: Home, tmp_path: Path) -> None:
    class OldHelper(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(length)
            body = json.dumps({"server_id": "old"} if self.path == "/health" else {"detail": "Not Found"}).encode()
            self.send_response(200 if self.path == "/health" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            self._reply()

        def do_POST(self) -> None:  # noqa: N802
            self._reply()

        def do_PUT(self) -> None:  # noqa: N802
            self._reply()

        def do_DELETE(self) -> None:  # noqa: N802
            self._reply()

        def log_message(self, *_: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), OldHelper)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({"token": "t" * 32, "server_id": "old", "port": server.server_port}))
        env = {**home.env, "HYPERGRAVITY_CONFIG": str(cfg), "HYPERGRAVITY_DB": str(tmp_path / "old.db")}
        for argv in (
            ["widget", "ls"],
            ["widget", "set", "m-1", "--form", "status", "--title", "T", "--status", "ready"],
            ["widget", "rm", "--yes", "m-1"],
        ):
            done = subprocess.run(
                [sys.executable, "-m", "hypergravity_server.hyg", *argv],
                env=env, cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20,
            )
            assert done.returncode == 1, argv
            assert hyg_words.UPDATE_FOR_WIDGETS in done.stderr, done.stderr
    finally:
        server.shutdown()
        server.server_close()


def test_widget_display_handles_expired_missing_fields_and_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = int(time.time())
    recorded: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/widgets":
            return httpx.Response(
                200,
                json={
                    "widgets": [
                        {
                            "slot": "old-slot",
                            "form": "status",
                            "title": "Nightly\x1b[31m\u202e",
                            "status": "failed",
                            "expires_at": now - 60,
                        },
                        {
                            "slot": "bare-slot",
                            "form": "list",
                            "title": "Minimal",
                        },
                        {
                            "slot": "p-empty",
                            "form": "progress",
                            "title": "Migration",
                            "value": "",
                            "progress": 0.5,
                        },
                        {
                            "slot": "p-huge",
                            "form": "progress",
                            "title": "Overflow",
                            "value": "x",
                            "progress": 1e308,
                        },
                    ]
                },
            )
        if request.method == "PUT" and request.url.path == "/api/widgets/m-2":
            body = json.loads(request.content)
            recorded.append(body)
            return httpx.Response(200, json={"slot": "m-2", **body, "by": "hyg", "updated_at": now})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    code, out, err = _run_mock(handler, ["widget", "ls"], tmp_path)
    assert code == 0 and err == ""
    assert hyg_words.WIDGET_OUT_OF_DATE in out
    assert "Minimal" in out
    assert "Migration: (50%)" in out
    assert "Overflow: x" in out
    assert "\x1b" not in out and "\u202e" not in out

    # Explicit --project (resolved relative to caller cwd) and --session are sent cleanly.
    monkeypatch.chdir(tmp_path)
    code, out, _ = _run_mock(
        handler,
        [
            "widget", "set", "m-2", "--form", "metric", "--title", "Tests", "--value", "10",
            "--project", "./sub", "--session", "sess-1", "--json",
        ],
        tmp_path,
    )
    assert code == 0
    assert json.loads(out)["slot"] == "m-2"
    assert recorded[-1]["project"] == str((tmp_path / "sub").resolve())
    assert recorded[-1]["session_id"] == "sess-1"

    # Without --project or -C, project is omitted so the helper scrubs all known sessions.
    _run_mock(
        handler,
        ["widget", "set", "m-2", "--form", "metric", "--title", "Tests", "--value", "10"],
        tmp_path,
    )
    assert "project" not in recorded[-1]

    # Explicit -C sets project when --project is omitted.
    _run_mock(
        handler,
        ["widget", "set", "m-2", "--form", "metric", "--title", "Tests", "--value", "10"],
        tmp_path,
        folder_explicit=True,
    )
    assert recorded[-1]["project"] == str(tmp_path.resolve())

    # Direct call also rejects reserved `by`.
    with pytest.raises(HygProblem, match=texts.WIDGET_BAD_BY):
        _run_mock(
            handler,
            ["widget", "set", "m-2", "--form", "metric", "--title", "T", "--value", "1", "--by", "verified"],
            tmp_path,
        )
    assert widget_mod._is_reserved_by("MAC") is True
    assert link_mod.build_session_url("s1", file_path="a/my file.py", line=12) == (
        "hypergravity://session/s1?file=a/my%20file.py&line=12"
    )


def test_hyg_link_generation_open_and_security_checks(home: Home, tmp_path: Path) -> None:
    folder = home.folder("linking")
    (folder / "src").mkdir()
    (folder / "src" / "my retry.py").write_text("x = 1\n", encoding="utf-8")
    (folder / ".env").write_text("TOKEN=secretValue123\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("nope\n", encoding="utf-8")
    (folder / "escape.txt").symlink_to(outside)
    (folder / "gitcfg").symlink_to(folder / ".git" / "config")
    (folder / "gitdir").symlink_to(folder / ".git")

    session = _create_session(home, folder, "Fix router clash")
    sid = session["id"]

    # Default session in cwd.
    basic = home.hyg(folder, "link")
    assert basic.returncode == 0, basic.stderr
    assert basic.stdout == f"hypergravity://session/{sid}\n"

    # Named session by short ID and title.
    by_id = home.hyg(home.root, "link", sid[:6])
    assert by_id.returncode == 0 and by_id.stdout == f"hypergravity://session/{sid}\n"
    by_title = home.hyg(home.root, "link", "Fix router clash")
    assert by_title.returncode == 0 and by_title.stdout == f"hypergravity://session/{sid}\n"

    # Archived session still resolves by name.
    assert home.hyg(folder, "archive", sid).returncode == 0
    archived_link = home.hyg(home.root, "link", sid[:6])
    assert archived_link.returncode == 0 and archived_link.stdout == f"hypergravity://session/{sid}\n"
    assert home.hyg(folder, "archive", "--undo", sid).returncode == 0

    # --message, --file (including .env and spaces), and --file --line.
    msg = home.hyg(folder, "link", "--message", "msg+1/2")
    assert msg.returncode == 0 and msg.stdout == f"hypergravity://session/{sid}?message=msg%2B1%2F2\n"

    file_only = home.hyg(folder, "link", "--file", "src/my retry.py")
    assert file_only.returncode == 0
    assert file_only.stdout == f"hypergravity://session/{sid}?file=src/my%20retry.py\n"

    file_line = home.hyg(folder, "link", "--file", "src/my retry.py", "--line", "42")
    assert file_line.returncode == 0
    assert file_line.stdout == f"hypergravity://session/{sid}?file=src/my%20retry.py&line=42\n"

    env_file = home.hyg(folder, "link", "--file", ".env")
    assert env_file.returncode == 0 and env_file.stdout == f"hypergravity://session/{sid}?file=.env\n"
    assert "secretValue123" not in env_file.stdout + env_file.stderr

    # --open invokes HYPERGRAVITY_OPEN with the exact URL without launching a real window.
    fake_open, log = make_fake_open(tmp_path)
    open_env = {**home.env, "HYPERGRAVITY_OPEN": str(fake_open)}
    opened = subprocess.run(
        [sys.executable, "-m", "hypergravity_server.hyg", "link", "--file", "src/my retry.py", "--line", "7", "--open"],
        env=open_env, cwd=folder, text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=30,
    )
    assert opened.returncode == 0, opened.stderr
    expected_url = f"hypergravity://session/{sid}?file=src/my%20retry.py&line=7"
    assert opened.stdout == f"{expected_url}\n"
    assert json.loads(log.read_text().splitlines()[-1]) == ["-b", APP_ID, expected_url]

    # Failed --open exits 1 with empty stdout.
    fail_open = subprocess.run(
        [sys.executable, "-m", "hypergravity_server.hyg", "link", "--open"],
        env={**home.env, "HYPERGRAVITY_APP": "/nowhere.app"},
        cwd=folder, text=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=30,
    )
    assert fail_open.returncode == 1 and fail_open.stdout == ""
    assert "isn’t installed on this computer" in fail_open.stderr

    # Invalid flags, paths, lines, messages, and symlink escapes exit 1.
    empty_folder = home.folder("no-sessions")
    no_sess = home.hyg(empty_folder, "link")
    assert no_sess.returncode == 1 and "No sessions in this folder" in no_sess.stderr

    bad_cases = [
        (["link", "--message", "m1", "--file", "a.py"], hyg_words.LINK_FLAG_CONFLICT),
        (["link", "--line", "3"], hyg_words.LINK_LINE_NEEDS_FILE),
        (["link", "--file", "a.py", "--line", "0"], hyg_words.LINK_BAD_LINE),
        (["link", "--file", "a.py", "--line", "-2"], hyg_words.LINK_BAD_LINE),
        (["link", "--file", "a.py", "--line", "ten"], hyg_words.LINK_BAD_LINE),
        (["link", "--file", "a.py", "--line", "9" * 5000], hyg_words.LINK_BAD_LINE),
        (["link", "--message", ""], hyg_words.LINK_BAD_MESSAGE),
        (["link", "--message", "m\u202e1"], hyg_words.LINK_BAD_MESSAGE),
        (["link", "--file", ""], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "/etc/passwd"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "../secret.txt"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "src/../a.py"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "src/./a.py"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "src//a.py"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "src\\a.py"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", ".git/config"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", ".GIT/HEAD"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "%2e%2e/a.py"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "%252e%252e/a.py"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "src%2fa.py"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "a\u202eb.py"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "escape.txt"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "gitcfg"], hyg_words.LINK_BAD_FILE_PATH),
        (["link", "--file", "gitdir"], hyg_words.LINK_BAD_FILE_PATH),
    ]
    for argv, expected in bad_cases:
        done = home.hyg(folder, *argv)
        assert done.returncode == 1, f"{argv}: rc={done.returncode} stderr={done.stderr}"
        assert expected in done.stderr, f"{argv}: {done.stderr!r}"
        assert "Traceback" not in done.stderr, f"{argv}: {done.stderr!r}"
