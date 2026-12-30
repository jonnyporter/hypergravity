"""Built-in ACP adapters, auto-discovery, drift reporting, and catalog AgentID validation."""

from __future__ import annotations

import json
import os
import shlex
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from support.programs import there
from test_agents import Desk, put_stand_in

from hypergravity_server import words
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.agents import AgentCatalog, AgentInfo, AgentProblem, programs
from hypergravity_server.agents import catalog as catalog_mod
from hypergravity_server.agents.checks import check
from hypergravity_server.agents.programs import Place, surroundings
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import CreateSessionRequest, UpdateSessionRequest

_AUTH = {"Authorization": "Bearer key"}
_ACP_SPECS = (
    ("opencode", "opencode", "OpenCode", ["acp"], "opencode upgrade"),
    ("kiro", "kiro-cli", "Kiro", ["acp"], "kiro-cli update"),
    ("copilot", "copilot", "GitHub Copilot", ["--acp", "--stdio"], "npm update -g @github/copilot"),
    ("fx", "fx", "fx", ["acp"], "fx upgrade"),
    ("grok", "grok", "Grok Build", ["acp"], None),
)


def _read_notes(programs_dir: Path) -> list[dict[str, Any]]:
    notes = programs_dir / "notes.jsonl"
    if not notes.exists():
        return []
    return [json.loads(line) for line in notes.read_text().splitlines()]


async def test_auto_discovers_builtin_acp_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs_dir = tmp_path / "programs"
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    for name in ("claude", "codex", "agy", "open"):
        put_stand_in(programs_dir / name)

    catalog = AgentCatalog()
    try:
        initial = await catalog.settled()
        assert [info.id for info in initial] == ["claude", "codex", "antigravity"]
        assert [info.supports_helpers for info in initial] == [True, True, False]

        for _, binary, _, _, _ in _ACP_SPECS:
            put_stand_in(programs_dir / binary)
        marker = tmp_path / "ran-unknown"
        unknown = programs_dir / "untrusted-agent"
        unknown.write_text(f"#!/bin/sh\necho ran > {shlex.quote(str(marker))}\n")
        unknown.chmod(0o755)

        found = {info.id: info for info in await catalog.settled()}
        assert list(found) == [
            "claude",
            "codex",
            "antigravity",
            "opencode",
            "kiro",
            "copilot",
            "fx",
            "grok",
        ]
        assert not marker.exists()

        notes = _read_notes(programs_dir)
        for agent_id, binary, display_name, expected_args, update_command in _ACP_SPECS:
            info = found[agent_id]
            assert info.state == "ready"
            assert info.name == display_name
            assert info.kind == "builtin"
            assert info.update_command == update_command
            assert info.supports_helpers is False
            assert info.default_model == "neon"
            assert [m.id for m in info.models] == ["neon", "brisk", "orchestrator"]

            starts = [n["started"] for n in notes if n.get("agent") == binary and "started" in n]
            assert ["--version"] in starts and expected_args in starts
            new_calls = [
                n["params"]["cwd"]
                for n in notes
                if n.get("agent") == binary and n.get("method") == "session/new"
            ]
            assert new_calls
            for cwd in new_calls:
                assert Path(cwd).name.startswith("hypergravity-acp-")
                assert Path(cwd) != Path.home()
                assert not Path(cwd).exists()
    finally:
        await catalog.close()
        programs.forget_search_path()


async def test_removed_and_restored_optional_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs_dir = tmp_path / "programs"
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    put_stand_in(programs_dir / "opencode")

    catalog = AgentCatalog()
    try:
        by_id = {info.id: info for info in await catalog.settled()}
        assert by_id["opencode"].state == "ready"

        there(programs_dir / "opencode").rename(programs_dir / "opencode-away")
        await catalog.look()
        by_id = {info.id: info for info in await catalog.settled()}
        assert by_id["opencode"].state == "missing"
        assert "installed on your computer" in (by_id["opencode"].detail or "")

        (programs_dir / "opencode-away").rename(there(programs_dir / "opencode"))
        await catalog.look()
        by_id = {info.id: info for info in await catalog.settled()}
        assert by_id["opencode"].state == "ready"
    finally:
        await catalog.close()
        programs.forget_search_path()


