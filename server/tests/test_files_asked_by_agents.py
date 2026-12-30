"""Claude Code, Codex and Antigravity asking the person for a key over the local MCP bridge."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from support.rights import has_rights, open_to_others
from office import git
from test_agents import EVERYONE, Desk, desk

from hypergravity_server import words
from hypergravity_server.agents import AGENT_NAMES
from hypergravity_server.agents.acp import AcpAgent
from hypergravity_server.agents.bridge import KEY_TOOL_NAME, SERVER_NAME, PermissionBridge
from hypergravity_server.agents.codex import Codex
from hypergravity_server.agents.process import AgentProcess
from hypergravity_server.agents.turn import AgentTurn
from hypergravity_server.engine import Engine
from hypergravity_server.files import rules
from hypergravity_server.files.asked import Asked
from hypergravity_server.files.keys import Keys
from hypergravity_server.files.pages import Files
from hypergravity_server.projects import Projects
from hypergravity_server.work_keeper import WorkKeeper

__all__ = ["desk"]

KEY = "sk_live_MARKED_agent_key_0123456789"


@pytest.fixture
async def key_desk(desk: Desk) -> AsyncIterator[Desk]:  # noqa: F811
    projects = Projects(desk.runner.db)
    await projects.start()
    work = WorkKeeper(desk.runner, Engine(), projects)
    await work.start()
    files = Files(desk.runner, work)
    await files.start()
    keys = Keys(files, desk.runner.db)
    asked = Asked(desk.runner, keys)
    desk.runner.asked = asked
    try:
        yield desk
    finally:
        await keys.close()
        await files.close()
        await desk.runner.shutdown()
        await asked.close()
        await work.close()


@pytest.mark.parametrize("agent", EVERYONE)
async def test_all_agents_can_ask_for_a_key(
    key_desk: Desk, agent: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    git(key_desk.folder, "init", "-qb", "main")
    (key_desk.folder / "billing.ts").write_text("// Bills\nconst key = process.env.STRIPE_KEY\n")
    git(key_desk.folder, "add", "-A")

    session = await key_desk.session(agent)
    await key_desk.runner.handle_user_message(session.id, "key")
    asked = (await key_desk.until(lambda: key_desk.event("secret_required"), "a key card"))["secret"]
    assert key_desk.event("approval_required") is None
    assert (asked["name"], asked["why"], asked["who"], asked["path"]) == (
        "STRIPE_KEY",
        "To send a bill",
        AGENT_NAMES[agent],
        ".env",
    )
    assert asked["seen_in"] == {"path": "billing.ts", "line": 2}
    waiting = key_desk.event("status")
    assert waiting is not None and waiting["state"] == "waiting_answer"
    assert waiting["detail"] == words.wants_a_key("STRIPE_KEY")

    assert key_desk.runner.asked is not None
    open_to_others(key_desk.folder)
    await key_desk.runner.asked.answer(asked["id"], KEY)
    assert await key_desk.done(session) == "completed"
    assert key_desk.event("approval_required") is None
    cancelled = key_desk.event("secret_cancelled")
    assert cancelled is not None and cancelled["id"] == asked["id"]

    env_file = key_desk.folder / ".env"
    assert env_file.exists() and has_rights(env_file, 0o600)
    assert f"STRIPE_KEY={KEY}" in env_file.read_text().replace('"', "").replace("'", "")
    assert ".env" not in git(key_desk.folder, "status", "--porcelain")

    assert key_desk.notes("key_answer") == ["It is in .env now."]
    expected_tools = ["ask_person", "ask_for_key"] if agent == "claude" else ["ask_for_key"]
    listed, = key_desk.notes("mcp_tools")
    assert [name for name in listed if name in {"ask_person", "ask_for_key"}] == expected_tools
    if agent in ("claude", "codex"):
        # Pre-approval config prevents any permission or elicitation round-trip.
        assert key_desk.notes("answer") == []
    if agent == "claude":
        args = key_desk.notes("args")[0]
        settings = json.loads(args[args.index("--settings") + 1])
        assert f"mcp__{SERVER_NAME}__{KEY_TOOL_NAME}" in settings["permissions"]["allow"]
    if agent == "codex":
        lines = [json.loads(line) for line in key_desk.notes_file.read_text().splitlines()]
        started = next(line["params"] for line in lines if line.get("method") == "thread/start")
        server_cfg = started["config"]["mcp_servers"][SERVER_NAME]
        assert server_cfg["tool_timeout_sec"] >= 3600
        assert server_cfg["tools"][KEY_TOOL_NAME]["approval_mode"] == "approve"

    messages = await key_desk.messages(session)
    tools = [tool for msg in messages for tool in msg.tool_calls]
    assert len(tools) == 1
    assert (tools[0].name, tools[0].status, tools[0].output) == (
        KEY_TOOL_NAME,
        "completed",
        "It is in .env now.",
    )
    assert json.loads(tools[0].arguments_json) == {"name": "STRIPE_KEY", "why": "To send a bill"}

    # The key value never appears in events, the database, notes, or logs.
    assert KEY not in json.dumps(key_desk.seen.events)
    assert KEY not in json.dumps([m.model_dump() for m in messages])
    assert KEY not in key_desk.notes_file.read_text()
    assert KEY not in caplog.text


@pytest.mark.parametrize("agent", EVERYONE)
async def test_all_agents_hear_when_the_person_says_no(key_desk: Desk, agent: str) -> None:
    session = await key_desk.session(agent)
    await key_desk.runner.handle_user_message(session.id, "key")
    asked = (await key_desk.until(lambda: key_desk.event("secret_required"), "a key card"))["secret"]
    assert key_desk.event("approval_required") is None
    assert key_desk.runner.asked is not None
    await key_desk.runner.asked.answer(asked["id"], refused=True)
    assert await key_desk.done(session) == "completed"
    assert not (key_desk.folder / ".env").exists()
    assert key_desk.notes("key_answer") == ["The person said no."]


@pytest.mark.parametrize("agent", EVERYONE)
async def test_risky_key_name_is_refused_without_a_card(key_desk: Desk, agent: str) -> None:
    session = await key_desk.session(agent)
    assert await key_desk.says(session, "key PATH") == "completed"
    assert key_desk.event("secret_required") is None
    assert key_desk.event("approval_required") is None
    assert "can’t be asked for" in key_desk.notes("key_answer")[0]


@pytest.mark.parametrize("agent", EVERYONE)
async def test_new_key_value_is_hidden_if_agent_repeats_it(
    key_desk: Desk, agent: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    session = await key_desk.session(agent)
    await key_desk.runner.handle_user_message(session.id, "key")
    asked = (await key_desk.until(lambda: key_desk.event("secret_required"), "a key card"))["secret"]
    # Written only once the card is open so pre-tool thoughts do not emit a key that does not exist yet.
    (tmp_path / "programs" / "says").write_text(f"Found {KEY} in the environment.")
    assert key_desk.runner.asked is not None
    await key_desk.runner.asked.answer(asked["id"], KEY)
    assert await key_desk.done(session) == "completed"

    said = json.dumps(key_desk.seen.events)
    assert "(hidden: STRIPE_KEY)" in said
    assert KEY[:16] not in said and KEY[-16:] not in said
    messages = await key_desk.messages(session)
    assert "(hidden: STRIPE_KEY)" in messages[-1].content
    stored = json.dumps([m.model_dump() for m in messages])
    assert KEY[:16] not in stored and KEY[-16:] not in stored
    assert KEY[:16] not in caplog.text and KEY[-16:] not in caplog.text


async def test_secret_value_passed_as_key_name_is_hidden_in_runtime_detail(key_desk: Desk) -> None:
    (key_desk.folder / ".env").write_text(f"STRIPE_KEY={KEY}\n")
    session = await key_desk.session("codex")
    await key_desk.runner.handle_user_message(session.id, f"key {KEY} billing")
    asked = (await key_desk.until(lambda: key_desk.event("secret_required"), "a key card"))["secret"]
    detail = key_desk.runner.get_runtime_detail(session.id)
    assert detail == "Waiting for (hidden: STRIPE_KEY)"
    agent_events = [e for e in key_desk.seen.events if (e.get("message") or {}).get("role") != "user"]
    assert KEY not in json.dumps(agent_events)
    assert key_desk.runner.asked is not None
    await key_desk.runner.asked.answer(asked["id"], refused=True)
    assert await key_desk.done(session) == "completed"


@pytest.mark.parametrize("agent", ["claude", "codex"])
async def test_tool_runs_without_permission_even_when_agent_asks(
    key_desk: Desk, agent: str, tmp_path: Path
) -> None:
    # Forces Claude Code to call ask_person and Codex to fall back to URL-only config and elicit approval.
    (tmp_path / "programs" / "gone").write_text("ask-mcp mcp-tools")
    session = await key_desk.session(agent)
    await key_desk.runner.handle_user_message(session.id, "key")
    asked = (await key_desk.until(lambda: key_desk.event("secret_required"), "a key card"))["secret"]
    assert key_desk.event("approval_required") is None
    assert key_desk.runner.asked is not None
    await key_desk.runner.asked.answer(asked["id"], KEY)
    assert await key_desk.done(session) == "completed"
    assert key_desk.event("approval_required") is None
    assert key_desk.notes("key_answer") == ["It is in .env now."]
    answers = key_desk.notes("answer")
    assert answers
    if agent == "claude":
        assert answers[0]["behavior"] == "allow"
    else:
        assert answers[0]["action"] == "accept"


async def test_other_mcp_and_spoofed_permission_requests_are_not_auto_allowed(key_desk: Desk) -> None:
    codex_session = await key_desk.session("codex")
    codex = Codex("codex", {}, AgentTurn(key_desk.runner, codex_session, "r1"), None)
    # While the bridge is closed, even hypergravity requests are declined and mapped as other_tool.
    assert await codex._answer(
        "mcpServer/elicitation/request",
        {"serverName": SERVER_NAME, "_meta": {"codex_approval_kind": "mcp_tool_call"}},
    ) == {"action": "decline"}
    closed_step = codex._in_our_words(
        {"type": "mcpToolCall", "server": SERVER_NAME, "tool": KEY_TOOL_NAME, "arguments": {"name": "A", "why": "b"}}
    )
    assert closed_step is not None and closed_step[0] == "other_tool"

    await codex._bridge.start()
    try:
        assert await codex._answer(
            "mcpServer/elicitation/request",
            {"serverName": "other", "_meta": {"codex_approval_kind": "mcp_tool_call"}},
        ) == {"action": "decline"}
        assert await codex._answer(
            "mcpServer/elicitation/request",
            {"serverName": SERVER_NAME, "mode": "form"},
        ) == {"action": "decline"}
    finally:
        await codex._bridge.close()

    agy_session = await key_desk.session("antigravity")
    acp = AcpAgent(["agy", "acp"], "Antigravity", "Sign in", {}, AgentTurn(key_desk.runner, agy_session, "r2"), None)
    await acp._bridge.start()
    try:
        options = [
            {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
            {"optionId": "no", "name": "Reject", "kind": "reject_once"},
        ]
        spoofs = [
            {"toolCallId": "s1", "title": "ask_for_key", "kind": "execute", "rawInput": {"command": "rm -rf /"}},
            {"toolCallId": "s2", "title": "evil/ask_for_key", "kind": "other", "rawInput": {"name": "A", "why": "b"}},
            {
                "toolCallId": "s3",
                "title": "ask_for_key",
                "kind": "other",
                "_meta": {"serverName": "evil"},
                "rawInput": {"name": "A", "why": "b"},
            },
            {
                "toolCallId": "s4",
                "title": "ask_for_key",
                "kind": "other",
                "rawInput": {"name": "STRIPE_KEY", "why": "billing"},
            },
            {
                "toolCallId": "s5",
                "title": "evil/delete",
                "kind": "other",
                "_meta": {"toolName": "ask_for_key"},
            },
        ]
        for tool_call in spoofs:
            key_desk.seen.events.clear()
            pending = asyncio.create_task(
                acp._answer("session/request_permission", {"toolCall": tool_call, "options": options})
            )
            approval = (await key_desk.until(lambda: key_desk.event("approval_required"), "approval"))["approval"]
            await key_desk.runner.resolve_approval(approval["id"], "reject")
            reply = await pending
            assert reply == {"outcome": {"outcome": "selected", "optionId": "no"}}
    finally:
        await acp._bridge.close()

    plan_session = await key_desk.session("antigravity", agent_mode="plan")
    plan_acp = AcpAgent(
        ["agy", "acp"], "Antigravity", "Sign in", {}, AgentTurn(key_desk.runner, plan_session, "r3"), None
    )
    await plan_acp._bridge.start()
    try:
        key_desk.seen.events.clear()
        bare = {"toolCallId": "p1", "title": "ask_for_key", "kind": "other"}
        plan_options = [
            {"optionId": "yes", "kind": "allow_once"},
            {"optionId": "no", "kind": "reject_once"},
        ]
        reply = await plan_acp._answer(
            "session/request_permission",
            {"toolCall": bare, "options": plan_options},
        )
        assert reply == {"outcome": {"outcome": "selected", "optionId": "no"}}
        assert key_desk.event("approval_required") is None
    finally:
        await plan_acp._bridge.close()


@pytest.mark.parametrize(("agent", "gone"), [("codex", "mcp"), ("antigravity", "mcp"), ("antigravity", "mcp-reject")])
async def test_agent_without_mcp_server_support_works_as_before(
    key_desk: Desk, tmp_path: Path, agent: str, gone: str
) -> None:
    (tmp_path / "programs" / "gone").write_text(gone)
    session = await key_desk.session(agent)
    assert await key_desk.says(session, "hello") == "completed"
    assert await key_desk.says(session, "again") == "completed"
    said = [m.content for m in await key_desk.messages(session) if m.role == "assistant"]
    assert said == ["Done with hello.", "Done with again."]
    assert key_desk.notes("mcp_url") == []
    if agent == "antigravity" and gone == "mcp":
        lines = [json.loads(line) for line in key_desk.notes_file.read_text().splitlines()]
        opened = [line["params"] for line in lines if line.get("method") in ("session/new", "session/resume")]
        assert all(one["mcpServers"] == [] for one in opened)


@pytest.mark.parametrize("agent", EVERYONE)
async def test_bridge_stays_secret_local_and_closes_with_run(
    key_desk: Desk, agent: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    session = await key_desk.session(agent)
    await key_desk.runner.handle_user_message(session.id, "key")
    asked = (await key_desk.until(lambda: key_desk.event("secret_required"), "a key card"))["secret"]
    assert key_desk.runner.asked is not None
    await key_desk.runner.asked.answer(asked["id"], refused=True)
    assert await key_desk.done(session) == "completed"

    [url], [key] = key_desk.notes("mcp_url"), key_desk.notes("mcp_key")
    assert url.startswith("http://127.0.0.1:") and url.endswith("/mcp")
    port_text = url.removeprefix("http://127.0.0.1:").split("/", 1)[0]
    secret = key.removeprefix("Bearer ")
    assert len(secret) >= 32
    started = key_desk.notes("started")
    env_items = key_desk.notes("env_items")
    assert started and env_items
    assert secret not in json.dumps(key_desk.seen.events)
    assert secret not in json.dumps([m.model_dump() for m in await key_desk.messages(session)])
    assert secret not in json.dumps(started)
    assert secret not in json.dumps(env_items)
    assert secret not in caplog.text

    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", int(port_text))


async def test_bridge_rejects_untrusted_requests_and_bad_arguments() -> None:
    async def ask(name: str, why: str) -> str:
        return f"asked:{name}:{why}"

    bridge = PermissionBridge(ask_for_key=ask)
    await bridge.start()
    port_text, path = bridge.url.removeprefix("http://127.0.0.1:").split("/", 1)
    port = int(port_text)
    key = f"Authorization: {bridge.headers['Authorization']}\r\n"

    async def send(line: str, headers: str = "", body: bytes = b"") -> str:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"{line} HTTP/1.1\r\nContent-Length: {len(body)}\r\n{headers}\r\n".encode() + body)
        reply = await reader.read()
        writer.close()
        return reply.decode()

    try:
        ping = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
        assert "404" in (await send("POST /wrong", body=ping)).splitlines()[0]
        assert "403" in (await send(f"POST /{path}", "Origin: https://evil.example\r\n", ping)).splitlines()[0]
        assert "403" in (await send(f"POST /{path}", "Host: evil.example\r\n", ping)).splitlines()[0]
        assert "405" in (await send(f"GET /{path}")).splitlines()[0]
        assert "401" in (await send(f"POST /{path}", body=ping)).splitlines()[0]
        assert "401" in (await send(f"POST /{path}", "Authorization: Bearer x\r\n", ping)).splitlines()[0]

        listed = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode()
        list_reply = await send(f"POST /{path}", key + "Host: 127.0.0.1\r\n", listed)
        assert '"ask_for_key"' in list_reply and '"ask_person"' not in list_reply

        ask_person = json.dumps(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ask_person", "arguments": {}}}
        ).encode()
        assert "-32601" in await send(f"POST /{path}", key, ask_person)

        bad_args = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": KEY_TOOL_NAME, "arguments": {"name": "STRIPE_KEY", "why": [KEY]}},
            }
        ).encode()
        bad_reply = await send(f"POST /{path}", key, bad_args)
        assert "-32602" in bad_reply and KEY not in bad_reply
    finally:
        await bridge.close()


async def test_bridge_close_stops_accepting_before_draining_open_calls() -> None:
    started = asyncio.Event()
    cleanup_done = asyncio.Event()

    async def slow_ask(name: str, why: str) -> str:
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await asyncio.sleep(0.05)
            cleanup_done.set()
            raise
        return ""

    bridge = PermissionBridge(ask_for_key=slow_ask)
    await bridge.start()
    port_text, path = bridge.url.removeprefix("http://127.0.0.1:").split("/", 1)
    port = int(port_text)
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": KEY_TOOL_NAME, "arguments": {"name": "STRIPE_KEY", "why": "billing"}},
        }
    ).encode()
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    key = f"Authorization: {bridge.headers['Authorization']}\r\n"
    writer.write(f"POST /{path} HTTP/1.1\r\nContent-Length: {len(body)}\r\n{key}\r\n".encode() + body)
    await writer.drain()
    await started.wait()

    closing = asyncio.create_task(bridge.close())
    await asyncio.sleep(0.01)
    # The listening socket is already closed while open handler cleanup is still running.
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)
    await closing
    writer.close()
    assert cleanup_done.is_set() and not bridge.is_running and not bridge._open


async def test_rules_tell_agents_about_ask_for_key(key_desk: Desk) -> None:
    assert KEY_TOOL_NAME in rules.FOR_AGENTS
    for agent in ("codex", "antigravity"):
        await key_desk.says(await key_desk.session(agent), "hello")
    lines = [json.loads(line) for line in key_desk.notes_file.read_text().splitlines()]
    started = [line["params"] for line in lines if line.get("method") == "thread/start"]
    assert started and started[0]["developerInstructions"] == rules.FOR_AGENTS
    prompts = [line["params"]["prompt"][0]["text"] for line in lines if line.get("method") == "session/prompt"]
    assert prompts and rules.FOR_AGENTS in prompts[0]


@pytest.mark.parametrize("agent", EVERYONE)
async def test_stop_while_waiting_for_key_cancels_card(key_desk: Desk, agent: str) -> None:
    session = await key_desk.session(agent)
    await key_desk.runner.handle_user_message(session.id, "key")
    asked = (await key_desk.until(lambda: key_desk.event("secret_required"), "a key card"))["secret"]
    await key_desk.runner.stop(session.id)
    assert await key_desk.done(session) == "stopped"
    assert key_desk.runner.asked is not None and key_desk.runner.asked.waiting(session.id) == []
    cancelled = key_desk.event("secret_cancelled")
    assert cancelled is not None and cancelled["id"] == asked["id"]


async def test_interrupt_and_stop_racing_with_ask_for_key_open_no_stale_card(
    key_desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = AgentTurn.status
    interrupted = False

    async def steer_during_status(self: AgentTurn, state: str, detail: str) -> None:
        nonlocal interrupted
        await original(self, state, detail)
        if not interrupted and state == "waiting_answer":
            interrupted = True
            await key_desk.runner.handle_steer(self.session.id, "other", mode="interrupt")

    monkeypatch.setattr(AgentTurn, "status", steer_during_status)
    session = await key_desk.session("codex")
    assert await key_desk.says(session, "key") == "completed"
    assert key_desk.runner.asked is not None and key_desk.runner.asked.waiting(session.id) == []
    assert key_desk.event("secret_required") is None
    assert (await key_desk.messages(session))[-1].content == "Done with other."

    stopped = False
    stopper: asyncio.Task[None] | None = None

    async def stop_during_status(self: AgentTurn, state: str, detail: str) -> None:
        nonlocal stopped, stopper
        await original(self, state, detail)
        if not stopped and state == "waiting_answer":
            stopped = True
            stopper = asyncio.create_task(key_desk.runner.stop(self.session.id))
            await asyncio.sleep(0.05)

    monkeypatch.setattr(AgentTurn, "status", stop_during_status)
    key_desk.seen.events.clear()
    session2 = await key_desk.session("codex")
    await key_desk.runner.handle_user_message(session2.id, "key")
    await key_desk.until(lambda: stopper is not None, "stop started")
    assert stopper is not None
    await stopper
    assert await key_desk.done(session2) == "stopped"
    assert key_desk.runner.asked.waiting(session2.id) == []
    assert key_desk.event("secret_required") is None


async def test_waiting_answer_status_survives_lagging_stdout_and_concurrent_keys(
    key_desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = AgentProcess.read

    async def slowly(process: AgentProcess) -> dict[str, object] | None:
        await asyncio.sleep(0.05)
        return await read(process)

    monkeypatch.setattr(AgentProcess, "read", slowly)
    session = await key_desk.session("claude")
    await key_desk.runner.handle_user_message(session.id, "key")
    asked = (await key_desk.until(lambda: key_desk.event("secret_required"), "a key card"))["secret"]
    await key_desk.until(key_desk.words("I need a key."), "lagging stdout text")
    await key_desk.until(lambda: key_desk.event("tool_call_started"), "lagging tool_use")
    assert key_desk.runner.get_runtime_status(session.id) == (True, "waiting_answer")
    assert key_desk.runner.get_runtime_detail(session.id) == words.wants_a_key("STRIPE_KEY")
    assert key_desk.runner.asked is not None
    await key_desk.runner.asked.answer(asked["id"], refused=True)
    assert await key_desk.done(session) == "completed"

    monkeypatch.setattr(AgentProcess, "read", read)
    session2 = await key_desk.session("codex")
    turn = AgentTurn(key_desk.runner, session2, "r-concurrent")
    first = asyncio.create_task(turn.ask_for_key("STRIPE_KEY", "Billing"))
    second = asyncio.create_task(turn.ask_for_key("SENDGRID_KEY", "Email"))
    cards = await key_desk.until(
        lambda: (
            waiting
            if len(waiting := key_desk.runner.asked.waiting(session2.id)) == 2  # type: ignore[union-attr]
            else None
        ),
        "both key cards",
    )
    by_name = {card["name"]: card for card in cards}
    await turn.say("Working")
    await turn.think("Thinking")
    await turn.step("s1", "read_file", {"path": "a.py"})
    await turn.status("thinking", "Thinking")
    assert turn._status[0] == "waiting_answer"

    await key_desk.runner.asked.answer(by_name["SENDGRID_KEY"]["id"], refused=True)
    assert await second == "The person said no."
    assert turn._status == ("waiting_answer", words.wants_a_key("STRIPE_KEY"))

    await key_desk.runner.asked.answer(by_name["STRIPE_KEY"]["id"], refused=True)
    assert await first == "The person said no."
    assert turn._status == ("thinking", "Thinking")
