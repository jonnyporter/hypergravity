from __future__ import annotations

import base64
import json
import os
import plistlib
import subprocess
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import State
from starlette.testclient import WebSocketDenialResponse

from hypergravity_server import platform, terminal, tools, update_activity, update_paths, words
from hypergravity_server.agents.acp import AcpAgent
from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.codex import Codex, start_codex
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.lifecycle import watch_owner
from hypergravity_server.main import create_app
from hypergravity_server.terminal import TerminalManager
from tests.test_server import MockLMStudioClient


@pytest.fixture(autouse=True)
def reset_paths() -> Iterator[None]:
    update_paths.roots.cache_clear()
    update_paths._prefixes.cache_clear()
    update_paths._embedded.cache_clear()
    yield
    update_paths.roots.cache_clear()
    update_paths._prefixes.cache_clear()
    update_paths._embedded.cache_clear()


def test_only_a_local_mac_can_ask_and_the_route_cannot_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_HANDS", str(tmp_path / "no-hands"))
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "helper.db"))
    config = ServerConfig(token="a" * 64, default_workspace=str(tmp_path))
    app = create_app(
        config=config, db=Database(tmp_path / "helper.db"), lmstudio=MockLMStudioClient(),
        enable_mdns=False, enable_wormhole=False,
    )
    token = {"Authorization": "Bearer " + config.token}
    path = "/api/updates/activity"
    with TestClient(app, client=("127.0.0.1", 45000)) as mac:
        assert mac.get(path, headers=token).json() == {"busy": False, "pid": os.getpid(), "build": None}
        assert mac.get(path).status_code == 401
        assert mac.post(path, headers=token).status_code == 405
        phone = TestClient(app, client=("192.168.1.10", 45000))
        assert phone.get(path, headers=token).status_code == 403


def test_trial_probes_work_but_writes_wait_for_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_HANDS", str(tmp_path / "no-hands"))
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "helper.db"))
    config = ServerConfig(token="a" * 64, default_workspace=str(tmp_path))
    committed = threading.Event()
    app = create_app(
        config=config, db=Database(tmp_path / "helper.db"), lmstudio=MockLMStudioClient(),
        enable_mdns=False, enable_wormhole=False, update_committed=committed,
    )
    token = {"Authorization": "Bearer " + config.token}
    with TestClient(app, client=("127.0.0.1", 45000), headers=token) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/updates/activity").status_code == 200
        path = "/api/sessions"
        before = client.get(path).json()
        body = {"title": "Keep this", "workspace_path": str(tmp_path)}
        for method in ("POST", "PATCH", "DELETE", "PUT"):
            response = client.request(method, path, json=body)
            assert response.status_code == 503
            assert response.headers["Retry-After"] == "1"
            assert response.json()["detail"] == words.UPDATE_STARTING
        with pytest.raises(WebSocketDenialResponse) as denial, client.websocket_connect("/ws/sessions/test"):
            pytest.fail("The trial accepted a WebSocket")
        assert denial.value.status_code == 503
        assert client.get(path).json() == before

        committed.set()
        made = client.post(path, json=body)
        assert made.status_code == 200
        assert made.json()["title"] == body["title"]


def test_app_owned_trial_waits_for_the_commit_byte_and_stops_on_eof(tmp_path: Path) -> None:
    from tests.test_mac_app import Started, _wait_for

    helper = Started(tmp_path, "--app-owned", trial=True)
    try:
        pipe = helper.process.stdin
        assert pipe is not None
        secret = base64.b64encode(os.urandom(32))
        pipe.write(secret + b"\n")
        pipe.flush()
        helper.wait_until_ready()
        token = json.loads((tmp_path / "config.json").read_text())["token"]
        headers = {"Authorization": f"Bearer {token}"}
        with httpx.Client(base_url=f"http://127.0.0.1:{helper.port}", headers=headers, trust_env=False, timeout=30) as client:
            activity = "/api/updates/activity"
            assert client.get(activity).json()["pid"] == helper.process.pid
            request = {"workspace_path": str(tmp_path), "title": "Once"}
            assert client.post("/api/sessions", json=request).status_code == 503
            pipe.write(b"\x01")
            pipe.flush()
            _wait_for(lambda: client.post(activity).status_code == 405)
            made = client.post("/api/sessions", json=request)
        pipe.close()
        helper.process.stdin = None
        code, output = helper.result()
        assert code == 0
        assert secret.decode() not in output
        assert made.status_code == 200, made.text
    finally:
        helper.close()


