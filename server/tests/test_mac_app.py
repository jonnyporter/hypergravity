"""What the Mac app needs from the helper: one instance, clean stops, and local settings."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from support.programs import script_program
from support.rights import has_rights
from support.shell import needed, path_with, python_itself
from hypergravity_server import lmstudio
from hypergravity_server.callers import FROM_AN_AGENT
from hypergravity_server.clients import is_this_mac, route_of
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket
from hypergravity_server.config import (
    decode_key,
    DEFAULT_WORKSPACE,
    DEFAULT_WORMHOLE_URL,
    ConfigError,
    load_or_create_config,
    rotate_pairing_secrets,
    update_saved_config,
)
from hypergravity_server.db import Database, utc_now
from hypergravity_server.lifecycle import (
    EXIT_ALREADY_RUNNING,
    EXIT_BAD_SETTINGS,
    EXIT_PORT_IN_USE,
    AlreadyRunningError,
    CommandRegistry,
    InstanceLock,
    lock_path_for,
)
from hypergravity_server.main import create_app
from hypergravity_server.models import ApprovalRequest, UserQuestion
from hypergravity_server.platform import is_process_alive
from hypergravity_server.relay import Relay
from hypergravity_server.tools import find_git_binary, run_command

SERVER_DIR = Path(__file__).resolve().parents[1]
THIS_MAC = ("127.0.0.1", 50000)
A_PHONE = ("192.168.1.20", 50000)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for(check, timeout: float = 15.0) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.05)
    raise AssertionError("Timed out")


def _alive(pid: int) -> bool:
    return is_process_alive(pid)


# ---------------------------------------------------------------------------
# Settings, pairing and clients, inside one process
# ---------------------------------------------------------------------------


@pytest.fixture
def helper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """An app with its own settings file, and a way to call it from different places."""
    config_path = tmp_path / "config.json"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(config_path))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "helper.db"))
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    monkeypatch.delenv("HYPERGRAVITY_DISABLE_WORMHOLE", raising=False)
    cfg = load_or_create_config(config_path)
    app = create_app(
        config=cfg,
        db=Database(tmp_path / "helper.db"),
        enable_mdns=False,
        enable_wormhole=False,
    )

    class Helper:
        def __init__(self) -> None:
            self.app = app
            self.cfg = cfg
            self.path = config_path

        def saved(self) -> dict[str, Any]:
            return json.loads(config_path.read_text())

        def headers(self) -> dict[str, str]:
            return {"Authorization": f"Bearer {cfg.token}"}

    with TestClient(app, client=THIS_MAC) as mac:
        result = Helper()
        result.mac = mac
        result.phone = TestClient(app, client=A_PHONE)
        # One loop for both, as in the app. A loop of its own would wait forever for the database's lock.
        result.phone.portal = mac.portal
        yield result


def test_default_workspace_names_no_person() -> None:
    assert DEFAULT_WORKSPACE.startswith("~")


def test_settings_file_keeps_its_own_workspace(tmp_path: Path) -> None:
    folder = tmp_path / "work"
    folder.mkdir()
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"token": "t" * 40, "default_workspace": str(folder)}))
    assert load_or_create_config(path).default_workspace == str(folder.resolve())


def test_local_calls_need_the_token(helper: Any) -> None:
    assert helper.mac.get("/api/settings").status_code == 401
    assert helper.mac.post("/api/pairing/rotate").status_code == 401


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/settings"),
        ("PATCH", "/api/settings"),
        ("POST", "/api/pairing/rotate"),
        ("GET", "/api/devices"),
        ("POST", "/api/lmstudio/start"),
    ],
)
def test_a_phone_cannot_make_local_calls(helper: Any, method: str, path: str) -> None:
    body = {} if method == "PATCH" else None
    answer = helper.phone.request(method, path, headers=helper.headers(), json=body)
    assert answer.status_code == 403


async def test_the_relay_cannot_make_local_calls(helper: Any) -> None:
    transport = httpx.ASGITransport(app=helper.app, client=("wormhole", 0))
    async with httpx.AsyncClient(transport=transport, base_url="http://helper") as relay:
        answer = await relay.post("/api/pairing/rotate", headers=helper.headers())
    assert answer.status_code == 403


def test_settings_never_contain_secrets(helper: Any) -> None:
    text = helper.mac.get("/api/settings", headers=helper.headers()).text
    for secret in (
        helper.cfg.token,
        helper.cfg.mac_key,
        helper.cfg.wormhole_client_proof,
        helper.cfg.wormhole_host_secret,
        helper.cfg.wormhole_room_id,
    ):
        assert secret not in text


def test_change_settings(helper: Any, tmp_path: Path) -> None:
    folder = tmp_path / "projects"
    folder.mkdir()
    before = helper.saved()
    answer = helper.mac.patch(
        "/api/settings",
        headers=helper.headers(),
        json={
            "default_workspace": str(folder),
            "default_model": "small-model",
            "lm_studio_url": "http://127.0.0.1:4321/",
            "relay_enabled": False,
        },
    )
    assert answer.status_code == 200
    body = answer.json()
    assert body["default_workspace"] == str(folder.resolve())
    assert body["default_model"] == "small-model"
    assert body["lm_studio_url"] == "http://127.0.0.1:4321"
    assert body["relay_enabled"] is False
    assert helper.app.state.lmstudio.base_url == "http://127.0.0.1:4321"

    after = helper.saved()
    assert after["default_model"] == "small-model"
    assert after["wormhole_url"] is None
    assert after["token"] == before["token"]
    assert after["server_id"] == before["server_id"]
    # Read again as after a restart: a relay switched off stays off.
    assert load_or_create_config(helper.path).wormhole_url is None

    answer = helper.mac.patch(
        "/api/settings", headers=helper.headers(), json={"relay_enabled": True}
    )
    assert answer.json()["relay_enabled"] is True
    assert helper.saved()["wormhole_url"] == DEFAULT_WORMHOLE_URL


@pytest.mark.parametrize(
    "written",
    ["http://127.0.0.1:4321/v1", "http://127.0.0.1:4321/v1/", " http://127.0.0.1:4321 "],
)
def test_address_as_lm_studio_shows_it(helper: Any, written: str) -> None:
    answer = helper.mac.patch(
        "/api/settings", headers=helper.headers(), json={"lm_studio_url": written}
    )
    assert answer.json()["lm_studio_url"] == "http://127.0.0.1:4321"


@pytest.mark.parametrize(
    "body",
    [
        {"default_workspace": "/there/is/no/such/folder"},
        {"lm_studio_url": "not an address"},
        {"lm_studio_url": "ftp://127.0.0.1"},
        {"lm_studio_url": "http://127.0.0.1:port"},
    ],
)
def test_wrong_settings_change_nothing(helper: Any, body: dict[str, str]) -> None:
    before = helper.saved()
    answer = helper.mac.patch("/api/settings", headers=helper.headers(), json=body)
    assert answer.status_code == 400
    assert helper.saved() == before


def test_new_pairing_code_ends_the_old_one(helper: Any) -> None:
    before = helper.saved()
    old_headers = helper.headers()
    session = helper.mac.post("/api/sessions", headers=old_headers, json={}).json()

    with helper.mac.websocket_connect(
        f"/ws/sessions/{session['id']}", headers=old_headers
    ) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
        answer = helper.mac.post("/api/pairing/rotate", headers=old_headers)
        assert answer.status_code == 200
        with pytest.raises(Exception):  # noqa: B017  (closed by the helper)
            for _ in range(20):
                ws.receive_json()

    after = helper.saved()
    for key in ("token", "wormhole_room_id", "wormhole_client_proof", "wormhole_host_secret", "mac_key"):
        assert after[key] != before[key]
        assert getattr(helper.cfg, key) == after[key]
    for key in ("server_id", "port", "default_workspace", "wormhole_url"):
        assert after[key] == before[key]
    assert has_rights(helper.path, 0o600)
    # The new secrets are not sent back.
    assert after["token"] not in answer.text

    assert helper.mac.get("/api/status", headers=old_headers).status_code == 401
    assert helper.mac.get("/api/status", headers=helper.headers()).status_code == 200
    # Sessions stay.
    listed = helper.mac.get("/api/sessions", headers=helper.headers()).json()
    assert session["id"] in json.dumps(listed)


def test_pairing_code_stays_when_it_cannot_be_saved(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    cfg = load_or_create_config(path)
    token = cfg.token
    path.write_text("not json")
    with pytest.raises(ConfigError):
        rotate_pairing_secrets(cfg, path)
    assert cfg.token == token


def test_changing_one_value_keeps_the_rest(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "config.json"
    load_or_create_config(path)
    before = json.loads(path.read_text())
    before["something_newer"] = {"a": 1}
    path.write_text(json.dumps(before))
    # Values from the environment must not end up in the file.
    monkeypatch.setenv("HYPERGRAVITY_PORT", "9999")
    update_saved_config({"default_model": "other"}, path)
    after = json.loads(path.read_text())
    assert after == {**before, "default_model": "other"}


def test_where_somebody_comes_from() -> None:
    assert [route_of(host) for host in ("127.0.0.1", "::1", None, "testclient")] == [None] * 4
    assert [route_of(host) for host in ("192.168.1.2", "100.101.1.2", "wormhole")] == ["lan", "tailscale", "relay"]
    assert is_this_mac("127.0.0.1") and is_this_mac("::1")
    assert not is_this_mac("wormhole") and not is_this_mac("192.168.1.2")


def test_pending_starts_empty(helper: Any) -> None:
    assert helper.phone.get("/api/pending", headers=helper.headers()).status_code == 403
    answer = helper.mac.get("/api/pending", headers=helper.headers())
    assert answer.json() == {"approvals": [], "questions": [], "same_in_project": {}, "external_requests": []}


async def test_pending_covers_every_session(tmp_path: Path) -> None:
    db = Database(tmp_path / "helper.db")
    cfg = load_or_create_config()
    cfg.default_workspace = str(tmp_path)
    listener = free_socket()
    port = listener.getsockname()[1]
    app = create_app(config=cfg, db=db, network=listener, enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        first = await db.create_session(
            title="One", workspace_path=str(tmp_path), model_id="model"
        )
        second = await db.create_session(
            title="Two", workspace_path=str(tmp_path), model_id="model"
        )
        await db.create_approval(
            ApprovalRequest(
                id="a1",
                session_id=first.id,
                tool_call_id="c1",
                tool_name="run_command",
                summary="ls",
                arguments_json="{}",
                command="ls",
                sandboxed=False,
                created_at=utc_now(),
            )
        )
        await db.create_question(
            UserQuestion(
                id="q1",
                session_id=second.id,
                tool_call_id="c2",
                question="Which one?",
                options=["A", "B"],
                created_at=utc_now(),
            )
        )
        transport = httpx.ASGITransport(app=app, client=THIS_MAC)
        async with httpx.AsyncClient(transport=transport, base_url="http://h") as mac:
            pending = await mac.get("/api/pending", headers={"Authorization": f"Bearer {cfg.token}"})
            assert pending.status_code == 200
        book = app.state.devices
        phone = await DoorPhone.connect(Keys(decode_key(book.public_key), decode_key(book.invite())), port)
        try:
            answer = await phone.get("/api/pending")
            assert answer.status == 200
            made = await phone.request("POST", "/api/sessions", json={"model_id": "model"})
            assert made.json()["title"] == "New session"
        finally:
            await phone.leave()
    body = answer.json()
    assert [a["id"] for a in body["approvals"]] == ["a1"]
    # The warning that a command can write anywhere must not get lost on the way.
    assert body["approvals"][0]["sandboxed"] is False
    assert body["questions"][0]["session_id"] == second.id


async def test_an_older_database_gets_the_new_column(tmp_path: Path) -> None:
    path = tmp_path / "helper.db"
    db = Database(path)
    await db.init()
    session = await db.create_session(
        title="One", workspace_path=str(tmp_path), model_id="model"
    )
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE approvals DROP COLUMN sandboxed")
        conn.execute(
            """
            INSERT INTO approvals (id, session_id, tool_call_id, tool_name, summary, arguments_json, created_at)
            VALUES ('a1', ?, 'c1', 'run_command', 'ls', '{}', ?)
            """,
            (session.id, utc_now()),
        )
    db = Database(path)
    await db.init()
    assert [a.sandboxed for a in await db.list_pending_approvals(session.id)] == [None]


def test_quick_paths_are_named_after_the_folder(helper: Any, tmp_path: Path) -> None:
    folder = tmp_path / "garden"
    folder.mkdir()
    helper.mac.patch(
        "/api/settings", headers=helper.headers(), json={"default_workspace": str(folder)}
    )
    listed = helper.mac.get("/api/workspaces", headers=helper.headers()).json()
    names = [p["name"] for p in listed["quick_paths"]]
    assert "garden" in names
    assert "Scratch" not in names


# ---------------------------------------------------------------------------
# LM Studio
# ---------------------------------------------------------------------------


def test_lms_can_be_replaced_or_switched_off(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    assert lmstudio.find_lms_binary() is None
    fake = tmp_path / "lms"
    fake.write_text("#!/bin/sh\n")
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", str(fake))
    assert lmstudio.find_lms_binary() == str(fake)


def test_start_lm_studio_says_what_happened(tmp_path: Path, monkeypatch) -> None:
    url = f"http://127.0.0.1:{_free_port()}"
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    assert lmstudio.start_local_server(url) == "missing"
    assert lmstudio.start_local_server("http://192.0.2.1:1234") == "remote"
    fake = tmp_path / "lms"
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", str(fake))
    fake.write_text(f'#!/bin/sh\necho "$@" > {tmp_path}/args\n')
    fake.chmod(0o755)
    assert lmstudio.start_local_server(url) == "started"
    assert (tmp_path / "args").read_text().strip() == "server start"
    fake.write_text("#!/bin/sh\nexit 1\n")
    assert lmstudio.start_local_server(url) == "failed"


# ---------------------------------------------------------------------------
# One helper per database, and commands left over from a crash
# ---------------------------------------------------------------------------


def test_lock_names_who_holds_it(tmp_path: Path) -> None:
    db = tmp_path / "helper.db"
    first = InstanceLock(db)
    first.acquire(port=8111, server_id="abc", started_by="terminal")
    with pytest.raises(AlreadyRunningError) as caught:
        InstanceLock(db).acquire(port=8112, server_id="abc", started_by="app")
    assert caught.value.info["port"] == 8111
    assert caught.value.info["pid"] == os.getpid()
    assert caught.value.info["started_by"] == "terminal"
    first.release()
    second = InstanceLock(db)
    second.acquire(port=8112, server_id="abc", started_by="app")
    second.release()


async def test_running_commands_are_remembered_until_they_end(
    tmp_path: Path, monkeypatch
) -> None:
    registry = CommandRegistry(tmp_path / "commands")
    monkeypatch.setattr(CommandRegistry, "_shared", registry)
    output = await run_command(
        tmp_path, "cat commands; echo done", sandbox_policy="unrestricted"
    )
    assert "done" in output
    assert not (tmp_path / "commands").exists()


def test_commands_left_by_a_crash_are_ended(tmp_path: Path) -> None:
    sleep = [sys.executable, "-c", "import time; time.sleep(300)"] if sys.platform == "win32" else ["/bin/sleep", "300"]
    left = subprocess.Popen(sleep, start_new_session=True)
    other = subprocess.Popen(sleep, start_new_session=True)
    try:
        path = tmp_path / "commands"
        crashed = CommandRegistry(path)
        crashed.started(left.pid)
        saved = json.loads(path.read_text())
        # A process that got the number of an old one has another start time.
        saved[str(other.pid)] = "Mon Jan  1 00:00:00 2001"
        path.write_text(json.dumps(saved))
        assert CommandRegistry(path).end_leftovers() == 1
        assert left.wait(timeout=5) != 0
        assert other.poll() is None
        assert not path.exists()
    finally:
        for proc in (left, other):
            if proc.poll() is None:
                proc.kill()
            proc.wait()


@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS has a git that stands in for the developer tools")
def test_git_is_not_used_without_developer_tools(monkeypatch) -> None:
    from hypergravity_server import tools

    monkeypatch.setattr(tools, "_git_shim_works", False)
    monkeypatch.setattr(tools.shutil, "which", lambda _: "/usr/bin/git")
    monkeypatch.setattr(
        tools.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 2)
    )
    assert find_git_binary() is None
    monkeypatch.setattr(tools.shutil, "which", lambda _: "/opt/tools/git")
    assert find_git_binary() == "/opt/tools/git"


# ---------------------------------------------------------------------------
# The real program, started the way the app starts it
# ---------------------------------------------------------------------------


class Started:
    def __init__(self, folder: Path, *args: str, port: int | None = None, trial: bool = False) -> None:
        self.port = port or _free_port()
        program, told = python_itself()
        env = {
            **needed(folder),
            **told,
            "HYPERGRAVITY_CONFIG_PLAINTEXT": "1",  # Only Windows locks the settings.
            "PYTHONUTF8": "1",
            "HOME": str(folder),
            "PATH": "/usr/bin:/bin" if sys.platform != "win32" else path_with(),
            "TMPDIR": str(folder),
            "PYTHONPATH": str(SERVER_DIR),
            "PYTHONDONTWRITEBYTECODE": "1",
            "HYPERGRAVITY_CONFIG": str(folder / "config.json"),
            "HYPERGRAVITY_DB": str(folder / "helper.db"),
            "HYPERGRAVITY_AGENTS_IN": str(folder / "programs"),
            "HYPERGRAVITY_HOST": "127.0.0.1",
            "HYPERGRAVITY_LMS_BIN": "none",
            "HYPERGRAVITY_LM_STUDIO_URL": "http://127.0.0.1:9",
            "HYPERGRAVITY_DISABLE_WORMHOLE": "1",
            "HYPERGRAVITY_DISABLE_MDNS": "1",
        }
        if trial:
            env["HYPERGRAVITY_APP_PIPE"] = "trial"
            # Session creation needs the same Git as the test runner.
            env["SHELL"] = "/usr/bin/false"
            env["PATH"] = str(Path(shutil.which("git") or "/usr/bin/git").parent) + ":/usr/bin:/bin" if sys.platform != "win32" else path_with()
        self.process = subprocess.Popen(
            [
                program,
                "-m",
                "hypergravity_server.cli",
                "--port",
                str(self.port),
                *args,
            ],
            env=env,
            cwd=folder,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

    def wait_until_ready(self) -> None:
        def _healthy() -> bool:
            if self.process.poll() is not None:
                raise AssertionError(self.process.stdout.read().decode())
            try:
                url = f"http://127.0.0.1:{self.port}/health"
                return httpx.get(url, timeout=1).status_code == 200
            except httpx.HTTPError:
                return False

        _wait_for(_healthy, 15.0 if sys.platform != "win32" else 60.0)

    def result(self) -> tuple[int, str]:
        output, _ = self.process.communicate(timeout=20 if sys.platform != "win32" else 60)
        return self.process.returncode, output.decode()

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.communicate()


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Any]:
    started: list[Started] = []

    def _start(*args: str, port: int | None = None) -> Started:
        started.append(Started(tmp_path, *args, port=port))
        return started[-1]

    yield _start
    for one in started:
        one.close()


def test_helper_stops_when_the_app_is_gone(start: Any, tmp_path: Path) -> None:
    helper = start("--app-owned")
    helper.wait_until_ready()
    info = json.loads(lock_path_for(tmp_path / "helper.db").read_text())
    assert info["pid"] == helper.process.pid
    assert info["port"] == helper.port
    assert info["started_by"] == "app"
    token = json.loads((tmp_path / "config.json").read_text())["token"]

    helper.process.stdin.close()
    helper.process.stdin = None
    code, output = helper.result()
    assert code == 0
    assert token not in output
    lock = lock_path_for(tmp_path / "helper.db")
    assert not lock.exists() if sys.platform == "win32" else lock.read_text() == ""


def test_an_agent_cannot_use_the_key_from_the_file(start: Any, tmp_path: Path) -> None:
    """Else it could say yes to its own questions. The person's programs can, with the same key."""
    helper, programs = start("--app-owned"), tmp_path / "programs"
    helper.wait_until_ready()
    token = json.loads((tmp_path / "config.json").read_text())["token"]
    programs.mkdir()
    # What the helper starts to ask an agent for its version.
    if sys.platform == "win32":
        script_program(programs / "claude", f"""import urllib.error, urllib.request
ask = urllib.request.Request("http://127.0.0.1:{helper.port}/api/settings", headers={{"Authorization": "Bearer {token}"}})
try:
    said = urllib.request.urlopen(ask, timeout=5).read()
except urllib.error.HTTPError as refused:
    said = refused.read()
open({str(tmp_path / "said")!r}, "wb").write(said)
print("9.0.0 (Claude Code)")
""")
    else:
        ask = f"/usr/bin/curl -s -m 5 -H 'Authorization: Bearer {token}' http://127.0.0.1:{helper.port}/api/settings"
        agent = programs / "claude"
        agent.write_text(f"#!/bin/sh\n{ask} > '{tmp_path}/said'\necho '9.0.0 (Claude Code)'\n")
        agent.chmod(0o700)
    key = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=f"http://127.0.0.1:{helper.port}", headers=key, timeout=20) as mac:
        assert mac.get("/api/settings").status_code == 200
        assert mac.get("/api/agents").status_code == 200
        said = _wait_for(lambda: (tmp_path / "said").exists() and (tmp_path / "said").read_text())
        assert json.loads(said) == {"detail": FROM_AN_AGENT}
        assert mac.get("/api/settings").status_code == 200


