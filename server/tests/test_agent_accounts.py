"""Account isolation, catalog probe concurrency, DB tables, and endpoint guards."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import re
import shlex
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from support.programs import private, script_program
from test_agents import put_stand_in

from hypergravity_server import words
from hypergravity_server.agents import AgentCatalog, AgentInfo, AgentProblem, programs
from hypergravity_server.agents import catalog as catalog_mod
from hypergravity_server.agents import checks as checks_mod
from hypergravity_server.agents import setup as setup_mod
from hypergravity_server.agents.acp import AcpAgent
from hypergravity_server.agents.checks import check, missing
from hypergravity_server.agents.claude_code import ClaudeCode
from hypergravity_server.agents.codex import Codex
from hypergravity_server.agents.keychain import KEYCHAIN_ENV, KeychainStore
from hypergravity_server.agents import keychain as keychain_mod
from hypergravity_server.agents.programs import (
    ACCOUNT_ENV_VARS,
    MAKER_ENV_PREFIXES,
    Place,
    account_env_for,
    create_account_dir,
    env_prefix,
    surroundings,
)
from hypergravity_server.db import Database
from hypergravity_server.pacing import Pacer


def _fake_custom_acp_script(
    reject_version: bool = True,
    log_path: Path | None = None,
    *,
    hang_version: bool = False,
) -> str:
    if hang_version:
        version_block = (
            'if sys.argv[1:] == ["--version"]:\n'
            "    import time\n"
            "    time.sleep(60)\n"
            "    sys.exit(0)\n"
        )
    elif reject_version:
        version_block = 'if sys.argv[1:] == ["--version"]:\n    sys.exit("unknown flag --version")\n'
    else:
        version_block = 'if sys.argv[1:] == ["--version"]:\n    print("1.2.3")\n    sys.exit(0)\n'
    log_block = (
        f"""with open({str(log_path)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
"""
        if log_path is not None
        else ""
    )
    return f"""#!{sys.executable}
import json, os, sys
{log_block}{version_block}for raw in sys.stdin:
    msg = json.loads(raw)
    method = msg.get("method")
    if method == "initialize":
        out = {{"protocolVersion": 1, "agentCapabilities": {{}}}}
    elif method == "session/new":
        out = {{"sessionId": "custom-1", "configOptions": [{{"id": "model", "currentValue": "m1", "options": [{{"value": "m1", "name": "Model 1"}}]}}]}}
    else:
        out = {{}}
    if "id" in msg:
        sys.stdout.write(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": out}}) + "\\n")
        sys.stdout.flush()
"""


async def test_set_agent_ref_handles_colons_hyphens_and_updates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    db2 = Database(db_path)
    await db.init()
    session = await db.create_session(
        title="Test", workspace_path=str(tmp_path), model_id="default"
    )

    # Separate Database instances bypass _write_lock so SQLite BEGIN IMMEDIATE is exercised.
    for round_no in range(5):
        await asyncio.gather(
            db.set_agent_ref(session.id, f"claude:work-{round_no}", f"ref-c-{round_no}", f"m{round_no}"),
            db2.set_agent_ref(session.id, f"acp:my-agent-{round_no}", f"ref-a-{round_no}", f"n{round_no}"),
            db.set_agent_ref(session.id, f"api:open-router-{round_no}", f"ref-r-{round_no}", None),
        )
    for round_no in range(5):
        assert await db.get_agent_ref(session.id, f"claude:work-{round_no}") == (
            f"ref-c-{round_no}",
            f"m{round_no}",
        )
        assert await db.get_agent_ref(session.id, f"acp:my-agent-{round_no}") == (
            f"ref-a-{round_no}",
            f"n{round_no}",
        )
        assert await db.get_agent_ref(session.id, f"api:open-router-{round_no}") == (
            f"ref-r-{round_no}",
            None,
        )

    await db.set_agent_ref(session.id, "claude:work-0", "ref-claude-2", "m9")
    assert await db.get_agent_ref(session.id, "claude:work-0") == ("ref-claude-2", "m9")
    assert await db.get_agent_ref(session.id, "acp:my-agent-0") == ("ref-a-0", "n0")

    # Missing session stays a no-op.
    await db.set_agent_ref("missing-session", "claude:work", "ref", None)
    assert await db.get_agent_ref("missing-session", "claude:work") == (None, None)

    # Corrupt JSON in agent_refs_json is replaced cleanly instead of failing.
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            "UPDATE sessions SET agent_refs_json = 'not-json' WHERE id = ?",
            (session.id,),
        )
        conn.commit()
    await db.set_agent_ref(session.id, "codex:team-1", "ref-codex", "m4")
    assert await db.get_agent_ref(session.id, "codex:team-1") == ("ref-codex", "m4")

    # A COMMIT error after SQLite auto-rollback propagates for retry instead of rollback failure.
    real_connect = db._connect
    failed_once = False

    class _AutoRollbackConn:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        async def __aenter__(self) -> _AutoRollbackConn:
            await self._inner.__aenter__()
            return self

        async def __aexit__(self, *args: Any) -> Any:
            return await self._inner.__aexit__(*args)

        def execute(self, sql: str, *args: Any) -> Any:
            nonlocal failed_once
            if sql == "COMMIT" and not failed_once:
                failed_once = True

                async def _fail_commit() -> Any:
                    await self._inner.execute("ROLLBACK")
                    raise sqlite3.OperationalError("database is locked")

                return _fail_commit()
            return self._inner.execute(sql, *args)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    monkeypatch.setattr(db, "_connect", lambda **kw: _AutoRollbackConn(real_connect(**kw)))
    await db.set_agent_ref(session.id, "claude:retry-1", "ref-retry", "m10")
    assert failed_once is True
    assert await db2.get_agent_ref(session.id, "claude:retry-1") == ("ref-retry", "m10")


async def test_agent_tables_persist_across_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    await db.init()

    with sqlite3.connect(db_path) as conn:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(agent_endpoints)")]
    assert "keychain_ref" in cols
    assert "api_key" not in cols
    assert "secret" not in cols

    acct = await db.create_agent_account("claude:work", "claude", "Work", "/tmp/acct-1")
    acp = await db.create_agent_acp("acp:my-acp", "My ACP", "/opt/bin/my-acp", ["acp", "--stdio"])
    ep = await db.create_agent_endpoint(
        "api:openrouter",
        "OpenRouter",
        "openai",
        "https://openrouter.ai/api",
        "anthropic/claude-sonnet-4",
        ["openai/gpt-5"],
        "endpoint:openrouter",
    )

    with pytest.raises(sqlite3.IntegrityError):
        await db.create_agent_account("claude:work", "claude", "Dup", "/tmp/acct-2")

    updated = await db.update_agent_endpoint(
        "api:openrouter",
        name="OpenRouter 2",
        extra_models=["openai/gpt-5", "vendor/model-b"],
    )
    assert updated is not None
    assert updated.name == "OpenRouter 2"
    assert updated.extra_models == ["openai/gpt-5", "vendor/model-b"]

    # Reopen from disk to confirm persistence.
    db2 = Database(db_path)
    await db2.init()
    assert await db2.get_agent_account(acct.id) == acct
    assert await db2.list_agent_accounts() == [acct]
    assert await db2.get_agent_acp(acp.id) == acp
    assert await db2.list_agent_acp() == [acp]
    reloaded = await db2.get_agent_endpoint(ep.id)
    assert reloaded == updated
    assert await db2.list_agent_endpoints() == [updated]

    assert await db2.delete_agent_account(acct.id) is True
    assert await db2.delete_agent_account(acct.id) is False
    assert await db2.delete_agent_acp(acp.id) is True
    assert await db2.delete_agent_acp(acp.id) is False
    assert await db2.delete_agent_endpoint(ep.id) is True
    assert await db2.delete_agent_endpoint(ep.id) is False
    assert await db2.update_agent_endpoint(ep.id, name="Gone") is None


def test_account_dir_is_colon_free_mode_0700(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_dir / "config.json"))

    claude_dir = create_account_dir("claude", "Work / Main")
    codex_dir = create_account_dir("codex", "Team:2")
    codex_dir_2 = create_account_dir("codex", "Team:2")
    opencode_dir = create_account_dir("opencode", "Personal")

    for folder in (claude_dir, codex_dir, codex_dir_2, opencode_dir):
        assert folder.parent == cfg_dir / "accounts"
        assert ":" not in folder.relative_to(folder.anchor).as_posix()
        assert private(folder)
    assert codex_dir != codex_dir_2
    assert private(cfg_dir / "accounts")

    for sub in ("config", "data", "state"):
        sub_dir = opencode_dir / sub
        assert sub_dir.is_dir()
        assert private(sub_dir)

    assert account_env_for("claude", claude_dir) == {"CLAUDE_CONFIG_DIR": str(claude_dir)}
    assert account_env_for("codex", codex_dir) == {"CODEX_HOME": str(codex_dir)}
    assert account_env_for("opencode", opencode_dir) == {
        "XDG_CONFIG_HOME": str(opencode_dir / "config"),
        "XDG_DATA_HOME": str(opencode_dir / "data"),
        "XDG_STATE_HOME": str(opencode_dir / "state"),
    }

    with pytest.raises(ValueError):
        create_account_dir("antigravity", "Work")
    with pytest.raises(ValueError):
        create_account_dir("grok", "Work")
    with pytest.raises(ValueError):
        create_account_dir("claude", "Work", base_dir=tmp_path / "bad:dir")
    with pytest.raises(ValueError):
        account_env_for("claude", "/tmp/bad:dir")

    # Relative config path returns an absolute path, and existing base_dir keeps its mode.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", "relcfg/config.json")
    rel_dir = create_account_dir("claude", "Rel")
    assert rel_dir.is_absolute()
    assert rel_dir.parent == tmp_path / "relcfg" / "accounts"
    assert private(rel_dir)

    # Pre-existing default accounts folder is tightened to 0700.
    default_accounts = tmp_path / "relcfg" / "accounts"
    os.chmod(default_accounts, 0o755)
    create_account_dir("claude", "Rel2")
    assert private(default_accounts)

    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    os.chmod(shared, 0o755)
    shared_acct = create_account_dir("opencode", "Shared", base_dir=Path("shared"))
    assert shared_acct.is_absolute()
    assert shared_acct.parent == shared
    assert private(shared, 0o755)
    assert private(shared_acct)
    for sub in ("config", "data", "state"):
        assert private(shared_acct / sub)

    fresh_base = tmp_path / "fresh_base"
    fresh_acct = create_account_dir("claude", "Fresh", base_dir=fresh_base)
    assert private(fresh_base)
    assert private(fresh_acct)


def test_surroundings_strips_account_and_maker_vars_when_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CLAUDECODE", raising=False)
    for var in ACCOUNT_ENV_VARS:
        monkeypatch.setenv(var, f"/host/{var}")
    maker_vars = {
        "ANTHROPIC_API_KEY": "secret-a",
        "OPENAI_API_KEY": "secret-o",
        "CLAUDE_FOO": "secret-c",
        "CODEX_API_KEY": "secret-x",
        "MCP_TOKEN": "secret-m",
    }
    for key, value in maker_vars.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("HYPERGRAVITY_KEY", "secret-h")
    monkeypatch.setenv("PYTHONPATH", "/ours")
    monkeypatch.setenv("MY_TOOL", "1")

    isolated = surroundings("/bin", isolated=True)
    for var in (*ACCOUNT_ENV_VARS, *maker_vars, "HYPERGRAVITY_KEY", "PYTHONPATH"):
        assert var not in isolated
    assert isolated["PATH"] == "/bin"
    assert isolated["HOME"] == os.environ["HOME"]
    assert isolated["MY_TOOL"] == "1"
    assert isolated["LANG"]

    # Non-isolated built-in agents keep CLAUDE_CONFIG_DIR outside CLAUDECODE (matching test_agents.py).
    default_env = surroundings("/bin")
    assert default_env["CLAUDE_CONFIG_DIR"] == "/host/CLAUDE_CONFIG_DIR"

    monkeypatch.setenv("CLAUDECODE", "1")
    inside_agent_env = surroundings("/bin")
    for key in maker_vars:
        assert key.startswith(MAKER_ENV_PREFIXES)
        assert key not in inside_agent_env


def in_front(command: str) -> list[str]:
    """What a line for Terminal sets for the program that it starts."""
    if sys.platform != "win32":
        return [word for word in shlex.split(command) if re.match(r"[A-Z_]+=", word)]
    said = re.findall(r"\$env:([A-Z_]+)='((?:[^']|'')*)';", command)
    return [f"{key}={value.replace(chr(39) * 2, chr(39))}" for key, value in said]


async def test_account_signed_out_missing_and_too_old_resolve_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs_dir = tmp_path / "programs"
    for binary in ("claude", "codex", "opencode"):
        put_stand_in(programs_dir / binary)
        (programs_dir / f"signed-out-{binary}").write_text("")
    quoted_dir = tmp_path / "My Account's Dir"
    quoted_dir.mkdir()
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()

    claude_env = account_env_for("claude", quoted_dir)
    claude_info = await check(
        "claude:work",
        Place(str(programs_dir / "claude")),
        surroundings(str(programs_dir), isolated=True),
        parent_id="claude",
        label="Work",
        kind="account",
        account_env=claude_env,
    )
    assert claude_info.kind == "account"
    assert claude_info.parent_id == "claude"
    assert claude_info.label == "Work"
    assert claude_info.name == "Claude Code"
    assert claude_info.state == "signed_out"
    # Its own login, unchanged, into the folder of this account. It opens a browser, so only on the Mac.
    assert claude_info.sign_in_on == ["mac"]
    assert claude_info.command is not None
    assert claude_info.command.startswith(env_prefix(claude_env) + " ")
    assert in_front(claude_info.command) == [f"CLAUDE_CONFIG_DIR={quoted_dir}"]
    assert claude_info.detail == words.not_signed_in_mac_only("Claude Code", claude_info.command)

    codex_env = account_env_for("codex", quoted_dir)
    codex_info = await check(
        "codex:work",
        Place(str(programs_dir / "codex"), app="ChatGPT"),
        surroundings(str(programs_dir), isolated=True),
        parent_id="codex",
        label="Work",
        kind="account",
        account_env=codex_env,
    )
    assert codex_info.state == "signed_out"
    assert codex_info.sign_in_on == ["mac", "phone"]
    assert codex_info.command is not None
    assert in_front(codex_info.command) == [f"CODEX_HOME={quoted_dir}"]
    # Must show the isolated command instead of pointing at the default ChatGPT app login.
    assert codex_info.detail == words.not_signed_in("Codex", codex_info.command)

    opencode_env = account_env_for("opencode", quoted_dir)
    opencode_info = await check(
        "opencode:work",
        Place(str(programs_dir / "opencode")),
        surroundings(str(programs_dir), isolated=True),
        parent_id="opencode",
        label="Work",
        kind="account",
        account_env=opencode_env,
    )
    assert opencode_info.state == "signed_out"
    assert opencode_info.command is not None
    assert in_front(opencode_info.command) == [
        f"XDG_CONFIG_HOME={quoted_dir / 'config'}",
        f"XDG_DATA_HOME={quoted_dir / 'data'}",
        f"XDG_STATE_HOME={quoted_dir / 'state'}",
    ]
    assert opencode_info.detail == words.sign_in_yourself("OpenCode", opencode_info.command)

    gone = missing("claude:work", None, parent_id="claude", label="Work", kind="account")
    assert gone.state == "missing"
    assert gone.kind == "account"
    assert gone.parent_id == "claude"
    assert gone.label == "Work"
    assert gone.install is not None and "claude" in gone.install.page

    (programs_dir / "version-codex").write_text("0.100.0")
    old_codex = await check(
        "codex:work",
        Place(str(programs_dir / "codex")),
        surroundings(str(programs_dir), isolated=True),
        parent_id="codex",
        label="Work",
        kind="account",
        account_env=codex_env,
    )
    assert old_codex.state == "too_old"
    assert old_codex.command == setup_mod.INSTALL["codex"].command


async def test_account_probe_sign_in_and_driver_are_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.delenv("CLAUDECODE", raising=False)
    for var in ACCOUNT_ENV_VARS:
        monkeypatch.setenv(var, f"/host/{var}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "host-anthropic")
    monkeypatch.setenv("OPENAI_API_KEY", "host-openai")
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()

    programs_dir = tmp_path / "programs"
    for binary in ("claude", "codex", "opencode", "open"):
        put_stand_in(programs_dir / binary)
    (programs_dir / "signed-out-codex").write_text("")

    db = Database(tmp_path / "test.db")
    await db.init()
    claude_dir = create_account_dir("claude", "Work")
    codex_dir = create_account_dir("codex", "Work")
    opencode_dir = create_account_dir("opencode", "Work")
    await db.create_agent_account("claude:work", "claude", "Work", str(claude_dir))
    await db.create_agent_account("codex:work", "codex", "Work", str(codex_dir))
    await db.create_agent_account("opencode:work", "opencode", "Work", str(opencode_dir))

    seen_start: dict[str, Any] = {}
    real_start = setup_mod.SignIns.start

    async def spy_start(
        self: setup_mod.SignIns,
        id: str,
        program: str,
        env: dict[str, str],
        on: setup_mod.Where,
        *,
        way_id: str | None = None,
        still_current: Callable[[], bool] | None = None,
    ) -> asyncio.Task[None] | None:
        seen_start["id"] = id
        seen_start["way_id"] = way_id
        seen_start["env"] = dict(env)
        return await real_start(
            self, id, program, env, on, way_id=way_id, still_current=still_current
        )

    monkeypatch.setattr(setup_mod.SignIns, "start", spy_start)

    catalog = AgentCatalog()
    try:
        await catalog.load(db)
        infos = {info.id: info for info in await catalog.settled()}
        assert infos["claude:work"].state == "ready"
        assert infos["opencode:work"].state == "ready"
        assert infos["codex:work"].state == "signed_out"

        # Recheck keeps account identity fields intact while re-checking.
        catalog.recheck("codex:work")
        rechecked = next(i for i in catalog.infos() if i.id == "codex:work")
        assert rechecked.kind == "account"
        assert rechecked.parent_id == "codex"
        assert rechecked.label == "Work"

        await catalog.settled()
        signing_in = await catalog.sign_in("codex:work", "mac")
        assert signing_in.sign_in is not None
        assert signing_in.sign_in.state == "waiting"
        assert seen_start["id"] == "codex:work"
        assert seen_start["way_id"] == "codex"
        assert seen_start["env"]["CODEX_HOME"] == str(codex_dir)
        for var in (*ACCOUNT_ENV_VARS, "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
            if var != "CODEX_HOME":
                assert var not in seen_start["env"]

        (programs_dir / "person").write_text("signs in")
        for _ in range(100):
            by_id = {info.id: info for info in await catalog.settled()}
            if by_id["codex:work"].state == "ready":
                break
            await asyncio.sleep(0.02)
        assert by_id["codex:work"].state == "ready"

        fake_turn = SimpleNamespace(ask_for_key=lambda *_: None)
        claude_driver = await catalog.driver("claude:work", fake_turn, None)  # type: ignore[arg-type]
        assert isinstance(claude_driver, ClaudeCode)
        assert claude_driver._env["CLAUDE_CONFIG_DIR"] == str(claude_dir)
        assert "OPENAI_API_KEY" not in claude_driver._env
        assert "ANTHROPIC_API_KEY" not in claude_driver._env
        assert "CODEX_HOME" not in claude_driver._env

        codex_driver = await catalog.driver("codex:work", fake_turn, None)  # type: ignore[arg-type]
        assert isinstance(codex_driver, Codex)
        assert codex_driver._env["CODEX_HOME"] == str(codex_dir)
        assert "CLAUDE_CONFIG_DIR" not in codex_driver._env

        opencode_driver = await catalog.driver("opencode:work", fake_turn, None)  # type: ignore[arg-type]
        assert isinstance(opencode_driver, AcpAgent)
        assert opencode_driver._env["XDG_CONFIG_HOME"] == str(opencode_dir / "config")
        assert opencode_driver._env["XDG_DATA_HOME"] == str(opencode_dir / "data")
        assert opencode_driver._env["XDG_STATE_HOME"] == str(opencode_dir / "state")
        assert "CLAUDE_CONFIG_DIR" not in opencode_driver._env
    finally:
        await catalog.close()
        programs.forget_search_path()


async def test_custom_acp_probe_version_optional_and_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()

    no_ver_log = tmp_path / "my-acp.jsonl"
    script_no_ver = script_program(
        tmp_path / "my-acp", _fake_custom_acp_script(reject_version=True, log_path=no_ver_log)
    )

    no_args_log = tmp_path / "plain-acp.jsonl"
    script_no_args = script_program(
        tmp_path / "plain-acp", _fake_custom_acp_script(reject_version=False, log_path=no_args_log)
    )

    db = Database(tmp_path / "test.db")
    await db.init()
    await db.create_agent_acp("acp:my-acp", "My ACP", str(script_no_ver), ["--custom", "--stdio"])
    await db.create_agent_acp("acp:plain", "Plain ACP", str(script_no_args), [])
    await db.create_agent_acp("acp:missing", "Missing ACP", str(tmp_path / "gone"), ["acp"])

    catalog = AgentCatalog()
    try:
        await catalog.load(db)
        found = {info.id: info for info in await catalog.settled()}

        custom = found["acp:my-acp"]
        assert custom.kind == "acp"
        assert custom.state == "ready"
        assert custom.version is None
        assert [m.id for m in custom.models] == ["m1"]
        no_ver_runs = [json.loads(line) for line in no_ver_log.read_text().splitlines()]
        assert [run["argv"] for run in no_ver_runs] == [["--version"], ["--custom", "--stdio"]]
        for run in no_ver_runs:
            probe_cwd = Path(run["cwd"])
            assert probe_cwd.name.startswith("hypergravity-acp-")
            assert probe_cwd != Path.home()
            assert not probe_cwd.exists()
        custom_driver = await catalog.driver("acp:my-acp", None, None)  # type: ignore[arg-type]
        assert isinstance(custom_driver, AcpAgent)
        assert custom_driver._argv == [str(script_no_ver), "--custom", "--stdio"]

        plain = found["acp:plain"]
        assert plain.state == "ready"
        assert plain.version == "1.2.3"
        no_args_runs = [json.loads(line) for line in no_args_log.read_text().splitlines()]
        assert [run["argv"] for run in no_args_runs] == [["--version"], []]
        for run in no_args_runs:
            probe_cwd = Path(run["cwd"])
            assert probe_cwd.name.startswith("hypergravity-acp-")
            assert not probe_cwd.exists()
        plain_driver = await catalog.driver("acp:plain", None, None)  # type: ignore[arg-type]
        assert isinstance(plain_driver, AcpAgent)
        assert plain_driver._argv == [str(script_no_args)]

        gone = found["acp:missing"]
        assert gone.kind == "acp"
        assert gone.state == "missing"

        assert await catalog.remove_acp("acp:my-acp") is True
        assert await catalog.remove_acp("acp:my-acp") is False
        assert "acp:my-acp" not in {info.id for info in catalog.infos()}
    finally:
        await catalog.close()
        programs.forget_search_path()

    # Hanging --version skips version parsing when optional, and still fails when required.
    monkeypatch.setattr(checks_mod, "_VERSION_OPTIONAL_TIMEOUT", 1.0)
    hang_log = tmp_path / "hang-acp.jsonl"
    hang_script = script_program(
        tmp_path / "hang-acp", _fake_custom_acp_script(log_path=hang_log, hang_version=True)
    )
    hang_ok = await check(
        "acp:hang",
        Place(str(hang_script)),
        surroundings(str(tmp_path)),
        kind="acp",
        name="Hang ACP",
        acp_args=("--stdio",),
        version_optional=True,
    )
    assert hang_ok.state == "ready"
    assert hang_ok.version is None
    assert [m.id for m in hang_ok.models] == ["m1"]
    hang_runs = [json.loads(line) for line in hang_log.read_text().splitlines()]
    assert [run["argv"] for run in hang_runs] == [["--version"], ["--stdio"]]
    for run in hang_runs:
        probe_cwd = Path(run["cwd"])
        assert probe_cwd.name.startswith("hypergravity-acp-")
        assert not probe_cwd.exists()

    seen_limits: list[tuple[float, str]] = []

    async def timeout_run_in_dir(
        argv: list[str], env: dict[str, str], *, cwd: str, limit: float = 20
    ) -> tuple[int, str, str]:
        seen_limits.append((limit, cwd))
        raise TimeoutError

    monkeypatch.setattr(checks_mod, "_run_in_dir", timeout_run_in_dir)
    hang_fail = await check(
        "acp:hang",
        Place(str(hang_script)),
        surroundings(str(tmp_path)),
        kind="acp",
        name="Hang ACP",
        acp_args=("--stdio",),
        version_optional=False,
    )
    assert len(seen_limits) == 1
    assert seen_limits[0][0] == 20
    assert Path(seen_limits[0][1]).name.startswith("hypergravity-acp-")
    assert hang_fail.state == "problem"
    assert hang_fail.detail == words.does_not_answer("Hang ACP")


async def test_catalog_probe_concurrency_capped_at_four(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    for binary in ("claude", "codex", "agy"):
        put_stand_in(programs_dir / binary)

    db = Database(tmp_path / "test.db")
    await db.init()
    for index in range(7):
        folder = create_account_dir("claude", f"Acct {index}")
        await db.create_agent_account(f"claude:acct-{index}", "claude", f"Acct {index}", str(folder))

    in_flight = 0
    max_in_flight = 0

    async def slow_check(id: str, place: Place, env: dict[str, str], **kwargs: Any) -> AgentInfo:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.03)
            return AgentInfo(
                id=id,
                name=kwargs.get("name") or id,
                state="ready",
                kind=kwargs.get("kind") or "builtin",
                parent_id=kwargs.get("parent_id"),
                label=kwargs.get("label"),
            )
        finally:
            in_flight -= 1

    monkeypatch.setattr(catalog_mod, "check", slow_check)
    catalog = AgentCatalog()
    try:
        await catalog.load(db)
        infos = await catalog.settled()
        assert len(infos) == 10
        assert max_in_flight == 4
    finally:
        await catalog.close()
        programs.forget_search_path()


async def test_catalog_handles_removed_entries_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    for binary in ("codex", "open"):
        put_stand_in(programs_dir / binary)
    (programs_dir / "signed-out-codex").write_text("")

    db = Database(tmp_path / "test.db")
    await db.init()
    codex_dir = create_account_dir("codex", "Temp")
    acct = await db.create_agent_account("codex:temp", "codex", "Temp", str(codex_dir))

    catalog = AgentCatalog()
    try:
        catalog.add_account(acct)
        await catalog.settled()
        started = await catalog.sign_in("codex:temp", "mac")
        assert started.sign_in is not None and started.sign_in.state == "waiting"

        assert await catalog.remove_account("codex:temp") is True
        assert await catalog.remove_account("codex:temp") is False
        assert catalog._sign_ins.of("codex:temp") is None
        assert "codex:temp" not in {info.id for info in catalog.infos()}

        catalog.recheck("codex:temp")
        with pytest.raises(AgentProblem, match=words.AGENT_NOT_AVAILABLE):
            await catalog.sign_in("codex:temp", "mac")
        with pytest.raises(AgentProblem, match=words.AGENT_NOT_AVAILABLE):
            await catalog.stop_signing_in("codex:temp")
        with pytest.raises(AgentProblem, match=words.AGENT_NOT_AVAILABLE):
            await catalog.driver("codex:temp", None, None)  # type: ignore[arg-type]

        # Removing an account mid-check does not resurrect it or leak state.
        gate = asyncio.Event()
        entered = asyncio.Event()

        async def blocking_check(id: str, place: Place, env: dict[str, str], **kwargs: Any) -> AgentInfo:
            if id == "codex:temp2":
                entered.set()
                await gate.wait()
            return AgentInfo(id=id, name=id, state="ready")

        monkeypatch.setattr(catalog_mod, "check", blocking_check)
        acct2 = await db.create_agent_account("codex:temp2", "codex", "Temp 2", str(codex_dir))
        catalog.add_account(acct2)
        catalog.recheck("codex:temp2")
        await entered.wait()
        removed = asyncio.create_task(catalog.remove_account("codex:temp2"))
        await asyncio.sleep(0.01)
        gate.set()
        assert await removed is True
        assert "codex:temp2" not in {info.id for info in catalog.infos()}
    finally:
        await catalog.close()
        programs.forget_search_path()


async def test_endpoint_persists_and_guards_missing_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KEYCHAIN_ENV, "memory")
    store = KeychainStore(service="net.oovra.hypergravity.test.accounts")
    secret = "sk-test-never-exposed-12345"
    store.set("endpoint:openrouter", secret)

    db = Database(tmp_path / "test.db")
    await db.init()
    await db.create_agent_endpoint(
        "api:openrouter",
        "OpenRouter",
        "openai",
        "https://openrouter.ai/api/v1",
        "anthropic/claude-sonnet-4",
        ["anthropic/claude-sonnet-4", "openai/gpt-5"],
        "endpoint:openrouter",
    )
    await db.create_agent_endpoint(
        "api:nokey",
        "No Key",
        "anthropic",
        "https://api.anthropic.com/v1",
        "claude-sonnet-4",
        [],
        "endpoint:nokey",
    )

    catalog = AgentCatalog(keychain=store)
    try:
        await catalog.load(db, keychain=store)
        infos = {info.id: info for info in await catalog.settled()}

        openrouter = infos["api:openrouter"]
        assert openrouter.kind == "api"
        assert openrouter.protocol == "openai"
        assert openrouter.base_url == "https://openrouter.ai/api"
        assert openrouter.has_key is True
        assert openrouter.state == "ready"
        assert openrouter.detail is None
        assert [m.id for m in openrouter.models] == ["anthropic/claude-sonnet-4", "openai/gpt-5"]
        assert secret not in openrouter.model_dump_json()

        nokey = infos["api:nokey"]
        assert nokey.has_key is False
        assert nokey.state == "problem"
        assert nokey.detail == words.ENDPOINT_MISSING_KEY

        catalog.recheck("api:openrouter")
        after_recheck = {info.id: info for info in catalog.infos()}["api:openrouter"]
        assert after_recheck.state == "ready"
        assert after_recheck.detail is None

        with pytest.raises(AgentProblem, match=words.ENDPOINT_NOT_READY):
            await catalog.driver("api:openrouter", None, None)  # type: ignore[arg-type]
        with pytest.raises(AgentProblem, match=words.ENDPOINT_MISSING_KEY):
            await catalog.driver("api:nokey", None, None)  # type: ignore[arg-type]
        with pytest.raises(AgentProblem):
            await catalog.sign_in("api:openrouter", "mac")

        assert await catalog.remove_endpoint("api:openrouter") is True
        assert "api:openrouter" not in {info.id for info in catalog.infos()}
    finally:
        store.delete("endpoint:openrouter")
        await catalog.close()


async def test_sign_in_and_driver_races_on_removal_and_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    for binary in ("claude", "codex", "open"):
        put_stand_in(programs_dir / binary)
    (programs_dir / "signed-out-codex").write_text("")

    db = Database(tmp_path / "test.db")
    await db.init()
    dir1 = create_account_dir("codex", "First")
    dir2 = create_account_dir("codex", "Second")
    dir_claude = create_account_dir("claude", "Replacement")
    acct1 = await db.create_agent_account("codex:race", "codex", "First", str(dir1))

    catalog = AgentCatalog()
    try:
        # Removal while sign_in waits on SignIns._lock must not spawn a sign-in process.
        catalog.add_account(acct1)
        await catalog.settled()
        called_go = 0

        async def spy_go(program: str, env: dict[str, str], on: setup_mod.Where, show: Any) -> None:
            nonlocal called_go
            called_go += 1
            show("waiting", "https://auth.openai.com/x")
            await asyncio.sleep(60)

        monkeypatch.setitem(
            setup_mod.WAYS, "codex", setup_mod.Way("OpenAI", ("mac", "phone"), spy_go)
        )
        entered_start = asyncio.Event()
        real_start_for_lock = catalog._sign_ins.start

        async def notify_start(*args: Any, **kwargs: Any) -> asyncio.Task[None] | None:
            entered_start.set()
            return await real_start_for_lock(*args, **kwargs)

        monkeypatch.setattr(catalog._sign_ins, "start", notify_start)
        await catalog._sign_ins._lock.acquire()
        pending_sign_in = asyncio.create_task(catalog.sign_in("codex:race", "mac"))
        await entered_start.wait()
        await asyncio.sleep(0.01)
        catalog._known.pop("codex:race", None)
        catalog._sign_ins._lock.release()
        with pytest.raises(AgentProblem, match=words.AGENT_NOT_AVAILABLE):
            await pending_sign_in
        monkeypatch.setattr(catalog._sign_ins, "start", real_start_for_lock)
        assert called_go == 0
        assert catalog._sign_ins.of("codex:race") is None

        # Replacing with a claude account during search_path() fails cleanly without KeyError.
        catalog.add_account(acct1)
        await catalog.settled()
        gate = asyncio.Event()
        entered = asyncio.Event()
        armed = False
        real_search_path = catalog_mod.search_path
        real_checked = catalog._checked

        async def arm_after_checked(*args: Any, **kwargs: Any) -> Any:
            nonlocal armed
            result = await real_checked(*args, **kwargs)
            armed = True
            return result

        async def gated_search_path() -> str:
            if armed and not entered.is_set():
                entered.set()
                await gate.wait()
            return await real_search_path()

        monkeypatch.setattr(catalog, "_checked", arm_after_checked)
        monkeypatch.setattr(catalog_mod, "search_path", gated_search_path)
        stale_sign_in = asyncio.create_task(catalog.sign_in("codex:race", "mac"))
        await entered.wait()
        claude_acct = await db.create_agent_account("codex:race-c", "claude", "C", str(dir_claude))
        claude_same_id = type(acct1)(
            id="codex:race", kind="claude", label="C", env_dir=claude_acct.env_dir, created_at=acct1.created_at
        )
        catalog.add_account(claude_same_id)
        gate.set()
        with pytest.raises(AgentProblem, match=words.AGENT_NOT_AVAILABLE):
            await stale_sign_in

        # Replacing during begun.wait() must not stop the replacement's sign-in task.
        monkeypatch.setattr(catalog, "_checked", real_checked)
        monkeypatch.setattr(catalog_mod, "search_path", real_search_path)
        catalog.add_account(acct1)
        await catalog.settled()
        begun_gate = asyncio.Event()
        in_go = asyncio.Event()
        replacement_ready = asyncio.Event()
        real_start = catalog._sign_ins.start

        async def slow_go(program: str, env: dict[str, str], on: setup_mod.Where, show: Any) -> None:
            in_go.set()
            await begun_gate.wait()
            show("waiting", "https://auth.openai.com/x")
            await asyncio.sleep(60)

        async def delayed_first_start(*args: Any, **kwargs: Any) -> asyncio.Task[None] | None:
            task = await real_start(*args, **kwargs)
            await replacement_ready.wait()
            return task

        monkeypatch.setitem(
            setup_mod.WAYS, "codex", setup_mod.Way("OpenAI", ("mac", "phone"), slow_go)
        )
        monkeypatch.setattr(catalog._sign_ins, "start", delayed_first_start)
        first_call = asyncio.create_task(catalog.sign_in("codex:race", "mac"))
        await in_go.wait()
        monkeypatch.setattr(catalog._sign_ins, "start", real_start)
        acct2 = type(acct1)(
            id="codex:race", kind="codex", label="Second", env_dir=str(dir2), created_at=acct1.created_at
        )
        catalog.add_account(acct2)
        in_go.clear()
        replacement_start = asyncio.create_task(
            catalog._sign_ins.start(
                "codex:race", str(programs_dir / "codex"), {"CODEX_HOME": str(dir2)}, "mac", way_id="codex"
            )
        )
        await in_go.wait()
        begun_gate.set()
        replacement_task = await replacement_start
        assert replacement_task is not None
        replacement_ready.set()
        with pytest.raises(AgentProblem, match=words.AGENT_NOT_AVAILABLE):
            await first_call
        assert catalog._sign_ins._tasks.get("codex:race") is replacement_task
        assert not replacement_task.cancelled()

        # Replacing a ready entry with a signed-out entry during driver()'s search_path() fails.
        (programs_dir / "signed-out-codex").unlink(missing_ok=True)
        catalog.add_account(acct2)
        await catalog.settled()
        gate = asyncio.Event()
        entered = asyncio.Event()
        armed = False
        monkeypatch.setattr(catalog, "_checked", arm_after_checked)
        monkeypatch.setattr(catalog_mod, "search_path", gated_search_path)
        driver_task = asyncio.create_task(catalog.driver("codex:race", None, None))  # type: ignore[arg-type]
        await entered.wait()
        catalog.add_account(acct1)
        gate.set()
        with pytest.raises(AgentProblem, match=words.AGENT_NOT_AVAILABLE):
            await driver_task
    finally:
        await catalog.close()
        programs.forget_search_path()


async def test_catalog_load_keychain_off_loop_and_bad_ref(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KEYCHAIN_ENV, "memory")
    loop_thread = threading.get_ident()
    created = 0
    seen_threads: list[int] = []
    real_has = KeychainStore.has

    class _SpyStore(KeychainStore):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            nonlocal created
            created += 1
            super().__init__(*args, **kwargs)

        def has(self, account: str) -> bool:
            seen_threads.append(threading.get_ident())
            return real_has(self, account)

    monkeypatch.setattr(catalog_mod, "KeychainStore", _SpyStore)
    monkeypatch.setattr(keychain_mod, "_memory_items", {})
    db = Database(tmp_path / "test.db")
    await db.init()
    await db.create_agent_endpoint(
        "api:bad-empty", "Bad Empty", "openai", "https://api.example.com/v1", "m", [], ""
    )
    await db.create_agent_endpoint(
        "api:bad-null", "Bad Null", "openai", "https://api.example.com/v1", "m", [], "a\0b"
    )
    await db.create_agent_endpoint(
        "api:good", "Good", "openai", "https://api.example.com/v1", "m", [], "endpoint:good"
    )
    _SpyStore().set("endpoint:good", "sk-secret")
    created = 0

    catalog = AgentCatalog()
    try:
        await catalog.load(db)
        infos = {info.id: info for info in catalog.infos()}
        assert created == 1
        assert len(seen_threads) == 3
        assert all(tid != loop_thread for tid in seen_threads)
        assert infos["api:bad-empty"].has_key is False
        assert infos["api:bad-null"].has_key is False
        assert infos["api:good"].has_key is True
    finally:
        await catalog.close()


async def test_catalog_protects_builtins_and_cancels_replaced_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv(KEYCHAIN_ENV, "memory")
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    for binary in ("claude", "codex", "open"):
        put_stand_in(programs_dir / binary)
    (programs_dir / "signed-out-codex").write_text("")

    db = Database(tmp_path / "test.db")
    await db.init()
    dir1 = create_account_dir("codex", "One")
    dir2 = create_account_dir("codex", "Two")
    bad_acct = await db.create_agent_account("claude", "claude", "Bad", str(dir1))
    bad_acp = await db.create_agent_acp("local", "Bad Local", "/bin/sh", [])
    bad_ep = await db.create_agent_endpoint(
        "codex", "Bad Ep", "openai", "https://api.example.com/v1", "m", [], "endpoint:bad"
    )

    catalog = AgentCatalog()
    try:
        with pytest.raises(ValueError):
            catalog.add_account(bad_acct)
        with pytest.raises(ValueError):
            catalog.add_acp(bad_acp)
        with pytest.raises(ValueError):
            catalog.upsert_endpoint(bad_ep, has_key=False)
        await catalog.load(db)
        infos = {info.id: info for info in catalog.infos()}
        assert infos["claude"].kind == "builtin"
        assert infos["codex"].kind == "builtin"
        assert "local" not in infos

        acct1 = await db.create_agent_account("codex:swap", "codex", "One", str(dir1))
        catalog.add_account(acct1)
        await catalog.settled()
        # Mismatched kind cannot overwrite an existing custom entry.
        clash_ep = await db.create_agent_endpoint(
            "codex:swap", "Clash", "openai", "https://api.example.com/v1", "m", [], "endpoint:c"
        )
        with pytest.raises(ValueError):
            catalog.upsert_endpoint(clash_ep, has_key=False)
        assert {info.id: info for info in catalog.infos()}["codex:swap"].kind == "account"

        # Active sign-in survives same-env replacement, drops on env change, and old check cancels.
        started = await catalog.sign_in("codex:swap", "mac")
        assert started.sign_in is not None and started.sign_in.state == "waiting"
        gate = asyncio.Event()
        entered = asyncio.Event()

        async def blocking_check(id: str, place: Place, env: dict[str, str], **kwargs: Any) -> AgentInfo:
            entered.set()
            await gate.wait()
            return AgentInfo(id=id, name=id, state="ready")

        monkeypatch.setattr(catalog_mod, "check", blocking_check)
        catalog.recheck("codex:swap")
        await entered.wait()
        old_check = catalog._known["codex:swap"].check
        assert old_check is not None
        catalog.add_account(acct1)
        await asyncio.sleep(0.01)
        assert old_check.cancelled()
        assert catalog._sign_ins.of("codex:swap") is not None

        acct2 = type(acct1)(
            id="codex:swap", kind="codex", label="Two", env_dir=str(dir2), created_at=acct1.created_at
        )
        catalog.add_account(acct2)
        await asyncio.sleep(0.01)
        assert catalog._sign_ins.of("codex:swap") is None
        gate.set()
    finally:
        await catalog.close()
        programs.forget_search_path()


async def test_check_strips_env_when_account_env_passed_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLAUDECODE", raising=False)
    for var in ACCOUNT_ENV_VARS:
        monkeypatch.setenv(var, f"/host/{var}")
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CODEX_API_KEY", "MCP_TOKEN"):
        monkeypatch.setenv(key, f"host-{key}")
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()

    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / "claude")
    acct_dir = tmp_path / "acct"
    acct_dir.mkdir()
    acct_env = account_env_for("claude", acct_dir)

    # Deliberately omit isolated=True from surroundings().
    info = await check(
        "claude:work",
        Place(str(programs_dir / "claude")),
        surroundings(str(programs_dir)),
        parent_id="claude",
        label="Work",
        kind="account",
        account_env=acct_env,
    )
    assert info.state == "ready"
    notes = [json.loads(line) for line in (programs_dir / "notes.jsonl").read_text().splitlines()]
    envs = [entry["env_items"] for entry in notes if "env_items" in entry]
    assert envs
    for child_env in envs:
        assert child_env["CLAUDE_CONFIG_DIR"] == str(acct_dir)
        for leaked in (
            "CODEX_HOME",
            "XDG_CONFIG_HOME",
            "XDG_DATA_HOME",
            "XDG_STATE_HOME",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "CODEX_API_KEY",
            "MCP_TOKEN",
        ):
            assert leaked not in child_env


async def test_persisted_account_pacing_restore_and_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_dir / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / "claude")

    db = Database(tmp_path / "test.db")
    await db.init()
    dir1 = create_account_dir("claude", "Work")
    dir2 = create_account_dir("claude", "Work 2")
    acct1 = await db.create_agent_account("claude:work", "claude", "Work", str(dir1))

    reset_at = time.time() + 3600
    plans_path = cfg_dir / "pacing" / "plans.json"
    accounts_path = cfg_dir / "pacing" / "accounts.json"
    pacer = Pacer(plans_path)
    pacer.saw("claude:work", [{"name": "5 hours", "used": 1.0, "resets_at": reset_at}], time.time())
    accounts_path.write_text(
        json.dumps({"claude:work": {"plan": "Max", "fingerprint": "fp-a"}}),
        encoding="utf-8",
    )

    # Restart restores saved plan, fingerprint, and usage for unchanged accounts.
    catalog_same = AgentCatalog()
    try:
        await catalog_same.load(db)
        loaded = catalog_same._info("claude:work")
        assert loaded is not None
        assert len(loaded.usage) == 1
        assert loaded.usage[0].used == 1.0
        assert catalog_same._known["claude:work"].saved_plan == "Max"
        assert catalog_same._known["claude:work"].saved_fingerprint == "fp-a"
    finally:
        await catalog_same.close()

    # Switching login across restart triggers pacer.forget even when fresh_usage is empty.
    async def check_account_b(id: str, place: Place, env: dict[str, str], **kwargs: Any) -> AgentInfo:
        info = AgentInfo(
            id=id,
            name="Claude Code" if id.startswith("claude") else id,
            state="ready",
            kind=kwargs.get("kind") or "builtin",
            parent_id=kwargs.get("parent_id"),
            label=kwargs.get("label"),
            plan="Pro" if id == "claude:work" else None,
        )
        if id == "claude:work":
            info._account_fingerprint = "fp-b"
        return info

    monkeypatch.setattr(catalog_mod, "check", check_account_b)
    catalog_switched = AgentCatalog()
    try:
        await catalog_switched.load(db)
        infos = {info.id: info for info in await catalog_switched.settled()}
        assert infos["claude:work"].usage == []
        assert catalog_switched.pacer.readings("claude:work") == []
        assert catalog_switched.pacer.outlook("claude:work", time.time()) is None
        saved = json.loads(accounts_path.read_text(encoding="utf-8"))
        assert saved == {"claude:work": {"plan": "Pro", "fingerprint": "fp-b"}}

        # Removing an account clears pacing state and accounts.json metadata.
        catalog_switched.pacer.saw(
            "claude:work", [{"name": "5 hours", "used": 0.9, "resets_at": reset_at}], time.time()
        )
        assert await catalog_switched.remove_account("claude:work") is True
        assert catalog_switched.pacer.readings("claude:work") == []
        assert not plans_path.exists()
        assert "claude:work" not in catalog_switched._accounts
        assert not accounts_path.exists()

        # Brand-new add_account() does not restore stale saved data.
        Pacer(plans_path).saw(
            "claude:work", [{"name": "5 hours", "used": 0.8, "resets_at": reset_at}], time.time()
        )
        accounts_path.write_text(
            json.dumps({"claude:work": {"plan": "Max", "fingerprint": "fp-stale"}}),
            encoding="utf-8",
        )
        catalog_fresh = AgentCatalog()
        try:
            catalog_fresh.add_account(acct1)
            fresh = catalog_fresh._info("claude:work")
            assert fresh is not None
            assert fresh.usage == []
            assert catalog_fresh._known["claude:work"].saved_plan is None
            assert catalog_fresh._known["claude:work"].saved_fingerprint is None
            # Replacing with a different env_dir clears persisted pacing and account entries.
            acct_other = dataclasses.replace(acct1, env_dir=str(dir2))
            catalog_fresh.add_account(acct_other)
            assert catalog_fresh.pacer.readings("claude:work") == []
            assert not plans_path.exists()
            assert "claude:work" not in catalog_fresh._accounts
            assert not accounts_path.exists()
        finally:
            await catalog_fresh.close()
    finally:
        await catalog_switched.close()
        programs.forget_search_path()


async def test_remove_account_does_not_cancel_replacement_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    for binary in ("codex", "open"):
        put_stand_in(programs_dir / binary)
    (programs_dir / "signed-out-codex").write_text("")

    db = Database(tmp_path / "test.db")
    await db.init()
    dir1 = create_account_dir("codex", "One")
    dir2 = create_account_dir("codex", "Two")
    acct1 = await db.create_agent_account("codex:swap-rem", "codex", "One", str(dir1))
    acct2 = dataclasses.replace(acct1, label="Two", env_dir=str(dir2))

    async def slow_go(program: str, env: dict[str, str], on: setup_mod.Where, show: Any) -> None:
        show("waiting", "https://auth.openai.com/x")
        await asyncio.sleep(60)

    monkeypatch.setitem(
        setup_mod.WAYS, "codex", setup_mod.Way("OpenAI", ("mac", "phone"), slow_go)
    )

    real_check = catalog_mod.check
    entered_check = asyncio.Event()
    release_check = asyncio.Event()
    block_next = False

    async def gated_check(id: str, place: Place, env: dict[str, str], **kwargs: Any) -> AgentInfo:
        nonlocal block_next
        if id == "codex:swap-rem" and block_next:
            block_next = False
            entered_check.set()
            try:
                await release_check.wait()
            except asyncio.CancelledError:
                await release_check.wait()
                raise
        return await real_check(id, place, env, **kwargs)

    monkeypatch.setattr(catalog_mod, "check", gated_check)

    catalog = AgentCatalog()
    try:
        catalog.add_account(acct1)
        await catalog.settled()
        await catalog.sign_in("codex:swap-rem", "mac")
        task1 = catalog._sign_ins.task_of("codex:swap-rem")
        assert task1 is not None

        block_next = True
        catalog.recheck("codex:swap-rem")
        await entered_check.wait()

        remove_task = asyncio.create_task(catalog.remove_account("codex:swap-rem"))
        await asyncio.sleep(0.01)
        assert "codex:swap-rem" not in catalog._known
        assert catalog._sign_ins.of("codex:swap-rem") is None

        catalog.add_account(acct2)
        started2 = await catalog.sign_in("codex:swap-rem", "mac")
        task2 = catalog._sign_ins.task_of("codex:swap-rem")
        assert task2 is not None and task2 is not task1
        assert started2.sign_in is not None and started2.sign_in.state == "waiting"

        release_check.set()
        assert await remove_task is True
        assert catalog._sign_ins.task_of("codex:swap-rem") is task2
        assert not task2.cancelled()
        active = catalog._sign_ins.of("codex:swap-rem")
        assert active is not None and active.state == "waiting"
    finally:
        release_check.set()
        await catalog.close()
        programs.forget_search_path()


async def test_checked_rechecks_when_replaced_during_has_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / "claude")

    db = Database(tmp_path / "test.db")
    await db.init()
    dir1 = create_account_dir("claude", "One")
    dir2 = create_account_dir("claude", "Two")
    acct1 = await db.create_agent_account("claude:swap-chk", "claude", "One", str(dir1))
    acct2 = dataclasses.replace(acct1, label="Two", env_dir=str(dir2))

    real_search_path = catalog_mod.search_path
    real_check = catalog_mod.check
    armed = False
    entered = asyncio.Event()
    gate = asyncio.Event()
    checked_dirs: list[str | None] = []

    async def gated_search_path() -> str:
        if armed and not entered.is_set():
            entered.set()
            await gate.wait()
        return await real_search_path()

    async def spy_check(id: str, place: Place, env: dict[str, str], **kwargs: Any) -> AgentInfo:
        if id == "claude:swap-chk":
            checked_dirs.append(env.get("CLAUDE_CONFIG_DIR"))
        return await real_check(id, place, env, **kwargs)

    monkeypatch.setattr(catalog_mod, "search_path", gated_search_path)
    monkeypatch.setattr(catalog_mod, "check", spy_check)

    catalog = AgentCatalog()
    try:
        catalog.add_account(acct1)
        await catalog.settled()
        checked_dirs.clear()
        armed = True

        fake_turn = SimpleNamespace(ask_for_key=lambda *_: None)
        driver_task = asyncio.create_task(
            catalog.driver("claude:swap-chk", fake_turn, None)  # type: ignore[arg-type]
        )
        await entered.wait()
        catalog.add_account(acct2)
        gate.set()
        driver = await driver_task
        assert isinstance(driver, ClaudeCode)
        assert driver._env["CLAUDE_CONFIG_DIR"] == str(dir2)
        assert checked_dirs == [str(dir2)]
    finally:
        gate.set()
        await catalog.close()
        programs.forget_search_path()


async def test_sign_in_preserves_task_when_label_updated_same_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    for binary in ("codex", "open"):
        put_stand_in(programs_dir / binary)
    (programs_dir / "signed-out-codex").write_text("")

    db = Database(tmp_path / "test.db")
    await db.init()
    dir1 = create_account_dir("codex", "Work")
    acct1 = await db.create_agent_account("codex:relabel", "codex", "Work", str(dir1))
    acct_renamed = dataclasses.replace(acct1, label="Work Renamed")

    async def slow_go(program: str, env: dict[str, str], on: setup_mod.Where, show: Any) -> None:
        show("waiting", "https://auth.openai.com/x", "CODE-1")
        await asyncio.sleep(60)

    monkeypatch.setitem(
        setup_mod.WAYS, "codex", setup_mod.Way("OpenAI", ("mac", "phone"), slow_go)
    )

    catalog = AgentCatalog()
    try:
        catalog.add_account(acct1)
        await catalog.settled()
        await catalog.sign_in("codex:relabel", "phone")
        task1 = catalog._sign_ins.task_of("codex:relabel")
        assert task1 is not None

        real_start = catalog._sign_ins.start
        entered_second = asyncio.Event()
        release_second = asyncio.Event()

        async def paused_start(*args: Any, **kwargs: Any) -> asyncio.Task[None] | None:
            task = await real_start(*args, **kwargs)
            entered_second.set()
            await release_second.wait()
            return task

        monkeypatch.setattr(catalog._sign_ins, "start", paused_start)
        second = asyncio.create_task(catalog.sign_in("codex:relabel", "phone"))
        await entered_second.wait()
        catalog.add_account(acct_renamed)
        release_second.set()
        result = await second
        assert result.label == "Work Renamed"
        assert result.sign_in is not None and result.sign_in.state == "waiting"
        assert catalog._sign_ins.task_of("codex:relabel") is task1
        assert not task1.cancelled()
    finally:
        await catalog.close()
        programs.forget_search_path()


async def test_check_ignores_version_when_optional_version_exits_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/false")
    script = script_program(
        tmp_path / "bogus-ver-acp",
        f"""#!{sys.executable}
import json, sys
if sys.argv[1:] == ["--version"]:
    print("error: unknown flag --version (ACP 1.0.0)")
    sys.exit(2)
for raw in sys.stdin:
    msg = json.loads(raw)
    method = msg.get("method")
    if method == "initialize":
        out = {{"protocolVersion": 1, "agentCapabilities": {{}}}}
    elif method == "session/new":
        out = {{"sessionId": "s1", "configOptions": [{{"id": "model", "currentValue": "m1", "options": [{{"value": "m1", "name": "Model 1"}}]}}]}}
    else:
        out = {{}}
    if "id" in msg:
        sys.stdout.write(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": out}}) + "\\n")
        sys.stdout.flush()
""",
    )
    info = await check(
        "acp:bogus-ver",
        Place(str(script)),
        surroundings(str(tmp_path)),
        kind="acp",
        name="Bogus Ver",
        acp_args=("--stdio",),
        version_optional=True,
    )
    assert info.state == "ready"
    assert info.version is None


async def test_driver_refreshes_limits_for_antigravity_parent_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    put_stand_in(programs_dir / "agy")

    monkeypatch.setitem(
        catalog_mod.ADAPTERS,
        "antigravity",
        dataclasses.replace(catalog_mod.ADAPTERS["antigravity"], account_env="xdg"),
    )

    db = Database(tmp_path / "test.db")
    await db.init()
    agy_dir = create_account_dir("antigravity", "Work")
    acct = await db.create_agent_account("antigravity:work", "antigravity", "Work", str(agy_dir))

    refreshed: list[str] = []
    catalog = AgentCatalog()
    monkeypatch.setattr(catalog, "refresh_limits", lambda id, *, force=False: refreshed.append(id))
    try:
        catalog.add_account(acct)
        await catalog.settled()
        refreshed.clear()  # What the checks asked for.
        fake_turn = SimpleNamespace(ask_for_key=lambda *_: None)
        driver = await catalog.driver("antigravity:work", fake_turn, None)  # type: ignore[arg-type]
        assert isinstance(driver, AcpAgent)
        assert refreshed == ["antigravity:work"]
        await driver.close()
        assert refreshed == ["antigravity:work", "antigravity:work"]
    finally:
        await catalog.close()
        programs.forget_search_path()