@pytest.mark.parametrize("payload", [b"", b"?", b"0\x01"])
def test_losing_the_owner_does_not_commit_a_trial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: bytes) -> None:
    committed, gone = threading.Event(), threading.Event()
    path = tmp_path / "pipe"
    path.write_bytes(payload)
    with path.open("rb", buffering=0) as stream:
        monkeypatch.setattr(sys, "stdin", stream)
        watch_owner(gone.set, committed).join(2)
    assert gone.is_set()
    assert not committed.is_set()


async def test_hyg_receives_the_trial_message_and_can_repeat_after_commit() -> None:
    from hypergravity_server.hyg.mac import HygProblem, Mac
    from tests.test_channel import echo

    committed = threading.Event()
    transport = httpx.ASGITransport(app=update_activity.Trial(echo, committed))
    async with httpx.AsyncClient(transport=transport, base_url="http://mac") as client:
        mac = Mac("http://mac", "token", client=client)
        body = {"title": "Once"}
        with pytest.raises(HygProblem) as retry:
            await mac.post("/api/sessions", body)
        assert retry.value.status == 503 and str(retry.value) == words.UPDATE_STARTING
        committed.set()
        assert await mac.post("/api/sessions", body) == body


async def test_trial_rejects_phone_writes_and_sockets_until_commit() -> None:
    from tests.phone import Left
    from tests.test_channel import echo, serving

    committed = threading.Event()
    async with serving(update_activity.Trial(echo, committed)) as mac:
        phone = await mac.phone()
        reply = await phone.request("POST", "/api/sessions", body=b"one")
        assert reply.status == 503
        assert reply.json()["detail"] == words.UPDATE_STARTING
        with pytest.raises(Left, match="1013"):
            await phone.websocket("/ws/sessions/test")
        committed.set()
        assert (await phone.request("POST", "/api/sessions", body=b"one")).body == b"one"
        stream = await phone.websocket("/ws/sessions/test")
        await stream.send_json({"type": "ping"})
        assert await stream.receive_json() == {"type": "ping"}


def test_packaged_build_reads_only_the_bundled_plist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = tmp_path / "My own name.app"
    contents = app / "Contents"
    contents.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleVersion": "22"}))
    monkeypatch.setattr("sys.executable", str(contents / "Resources/helper/bin/hypergravity-helper"))
    assert update_activity.packaged_build() == "22"
    assert update_paths.private(contents / "MacOS/Hypergravity")
    assert str(app).replace("\\", "\\\\") in update_paths.rules()
    monkeypatch.setattr("sys.executable", str(contents / "Resources/helper/bin/python"))
    assert update_activity.packaged_build() is None