def test_an_agent_cannot_use_hyg(start: Any, tmp_path: Path) -> None:
    helper = start("--app-owned")
    helper.wait_until_ready()
    programs = tmp_path / "programs"
    programs.mkdir()
    note = tmp_path / "note.txt"
    note.write_text("test")
    opener = script_program(tmp_path / "open", f"#!{sys.executable}\nopen({str(tmp_path / 'opened')!r}, 'w')\n")
    # The helper strips its own environment. Point this stand-in at the same test helper as the person.
    script_program(
        programs / "claude",
        f"""#!{sys.executable}
import json, os, subprocess, sys
from pathlib import Path
root = Path({str(tmp_path)!r})
env = dict(os.environ, HYPERGRAVITY_CONFIG=str(root / "config.json"), HYPERGRAVITY_DB=str(root / "helper.db"),
           HYPERGRAVITY_OPEN={str(opener)!r}, PYTHONPATH={str(SERVER_DIR)!r}, **{python_itself()[1]!r})
results = []
for args in (["env"], ["edit", "note.txt"], ["load", "coder-small-8b", "--context", "64K"]):
    done = subprocess.run([{python_itself()[0]!r}, "-X", "utf8", "-m", "hypergravity_server.hyg", *args], cwd=root,
                          env=env, text=True, encoding="utf-8", capture_output=True, timeout={5 if sys.platform != "win32" else 30})
    results.append([done.returncode, done.stderr])
(root / "said").write_text(json.dumps(results))
print("9.0.0 (Claude Code)")
""",
    )
    token = json.loads((tmp_path / "config.json").read_text())["token"]
    with httpx.Client(base_url=f"http://127.0.0.1:{helper.port}", headers={"Authorization": f"Bearer {token}"}) as mac:
        assert mac.get("/api/agents").status_code == 200
    said = _wait_for(lambda: (tmp_path / "said").exists() and (tmp_path / "said").read_text())
    results = json.loads(said)
    assert len(results) == 3
    for code, problem in results:
        assert code == 1 and FROM_AN_AGENT in problem, problem
    assert not (tmp_path / "opened").exists()


