"""Tests for `hyg import` and `hyg keys`, including local fallback and exit codes."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import httpx
import pytest
from support.shell import HELPER, needed, path_with

from hypergravity_server import words as texts
from hypergravity_server.hyg import imports as hyg_imports
from hypergravity_server.hyg import keys as hyg_keys
from hypergravity_server.hyg import words as hyg_words
from hypergravity_server.hyg.__main__ import read
from hypergravity_server.hyg.commands import Desk
from hypergravity_server.hyg.mac import HygProblem
from hypergravity_server.hyg.screen import Screen

SERVER_DIR = Path(__file__).resolve().parents[1]
TEST_PATH = path_with()
SECRET_VALUE = "tok_unique_value_5544332211_abc"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def _make_claude_session(home: Path, project: Path, *, title: str, text: str) -> tuple[str, Path]:
    sid = str(uuid.uuid4())
    encoded = str(project).replace("/", "-").replace("\\", "-").replace(":", "-")
    path = home / ".claude" / "projects" / encoded / f"{sid}.jsonl"
    _write_jsonl(
        path,
        [
            {"type": "summary", "summary": title},
            {
                "type": "user",
                "cwd": str(project),
                "timestamp": "2026-12-24T19:00:00Z",
                "message": {"role": "user", "content": text},
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-24T19:02:00Z",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Added backoff with jitter."}],
                },
            },
        ],
    )
    return sid, path


def _make_codex_session(home: Path, project: Path) -> Path:
    path = home / ".codex" / "sessions" / "2026" / "12" / "21" / "rollout-2026-12-21-abc.jsonl"
    _write_jsonl(
        path,
        [
            {
                "type": "session_meta",
                "timestamp": "2026-12-21T08:00:00Z",
                "payload": {"id": "codex-thread-1", "cwd": str(project)},
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:02:00Z",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Add cursor pagination to events"}],
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:04:00Z",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Added opaque cursor tokens."}],
                },
            },
        ],
    )
    return path


def _make_pi_session(home: Path, project: Path) -> Path:
    path = home / ".pi" / "agent" / "sessions" / "--harbor-api--" / "2026-12-18_pi.jsonl"
    _write_jsonl(
        path,
        [
            {"type": "session", "id": "pi-session-1", "cwd": str(project)},
            {"type": "session_info", "name": "Notes on webhook retries"},
            {
                "type": "message",
                "timestamp": 1766052000000,
                "message": {"role": "user", "content": [{"type": "text", "text": "Summarize webhook rules"}]},
            },
            {
                "type": "message",
                "timestamp": 1766052010000,
                "message": {"role": "assistant", "content": [{"type": "text", "text": "Retries back off three times."}]},
            },
        ],
    )
    return path


class MovingInHome:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.port = _free_port()
        pythonpath = os.environ.get("PYTHONPATH")
        paths = [str(SERVER_DIR), *(pythonpath.split(os.pathsep) if pythonpath else [])]
        self.env = {
            **needed(root),
            "PATH": TEST_PATH,
            "SHELL": "/bin/false",
            "HOME": str(root),
            "TERM": "xterm-256color",
            "LANG": "en_US.UTF-8",
            "PYTHONPATH": os.pathsep.join(dict.fromkeys(paths)),
            "HYPERGRAVITY_CONFIG": str(root / "config.json"),
            "HYPERGRAVITY_DB": str(root / "helper.db"),
            "HYPERGRAVITY_ENGINE": "none",
            "HYPERGRAVITY_AGENTS_IN": str(root / "programs"),
            "HYPERGRAVITY_HOST": "127.0.0.1",
            "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
            "HYPERGRAVITY_DISABLE_MDNS": "1",
            "HYPERGRAVITY_LM_STUDIO_URL": "http://127.0.0.1:9",
            "HYPERGRAVITY_OPEN": "/usr/bin/false",
        }
        helper_log = root / "helper.log"
        with helper_log.open("wb") as out:
            self._proc = subprocess.Popen(
                [*HELPER, "--port", str(self.port)],
                env=self.env,
                cwd=root,
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=subprocess.STDOUT,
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

    def hyg(self, folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", *args],
            env=self.env,
            cwd=folder,
            text=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=40,
            start_new_session=True,
        )


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[MovingInHome]:
    made = MovingInHome(tmp_path_factory.mktemp("hyg_moving_in").resolve())
    yield made
    made.close()


class _FakeMac:
    def __init__(self, responses: dict[tuple[str, str], Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, Any]] = []

    async def get(self, path: str, **more: Any) -> Any:
        return self._handle("GET", path, more.get("params"))

    async def post(self, path: str, body: dict[str, Any] | None = None, **_: Any) -> Any:
        return self._handle("POST", path, body)

    def _handle(self, method: str, path: str, payload: Any) -> Any:
        self.calls.append((method, path, payload))
        value = self.responses[(method, path)]
        if isinstance(value, Exception):
            raise value
        return value


def _desk(mac: _FakeMac, *argv: str) -> tuple[Desk, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    _, args, _ = read(list(argv))
    return Desk(mac, Screen(out=out, err=err), None, args), out, err  # type: ignore[arg-type]


def test_hyg_import_end_to_end(home: MovingInHome) -> None:
    empty = home.hyg(home.root, "import")
    assert empty.returncode == 0, empty.stderr
    assert hyg_words.IMPORT_NOTHING_SCANNED in empty.stdout
    assert "hyg import --scan" in empty.stdout

    empty_json = home.hyg(home.root, "import", "--json")
    assert empty_json.returncode == 0, empty_json.stderr
    assert json.loads(empty_json.stdout)["total"] == 0
    assert json.loads(empty_json.stdout)["scanned_at"] is None

    project = home.root / "harbor-api"
    project.mkdir()
    (project / ".env").write_text(f"HARBOR_TOKEN={SECRET_VALUE}\n", encoding="utf-8")
    _, claude_path = _make_claude_session(
        home.root,
        project,
        title="Fix retry backoff on 429",
        text=f"Fix retry backoff using {SECRET_VALUE} in client.py",
    )
    _make_codex_session(home.root, project)
    _make_pi_session(home.root, project)

    scanned = home.hyg(home.root, "import", "--scan")
    assert scanned.returncode == 0, scanned.stderr
    assert "3 conversations" in scanned.stdout
    assert "Claude Code" in scanned.stdout
    assert "Codex" in scanned.stdout
    assert "Pi" in scanned.stdout
    assert SECRET_VALUE not in scanned.stdout + scanned.stderr

    rescan = home.hyg(home.root, "import", "--scan", "--json")
    assert rescan.returncode == 0, rescan.stderr
    rescan_data = json.loads(rescan.stdout)
    assert rescan_data["total"] == 3
    assert rescan_data["indexed"] == 0
    assert rescan_data["skipped"] == 0

    listed = home.hyg(home.root, "import")
    assert listed.returncode == 0, listed.stderr
    assert "harbor-api" in listed.stdout
    assert "Fix retry backoff on 429" in listed.stdout
    assert "Add cursor pagination to events" in listed.stdout
    assert "Notes on webhook retries" in listed.stdout
    assert hyg_words.IMPORT_NATIVE_RESUME in listed.stdout
    assert hyg_words.IMPORT_SUMMARY_RESUME in listed.stdout
    assert SECRET_VALUE not in listed.stdout + listed.stderr

    searched = home.hyg(home.root, "import", "--search", "retry", "backoff")
    assert searched.returncode == 0, searched.stderr
    assert "Fix retry backoff on 429" in searched.stdout
    assert "Add cursor pagination to events" not in searched.stdout

    searched_json = home.hyg(home.root, "import", "--search", "retry", "--json")
    assert searched_json.returncode == 0, searched_json.stderr
    items = [item for group in json.loads(searched_json.stdout)["groups"] for item in group["items"]]
    claude_item = next(item for item in items if item["source"] == "claude")
    assert SECRET_VALUE not in searched_json.stdout

    scan_search = home.hyg(home.root, "import", "--scan", "--search", "cursor", "--json")
    assert scan_search.returncode == 0, scan_search.stderr
    scan_search_items = [item for group in json.loads(scan_search.stdout)["groups"] for item in group["items"]]
    assert [item["source"] for item in scan_search_items] == ["codex"]

    all_items = {
        item["source"]: item
        for group in json.loads(home.hyg(home.root, "import", "--json").stdout)["groups"]
        for item in group["items"]
    }
    pi_id = all_items["pi"]["id"]

    continued = home.hyg(home.root, "import", "--continue", claude_item["id"], "--json")
    assert continued.returncode == 0, continued.stderr
    continued_data = json.loads(continued.stdout)
    assert continued_data["already_existed"] is False
    assert continued_data["resume_kind"] == "native"
    session_short = continued_data["session"]["id"][:4]

    again = home.hyg(home.root, "import", "--continue", claude_item["id"])
    assert again.returncode == 0, again.stderr
    assert hyg_words.IMPORT_ALREADY_IN in again.stdout
    assert f"hyg go -s {session_short}" in again.stdout

    listed_after = home.hyg(home.root, "import")
    assert listed_after.returncode == 0, listed_after.stderr
    assert hyg_words.IMPORT_ALREADY_IN in listed_after.stdout

    pi_continued = home.hyg(home.root, "import", "--continue", pi_id)
    assert pi_continued.returncode == 0, pi_continued.stderr
    assert hyg_words.IMPORT_SUMMARY_RESUME in pi_continued.stdout

    missing = home.hyg(home.root, "import", "--continue", "imp_missing")
    assert missing.returncode == 1
    assert texts.IMPORT_NOT_FOUND in missing.stderr

    # Removing a scanned transcript reports IMPORT_FILE_MISSING on continue.
    _, removed_path = _make_claude_session(
        home.root,
        project,
        title="Removed file session",
        text="Check file removal handling",
    )
    home.hyg(home.root, "import", "--scan")
    refreshed = [
        item
        for group in json.loads(home.hyg(home.root, "import", "--search", "removal", "--json").stdout)["groups"]
        for item in group["items"]
    ]
    removed_id = refreshed[0]["id"]
    removed_path.unlink()
    gone = home.hyg(home.root, "import", "--continue", removed_id)
    assert gone.returncode == 1
    assert hyg_words.IMPORT_FILE_MISSING_CLI in gone.stderr


def shown(on_mac: str, elsewhere: str) -> str:
    """Windows and Linux have the names on their own keyboards."""
    return on_mac if sys.platform == "darwin" else elsewhere


def test_hyg_keys_end_to_end_and_help(home: MovingInHome) -> None:
    key_path = home.root / "keybindings.json"
    key_path.unlink(missing_ok=True)

    defaults = home.hyg(home.root, "keys")
    assert defaults.returncode == 0, defaults.stderr
    assert "changes" in defaults.stdout
    assert shown("⌥⌘1", "Ctrl+Alt+1") in defaults.stdout
    assert "In the message box" in defaults.stdout

    no_custom = home.hyg(home.root, "keys", "--custom")
    assert no_custom.returncode == 0, no_custom.stderr
    assert hyg_words.KEYS_NO_CUSTOM in no_custom.stdout

    check_ok = home.hyg(home.root, "keys", "--check")
    assert check_ok.returncode == 0, check_ok.stderr
    assert hyg_words.KEYS_CHECK_OK in check_ok.stdout

    key_path.write_text(
        json.dumps({
            "version": 1,
            "bindings": [
                {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
                {"command": "send", "key": "return", "modifiers": [shown("control", "option")], "when": "composer"},
                {"command": "files", "key": None, "modifiers": [], "when": "everywhere"},
            ],
        }),
        encoding="utf-8",
    )

    custom = home.hyg(home.root, "keys", "--custom")
    assert custom.returncode == 0, custom.stderr
    assert "changes" in custom.stdout and shown("⌥⌘D", "Ctrl+Alt+D") in custom.stdout
    assert "send" in custom.stdout and shown("⌃Return", "Alt+Enter") in custom.stdout
    assert "files" in custom.stdout and hyg_words.KEYS_UNBOUND in custom.stdout
    assert "newSession" not in custom.stdout

    custom_json = home.hyg(home.root, "keys", "--custom", "--json")
    assert custom_json.returncode == 0, custom_json.stderr
    parsed_custom = json.loads(custom_json.stdout)
    assert [row["command"] for row in parsed_custom["bindings"]] == ["changes", "send", "files"]
    assert parsed_custom["issues"] == [] and parsed_custom["clashes"] == [] and parsed_custom["error"] is None

    full = home.hyg(home.root, "keys")
    assert full.returncode == 0, full.stderr
    assert hyg_words.KEYS_CUSTOM_TAG in full.stdout
    assert home.hyg(home.root, "keys", "--check").returncode == 0

    # Clashed overrides fail --check (plain and JSON), while list still prints and exits 0.
    key_path.write_text(
        json.dumps({
            "version": 1,
            "bindings": [
                {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
                {"command": "files", "key": "d", "modifiers": ["command", "option"], "when": "changes"},
            ],
        }),
        encoding="utf-8",
    )
    list_clash = home.hyg(home.root, "keys")
    assert list_clash.returncode == 0
    assert "Already used by changes" in list_clash.stderr

    check_clash = home.hyg(home.root, "keys", "--check")
    assert check_clash.returncode == 1
    assert "Already used by changes" in check_clash.stdout

    check_clash_json = home.hyg(home.root, "keys", "--check", "--json")
    assert check_clash_json.returncode == 1
    assert len(json.loads(check_clash_json.stdout)["clashes"]) == 1

    # Corrupt JSON fails --check with KEYBINDINGS_LOAD_FAILED.
    key_path.write_text("{broken", encoding="utf-8")
    check_bad = home.hyg(home.root, "keys", "--check")
    assert check_bad.returncode == 1
    assert texts.KEYBINDINGS_LOAD_FAILED in check_bad.stdout

    check_bad_json = home.hyg(home.root, "keys", "--check", "--json")
    assert check_bad_json.returncode == 1
    assert json.loads(check_bad_json.stdout)["error"] == texts.KEYBINDINGS_LOAD_FAILED

    helped = home.hyg(home.root, "help", "all")
    assert helped.returncode == 0
    for needle in ("hyg import", "hyg keys"):
        matching = [line for line in helped.stdout.splitlines() if needle in line]
        assert matching and len(matching[0]) <= 80


def test_hyg_keys_local_fallback_without_helper(tmp_path: Path) -> None:
    cfg = tmp_path / "config.json"
    env = {
        **needed(tmp_path),
        "PATH": TEST_PATH,
        "SHELL": "/bin/false",
        "HOME": str(tmp_path),
        "TERM": "dumb",
        "LANG": "en_US.UTF-8",
        "PYTHONPATH": os.pathsep.join(filter(None, [str(SERVER_DIR), os.environ.get("PYTHONPATH")])),
        "HYPERGRAVITY_CONFIG": str(cfg),
        "HYPERGRAVITY_DB": str(tmp_path / "missing.db"),
        "HYPERGRAVITY_OPEN": "/usr/bin/false",
    }

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "hypergravity_server.hyg", *args],
            env=env,
            cwd=tmp_path,
            text=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=20,
        )

    # No config.json and no keybindings.json.
    listed = run("keys")
    assert listed.returncode == 0, listed.stderr
    assert "changes" in listed.stdout
    assert hyg_words.KEYS_LOCAL_OFFLINE in listed.stderr
    assert run("keys", "--check").returncode == 0
    assert hyg_words.KEYS_NO_CUSTOM in run("keys", "--custom").stdout

    # Valid local override with stale config.json pointing to a closed port.
    cfg.write_text(json.dumps({"token": "t" * 32, "server_id": "offline", "port": _free_port()}))
    key_path = tmp_path / "keybindings.json"
    key_path.write_text(
        json.dumps({
            "version": 1,
            "bindings": [
                {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
            ],
        }),
        encoding="utf-8",
    )
    custom_json = run("keys", "--custom", "--json")
    assert custom_json.returncode == 0, custom_json.stderr
    assert hyg_words.KEYS_LOCAL_OFFLINE in custom_json.stderr
    data = json.loads(custom_json.stdout)
    assert [row["command"] for row in data["bindings"]] == ["changes"]
    assert data["path"] == str(key_path)
    assert run("keys", "--check").returncode == 0

    # Clashed and corrupt local keybindings.json both exit 1 with --check.
    key_path.write_text(
        json.dumps({
            "version": 1,
            "bindings": [
                {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
                {"command": "files", "key": "d", "modifiers": ["command", "option"], "when": "changes"},
            ],
        }),
        encoding="utf-8",
    )
    clash = run("keys", "--check", "--json")
    assert clash.returncode == 1
    assert len(json.loads(clash.stdout)["clashes"]) == 1

    key_path.write_text("{not json", encoding="utf-8")
    corrupt = run("keys", "--check")
    assert corrupt.returncode == 1
    assert texts.KEYBINDINGS_LOAD_FAILED in corrupt.stdout


def test_older_helper_404_and_auth_failures(home: MovingInHome, tmp_path: Path) -> None:
    status_for_keys = [404]

    class StubHelper(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(length)
            if self.path == "/health":
                code, body = 200, {"server_id": "stub"}
            elif self.path.startswith("/api/keys"):
                code = status_for_keys[0]
                body = {"detail": "Not Found" if code == 404 else "Access denied."}
            else:
                code, body = 404, {"detail": "Not Found"}
            payload = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:  # noqa: N802
            self._reply()

        def do_POST(self) -> None:  # noqa: N802
            self._reply()

        def log_message(self, *_: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), StubHelper)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = tmp_path / "config.json"
        cfg.write_text(json.dumps({"token": "t" * 32, "server_id": "stub", "port": server.server_port}))
        (tmp_path / "keybindings.json").write_text(
            json.dumps({
                "version": 1,
                "bindings": [
                    {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
                ],
            }),
            encoding="utf-8",
        )
        env = {**home.env, "HYPERGRAVITY_CONFIG": str(cfg), "HYPERGRAVITY_DB": str(tmp_path / "stub.db")}

        def run(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-m", "hypergravity_server.hyg", *args],
                env=env,
                cwd=tmp_path,
                text=True,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=20,
            )

        for argv in (["import"], ["import", "--scan"], ["import", "--continue", "imp_1"]):
            done = run(*argv)
            assert done.returncode == 1, argv
            assert hyg_words.UPDATE_FOR_IMPORTS in done.stderr, done.stderr

        # Older 404 helper falls back to local keybindings.json.
        fallback = run("keys", "--custom", "--json")
        assert fallback.returncode == 0, fallback.stderr
        assert hyg_words.KEYS_LOCAL_OLD in fallback.stderr
        assert [row["command"] for row in json.loads(fallback.stdout)["bindings"]] == ["changes"]

        # Auth and permission errors never bypass the helper via local fallback.
        for code in (401, 403):
            status_for_keys[0] = code
            denied = run("keys")
            assert denied.returncode == 1, code
            assert denied.stdout == ""
            assert hyg_words.KEYS_LOCAL_OLD not in denied.stderr
            assert hyg_words.KEYS_LOCAL_UNREACHABLE not in denied.stderr
    finally:
        server.shutdown()
        server.server_close()


async def test_unit_parsing_partial_scan_escaping_and_missing_fields(home: MovingInHome, tmp_path: Path) -> None:
    assert read(["import"])[0] == "import"
    assert read(["import", "--scan"])[1].scan is True
    assert read(["import", "--search", "retry", "429", "--json"])[1].search == ["retry", "429"]
    assert read(["import", "--continue", "imp_1"])[1].continue_id == "imp_1"
    assert read(["keys", "--custom", "--check", "--json"])[0] == "keys"

    for bad in (
        ["import", "--scan", "--continue", "imp_1"],
        ["import", "--search", "retry", "--continue", "imp_1"],
        ["import", "--continue", ""],
        ["import", "--continue", "   "],
        ["import", "--continue", "."],
        ["import", "--continue", ".."],
        ["import", "--continue", "a/b"],
        ["import", "--continue", "a\\b"],
        ["import", "--continue", "a\nb"],
        ["import", "--search", ""],
        ["import", "--search", "   "],
        ["import", "--scan", "--search", "   "],
        ["import", "--continue", "imp_1", "-C", ""],
        ["import", "--continue", "imp_1", "-C", "   "],
    ):
        with pytest.raises(HygProblem):
            read(bad)
        cli = home.hyg(home.root, *bad)
        assert cli.returncode == 2, bad

    with pytest.raises(HygProblem):
        read(["import", "--continue", "a\x00b"])

    # Empty -C is rejected without touching the helper.
    empty_folder_mac = _FakeMac({})
    _, empty_folder_args, _ = read(["import"])
    empty_folder_args.continue_id = "imp_1"
    empty_folder_args.folder = ""
    with pytest.raises(HygProblem, match='Folder not found: ""'):
        await hyg_imports.imports(Desk(empty_folder_mac, Screen(), None, empty_folder_args))  # type: ignore[arg-type]
    assert empty_folder_mac.calls == []

    # Partial source failure succeeds (exit 0) and escapes ANSI/bidi characters.
    partial_mac = _FakeMac({
        ("POST", "/api/imports/scan"): {
            "total": 1,
            "indexed": 1,
            "skipped": 0,
            "sources": [
                {"id": "claude", "count": 1, "error": None},
                {"id": "t3code", "count": 0, "error": "Boom\x1b[31m\u202e"},
            ],
        },
        ("GET", "/api/imports"): {
            "total": 2,
            "scanned_at": "2026-12-26T02:00:00Z",
            "sources": [
                {"id": "t3code", "count": 0, "error": "Store unreadable\u200b"},
            ],
            "groups": [
                {
                    "project": "",
                    "name": "",
                    "items": [
                        {
                            "id": "imp_1",
                            "source": "future\u200b",
                            "title": "Fix\x1b[31m\u200b bug\u202e",
                            "message_count": None,
                        }
                    ],
                }
            ],
        },
        ("POST", "/api/imports/imp_1/continue"): {
            "session": {"id": "12345678-abcd", "title": "Fix\u200b bug\r\nsecond", "workspace_path": str(tmp_path)},
            "already_existed": False,
            "resume_kind": "summary",
        },
    })
    scan_desk, scan_out, _ = _desk(partial_mac, "import", "--scan")
    assert await hyg_imports.imports(scan_desk) == 0
    assert "\x1b" not in scan_out.getvalue() and "\u202e" not in scan_out.getvalue()
    assert "\\u202e" in scan_out.getvalue()

    list_desk, list_out, list_err = _desk(partial_mac, "import")
    assert await hyg_imports.imports(list_desk) == 0
    assert "Other" in list_out.getvalue()
    assert "0 messages" in list_out.getvalue()
    assert "1 more." in list_out.getvalue()
    assert "\u200b" not in list_out.getvalue() and "\\u200b" in list_out.getvalue()
    assert "\\u200b" in list_err.getvalue()
    assert "\x1b" not in list_out.getvalue() and "\u202e" not in list_out.getvalue()

    # `--continue` omits workspace_path unless -C is passed, and escapes format chars in title.
    cont_desk, cont_out, _ = _desk(partial_mac, "import", "--continue", "imp_1")
    assert await hyg_imports.imports(cont_desk) == 0
    assert partial_mac.calls[-1] == ("POST", "/api/imports/imp_1/continue", {})
    assert "1234" in cont_out.getvalue()
    assert "\u200b" not in cont_out.getvalue() and "\\u200b" in cont_out.getvalue()
    assert "\\u000d" not in cont_out.getvalue()

    # Missing source file gives CLI-accurate instructions pointing to the Mac or iPhone app.
    missing_file_mac = _FakeMac({("POST", "/api/imports/imp_1/continue"): HygProblem(texts.IMPORT_FILE_MISSING)})
    with pytest.raises(HygProblem) as missing_exc:
        await hyg_imports.imports(_desk(missing_file_mac, "import", "--continue", "imp_1")[0])
    assert str(missing_exc.value) == hyg_words.IMPORT_FILE_MISSING_CLI

    cont_folder_desk, _, _ = _desk(partial_mac, "import", "--continue", "imp_1", "-C", str(tmp_path))
    assert await hyg_imports.imports(cont_folder_desk) == 0
    assert partial_mac.calls[-1] == (
        "POST",
        "/api/imports/imp_1/continue",
        {"workspace_path": str(tmp_path.resolve())},
    )

    # All-sources-failed scan returns exit code 1 in plain and JSON modes.
    failed_scan_mac = _FakeMac({
        ("POST", "/api/imports/scan"): {
            "total": 0,
            "indexed": 0,
            "skipped": 0,
            "sources": [
                {"id": "claude", "count": 0, "error": "Unreadable"},
                {"id": "t3code", "count": 0, "error": "Unreadable"},
            ],
        },
    })
    assert await hyg_imports.imports(_desk(failed_scan_mac, "import", "--scan")[0]) == 1
    fail_json_desk, fail_json_out, _ = _desk(failed_scan_mac, "import", "--scan", "--json")
    assert await hyg_imports.imports(fail_json_desk) == 1
    assert len(json.loads(fail_json_out.getvalue())["sources"]) == 2

    # Keys preserves unknown future modifiers/contexts and escapes control characters.
    odd_keys_mac = _FakeMac({
        ("GET", "/api/keys"): {
            "version": 1,
            "bindings": [
                {"command": "future\u200b", "key": "x\x1b[31m", "modifiers": ["hyper"], "when": "preview\u202e"},
                {"command": "future2", "key": "a", "modifiers": ["command", "hyper"], "when": "everywhere"},
            ],
            "overrides": [],
        },
    })
    odd_desk, odd_out, _ = _desk(odd_keys_mac, "keys")
    assert await hyg_keys.keys(odd_desk) == 0
    text = odd_out.getvalue()
    assert "\x1b" not in text and "\u202e" not in text and "\u200b" not in text
    assert "\\u200b" in text and "\\u202e" in text
    assert "hyper+X\\u001b[31M" in text
    assert shown("⌘+hyper+A", "Ctrl+hyper+A") in text

    # Empty or missing bindings fail --check (plain and JSON) instead of claiming all are valid.
    for payload, expected in (
        ({"bindings": []}, hyg_words.KEYS_NONE),
        ({}, hyg_words.KEYS_BAD_RESPONSE),
        ([], hyg_words.KEYS_BAD_RESPONSE),
    ):
        list_desk, list_out, _ = _desk(_FakeMac({("GET", "/api/keys"): payload}), "keys")
        assert await hyg_keys.keys(list_desk) == 0
        assert expected in list_out.getvalue()

        check_desk, check_out, _ = _desk(_FakeMac({("GET", "/api/keys"): payload}), "keys", "--check")
        assert await hyg_keys.keys(check_desk) == 1
        assert expected in check_out.getvalue()
        assert hyg_words.KEYS_CHECK_OK not in check_out.getvalue()

        check_json_desk, check_json_out, _ = _desk(_FakeMac({("GET", "/api/keys"): payload}), "keys", "--check", "--json")
        assert await hyg_keys.keys(check_json_desk) == 1
        assert json.loads(check_json_out.getvalue()) == (payload if isinstance(payload, dict) else {})