async def test_paths_closed_in_every_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in [".hypergravity/updates", f"Applications/.hypergravity-update-{platform.current_user_id_str()}-test",
                 "Applications/Hypergravity.app"]:
        base = tmp_path / name
        base.mkdir(parents=True)
        (base / "proof").write_text("should be invisible")
        link = tmp_path / "alias"
        link.symlink_to(base)
        for path in [base, link]:
            assert tools.is_rule_protected_path(str(path / "proof"), tmp_path)
            with pytest.raises(tools.WorkspaceSecurityError):
                tools.read_file(tmp_path, str(path / "proof"))
            with pytest.raises(tools.WorkspaceSecurityError):
                tools.resolve_workspace_path(path, "new")
        link.unlink()
    assert "proof" not in tools.find_files(tmp_path)
    assert "invisible" not in await tools.search_files(tmp_path, "invisible")
    assert "Hypergravity.app" not in tools.list_dir(tmp_path, "Applications")
    public = tmp_path / "build/Hypergravity.app"
    public.mkdir(parents=True)
    (public / "product.txt").write_text("visible text")
    assert "visible text" in tools.read_file(tmp_path, "build/Hypergravity.app/product.txt")
    assert "product.txt" in tools.find_files(tmp_path)
    assert "product.txt" in await tools.search_files(tmp_path, "visible text")
    assert not tools.is_rule_protected_path(str(public), tmp_path)
    monkeypatch.setattr(update_paths, "required", lambda: True)
    for profile in [
        *(tools._build_sandbox_profile(tmp_path, policy) for policy in ("workspace", "read_only", "unrestricted")),
        tools._build_sandbox_profile(tmp_path, is_rule_run=True), tools.check_sandbox_profile(),
        tools._key_rules(),
    ]:
        profile = profile.replace("\\\\", "/")
        assert ".hypergravity/updates" in profile and ".hypergravity-update-" in profile
        assert "Hypergravity.app" in profile and "deny file-read* file-write*" in profile
    if sys.platform != "darwin":  # There no command has such a sandbox, and `command_profile` says so.
        assert tools.command_profile("unrestricted") is None
        return
    monkeypatch.setattr(tools, "_probe_sandbox_exec", lambda: False)
    with pytest.raises(tools.WorkspaceSecurityError):
        tools.command_profile("unrestricted")


@pytest.fixture(scope="module")
def native_sandbox() -> None:
    if sys.platform != "darwin":
        pytest.skip("Only macOS has this sandbox")
    # Probe independently of the profiles under test. Only a host denial can skip them.
    probe = subprocess.run(
        ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"],
        capture_output=True, timeout=5,
    )
    if probe.returncode == 71 and b"sandbox_apply" in probe.stderr:
        pytest.skip("macOS denied sandbox_apply inside the test sandbox")
    probe.check_returncode()


@pytest.mark.usefixtures("native_sandbox")
def test_native_command_is_denied_even_in_unrestricted_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    private = tmp_path / ".hypergravity/updates"
    private.mkdir(parents=True)
    (private / "test").write_bytes(b"private")
    (tmp_path / "link").symlink_to(private)
    (tmp_path / "public").write_bytes(b"public")
    profiles = [tools.command_profile("unrestricted", tmp_path), tools._build_sandbox_profile(tmp_path, "workspace")]
    for profile in profiles:
        assert profile
        argv = ["/usr/bin/sandbox-exec", "-p", profile]
        allowed = subprocess.run([*argv, "/bin/cat", str(tmp_path / "public")], capture_output=True)
        assert allowed.stdout == b"public"
        for name in (private, tmp_path / "link"):
            blocked = subprocess.run([*argv, "/bin/cat", str(name / "test")], capture_output=True)
            assert blocked.returncode != 0 and not blocked.stdout
            change = subprocess.run([*argv, "/usr/bin/touch", str(name / "new")], capture_output=True)
            assert change.returncode != 0 and not (name / "new").exists()


@pytest.mark.usefixtures("native_sandbox")
async def test_provider_can_apply_its_own_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".hypergravity/updates").mkdir(parents=True)
    assert update_paths.required()
    program = tmp_path / "agent"
    program.write_text(f"""#!{sys.executable}
import json, subprocess, sys
for line in sys.stdin:
    request = json.loads(line)
    if request["method"] == "initialize":
        subprocess.run(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"], check=True)
        print(json.dumps({{"id": request["id"], "result": {{}}}}), flush=True)
""")
    program.chmod(0o700)
    peer = await start_codex(str(program), dict(os.environ), str(tmp_path), AsyncMock(), AsyncMock())
    await peer.close()