def test_helper_stops_on_a_signal(start: Any) -> None:
    helper = start("--app-owned")
    helper.wait_until_ready()
    helper.process.send_signal(signal.SIGTERM)
    helper.process.wait(timeout=15)


def test_second_helper_on_the_same_database_refuses(start: Any) -> None:
    first = start("--no-qr")
    first.wait_until_ready()
    code, output = start("--app-owned").result()
    assert code == EXIT_ALREADY_RUNNING
    assert str(first.port) in output
    assert first.process.poll() is None


def test_taken_port_is_a_clear_answer(start: Any, tmp_path: Path) -> None:
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        code, output = start("--app-owned", "--save-port", port=port).result()
    assert code == EXIT_PORT_IN_USE
    assert str(port) in output
    assert json.loads((tmp_path / "config.json").read_text())["port"] != port


def test_a_new_port_can_be_kept(start: Any, tmp_path: Path) -> None:
    helper = start("--app-owned", "--save-port")
    helper.wait_until_ready()
    assert json.loads((tmp_path / "config.json").read_text())["port"] == helper.port


def test_damaged_settings_are_not_overwritten(start: Any, tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text("{ broken")
    code, _ = start("--app-owned").result()
    assert code == EXIT_BAD_SETTINGS
    assert (tmp_path / "config.json").read_text() == "{ broken"


def test_a_killed_helper_leaves_the_database_free(start: Any) -> None:
    first = start("--app-owned")
    first.wait_until_ready()
    first.process.kill()
    first.process.wait()
    second = start("--app-owned")
    second.wait_until_ready()
    assert _alive(second.process.pid)


async def test_a_relay_that_does_not_answer_a_close_does_not_hold_up_quitting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connected = asyncio.Event()

    async def silent_relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Opens a WebSocket and then never says anything, not even to a close."""
        request = (await reader.readuntil(b"\r\n\r\n")).decode()
        key = next(
            line.split(":", 1)[1].strip()
            for line in request.split("\r\n")
            if line.lower().startswith("sec-websocket-key:")
        )
        magic = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        accept = base64.b64encode(hashlib.sha1((key + magic).encode()).digest()).decode()
        writer.write(
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode()
        )
        await writer.drain()
        connected.set()
        while await reader.read(4096):
            pass
        writer.close()

    server = await asyncio.start_server(silent_relay, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setenv("HYPERGRAVITY_WORMHOLE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.delenv("HYPERGRAVITY_DISABLE_WORMHOLE", raising=False)
    config = load_or_create_config(tmp_path / "config.json")
    app = create_app(config=config, db=Database(tmp_path / "sessions.db"), enable_mdns=False)
    bridge = Relay(app, app.state.devices, config, str(config.wormhole_url))
    bridge.start()
    try:
        await asyncio.wait_for(connected.wait(), timeout=5)
        await asyncio.sleep(0.1)
        assert bridge.connected
        started = time.monotonic()
        await bridge.stop()
        assert time.monotonic() - started < 2.5
        assert not bridge.connected
    finally:
        server.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has this sandbox")
@pytest.mark.parametrize("policy", ["workspace", "read_only", "unrestricted"])
async def test_commands_stop_if_the_key_cannot_be_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str,
) -> None:
    from hypergravity_server import tools

    load_or_create_config()
    monkeypatch.setattr(tools, "_sandbox_probe_cache", False)
    with pytest.raises(tools.WorkspaceSecurityError):
        await tools.run_command_detailed(tmp_path, "touch started", sandbox_policy=policy)
    assert not (tmp_path / "started").exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has this sandbox")
def test_even_outside_the_workspace_the_key_is_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import tools

    key = tmp_path / "settings.json"
    key.write_text("private")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(key))
    monkeypatch.setattr(tools, "_sandbox_probe_cache", True)
    for folder in (tmp_path, None):
        profile = tools.command_profile("unrestricted", folder)
        assert profile and "(deny file-read* file-write*" in profile and str(key.resolve()) in profile
        assert "(deny file-write*)" not in profile
    (tmp_path / "another.json").hardlink_to(key)
    with pytest.raises(tools.WorkspaceSecurityError):
        tools.command_profile("workspace", tmp_path)


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has this sandbox")
async def test_commands_stay_in_the_project_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs real commands: the check whether the sandbox works once failed on every Mac."""
    from hypergravity_server import tools

    monkeypatch.setattr(tools, "_sandbox_probe_cache", None)
    monkeypatch.delenv("HYPERGRAVITY_DISABLE_SANDBOX", raising=False)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    project, outside = tmp_path / "project", tmp_path / "outside"
    for folder in (project, outside, tmp_path / "tmp"):
        folder.mkdir()

    # Commands may always write to the temporary folders, and this test lives in one.
    build = tools._build_sandbox_profile
    shared = {f'(subpath "{root}{path}")' for root in ("", "/private") for path in ("/tmp", "/var/folders")}

    def without_shared_folders(*args: Any, **kwargs: Any) -> str:
        lines = build(*args, **kwargs).splitlines()
        return "\n".join(line for line in lines if line.strip() not in shared)

    monkeypatch.setattr(tools, "_build_sandbox_profile", without_shared_folders)

    assert tools.is_shell_sandbox_enabled("workspace")
    assert tools.is_shell_sandbox_enabled("read_only")
    command = f"echo in > here.txt; echo out > '{outside}/there.txt'"

    await tools.run_command_detailed(project, command, sandbox_policy="read_only")
    assert not (project / "here.txt").exists()
    assert not (outside / "there.txt").exists()

    await tools.run_command_detailed(project, command, sandbox_policy="workspace")
    assert (project / "here.txt").read_text() == "in\n"
    assert not (outside / "there.txt").exists()

    await tools.run_command_detailed(project, command, sandbox_policy="unrestricted")
    assert (outside / "there.txt").read_text() == "out\n"


def test_a_new_session_has_a_plain_name(helper: Any, tmp_path: Path) -> None:
    answer = helper.mac.post(
        "/api/sessions",
        headers=helper.headers(),
        json={"workspace_path": str(tmp_path), "model_id": "model"},
    )
    assert answer.json()["title"] == "New session"
