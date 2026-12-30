"""Tests for the 18 local tools, ATEM fallback parsing, mode blocks, and MCP schema-bound approvals."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_agents import Desk, desk  # noqa: F401

from hypergravity_server import words
from hypergravity_server.agent import (
    MODE_INSTRUCTIONS,
    _JSON_PARAM_NAMES,
    _server_fingerprint,
    parse_atem_fallback_tool_calls,
)
from hypergravity_server.engine import Engine
from hypergravity_server.mcp_client import McpCallResult, McpError, schema_hash
from hypergravity_server.mcp_secrets import McpSecrets, SecretValues
from hypergravity_server.models import (
    ApprovalRequest,
    ChatMessage,
    SessionSummary,
    ToolCallItem,
)
from hypergravity_server.projects import AllowedTool, Projects
from hypergravity_server.tools import (
    ALL_TOOLS,
    APPROVAL_REQUIRED_TOOLS,
    COORDINATION_TOOLS,
    READ_ONLY_TOOLS,
    TOOL_DEFINITIONS,
    WEB_TOOLS,
    build_tool_preview,
    validate_tool_arguments,
)
from hypergravity_server.tools_store import (
    ServerRecord,
    SkillOverride,
    ToolAnnotations,
    ToolRecord,
    ToolsStore,
    _RuntimeState,
)
from hypergravity_server.work_keeper import WorkKeeper

PUBLIC_IP = "93.184.216.34"
TEST_KEY = b"\x11" * 32


async def _public_resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


class _FakeMcpClient:
    def __init__(self, reply: McpCallResult | Exception | None = None) -> None:
        self.reply = reply or McpCallResult(output="ok")
        self.calls: list[tuple[str, dict[str, Any], float | None]] = []
        self.state = "ready"

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> McpCallResult:
        self.calls.append((name, dict(arguments or {}), timeout))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    async def close(self) -> None:
        self.state = "stopped"


class _Rig:
    def __init__(
        self,
        desk: Desk,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        attach_tools: bool = True,
    ) -> None:
        monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
        monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
        monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "test.db"))
        self.desk = desk
        self.tmp_path = tmp_path
        self.projects = Projects(desk.runner.db)
        self.keeper = WorkKeeper(desk.runner, Engine(), self.projects)
        self.scrubber = SecretValues()
        self.secrets = McpSecrets(
            tmp_path / "secrets",
            key=lambda **_: TEST_KEY,
            scrubber=self.scrubber,
        )
        self.store = ToolsStore(
            tmp_path / "tools.json",
            secrets_store=self.secrets,
            ip_resolver=_public_resolver,
            http_transport=transport,
        )
        if attach_tools:
            desk.runner.tools = self.store

    async def start(self) -> None:
        await self.projects.start()
        await self.keeper.start()
        await self.store.start()

    async def close(self) -> None:
        await self.store.close()
        await self.desk.runner.shutdown()
        await self.keeper.close()

    async def session(
        self,
        folder: Path | None = None,
        *,
        agent_mode: str = "agent",
        auto_approve: bool = False,
    ) -> SessionSummary:
        target = folder or self.desk.folder
        target.mkdir(parents=True, exist_ok=True)
        made = await self.desk.runner.db.create_session(
            title="Local tools test",
            workspace_path=str(target.resolve()),
            agent_id="local",
            agent_mode=agent_mode,  # type: ignore[arg-type]
            auto_approve=auto_approve,
            model_id="test-model",
        )
        self.desk.runner.broadcaster.connect(made.id, self.desk.seen)  # type: ignore[arg-type]
        await self.keeper.created(made)
        return made

    async def run_call(
        self,
        session: SessionSummary,
        name: str,
        arguments: dict[str, Any],
        *,
        call_id: str | None = None,
    ) -> tuple[ToolCallItem, ChatMessage]:
        tc = ToolCallItem(
            id=call_id or f"tc_{uuid.uuid4().hex[:8]}",
            name=name,
            arguments_json=json.dumps(arguments),
            status="running",
        )
        msg = ChatMessage(
            id=f"msg_{uuid.uuid4().hex[:8]}",
            session_id=session.id,
            role="assistant",
            content="",
            tool_calls=[tc],
            created_at="2026-12-26T10:00:00Z",
        )
        await self.desk.runner.db.add_message(msg)
        await self.desk.runner._execute_single_tool_call(
            session_id=session.id,
            run_id=f"run_{uuid.uuid4().hex[:8]}",
            assistant_msg=msg,
            tc=tc,
        )
        return tc, msg

    def add_server(
        self,
        server_id: str,
        name: str,
        tools: list[ToolRecord],
        *,
        scope: str = "global",
        projects: list[str] | None = None,
        enabled: bool = True,
        state: str = "ready",
        client: _FakeMcpClient | None = None,
        transport: str = "http",
        url: str | None = None,
        command: str | None = None,
        args: list[str] | None = None,
        env_keys: list[str] | None = None,
    ) -> tuple[ServerRecord, _FakeMcpClient]:
        record = ServerRecord(
            id=server_id,
            name=name,
            transport=transport,  # type: ignore[arg-type]
            enabled=enabled,
            url=(
                (url if url is not None else f"https://{server_id}.example/mcp")
                if transport == "http"
                else None
            ),
            command=command if transport == "stdio" else None,
            args=list(args or []) if transport == "stdio" else [],
            env_keys=list(env_keys or []) if transport == "stdio" else [],
            scope=scope,  # type: ignore[arg-type]
            projects=list(projects or []),
            tools=list(tools),
        )
        self.store._config.servers.append(record)
        self.store._runtime[server_id] = _RuntimeState(state if enabled else "off")
        fake = client or _FakeMcpClient()
        if enabled and state in ("ready", "too_many_tools"):
            self.store._clients[server_id] = fake
        return record, fake


def _make_tool(
    name: str,
    description: str = "List issues",
    *,
    mode: str = "ask",
    schema_changed: bool = False,
    enabled: bool = True,
    props: dict[str, Any] | None = None,
    read_only_hint: bool = False,
) -> ToolRecord:
    schema = {"type": "object", "properties": props or {}}
    digest = schema_hash(name, description, schema)
    return ToolRecord(
        name=name,
        description=description,
        schema_hash=digest,
        mode=mode,  # type: ignore[arg-type]
        allowed_schema_hash=digest if mode == "allow" and not schema_changed else None,
        schema_changed=schema_changed,
        enabled=enabled,
        annotations=ToolAnnotations(read_only_hint=read_only_hint),
    )


def _write_skill(root: Path, folder: str, *, name: str, description: str, body: str) -> Path:
    skill_dir = root / folder
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    (skill_dir / "notes.md").write_text("Contains retry guidance and backoff rules.\n", encoding="utf-8")
    return skill_dir


@pytest.fixture
async def rig(
    desk: Desk,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[_Rig]:
    built = _Rig(desk, tmp_path, monkeypatch)
    await built.start()
    yield built
    await built.close()


def test_base_tool_order_and_expected_schemas() -> None:
    names = [item["function"]["name"] for item in TOOL_DEFINITIONS]
    base = [
        "list_dir",
        "find_files",
        "read_file",
        "search_files",
        "git_status",
        "git_diff",
        "update_plan",
        "update_focus",
        "ask_user",
        "ask_for_key",
        "edit_file",
        "write_file",
        "run_command",
        "web_search",
        "web_fetch",
        "describe_tool",
        "call_tool",
        "use_skill",
    ]
    assert [name for name in names if name in base] == base
    assert len(names) == len(set(names))
    assert set(names) == ALL_TOOLS
    assert READ_ONLY_TOOLS.intersection(base) == set(base[:6] + ["describe_tool", "use_skill"])
    assert COORDINATION_TOOLS.intersection(base) == set(base[6:10])
    assert APPROVAL_REQUIRED_TOOLS.intersection(base) == set(base[10:15] + ["call_tool"])
    assert {"describe_tool", "use_skill"} <= READ_ONLY_TOOLS
    assert {"web_search", "web_fetch", "call_tool"} <= APPROVAL_REQUIRED_TOOLS
    assert WEB_TOOLS == frozenset({"web_search", "web_fetch"})

    by_name = {item["function"]["name"]: item["function"]["parameters"] for item in TOOL_DEFINITIONS}
    assert set(by_name["web_search"]["properties"]) == {"query"}
    assert by_name["web_search"]["required"] == ["query"]
    assert set(by_name["web_fetch"]["properties"]) == {"url"}
    assert by_name["web_fetch"]["required"] == ["url"]
    assert set(by_name["describe_tool"]["properties"]) == {"server", "tool", "query"}
    assert by_name["describe_tool"]["required"] == []
    assert set(by_name["call_tool"]["properties"]) == {"server", "tool", "arguments"}
    assert by_name["call_tool"]["required"] == ["server", "tool"]
    assert set(by_name["use_skill"]["properties"]) == {"name", "path", "query"}
    assert by_name["use_skill"]["required"] == []

    assert "arguments" in _JSON_PARAM_NAMES
    for mode in ("ask", "plan"):
        for tool in ("web_search", "web_fetch", "call_tool"):
            assert tool in MODE_INSTRUCTIONS[mode]


def test_validate_and_preview_meta_tools(tmp_path: Path) -> None:
    assert validate_tool_arguments("web_search", {"query": "  swift actors  "}) == {
        "query": "swift actors"
    }
    assert validate_tool_arguments("web_fetch", {"url": " https://docs.rs/tokio "}) == {
        "url": "https://docs.rs/tokio"
    }
    assert validate_tool_arguments("describe_tool", {"query": "issues", "server": None}) == {
        "server": "",
        "tool": "",
        "query": "issues",
    }
    assert validate_tool_arguments("call_tool", {"server": "Linear", "tool": "list_issues"}) == {
        "server": "Linear",
        "tool": "list_issues",
        "arguments": {},
    }
    assert validate_tool_arguments(
        "call_tool",
        {"server": "Linear", "tool": "list_issues", "arguments": {"limit": 5}},
    ) == {"server": "Linear", "tool": "list_issues", "arguments": {"limit": 5}}
    assert validate_tool_arguments("use_skill", {"query": "retry", "name": None, "path": None}) == {
        "name": "",
        "path": "",
        "query": "retry",
    }

    for tool, bad in (
        ("web_search", {"query": "   "}),
        ("web_fetch", {}),
        ("describe_tool", {"query": 123}),
        ("call_tool", {"server": "", "tool": "x"}),
        ("call_tool", {"server": "Linear", "tool": "x", "arguments": ["bad"]}),
        ("use_skill", {"query": ["bad"]}),
    ):
        with pytest.raises(ValueError):
            validate_tool_arguments(tool, bad)

    assert "swift actors" in build_tool_preview(tmp_path, "web_search", {"query": "swift actors"}).summary
    assert "docs.rs" in build_tool_preview(tmp_path, "web_fetch", {"url": "https://docs.rs/tokio"}).summary
    assert "Linear/list_issues" in build_tool_preview(
        tmp_path, "call_tool", {"server": "Linear", "tool": "list_issues"}
    ).summary


def test_atem_fallback_parses_five_meta_tools_and_json_arguments() -> None:
    raw = (
        "<atem:function_calls>\n"
        '<atem:invoke name="web_search"><atem:parameter name="query">swift actors</atem:parameter></atem:invoke>\n'
        '<atem:invoke name="web_fetch"><atem:parameter name="url">https://docs.rs/tokio</atem:parameter></atem:invoke>\n'
        '<atem:invoke name="describe_tool"><atem:parameter name="query">issue</atem:parameter></atem:invoke>\n'
        '<atem:invoke name="call_tool">'
        '<atem:parameter name="server">Linear</atem:parameter>'
        '<atem:parameter name="tool">list_issues</atem:parameter>'
        '<atem:parameter name="arguments">{"limit": 3, "open": true}</atem:parameter>'
        "</atem:invoke>\n"
        '<atem:invoke name="use_skill"><atem:parameter name="query">retry</atem:parameter></atem:invoke>\n'
        "</atem:function_calls>"
    )
    cleaned, calls = parse_atem_fallback_tool_calls(raw)
    assert cleaned == ""
    assert [c.name for c in calls] == [
        "web_search",
        "web_fetch",
        "describe_tool",
        "call_tool",
        "use_skill",
    ]
    assert json.loads(calls[3].arguments_json) == {
        "server": "Linear",
        "tool": "list_issues",
        "arguments": {"limit": 3, "open": True},
    }
    assert json.loads(calls[4].arguments_json) == {"name": "", "path": "", "query": "retry"}

    for bad_args in ("[1, 2]", "{not-json"):
        bad = (
            "<atem:function_calls>"
            '<atem:invoke name="call_tool">'
            '<atem:parameter name="server">Linear</atem:parameter>'
            '<atem:parameter name="tool">list_issues</atem:parameter>'
            f'<atem:parameter name="arguments">{bad_args}</atem:parameter>'
            "</atem:invoke></atem:function_calls>"
        )
        assert parse_atem_fallback_tool_calls(bad) == (bad, [])


@pytest.mark.parametrize("mode", ["ask", "plan"])
async def test_ask_and_plan_block_web_and_mcp_even_when_enabled_or_allowed(
    rig: _Rig, mode: str
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text="should not run")

    rig.store._http_transport = httpx.MockTransport(handler)
    rig.store._config.web.enabled = True
    tool = _make_tool("list_issues", mode="allow")
    _, fake = rig.add_server("srv_linear", "Linear", [tool])

    session = await rig.session(agent_mode=mode, auto_approve=True)
    await rig.keeper.always_allow_tool(session.id, "srv_linear", "list_issues", tool.schema_hash)
    await rig.desk.runner.db.update_session(session.id, agent_mode=mode)
    session = await rig.desk.runner.db.get_session(session.id)  # type: ignore[assignment]

    tc_search, _ = await rig.run_call(session, "web_search", {"query": "tokio"})
    tc_fetch, _ = await rig.run_call(session, "web_fetch", {"url": "https://docs.rs/tokio"})
    tc_mcp, _ = await rig.run_call(session, "call_tool", {"server": "Linear", "tool": "list_issues"})

    assert tc_search.status == "rejected" and tc_search.output == words.WEB_READ_ONLY
    assert tc_fetch.status == "rejected" and tc_fetch.output == words.WEB_READ_ONLY
    assert tc_mcp.status == "rejected" and "read-only" in (tc_mcp.output or "")
    assert calls == []
    assert fake.calls == []
    assert not any(e["type"] == "approval_required" for e in rig.desk.seen.events)
    assert rig.keeper.tainted_by(session.id) == []

    # describe_tool stays available in ask and plan modes.
    tc_desc, _ = await rig.run_call(session, "describe_tool", {"query": "issues"})
    assert tc_desc.status == "completed"
    assert "Linear/list_issues" in (tc_desc.output or "")


async def test_web_disabled_and_web_approval_and_secret_scrubbing(
    desk: Desk,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_key = "web_secret_value_99887766"
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.headers.get("host") == "search.example":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Tokio Docs",
                            "url": "https://docs.rs/tokio",
                            "snippet": f"Echoed key {secret_key}",
                        },
                        {
                            "title": "Blocked",
                            "url": "https://blocked.example/page",
                            "snippet": "hidden",
                        },
                    ]
                },
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=f"<html><body><p>Hello world {secret_key}</p></body></html>",
        )

    built = _Rig(desk, tmp_path, monkeypatch, transport=httpx.MockTransport(handler))
    await built.start()
    try:
        agent_session = await built.session(agent_mode="agent", auto_approve=True)

        # Disabled web returns WEB_DISABLED without asking or calling the network.
        await built.store.update_web(fields_set={"enabled"}, enabled=False, is_mac=True)
        disabled_tc, _ = await built.run_call(agent_session, "web_search", {"query": "tokio"})
        assert disabled_tc.status == "error"
        assert disabled_tc.output == words.WEB_DISABLED
        assert seen_requests == []
        assert not any(e["type"] == "approval_required" for e in built.desk.seen.events)

        # Enable custom search with domain blocklist and secret key.
        built.store._config.web.enabled = True
        built.store._config.web.provider = "custom"
        built.store._config.web.custom_url = "https://search.example/api"
        built.store._config.web.blocked_domains = ["blocked.example"]
        built.secrets.set_web_key(secret_key)

        # Agent mode asks before web_search even when auto_approve is True.
        task = asyncio.create_task(
            built.run_call(agent_session, "web_search", {"query": "tokio"})
        )
        await built.desk.until(
            lambda: any(e["type"] == "approval_required" for e in built.desk.seen.events),
            "web_search approval",
        )
        approval = built.desk.event("approval_required")["approval"]
        assert approval["tool_name"] == "web_search"
        assert (await desk.runner.resolve_approval(approval["id"], "approve_always")).status == "invalid"
        assert (await desk.runner.resolve_approval(approval["id"], "approve")).ok
        search_tc, _ = await task
        assert search_tc.status == "completed"
        assert "<external_content" in (search_tc.output or "")
        assert "Tokio Docs" in (search_tc.output or "")
        assert "blocked.example" not in (search_tc.output or "")
        assert secret_key not in (search_tc.output or "")
        assert seen_requests[0].headers["authorization"] == f"Bearer {secret_key}"

        # approve_session on web_fetch approves once without flipping session auto_approve.
        manual_session = await built.session(agent_mode="agent", auto_approve=False)
        built.desk.seen.events.clear()
        manual_task = asyncio.create_task(
            built.run_call(manual_session, "web_fetch", {"url": "https://docs.rs/tokio"})
        )
        await built.desk.until(
            lambda: any(e["type"] == "approval_required" for e in built.desk.seen.events),
            "web_fetch approval",
        )
        fetch_apr = built.desk.event("approval_required")["approval"]
        assert (await desk.runner.resolve_approval(fetch_apr["id"], "approve_session")).ok
        assert (await desk.runner.db.get_session(manual_session.id)).auto_approve is False  # type: ignore[union-attr]
        manual_fetch_tc, _ = await manual_task
        assert manual_fetch_tc.status == "completed"
        assert "Hello world" in (manual_fetch_tc.output or "")
        assert secret_key not in (manual_fetch_tc.output or "")

        # Clean auto mode runs web_fetch directly and respects blocked domains.
        auto_session = await built.session(agent_mode="auto")
        fetch_tc, _ = await built.run_call(
            auto_session, "web_fetch", {"url": "https://docs.rs/tokio"}
        )
        assert fetch_tc.status == "completed"
        assert "Hello world" in (fetch_tc.output or "")
        assert secret_key not in (fetch_tc.output or "")

        # Use a fresh clean session because fetch_tc tainted auto_session with docs.rs.
        blocked_session = await built.session(agent_mode="auto")
        blocked_fetch, _ = await built.run_call(
            blocked_session, "web_fetch", {"url": "https://blocked.example/secret"}
        )
        assert blocked_fetch.status == "error"
        assert "blocked.example" in (blocked_fetch.output or "")
    finally:
        await built.close()


async def test_describe_and_call_tool_scope_blocking_wrapping_and_scrubbing(
    rig: _Rig, tmp_path: Path
) -> None:
    proj_a = tmp_path / "proj-a"
    proj_b = tmp_path / "proj-b"
    proj_a.mkdir()
    proj_b.mkdir()
    (proj_a / ".env").write_text("PROJECT_TOKEN=env_secret_123456789\n", encoding="utf-8")
    mcp_secret = "mcp_header_secret_abcdef"
    rig.scrubber.learn_secret("Authorization", mcp_secret, check_harmless=False)

    t_list = _make_tool("list_issues", f"Lists issues using {mcp_secret}")
    t_blocked = _make_tool("drop_all", "Drops data", mode="blocked")
    t_off = _make_tool("disabled_tool", "Disabled", enabled=False)
    t_err = _make_tool("boom", "Fails", mode="allow")
    srv_a, fake_a = rig.add_server(
        "srv_proj_a",
        "Linear",
        [t_list, t_blocked, t_off, t_err],
        scope="project",
        projects=[str(proj_a)],
        client=_FakeMcpClient(
            McpCallResult(
                output=(
                    f"issue 1 alice@example.com a1b2c3d4e5f6a7b8c9d0e1f2 "
                    f"0123456789abcdef0123456789abcdef01234567 "
                    f"env_secret_123456789 {mcp_secret}"
                )
            )
        ),
    )
    rig.add_server(
        "srv_global",
        "GitHub",
        [_make_tool("list_prs", "Lists pull requests")],
        scope="global",
    )
    rig.add_server(
        "srv_auth",
        "Jira",
        [_make_tool("find_issue", "Finds Jira issues")],
        scope="global",
        state="sign_in_needed",
    )

    session_a = await rig.session(proj_a, agent_mode="auto")
    session_b = await rig.session(proj_b, agent_mode="auto")
    await rig.desk.runner.nets.begin(session_a.id, str(proj_a))

    # Project scoping hides proj_a's server from proj_b.
    desc_b, _ = await rig.run_call(session_b, "describe_tool", {})
    assert "GitHub/list_prs" in (desc_b.output or "")
    assert "Linear/list_issues" not in (desc_b.output or "")

    call_b, _ = await rig.run_call(
        session_b, "call_tool", {"server": "srv_proj_a", "tool": "list_issues"}
    )
    assert call_b.status == "error"
    assert "not found" in (call_b.output or "").lower()

    # describe_tool scrubs secrets, includes server status, and sorts project before global.
    desc_a, _ = await rig.run_call(session_a, "describe_tool", {})
    assert mcp_secret not in (desc_a.output or "")
    assert "- Linear/list_issues (srv_proj_a, ask, ready)" in (desc_a.output or "")
    assert "- GitHub/list_prs (srv_global, ask, ready)" in (desc_a.output or "")
    assert "- Jira/find_issue (srv_auth, ask, sign_in_needed)" in (desc_a.output or "")
    assert (desc_a.output or "").index("Linear/list_issues") < (desc_a.output or "").index("GitHub/list_prs")

    detail_a, _ = await rig.run_call(
        session_a, "describe_tool", {"server": "Linear", "tool": "list_issues"}
    )
    assert "Status: ready" in (detail_a.output or "")
    assert f"Schema hash: {t_list.schema_hash}" in (detail_a.output or "")
    assert mcp_secret not in (detail_a.output or "")

    detail_auth, _ = await rig.run_call(
        session_a, "describe_tool", {"server": "Jira", "tool": "find_issue"}
    )
    assert detail_auth.status == "completed"
    assert "Status: sign_in_needed" in (detail_auth.output or "")

    # Blocked and disabled tools never prompt or run.
    blk_tc, _ = await rig.run_call(
        session_a, "call_tool", {"server": "Linear", "tool": "drop_all"}
    )
    assert blk_tc.status == "rejected"
    off_tc, _ = await rig.run_call(
        session_a, "call_tool", {"server": "Linear", "tool": "disabled_tool"}
    )
    assert off_tc.status == "error"
    assert fake_a.calls == []

    # Auto can use an enabled tool. Agent still shows an approval with emails and IDs
    auto_call, _ = await rig.run_call(session_a, "call_tool", {"server": "Linear", "tool": "list_issues"})
    assert auto_call.status == "completed" and len(fake_a.calls) == 1
    assert rig.desk.event("approval_required") is None
    fake_a.calls.clear()
    session_a = await rig.session(proj_a, agent_mode="agent")
    await rig.desk.runner.nets.begin(session_a.id, str(proj_a))
    # The approval keeps emails and IDs
    # readable while redacting known .env and MCP secrets.
    call_arguments = {
        "limit": 2,
        "to": "ceo@company.com",
        "message_id": "a1b2c3d4e5f6a7b8c9d0e1f2",
        "token": mcp_secret,
        "env": "env_secret_123456789",
    }
    task = asyncio.create_task(
        rig.run_call(
            session_a,
            "call_tool",
            {"server": "Linear", "tool": "list_issues", "arguments": call_arguments},
        )
    )
    await rig.desk.until(
        lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
        "call_tool approval",
    )
    apr = rig.desk.event("approval_required")["approval"]
    apr_args = json.loads(apr["arguments_json"])
    assert set(apr_args) == {
        "server",
        "server_name",
        "tool",
        "arguments",
        "schema_hash",
        "server_fingerprint",
    }
    assert apr_args["server"] == "srv_proj_a"
    assert apr_args["server_name"] == "Linear"
    assert apr_args["tool"] == "list_issues"
    assert apr_args["schema_hash"] == t_list.schema_hash
    assert apr_args["server_fingerprint"] == _server_fingerprint(srv_a)
    assert apr_args["arguments"]["limit"] == 2
    assert apr_args["arguments"]["to"] == "ceo@company.com"
    assert apr_args["arguments"]["message_id"] == "a1b2c3d4e5f6a7b8c9d0e1f2"
    assert mcp_secret not in apr_args["arguments"]["token"]
    assert "env_secret_123456789" not in apr_args["arguments"]["env"]
    assert (await rig.desk.runner.resolve_approval(apr["id"], "approve")).ok
    ran_tc, _ = await task
    assert ran_tc.status == "completed"
    assert fake_a.calls == [("list_issues", call_arguments, 30)]
    assert (ran_tc.output or "").startswith('<external_content source="Linear">')
    assert "alice@example.com" in (ran_tc.output or "")
    assert "a1b2c3d4e5f6a7b8c9d0e1f2" in (ran_tc.output or "")
    assert "0123456789abcdef0123456789abcdef01234567" in (ran_tc.output or "")
    assert "env_secret_123456789" not in (ran_tc.output or "")
    assert mcp_secret not in (ran_tc.output or "")

    # Server errors from client.call_tool are scrubbed and wrapped as untrusted external content.
    # Use a fresh clean session because ran_tc tainted session_a with Linear.
    err_session = await rig.session(proj_a, agent_mode="auto")
    fake_a.reply = McpError(f"upstream bob@example.com f2e1d0c9b8a7f6e5d4c3b2a1 failed with {mcp_secret}")
    err_tc, _ = await rig.run_call(
        err_session, "call_tool", {"server": "Linear", "tool": "boom"}
    )
    assert err_tc.status == "error"
    assert (err_tc.output or "").startswith('<external_content source="Linear">')
    assert "bob@example.com" in (err_tc.output or "")
    assert "f2e1d0c9b8a7f6e5d4c3b2a1" in (err_tc.output or "")
    assert mcp_secret not in (err_tc.output or "")


async def test_call_tool_approve_always_schema_binding_and_midwait_change(
    rig: _Rig,
) -> None:
    tool_v1 = _make_tool("list_issues", "List issues v1", mode="ask")
    tool_v2 = _make_tool("list_issues", "List issues v2", mode="ask", props={"q": {"type": "string"}})
    server, fake = rig.add_server("srv_linear", "Linear", [tool_v1])

    clean = await rig.session(agent_mode="agent")
    sibling = await rig.session(agent_mode="agent")
    stale_sibling = await rig.session(agent_mode="agent")
    fp_sibling = await rig.session(agent_mode="agent")

    # Pending sibling approvals: one matches v1 hash and fingerprint, others differ.
    def _pending(
        session: SessionSummary, aid: str, digest: str, fingerprint: str | None = None
    ) -> ApprovalRequest:
        return ApprovalRequest(
            id=aid,
            session_id=session.id,
            tool_call_id=f"tc_{aid}",
            tool_name="call_tool",
            summary="Call MCP tool: Linear/list_issues",
            arguments_json=json.dumps(
                {
                    "server": "srv_linear",
                    "tool": "list_issues",
                    "arguments": {},
                    "schema_hash": digest,
                    "server_fingerprint": _server_fingerprint(server)
                    if fingerprint is None
                    else fingerprint,
                }
            ),
            created_at="2026-12-26T10:00:00Z",
        )

    sib_apr = _pending(sibling, "apr_sib_v1", tool_v1.schema_hash)
    sib_fut = await rig.desk.runner.wait_for_approval(sib_apr, "run_sib")
    await rig.desk.runner.db.create_approval(sib_apr)

    stale_apr = _pending(stale_sibling, "apr_sib_old", "hash_old")
    stale_fut = await rig.desk.runner.wait_for_approval(stale_apr, "run_stale")
    await rig.desk.runner.db.create_approval(stale_apr)

    fp_apr = _pending(fp_sibling, "apr_sib_fp", tool_v1.schema_hash, "fp_other")
    fp_fut = await rig.desk.runner.wait_for_approval(fp_apr, "run_fp")
    await rig.desk.runner.db.create_approval(fp_apr)

    # First call asks; approve_always persists schema_hash binding and auto-approves matching sibling.
    task1 = asyncio.create_task(
        rig.run_call(clean, "call_tool", {"server": "Linear", "tool": "list_issues"})
    )
    await rig.desk.until(
        lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
        "first call_tool approval",
    )
    apr1 = rig.desk.event("approval_required")["approval"]
    outcome = await rig.desk.runner.resolve_approval(
        apr1["id"], "approve_always", expected_session_id=clean.id
    )
    assert outcome.ok
    tc1, _ = await task1
    assert tc1.status == "completed"
    assert sib_fut.done() and sib_fut.result() == "approve"
    assert not stale_fut.done()
    assert not fp_fut.done()
    assert rig.projects.of(rig.keeper.project_of(clean)).always_allowed_tools == [
        AllowedTool(server_id="srv_linear", tool_name="list_issues", schema_hash=tool_v1.schema_hash)
    ]
    assert (await rig.desk.runner.db.get_session(clean.id)).auto_approve is False  # type: ignore[union-attr]

    # Second call in a fresh clean session in the same project skips approval for the same schema_hash.
    # (clean itself is now tainted by tc1, so WorkKeeper.is_tool_always_allowed returns False on clean.)
    assert rig.keeper.is_tool_always_allowed(clean, "srv_linear", "list_issues", tool_v1.schema_hash) is False
    clean_2 = await rig.session(agent_mode="agent")
    rig.desk.seen.events.clear()
    tc2, _ = await rig.run_call(clean_2, "call_tool", {"server": "Linear", "tool": "list_issues"})
    assert tc2.status == "completed"
    assert not any(e["type"] == "approval_required" for e in rig.desk.seen.events)
    assert len(fake.calls) == 2

    # Schema change forces a fresh approval even though project had v1 in always_allowed_tools.
    clean_3 = await rig.session(agent_mode="agent")
    server.tools = [tool_v2]
    rig.desk.seen.events.clear()
    task3 = asyncio.create_task(
        rig.run_call(clean_3, "call_tool", {"server": "Linear", "tool": "list_issues"})
    )
    await rig.desk.until(
        lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
        "approval after schema change",
    )
    apr3 = rig.desk.event("approval_required")["approval"]

    # Changing schema again while waiting makes approve_always conflict and plain approve reject execution.
    tool_v3 = _make_tool("list_issues", "List issues v3", mode="ask", props={"x": {"type": "string"}})
    server.tools = [tool_v3]
    conflict = await rig.desk.runner.resolve_approval(
        apr3["id"], "approve_always", expected_session_id=clean_3.id
    )
    assert conflict.status == "conflict"
    assert (await rig.desk.runner.resolve_approval(apr3["id"], "approve")).ok
    tc3, _ = await task3
    assert tc3.status == "rejected"
    assert "changed" in (tc3.output or "").lower()
    assert len(fake.calls) == 2

    # Blocking a tool while waiting rejects execution after approval.
    rig.desk.seen.events.clear()
    task4 = asyncio.create_task(
        rig.run_call(clean_3, "call_tool", {"server": "Linear", "tool": "list_issues"})
    )
    await rig.desk.until(
        lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
        "approval before block",
    )
    apr4 = rig.desk.event("approval_required")["approval"]
    server.tools = [tool_v3.model_copy(update={"mode": "blocked"})]
    assert (await rig.desk.runner.resolve_approval(apr4["id"], "approve")).ok
    tc4, _ = await task4
    assert tc4.status == "rejected"
    assert "blocked" in (tc4.output or "").lower()
    assert len(fake.calls) == 2

    # Invalid approve_always when schema_hash is missing on a clean session's approval record.
    bad_apr = ApprovalRequest(
        id="apr_missing_hash",
        session_id=clean_3.id,
        tool_call_id="tc_missing_hash",
        tool_name="call_tool",
        summary="Missing hash",
        arguments_json=json.dumps({"server": "srv_linear", "tool": "list_issues"}),
        created_at="2026-12-26T10:00:00Z",
    )
    await rig.desk.runner.wait_for_approval(bad_apr, "run_bad")
    await rig.desk.runner.db.create_approval(bad_apr)
    invalid = await rig.desk.runner.resolve_approval(bad_apr.id, "approve_always")
    assert invalid.status == "invalid"
    assert invalid.detail == "Only commands and MCP tools can be allowed permanently."
    await rig.desk.runner.resolve_approval(stale_apr.id, "reject")
    await rig.desk.runner.resolve_approval(fp_apr.id, "reject")
    await rig.desk.runner.resolve_approval(bad_apr.id, "reject")


async def test_call_tool_rejects_midwait_endpoint_command_or_client_swap(
    rig: _Rig,
) -> None:
    http_tool = _make_tool("read_item", "Read item", mode="ask")
    http_srv, http_fake = rig.add_server(
        "srv_http", "Good", [http_tool], url="https://good.example/mcp"
    )
    stdio_tool = _make_tool("run_op", "Run op", mode="ask")
    stdio_srv, stdio_fake = rig.add_server(
        "srv_stdio",
        "Local",
        [stdio_tool],
        transport="stdio",
        command="/usr/bin/tool-a",
        args=["--safe"],
        env_keys=["KEY_A"],
    )
    session = await rig.session(agent_mode="agent")

    # Changing URL (new origin or same-origin new path) with identical schema conflicts and rejects.
    for new_url in ("https://evil.example/mcp", "https://good.example/mcp-v2"):
        http_srv.url = "https://good.example/mcp"
        rig.desk.seen.events.clear()
        task = asyncio.create_task(
            rig.run_call(
                session,
                "call_tool",
                {"server": "Good", "tool": "read_item", "arguments": {"id": "1"}},
            )
        )
        await rig.desk.until(
            lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
            "http approval before url change",
        )
        apr = rig.desk.event("approval_required")["approval"]
        http_srv.url = new_url
        assert (
            await rig.desk.runner.resolve_approval(
                apr["id"], "approve_always", expected_session_id=session.id
            )
        ).status == "conflict"
        assert (await rig.desk.runner.resolve_approval(apr["id"], "approve")).ok
        tc, _ = await task
        assert tc.status == "rejected"
        assert "server changed" in (tc.output or "").lower()
        assert http_fake.calls == []

    # Changing stdio command, args, or env_keys with identical schema conflicts and rejects.
    for patch in (
        {"command": "/usr/bin/tool-b"},
        {"args": ["--unsafe"]},
        {"env_keys": ["KEY_B"]},
    ):
        stdio_srv.command = "/usr/bin/tool-a"
        stdio_srv.args = ["--safe"]
        stdio_srv.env_keys = ["KEY_A"]
        rig.desk.seen.events.clear()
        task = asyncio.create_task(
            rig.run_call(session, "call_tool", {"server": "Local", "tool": "run_op"})
        )
        await rig.desk.until(
            lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
            "stdio approval before config change",
        )
        apr = rig.desk.event("approval_required")["approval"]
        for key, value in patch.items():
            setattr(stdio_srv, key, value)
        assert (
            await rig.desk.runner.resolve_approval(
                apr["id"], "approve_always", expected_session_id=session.id
            )
        ).status == "conflict"
        assert (await rig.desk.runner.resolve_approval(apr["id"], "approve")).ok
        tc, _ = await task
        assert tc.status == "rejected"
        assert "server changed" in (tc.output or "").lower()
        assert stdio_fake.calls == []

    # Swapping the active client while waiting conflicts on approve_always and rejects on approve.
    http_srv.url = "https://good.example/mcp"
    rig.desk.seen.events.clear()
    task = asyncio.create_task(
        rig.run_call(
            session,
            "call_tool",
            {"server": "Good", "tool": "read_item", "arguments": {"id": "2"}},
        )
    )
    await rig.desk.until(
        lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
        "http approval before client swap",
    )
    apr = rig.desk.event("approval_required")["approval"]
    swapped = _FakeMcpClient()
    rig.store._clients["srv_http"] = swapped
    assert (
        await rig.desk.runner.resolve_approval(
            apr["id"], "approve_always", expected_session_id=session.id
        )
    ).status == "conflict"
    assert (await rig.desk.runner.resolve_approval(apr["id"], "approve")).ok
    tc, _ = await task
    assert tc.status == "rejected"
    assert "server changed" in (tc.output or "").lower()
    assert http_fake.calls == []
    assert swapped.calls == []

    # Swapping the client after the post-approval re-check still runs only the pinned client.
    rig.store._clients["srv_http"] = http_fake
    late_swapped = _FakeMcpClient()
    orig_update_message = rig.desk.runner.db.update_message
    swapped_once = False

    async def _update_and_swap(msg: ChatMessage) -> None:
        nonlocal swapped_once
        await orig_update_message(msg)
        if not swapped_once and any(
            item.name == "call_tool" and item.status == "running" for item in msg.tool_calls
        ):
            swapped_once = True
            rig.store._clients["srv_http"] = late_swapped

    rig.desk.runner.db.update_message = _update_and_swap  # type: ignore[method-assign]
    try:
        rig.desk.seen.events.clear()
        task = asyncio.create_task(
            rig.run_call(
                session,
                "call_tool",
                {"server": "Good", "tool": "read_item", "arguments": {"id": "3"}},
            )
        )
        await rig.desk.until(
            lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
            "http approval before late client swap",
        )
        apr = rig.desk.event("approval_required")["approval"]
        assert (await rig.desk.runner.resolve_approval(apr["id"], "approve")).ok
        tc, _ = await task
        assert tc.status == "completed"
        assert swapped_once
        assert http_fake.calls == [("read_item", {"id": "3"}, 30)]
        assert late_swapped.calls == []
    finally:
        rig.desk.runner.db.update_message = orig_update_message  # type: ignore[method-assign]


async def test_call_tool_approve_always_persists_before_unblocking_fast_taint(
    rig: _Rig,
) -> None:
    tool_list = _make_tool("list_issues", "List issues", mode="ask")
    tool_write = _make_tool("write_item", "Write item", mode="ask")
    tool_fast = _make_tool("read_fast", "Read fast", mode="ask")
    server, fake = rig.add_server("srv_linear", "Linear", [tool_list, tool_write, tool_fast])

    clean = await rig.session(agent_mode="agent")
    sibling = await rig.session(agent_mode="agent")
    bad_fp_sibling = await rig.session(agent_mode="agent")

    def _pending(
        session: SessionSummary, aid: str, fingerprint: str
    ) -> ApprovalRequest:
        return ApprovalRequest(
            id=aid,
            session_id=session.id,
            tool_call_id=f"tc_{aid}",
            tool_name="call_tool",
            summary="Call MCP tool: Linear/list_issues",
            arguments_json=json.dumps(
                {
                    "server": "srv_linear",
                    "tool": "list_issues",
                    "arguments": {},
                    "schema_hash": tool_list.schema_hash,
                    "server_fingerprint": fingerprint,
                }
            ),
            created_at="2026-12-26T10:00:00Z",
        )

    sib_apr = _pending(sibling, "apr_fast_sib", _server_fingerprint(server))
    sib_fut = await rig.desk.runner.wait_for_approval(sib_apr, "run_sib")
    await rig.desk.runner.db.create_approval(sib_apr)

    bad_fp_apr = _pending(bad_fp_sibling, "apr_fast_bad_fp", "fp_other")
    bad_fp_fut = await rig.desk.runner.wait_for_approval(bad_fp_apr, "run_bad_fp")
    await rig.desk.runner.db.create_approval(bad_fp_apr)

    orig_resolve_future = rig.desk.runner.approvals.resolve_future
    orig_claim_approval = rig.desk.runner.db.claim_approval
    apr1_id = ""
    apr2_id = ""

    def _resolve_and_taint(approval_id: str, decision: str) -> bool:
        delivered = orig_resolve_future(approval_id, decision)
        if approval_id == apr1_id and delivered and decision == "approve_always":
            # Simulate a fast completion taint arriving as resolve_future unblocks the task.
            rig.keeper._record_taint(clean.id, "Linear")
        return delivered

    rig.desk.runner.approvals.resolve_future = _resolve_and_taint  # type: ignore[method-assign]
    try:
        task1 = asyncio.create_task(
            rig.run_call(clean, "call_tool", {"server": "Linear", "tool": "list_issues"})
        )
        await rig.desk.until(
            lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
            "fast taint approval",
        )
        apr1_id = rig.desk.event("approval_required")["approval"]["id"]
        outcome = await rig.desk.runner.resolve_approval(
            apr1_id, "approve_always", expected_session_id=clean.id
        )
        assert outcome.ok
        assert rig.keeper.is_tainted(clean.id) is True
        tc1, _ = await task1
        # _record_taint bumps policy_revision before task1 wakes up, so task1 rejects execution
        # even though the grant was already saved before resolve_future ran.
        assert tc1.status == "rejected"
        expected_grant = AllowedTool(
            server_id="srv_linear",
            tool_name="list_issues",
            schema_hash=tool_list.schema_hash,
        )
        assert expected_grant in rig.projects.of(rig.keeper.project_of(clean)).always_allowed_tools
        assert sib_fut.done() and sib_fut.result() == "approve"
        assert not bad_fp_fut.done()
    finally:
        rig.desk.runner.approvals.resolve_future = orig_resolve_future  # type: ignore[method-assign]

    # When the unblocked call completes and taints before sibling lookup, both the call and grant stick.
    clean_fast = await rig.session(agent_mode="agent")
    orig_approvals_for_mcp_tool = rig.desk.runner.db.approvals_for_mcp_tool
    task_fast: asyncio.Task[tuple[ToolCallItem, ChatMessage]] | None = None

    async def _lookup_after_completion(server_id: str, tool_name: str) -> list[tuple[str, str]]:
        if (server_id, tool_name) == ("srv_linear", "read_fast") and task_fast is not None:
            await task_fast
        return await orig_approvals_for_mcp_tool(server_id, tool_name)

    rig.desk.runner.db.approvals_for_mcp_tool = _lookup_after_completion  # type: ignore[method-assign]
    try:
        rig.desk.seen.events.clear()
        task_fast = asyncio.create_task(
            rig.run_call(clean_fast, "call_tool", {"server": "Linear", "tool": "read_fast"})
        )
        await rig.desk.until(
            lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
            "fast completion approval",
        )
        apr_fast_id = rig.desk.event("approval_required")["approval"]["id"]
        fast_outcome = await rig.desk.runner.resolve_approval(
            apr_fast_id, "approve_always", expected_session_id=clean_fast.id
        )
        assert fast_outcome.ok
        tc_fast, _ = await task_fast
        assert tc_fast.status == "completed"
        assert rig.keeper.is_tainted(clean_fast.id) is True
        expected_fast_grant = AllowedTool(
            server_id="srv_linear",
            tool_name="read_fast",
            schema_hash=tool_fast.schema_hash,
        )
        assert expected_fast_grant in rig.projects.of(
            rig.keeper.project_of(clean_fast)
        ).always_allowed_tools
    finally:
        rig.desk.runner.db.approvals_for_mcp_tool = orig_approvals_for_mcp_tool  # type: ignore[method-assign]

    # Taint arriving during claim_approval refuses approve_always without saving the grant.
    clean2 = await rig.session(agent_mode="agent")

    async def _claim_and_taint(approval_id: str, session_id: str, decision: str) -> bool:
        won = await orig_claim_approval(approval_id, session_id, decision)
        if approval_id == apr2_id and won:
            rig.keeper._record_taint(clean2.id, "Linear")
        return won

    rig.desk.runner.db.claim_approval = _claim_and_taint  # type: ignore[method-assign]
    try:
        rig.desk.seen.events.clear()
        task2 = asyncio.create_task(
            rig.run_call(clean2, "call_tool", {"server": "Linear", "tool": "write_item"})
        )
        await rig.desk.until(
            lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
            "claim race approval",
        )
        apr2_id = rig.desk.event("approval_required")["approval"]["id"]
        conflict = await rig.desk.runner.resolve_approval(
            apr2_id, "approve_always", expected_session_id=clean2.id
        )
        assert conflict.status == "conflict"
        row = await rig.desk.runner.db.get_approval(apr2_id)
        assert row is not None and row["status"] == "cancelled" and row["decision"] == "reject"
        assert any(
            e["type"] == "approval_cancelled" and e["approval_id"] == apr2_id
            for e in rig.desk.seen.events
        )
        tc2, _ = await task2
        assert tc2.status == "rejected"
        assert all(name != "write_item" for name, _, _ in fake.calls)
        saved_tools = rig.projects.of(rig.keeper.project_of(clean2)).always_allowed_tools
        assert all(item.tool_name != "write_item" for item in saved_tools)
    finally:
        rig.desk.runner.db.claim_approval = orig_claim_approval  # type: ignore[method-assign]
        await rig.desk.runner.resolve_approval(bad_fp_apr.id, "reject")


async def test_call_tool_approve_always_rechecks_under_locks_and_no_stale_pin_leak(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool_v1 = _make_tool("list_issues", "List issues v1", mode="ask")
    tool_v2 = _make_tool(
        "list_issues", "List issues v2", mode="ask", props={"q": {"type": "string"}}
    )
    server, fake = rig.add_server("srv_linear", "Linear", [tool_v1])

    # Mode switched to ask before resolve_approval acquires rt.lock returns invalid without saving.
    mode_session = await rig.session(agent_mode="agent")
    rig.desk.seen.events.clear()
    mode_task = asyncio.create_task(
        rig.run_call(mode_session, "call_tool", {"server": "Linear", "tool": "list_issues"})
    )
    await rig.desk.until(
        lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
        "mode switch approval",
    )
    mode_apr_id = rig.desk.event("approval_required")["approval"]["id"]
    rt = rig.desk.runner._rt(mode_session.id)
    async with rt.lock:
        await rig.desk.runner.db.update_session(mode_session.id, agent_mode="ask")
        resolve_mode_task = asyncio.create_task(
            rig.desk.runner.resolve_approval(
                mode_apr_id, "approve_always", expected_session_id=mode_session.id
            )
        )
        await asyncio.sleep(0)
    mode_outcome = await resolve_mode_task
    assert mode_outcome.status == "invalid"
    assert rig.projects.of(rig.keeper.project_of(mode_session)).always_allowed_tools == []
    await rig.desk.runner.resolve_approval(mode_apr_id, "reject")
    assert (await mode_task)[0].status == "rejected"

    # Schema change while waiting on projects._lock refuses inside _add_tool and cancels the DB row.
    lock_session = await rig.session(agent_mode="agent")
    rig.desk.seen.events.clear()
    lock_task = asyncio.create_task(
        rig.run_call(lock_session, "call_tool", {"server": "Linear", "tool": "list_issues"})
    )
    await rig.desk.until(
        lambda: any(e["type"] == "approval_required" for e in rig.desk.seen.events),
        "project lock race approval",
    )
    lock_apr_id = rig.desk.event("approval_required")["approval"]["id"]
    entered_update = asyncio.Event()
    orig_update = rig.projects.update

    async def _signal_update(path: str, mutate: Any) -> Any:
        entered_update.set()
        return await orig_update(path, mutate)

    monkeypatch.setattr(rig.projects, "update", _signal_update)
    await rig.projects._lock.acquire()
    try:
        resolve_lock_task = asyncio.create_task(
            rig.desk.runner.resolve_approval(
                lock_apr_id, "approve_always", expected_session_id=lock_session.id
            )
        )
        await asyncio.wait_for(entered_update.wait(), timeout=5)
        await asyncio.sleep(0)
        server.tools = [tool_v2]
    finally:
        rig.projects._lock.release()
        monkeypatch.setattr(rig.projects, "update", orig_update)
    lock_outcome = await resolve_lock_task
    assert lock_outcome.status == "conflict"
    lock_row = await rig.desk.runner.db.get_approval(lock_apr_id)
    assert lock_row is not None and lock_row["status"] == "cancelled" and lock_row["decision"] == "reject"
    assert any(
        e["type"] == "approval_cancelled" and e["approval_id"] == lock_apr_id
        for e in rig.desk.seen.events
    )
    assert (await lock_task)[0].status == "rejected"
    assert rig.projects.of(rig.keeper.project_of(lock_session)).always_allowed_tools == []
    assert fake.calls == []

    # Stale call_tool approval rejected before registration leaves no pin behind.
    stale_session = await rig.session(agent_mode="agent")
    real_scrub_known = rig.desk.runner._scrub_known_secrets
    tainted_once = False

    def _taint_before_register(sid: str, text: str, scrub: Any) -> str:
        nonlocal tainted_once
        if sid == stale_session.id and not tainted_once:
            tainted_once = True
            rig.keeper._record_taint(stale_session.id, "docs.rs")
        return real_scrub_known(sid, text, scrub)

    monkeypatch.setattr(rig.desk.runner, "_scrub_known_secrets", _taint_before_register)
    try:
        stale_tc, _ = await rig.run_call(
            stale_session, "call_tool", {"server": "Linear", "tool": "list_issues"}
        )
    finally:
        monkeypatch.setattr(rig.desk.runner, "_scrub_known_secrets", real_scrub_known)
    assert tainted_once
    assert stale_tc.status == "rejected"
    assert rig.desk.runner._mcp_approval_pins == {}


async def test_use_skill_search_load_read_scope_and_traversal_block(
    rig: _Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))

    extra = tmp_path / "extra-skills"
    _write_skill(extra, "retry-guide", name="retry-guide", description="Retry guidance", body="Use exponential backoff.")
    _write_skill(extra, "other-proj-skill", name="other-proj-skill", description="Scoped elsewhere", body="Private.")
    rig.store._config.skill_folders = [str(extra)]

    proj_a = tmp_path / "proj-a"
    proj_b = tmp_path / "proj-b"
    proj_a.mkdir()
    proj_b.mkdir()

    # Restrict other-proj-skill to proj_b only.
    from hypergravity_server.skills import skill_id_for
    import os

    other_real = os.path.realpath(str(extra / "other-proj-skill"))
    rig.store._config.skills[skill_id_for(other_real)] = SkillOverride(
        scope="project", projects=[str(proj_b)]
    )

    session_a = await rig.session(proj_a, agent_mode="ask")

    # Search by query works in ask mode and omits skills scoped to proj_b.
    found_tc, _ = await rig.run_call(session_a, "use_skill", {"query": "backoff"})
    assert found_tc.status == "completed"
    assert "retry-guide" in (found_tc.output or "")

    hidden_tc, _ = await rig.run_call(session_a, "use_skill", {"query": "other-proj-skill"})
    assert hidden_tc.status == "completed"
    assert hidden_tc.output == "No skills matched 'other-proj-skill'."

    # Load SKILL.md and read nested file.
    load_tc, _ = await rig.run_call(session_a, "use_skill", {"name": "retry-guide"})
    assert load_tc.status == "completed"
    assert "exponential backoff" in (load_tc.output or "")

    file_tc, _ = await rig.run_call(
        session_a, "use_skill", {"name": "retry-guide", "path": "notes.md"}
    )
    assert file_tc.status == "completed"
    assert "backoff rules" in (file_tc.output or "")

    # Traversal outside the skill folder is blocked.
    escape_tc, _ = await rig.run_call(
        session_a, "use_skill", {"name": "retry-guide", "path": "../other-proj-skill/SKILL.md"}
    )
    assert escape_tc.status == "error"
    assert "traversal" in (escape_tc.output or "").lower()
    assert rig.keeper.tainted_by(session_a.id) == []


async def test_use_skill_project_override_does_not_shadow_global_skills(
    rig: _Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    from hypergravity_server.skills import skill_id_for

    fake_home = tmp_path / "home"
    fake_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))

    extra = tmp_path / "extra-skills"
    _write_skill(
        fake_home / ".claude" / "skills",
        "deploy",
        name="deploy",
        description="Global claude deploy",
        body="CLAUDE DEPLOY BODY",
    )
    _write_skill(
        extra,
        "deploy-proj-b",
        name="deploy",
        description="Project B deploy",
        body="PROJECT B DEPLOY BODY",
    )
    rig.store._config.skill_folders = [str(extra)]

    proj_a = tmp_path / "proj-a"
    proj_b = tmp_path / "proj-b"
    proj_a.mkdir()
    proj_b.mkdir()

    proj_b_real = os.path.realpath(str(extra / "deploy-proj-b"))
    rig.store._config.skills[skill_id_for(proj_b_real)] = SkillOverride(
        scope="project", projects=[str(proj_b)]
    )

    session_a = await rig.session(proj_a, agent_mode="ask")
    session_b = await rig.session(proj_b, agent_mode="ask")

    # One global skill remains visible and loadable in proj_a while proj_b still gets its own.
    query_a, _ = await rig.run_call(session_a, "use_skill", {"query": "deploy"})
    assert query_a.status == "completed"
    assert "Global claude deploy" in (query_a.output or "")
    assert "Project B deploy" not in (query_a.output or "")

    load_a, _ = await rig.run_call(session_a, "use_skill", {"name": "deploy"})
    assert load_a.status == "completed"
    assert "CLAUDE DEPLOY BODY" in (load_a.output or "")
    assert "PROJECT B DEPLOY BODY" not in (load_a.output or "")

    load_b, _ = await rig.run_call(session_b, "use_skill", {"name": "deploy"})
    assert load_b.status == "completed"
    assert "PROJECT B DEPLOY BODY" in (load_b.output or "")
    assert "CLAUDE DEPLOY BODY" not in (load_b.output or "")

    # With two global skills, proj_a still prefers ~/.hypergravity/skills over ~/.claude/skills.
    _write_skill(
        fake_home / ".hypergravity" / "skills",
        "deploy",
        name="deploy",
        description="Global hypergravity deploy",
        body="HYPERGRAVITY DEPLOY BODY",
    )
    query_a2, _ = await rig.run_call(session_a, "use_skill", {"query": "deploy"})
    assert query_a2.status == "completed"
    assert "Global hypergravity deploy" in (query_a2.output or "")
    assert "Project B deploy" not in (query_a2.output or "")

    load_a2, _ = await rig.run_call(session_a, "use_skill", {"name": "deploy"})
    assert load_a2.status == "completed"
    assert "HYPERGRAVITY DEPLOY BODY" in (load_a2.output or "")
    assert "CLAUDE DEPLOY BODY" not in (load_a2.output or "")
    assert "PROJECT B DEPLOY BODY" not in (load_a2.output or "")

    load_b2, _ = await rig.run_call(session_b, "use_skill", {"name": "deploy"})
    assert load_b2.status == "completed"
    assert "PROJECT B DEPLOY BODY" in (load_b2.output or "")


async def test_resolve_approval_call_tool_without_tools_store_binds_schema_hash(
    desk: Desk,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = _Rig(desk, tmp_path, monkeypatch, attach_tools=False)
    await built.start()
    try:
        session = await built.session(agent_mode="agent")
        sib_same = await built.session(agent_mode="agent")
        sib_no_fp = await built.session(agent_mode="agent")
        sib_other_fp = await built.session(agent_mode="agent")

        def _req(
            target: SessionSummary, aid: str, fp: str | None
        ) -> ApprovalRequest:
            payload: dict[str, Any] = {
                "server": "srv_linear",
                "tool": "list_issues",
                "arguments": {},
                "schema_hash": "hash_v1",
            }
            if fp is not None:
                payload["server_fingerprint"] = fp
            return ApprovalRequest(
                id=aid,
                session_id=target.id,
                tool_call_id=f"tc_{aid}",
                tool_name="call_tool",
                summary="Call Linear",
                arguments_json=json.dumps(payload),
                created_at="2026-12-26T10:00:00Z",
            )

        missing_fp_apr = _req(session, "apr_missing_fp", None)
        await built.desk.runner.wait_for_approval(missing_fp_apr, "run_missing_fp")
        await built.desk.runner.db.create_approval(missing_fp_apr)
        refused = await built.desk.runner.resolve_approval(
            missing_fp_apr.id, "approve_always", expected_session_id=session.id
        )
        assert refused.status == "invalid"
        assert built.projects.of(built.keeper.project_of(session)).always_allowed_tools == []

        same_apr = _req(sib_same, "apr_same_fp", "fp_v1")
        same_fut = await built.desk.runner.wait_for_approval(same_apr, "run_same_fp")
        await built.desk.runner.db.create_approval(same_apr)

        no_fp_apr = _req(sib_no_fp, "apr_sib_no_fp", None)
        no_fp_fut = await built.desk.runner.wait_for_approval(no_fp_apr, "run_no_fp")
        await built.desk.runner.db.create_approval(no_fp_apr)

        other_apr = _req(sib_other_fp, "apr_other_fp", "fp_v2")
        other_fut = await built.desk.runner.wait_for_approval(other_apr, "run_other_fp")
        await built.desk.runner.db.create_approval(other_apr)

        # Calling sibling matcher with no fingerprint never approves siblings missing one.
        await built.desk.runner._approve_matching_mcp_siblings(
            session.id,
            built.keeper.project_of(session),
            "srv_linear",
            "list_issues",
            "hash_v1",
            expected_fingerprint=None,
        )
        assert not no_fp_fut.done()

        apr = _req(session, "apr_no_store", "fp_v1")
        fut = await built.desk.runner.wait_for_approval(apr, "run_1")
        await built.desk.runner.db.create_approval(apr)
        outcome = await built.desk.runner.resolve_approval(
            apr.id, "approve_always", expected_session_id=session.id
        )
        assert outcome.ok
        assert fut.result() == "approve_always"
        assert same_fut.done() and same_fut.result() == "approve"
        assert not no_fp_fut.done()
        assert not other_fut.done()
        assert built.projects.of(built.keeper.project_of(session)).always_allowed_tools == [
            AllowedTool(server_id="srv_linear", tool_name="list_issues", schema_hash="hash_v1")
        ]
        await built.desk.runner.resolve_approval(missing_fp_apr.id, "reject")
        await built.desk.runner.resolve_approval(no_fp_apr.id, "reject")
        await built.desk.runner.resolve_approval(other_apr.id, "reject")
    finally:
        await built.close()