@pytest.mark.parametrize("helper", ["Hypergravity/server/hypergravity-helper.exe"] if sys.platform == "win32" else ["lib/Hypergravity/server/bin/hypergravity-helper"])
@pytest.mark.skipif(sys.platform == "darwin", reason="The package of the Mac is an app")
def test_the_installed_app_is_out_of_reach_elsewhere_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, helper: str) -> None:
    program = tmp_path / helper
    program.parent.mkdir(parents=True)
    program.write_text("")
    monkeypatch.setattr(sys, "executable", str(program))
    app = update_paths.bundle()
    assert app is not None and app.name == "Hypergravity" and app in program.parents
    assert update_paths.mentions(f'rm "{app}/server/x"', str(tmp_path))
    assert update_paths.protected(str(program), str(tmp_path / "work"))
    assert not update_paths.protected("Hypergravity-notes.txt", str(tmp_path))


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has these ways to name a folder")
def test_every_shell_of_windows_names_the_same_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData/Local"))
    program = tmp_path / "AppData/Local/Hypergravity/server/hypergravity-helper.exe"
    monkeypatch.setattr(sys, "executable", str(program))
    update_paths.roots.cache_clear()
    update_paths._prefixes.cache_clear()
    update_paths._embedded.cache_clear()
    in_bash = "/" + tmp_path.drive[0].lower() + tmp_path.as_posix()[2:]
    work = str(tmp_path / "work")
    for command in (
        f"rm -rf {in_bash}/AppData/Local/Hypergravity", f'cat "/mnt{in_bash}/.hypergravity/updates/state"',
        r"del %LOCALAPPDATA%\Hypergravity\server\x", r"type %userprofile%\.hypergravity\updates\state",
        r"Remove-Item $env:LOCALAPPDATA\Hypergravity -Recurse", r'gc "${env:USERPROFILE}\.hypergravity\updates\state"',
        "rm $LOCALAPPDATA/Hypergravity/server/x",
    ):
        assert update_paths.mentions(command, work), command
    for command in ("ls /c/work", r"dir %LOCALAPPDATA%\Programs", "echo $env:PATH", f"ls {in_bash}/Hypergravity"):
        assert not update_paths.mentions(command, work), command