def test_empty_agents_in_does_not_fall_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy = tmp_path / "decoy"
    cwd_dir = tmp_path / "cwd"
    apps_dir = tmp_path / "apps"
    old_apps_dir = tmp_path / "old_apps"
    put_stand_in(decoy / "opencode")
    put_stand_in(tmp_path / "opencode")
    put_stand_in(cwd_dir / "opencode")
    put_stand_in(cwd_dir / "open")

    new_codex = apps_dir / "ChatGPT.app" / "Contents" / "Resources" / "codex-cli" / "bin" / "codex"
    old_codex = old_apps_dir / "Codex.app" / "Contents" / "Resources" / "codex"
    for binary in (new_codex, old_codex):
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)

    # The test fence reports X_OK=False for 0o755 files inside .app bundles.
    real_access = os.access

    def can_access(path: str | os.PathLike[str], mode: int) -> bool:
        target = Path(path)
        if target in (new_codex, old_codex) and mode == os.X_OK:
            return target.is_file() and bool(target.stat().st_mode & stat.S_IXUSR)
        return real_access(path, mode)

    monkeypatch.setattr(os, "access", can_access)
    monkeypatch.setattr(programs, "_APP_FOLDERS", (str(apps_dir), str(old_apps_dir)))
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setenv("HYPERGRAVITY_AGENTS_IN", "")

    assert programs.find_places("opencode", str(decoy)) == []
    assert programs.find_places("codex", str(apps_dir)) == []
    assert programs.find_old_app("codex") is None
    assert programs.find_program("opencode", f"{os.pathsep}{decoy}") == str(there(decoy / "opencode"))
    assert programs.find_program("../opencode", str(decoy)) is None
    assert programs.find_program("decoy/opencode", str(tmp_path)) is None
    assert programs.opener() is None

    if sys.platform != "darwin":
        return  # Below are the apps of a Mac. test_agent_programs.py has those of Windows.
    monkeypatch.setenv("HYPERGRAVITY_AGENTS_IN", f":{apps_dir}:{old_apps_dir}")
    found_codex = programs.find_places("codex", "")
    assert [place.program for place in found_codex] == [str(new_codex)]
    assert found_codex[0].app == "ChatGPT"
    assert programs.find_old_app("codex") == "Codex"
    put_stand_in(cwd_dir / "codex")
    assert [place.program for place in programs.find_places("codex", "")] == [str(new_codex)]


async def test_signed_out_states_for_builtin_acp_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs_dir = tmp_path / "programs"
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    for _, binary, _, _, _ in _ACP_SPECS:
        put_stand_in(programs_dir / binary)
        (programs_dir / f"signed-out-{binary}").write_text("")

    catalog = AgentCatalog()
    try:
        found = {info.id: info for info in await catalog.settled()}
        for agent_id, binary, display_name, expected_args in (
            ("opencode", "opencode", "OpenCode", ("auth", "login")),
            ("kiro", "kiro-cli", "Kiro", ("login",)),
            ("copilot", "copilot", "GitHub Copilot", ("login",)),
        ):
            info = found[agent_id]
            expected_cmd = programs.line_for_terminal([str(there(programs_dir / binary)), *expected_args])
            assert info.state == "signed_out"
            assert info.command == expected_cmd
            assert info.sign_in_on == []
            assert info.detail == words.sign_in_yourself(display_name, expected_cmd)

        grok = found["grok"]
        assert grok.state == "signed_out"
        assert grok.command is None
        assert grok.sign_in_on == []
        assert grok.detail == words.sign_in_with_program("Grok Build")
    finally:
        await catalog.close()
        programs.forget_search_path()


@pytest.mark.parametrize(
    ("agent_id", "binary", "flag", "display_name", "version", "part"),
    [
        ("opencode", "opencode", "acp-1", "OpenCode", "1.2.3", "ACP version 1"),
        ("kiro", "kiro-cli", "session/new", "Kiro", "2.0.1", "session/new"),
        ("copilot", "copilot", "session-id", "GitHub Copilot", "0.5.0", "session/new"),
    ],
)
async def test_acp_drift_reports_no_longer_has(
    tmp_path: Path,
    agent_id: str,
    binary: str,
    flag: str,
    display_name: str,
    version: str,
    part: str,
) -> None:
    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / binary)
    (programs_dir / f"version-{binary}").write_text(version)
    (programs_dir / f"gone-{binary}").write_text(flag)

    info = await check(agent_id, Place(str(programs_dir / binary)), surroundings(str(programs_dir)))
    assert info.state == "problem"
    assert info.version == version
    assert info.detail == words.no_longer_has(display_name, version, part)


@pytest.mark.parametrize(
    ("agent_id", "binary", "flag", "display_name", "version"),
    [
        ("grok", "grok", "bad-init", "Grok Build", "0.9.4"),
        ("grok", "grok", "bool-protocol", "Grok Build", "0.9.4"),
        ("opencode", "opencode", "bad-session", "OpenCode", "1.2.3"),
    ],
)
async def test_acp_drift_reports_answers_differently(
    tmp_path: Path,
    agent_id: str,
    binary: str,
    flag: str,
    display_name: str,
    version: str,
) -> None:
    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / binary)
    (programs_dir / f"version-{binary}").write_text(version)
    (programs_dir / f"gone-{binary}").write_text(flag)

    info = await check(agent_id, Place(str(programs_dir / binary)), surroundings(str(programs_dir)))
    assert info.state == "problem"
    assert info.version == version
    assert info.detail == words.answers_differently(display_name, version)


async def test_acp_without_models_and_version_failure(tmp_path: Path) -> None:
    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / "opencode")
    (programs_dir / "gone-opencode").write_text("models")
    ready = await check(
        "opencode", Place(str(programs_dir / "opencode")), surroundings(str(programs_dir))
    )
    assert ready.state == "ready"
    assert ready.default_model == "default"
    assert [m.id for m in ready.models] == ["default"]
    assert words.TELLS_NO_MODELS in ready.notes

    put_stand_in(programs_dir / "kiro-cli")
    (programs_dir / "gone-kiro-cli").write_text("bad-version")
    broken = await check(
        "kiro", Place(str(programs_dir / "kiro-cli")), surroundings(str(programs_dir))
    )
    assert broken.state == "problem"
    assert broken.detail == words.does_not_start("Kiro", "broken binary")