async def test_provider_requests_stop_before_auto_or_a_question(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    app = tmp_path / "Applications/Hypergravity.app"
    app.mkdir(parents=True)
    (tmp_path / "alias").symlink_to(app)
    assert update_paths.roots() is update_paths.roots()
    assert update_paths.mentions("cd Applications; touch Hypergravity.app/x", str(tmp_path))
    assert update_paths.mentions('cat "$HOME/.hypergravity/updates/state"', str(tmp_path))
    assert not update_paths.mentions("ls build/Hypergravity.app", str(tmp_path))
    assert not update_paths.mentions(f"ls {tmp_path}/build/Applications/Hypergravity.app", str(tmp_path))
    session = SimpleNamespace(agent_mode="auto", bypass=False, sandbox_policy="unrestricted", workspace_path=str(tmp_path / "build"), id="s")
    turn = SimpleNamespace(folder=str(tmp_path), step=AsyncMock(), has_step=lambda _: True, parent_of=lambda _: None,
                           may=AsyncMock(return_value=True), refuse_step=AsyncMock(), session_now=AsyncMock(return_value=session),
                           _runner=SimpleNamespace(tainted_by=lambda _: []), is_given=lambda *_: False)
    codex = Codex("codex", {}, turn, "thread")
    assert codex._limits(session) == ("on-request", "workspaceWrite", "auto_review")
    home = SimpleNamespace(agent_mode="auto", bypass=False, sandbox_policy="workspace", workspace_path=str(tmp_path), id="s")
    assert codex._limits(home) == ("on-request", "workspaceWrite", "auto_review")
    for command in ("touch alias/new", "cat ~/.hypergravity/updates/state", f"mv ok '{app}'"):
        reply = await codex._answer("item/commandExecution/requestApproval", {"itemId": "a", "command": command})
        assert reply == {"decision": "decline"}
    codex._raw_changes["a"] = [{"path": "x", "kind": {"type": "update", "movePath": str(app / "foo")}}]
    assert await codex._answer("item/fileChange/requestApproval", {"itemId": "a"}) == {"decision": "decline"}
    acp = AcpAgent(["agent"], "agent", "", {}, turn, None)
    reply = await acp._answer("session/request_permission", {
        "toolCall": {"toolCallId": "a", "kind": "move", "rawInput": {"from": "x", "to": str(app / "foo")}},
        "options": [{"kind": "allow_once", "optionId": "yes"}],
    })
    assert reply == {"outcome": {"outcome": "cancelled"}}
    for step in [
        {"kind": "execute", "rawInput": {"command": "rm -rf alias/new"}},
        {"kind": "move", "locations": [{"path": "safe"}, {"path": str(app)}]},
        {"kind": "edit", "content": [{"type": "diff", "path": str(app / "name"), "newText": "x"}]},
    ]:
        reply = await acp._answer("session/request_permission", {
            "toolCall": {"toolCallId": step["kind"], **step},
            "options": [{"kind": "allow_once", "optionId": "yes"}, {"kind": "reject_once", "optionId": "no"}],
        })
        assert reply["outcome"]["optionId"] == "no"
    claude = ClaudeCode("claude", {}, turn, None)
    turn.has_change = lambda _: False
    claude._told["write"].set()
    assert await claude._preview("Write", {"file_path": "alias/private"}) is None
    reply = await claude._decide("Write", {"file_path": "alias/private"}, "write")
    assert reply["behavior"] == "deny"
    turn.may.assert_not_called()
    # A project can contain a protected folder without itself being private.
    session.sandbox_policy = "workspace"
    request = {"itemId": "normal", "grantRoot": str(tmp_path)}
    assert await codex._answer("item/fileChange/requestApproval", request) == {"decision": "accept"}
    turn.may.assert_awaited_once()
    assert not turn.may.await_args.kwargs["always_ask"]
    request["grantRoot"] = str(app)
    assert await codex._answer("item/fileChange/requestApproval", request) == {"decision": "decline"}
    turn.may.assert_awaited_once()


async def test_activity_before_quitting(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    for minutes in (14, 15, 16):
        shift = {"state": "draft", "starts_at": (now + timedelta(minutes=minutes)).isoformat()}
        assert update_activity.night_soon(shift, now) is (minutes <= 15)
    item = SimpleNamespace(checking=None, landing=None, steps={}, commands=set())
    state = State({
        "work": SimpleNamespace(_lives={"1": item}, multi=SimpleNamespace(tasks={})),
        "agent": SimpleNamespace(_runtimes={}, is_running=lambda _: True),
        "terminals": TerminalManager(logs_dir=tmp_path),
        "lmstudio": SimpleNamespace(), "computer": SimpleNamespace(active=lambda: []),
        "night_store": SimpleNamespace(get_current_shift=AsyncMock(return_value=None)),
        "night_runner": SimpleNamespace(is_running=False),
    })
    assert await update_activity.activity(state) == {"busy": False, "pid": os.getpid(), "build": None}
    for owner, key, value in [
        (item, "checking", True), (item, "landing", True), (state.agent, "_runtimes", {"1": True}),
        (state.night_runner, "is_running", True), (state.computer, "active", lambda: ["task"]),
        (state.lmstudio, "_turns", SimpleNamespace(is_taken=True)),
        (state.lmstudio, "getting", SimpleNamespace(downloads=SimpleNamespace(rows=lambda: [{"state": "running"}]))),
        (state.terminals, "_sessions", {"1": SimpleNamespace(status="running", _target_pgids=lambda: [1, 2], _win_pid=1)}),
    ]:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(terminal, "works_in", lambda pid: pid == 1, raising=False)
            patch.setattr(owner, key, value, raising=False)
            assert (await update_activity.activity(state))["busy"] is True
    assert not (await update_activity.activity(state))["busy"]