@pytest.mark.parametrize(
    ("agent_id", "binary", "expected_args"),
    [
        ("opencode", "opencode", ["acp"]),
        ("kiro", "kiro-cli", ["acp"]),
        ("copilot", "copilot", ["--acp", "--stdio"]),
        ("fx", "fx", ["acp"]),
        ("grok", "grok", ["acp"]),
    ],
)
async def test_builtin_acp_agent_runs_a_turn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_id: str,
    binary: str,
    expected_args: list[str],
) -> None:
    if not (home := os.environ.get("HOME")) or not Path(home).is_relative_to(tmp_path):
        (tmp_path / "home").mkdir(exist_ok=True)
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / binary)

    async def path() -> str:
        return str(programs_dir)

    monkeypatch.setattr(catalog_mod, "search_path", path)
    folder = tmp_path / "project"
    folder.mkdir()
    db = Database(tmp_path / "test.db")
    await db.init()
    runner = AgentRunner(
        db=db,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    try:
        desk = Desk(runner, folder.resolve(), programs_dir / "notes.jsonl")
        session = await desk.session(agent_id)
        assert await desk.says(session, "hello") == "completed"
        said = [m.content for m in await desk.messages(session) if m.role == "assistant"]
        assert said == ["Done with hello."]
        ref, _ = await runner.db.get_agent_ref(session.id, agent_id)
        assert ref == f"{binary}-1"
        starts = [
            n["started"]
            for n in _read_notes(programs_dir)
            if n.get("agent") == binary and "started" in n
        ]
        assert expected_args in starts
        if binary == "fx":
            calls = [n for n in _read_notes(programs_dir) if n.get("agent") == binary and n.get("method")]
            prompt = next(i for i, n in enumerate(calls) if n["method"] == "session/prompt")
            assert [n["params"]["modeId"] for n in calls[:prompt] if n["method"] == "session/set_mode"] == ["ask"]
    finally:
        await runner.shutdown()


async def test_agent_id_validation_and_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    valid_ids = (
        "local",
        "claude",
        "opencode",
        "kiro",
        "copilot",
        "grok",
        "claude:work",
        "acp:my-agent",
        "api:openrouter",
        "0a_b:c-d",
        "a" * 64,
    )
    for agent_id in valid_ids:
        assert CreateSessionRequest(agent_id=agent_id).agent_id == agent_id
        assert UpdateSessionRequest(agent_id=agent_id).agent_id == agent_id

    invalid_ids = (
        "",
        "-claude",
        ":bad",
        "_bad",
        "Claude",
        "bad id",
        "bad/id",
        "bad.id",
        "a" * 65,
        "claude\n",
        "über",
    )
    for agent_id in invalid_ids:
        with pytest.raises(ValidationError):
            CreateSessionRequest(agent_id=agent_id)
        with pytest.raises(ValidationError):
            UpdateSessionRequest(agent_id=agent_id)

    older = AgentInfo(id="claude", name="Claude Code")
    assert older.kind == "builtin"
    assert older.parent_id is None
    assert older.label is None
    assert older.protocol is None
    assert older.base_url is None
    assert older.has_key is False
    assert older.update_command is None
    assert older.supports_helpers is False

    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    catalog = AgentCatalog()
    try:
        catalog.recheck("missing:id")
        with pytest.raises(AgentProblem, match="isn’t available"):
            await catalog.sign_in("missing:id", "mac")
        with pytest.raises(AgentProblem, match="isn’t available"):
            await catalog.stop_signing_in("missing:id")
        with pytest.raises(AgentProblem, match="isn’t available"):
            await catalog.driver("missing:id", None, None)  # type: ignore[arg-type]
        with pytest.raises(AgentProblem, match="OpenCode isn’t installed on your computer"):
            await catalog.driver("opencode", None, None)  # type: ignore[arg-type]
    finally:
        await catalog.close()
        programs.forget_search_path()

    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / "opencode")
    (programs_dir / "signed-out-opencode").write_text("")
    config = ServerConfig(token="key", default_workspace=str(tmp_path))
    app = create_app(
        config=config,
        db=Database(tmp_path / "test.db"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    try:
        with TestClient(app) as client:
            assert client.post("/api/agents/BAD!/sign-in", json={"on": "mac"}, headers=_AUTH).status_code == 422
            assert client.post("/api/agents/-bad/sign-in", json={"on": "mac"}, headers=_AUTH).status_code == 422
            assert client.post("/api/agents/claude%0a/sign-in", json={"on": "mac"}, headers=_AUTH).status_code == 422

            unknown = client.post("/api/agents/unknown:id/sign-in", json={"on": "mac"}, headers=_AUTH)
            assert unknown.status_code == 422

            stop_unknown = client.delete("/api/agents/unknown:id/sign-in", headers=_AUTH)
            assert stop_unknown.status_code == 422

            opencode = client.post("/api/agents/opencode/sign-in", json={"on": "mac"}, headers=_AUTH)
            assert opencode.status_code == 409
            assert "OpenCode isn’t signed in." in opencode.json()["detail"]

            created = client.post("/api/sessions", json={"agent_id": "opencode"}, headers=_AUTH)
            assert created.status_code == 200
            assert created.json()["agent_id"] == "opencode"

            rejected = client.post("/api/sessions", json={"agent_id": "BAD!"}, headers=_AUTH)
            assert rejected.status_code == 422
    finally:
        programs.forget_search_path()


async def test_missing_optional_agent_does_not_thrash_login_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    forgets = 0

    def count_forget() -> None:
        nonlocal forgets
        forgets += 1

    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    monkeypatch.setattr(catalog_mod, "forget_search_path", count_forget)
    catalog = AgentCatalog()
    try:
        # HYPERGRAVITY_AGENTS_IN is set by conftest, so misses never clear the login PATH.
        for _ in range(2):
            with pytest.raises(AgentProblem, match="OpenCode isn’t installed on your computer"):
                await catalog.driver("opencode", None, None)  # type: ignore[arg-type]
        assert forgets == 0

        monkeypatch.delenv("HYPERGRAVITY_AGENTS_IN", raising=False)
        empty = tmp_path / "empty"
        empty.mkdir()

        async def empty_path() -> str:
            return str(empty)

        clock = 100.0
        monkeypatch.setattr(catalog_mod, "search_path", empty_path)
        monkeypatch.setattr(
            catalog_mod, "time", SimpleNamespace(monotonic=lambda: clock, time=lambda: 1000.0)
        )

        for _ in range(3):
            with pytest.raises(AgentProblem, match="OpenCode isn’t installed on your computer"):
                await catalog.driver("opencode", None, None)  # type: ignore[arg-type]
        assert forgets == 1

        clock = 131.0
        with pytest.raises(AgentProblem, match="OpenCode isn’t installed on your computer"):
            await catalog.driver("opencode", None, None)  # type: ignore[arg-type]
        assert forgets == 2
    finally:
        await catalog.close()
        programs.forget_search_path()
