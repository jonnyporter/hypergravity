"""Taint tracking, always_allowed_tools, read-only web blocking, and tool/taint words."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_agents import Desk, desk  # noqa: F401

from hypergravity_server import words
from hypergravity_server.agent import _APPROVAL_INVALIDATED
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.engine import Engine
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import ApprovalRequest, LastRun, SessionSummary, ToolCallItem, WorkAsks
from hypergravity_server.projects import AllowedTool, Project, Projects
from hypergravity_server.work import MAX_TAINT_SOURCES, Now, WorkRecord, clean_taint_source, work_of
from hypergravity_server.work_details import doing, stake_of
from hypergravity_server.work_keeper import _ONLY_LOOKS, WorkKeeper
from hypergravity_server.work_steps import StepRefused, StepRequest, WorkSteps


async def _default_model(agent: str) -> str:
    return "default"


class Rig:
    """Desk with a WorkKeeper and WorkSteps without requiring the Swift engine binary."""

    def __init__(self, desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
        self.desk = desk
        self.projects = Projects(desk.runner.db)
        self.keeper = WorkKeeper(desk.runner, Engine(), self.projects)
        self.steps = WorkSteps(desk.runner, self.keeper, _default_model)

    async def start(self) -> None:
        await self.projects.start()
        await self.keeper.start()

    async def session(self, folder: Path | None = None, *, init_record: bool = True, **more: Any) -> SessionSummary:
        target = folder or self.desk.folder
        target.mkdir(parents=True, exist_ok=True)
        settings = {"agent_id": "claude", "agent_mode": "agent", "model_id": "default", **more}
        made = await self.desk.runner.db.create_session(
            title="Work item", workspace_path=str(target.resolve()), **settings
        )
        self.desk.runner.broadcaster.connect(made.id, self.desk.seen)  # type: ignore[arg-type]
        if init_record:
            await self.keeper.created(made)
        return made

    async def ask(
        self,
        session: SessionSummary,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        command: str | None = None,
        sandboxed: bool | None = None,
        approval_id: str | None = None,
        via_hear: bool = False,
    ) -> tuple[ApprovalRequest, asyncio.Future[str]]:
        aid = approval_id or f"apr_{tool_name}_{uuid.uuid4().hex[:8]}"
        approval = ApprovalRequest(
            id=aid,
            session_id=session.id,
            tool_call_id=f"tc_{aid}",
            tool_name=tool_name,
            summary=tool_name,
            arguments_json=json.dumps(arguments),
            command=command,
            sandboxed=sandboxed,
            created_at="2026-12-26T10:00:00Z",
        )
        fut = await self.desk.runner.wait_for_approval(approval, f"run_{aid}")
        await self.desk.runner.db.create_approval(approval)
        if via_hear:
            await self.desk.runner.broadcaster.broadcast(
                session.id,
                {"type": "approval_required", "approval": approval.model_dump()},
            )
        else:
            await self.keeper._note_approval(session.id, approval)
        return approval, fut

    async def work(self, session: SessionSummary) -> Any:
        current = await self.desk.runner.db.get_session(session.id)
        assert current is not None
        return self.keeper.work_for(self.desk.runner.with_status(current))

    async def close(self) -> None:
        await self.steps.close()
        await self.desk.runner.shutdown()
        await self.keeper.close()


@pytest.fixture
async def rig(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Rig]:  # noqa: F811
    built = Rig(desk, monkeypatch)
    await built.start()
    yield built
    await built.close()


def _session_summary(**more: Any) -> SessionSummary:
    run = LastRun(outcome="completed", ended_at="2026-12-26T10:00:00Z")
    return SessionSummary(
        id="s1",
        title="Check taint",
        workspace_path="/work/harbor",
        agent_mode="agent",
        model_id="default",
        created_at="2026-12-26T09:00:00Z",
        updated_at="2026-12-26T10:00:00Z",
        message_count=2,
        last_run=run,
        **more,
    )


def _approval(tool: str, arguments: dict[str, Any], **more: Any) -> ApprovalRequest:
    return ApprovalRequest(
        id="a1",
        session_id="s1",
        tool_call_id="t1",
        tool_name=tool,
        summary="",
        arguments_json=json.dumps(arguments),
        created_at="",
        **more,
    )


def test_old_records_and_projects_default_cleanly() -> None:
    record = WorkRecord.model_validate_json('{"folder": "/work/harbor"}')
    assert record.tainted_by == []
    project = Project.model_validate_json('{"always_allowed": ["npm test"]}')
    assert project.always_allowed_tools == []


def test_work_of_exposes_outside_read_and_hides_always_allow_when_tainted() -> None:
    noisy = ["  docs.rs  ", "docs.rs", "", "   ", *(f"host{i}.example" for i in range(15))]
    record = WorkRecord(tainted_by=noisy)
    assert len(record.tainted_by) == MAX_TAINT_SOURCES
    assert record.tainted_by[0] == "docs.rs"
    assert len(set(record.tainted_by)) == MAX_TAINT_SOURCES
    asks = WorkAsks(kind="approval", id="a1")
    work = work_of(_session_summary(has_pending_approval=True), record, Now(asks=asks, asks_line="x", may_always=True))
    assert work.outside_read == record.tainted_by
    assert [step.do for step in work.also] == ["refuse"]

    # Blank-only or capped blank/duplicate entries never create an invisible taint or drop real sources.
    assert WorkRecord(tainted_by=["   ", "\t\n"]).tainted_by == []
    assert WorkRecord(tainted_by=["   "] * 12 + ["docs.rs"]).tainted_by == ["docs.rs"]
    clean_work = work_of(
        _session_summary(has_pending_approval=True),
        WorkRecord(tainted_by=["   "]),
        Now(asks=asks, asks_line="x", may_always=True),
    )
    assert clean_work.outside_read == []
    assert [step.do for step in clean_work.also] == ["refuse", "always_allow"]


def test_clean_taint_source_exposes_bidi_and_strips_whitespace() -> None:
    assert clean_taint_source("  docs.rs\n\t ") == "docs.rs"
    assert clean_taint_source("   \n  ") == ""
    assert "\\u202e" in clean_taint_source("docs\u202ers.com")


def test_only_looks_includes_describe_and_use_skill_and_web_but_not_call_tool() -> None:
    assert {"describe_tool", "use_skill", "web_fetch", "web_search"} <= _ONLY_LOOKS
    assert "call_tool" not in _ONLY_LOOKS


def test_stake_of_and_step_cover_mcp_skills_taint_and_hidden_chars(tmp_path: Path) -> None:
    call = _approval("call_tool", {"server": "Linear", "tool": "list_issues", "arguments": {}})
    assert stake_of(call, str(tmp_path)) == words.wants_to_run_tool("list_issues", "Linear")
    assert stake_of(_approval("describe_tool", {"tool": "list_issues"}), str(tmp_path)) == words.wants_to_check_tool("list_issues")
    assert stake_of(_approval("use_skill", {"name": "swift-checks"}), str(tmp_path)) == words.wants_to_load_skill("swift-checks")

    # Invisible format characters in MCP/skill arguments are escaped visibly.
    hidden_call = stake_of(_approval("call_tool", {"server": "Lin\u200bear", "tool": "delete_\u200ball"}), str(tmp_path))
    assert "\\u200b" in hidden_call and "\u200b" not in hidden_call
    hidden_desc = stake_of(_approval("describe_tool", {"query": "a\u2060b"}), str(tmp_path))
    assert "\\u2060" in hidden_desc and "\u2060" not in hidden_desc
    hidden_skill = stake_of(_approval("use_skill", {"name": "swift\u200bchecks"}), str(tmp_path))
    assert "\\u200b" in hidden_skill and "\u200b" not in hidden_skill

    cmd = _approval("run_command", {"command": "npm test"}, command="npm test")
    assert stake_of(cmd, str(tmp_path), tainted_by=["docs.rs"]) == words.after_reading("docs.rs", words.wants_to_run("npm test"))
    assert stake_of(
        _approval("run_command", {"command": "git push"}, command="git push"),
        str(tmp_path),
        tainted_by=["docs.rs"],
    ) == words.after_reading("docs.rs", words.PUSHES)
    assert stake_of(
        _approval("web_fetch", {"url": "https://docs.rs/tokio"}),
        str(tmp_path),
        tainted_by=["example.com"],
    ) == words.after_reading("example.com", words.wants_to_open("docs.rs/tokio"))

    long_host = "very-long-subdomain.example-documentation-service.example"
    long_line = stake_of(cmd, str(tmp_path), tainted_by=[long_host])
    assert len(long_line) <= 60
    assert long_line.startswith(f"After reading {long_host[:30]}")

    assert doing("running_tool", "", ToolCallItem(id="1", name="describe_tool", arguments_json='{"tool": "list_issues"}'), None) == words.checks_tool("list_issues")
    assert doing("running_tool", "", ToolCallItem(id="2", name="call_tool", arguments_json='{"server": "Linear", "tool": "list_issues"}'), None) == words.uses_on("list_issues", "Linear")
    assert doing("running_tool", "", ToolCallItem(id="3", name="use_skill", arguments_json='{"name": "swift-checks"}'), None) == words.loads_skill("swift-checks")


async def test_taint_invalidates_pending_approvals_persists_and_resets(rig: Rig) -> None:
    session = await rig.session()
    command = "pytest -q"
    approval, fut = await rig.ask(session, "run_command", {"command": command}, command=command, sandboxed=True)

    question_asked = WorkAsks(kind="question", id="q_keep")
    rig.keeper.live(session.id).asking[question_asked.id] = (question_asked, "Continue?", False)

    before = await rig.work(session)
    assert before.outside_read == []
    assert before.asks is not None and before.asks.id == approval.id
    assert before.asks.at_stake is False
    assert [step.do for step in before.also] == ["refuse", "always_allow"]

    assert await rig.keeper.taint(session.id, "docs.rs") is True
    assert fut.done() and fut.result() == _APPROVAL_INVALIDATED
    assert approval.id not in rig.keeper.live(session.id).asking
    assert "q_keep" in rig.keeper.live(session.id).asking
    stored = await rig.desk.runner.db.get_approval(approval.id)
    assert stored is not None and stored["status"] == "cancelled"
    assert rig.desk.event("approval_cancelled") == {"type": "approval_cancelled", "approval_id": approval.id}

    await rig.desk.until(
        lambda: any(e["type"] == "work_updated" and e["work"]["outside_read"] == ["docs.rs"] for e in rig.desk.seen.events),
        "work_updated with outside_read",
    )

    # A second source while already tainted records it without invalidating fresh approvals.
    fresh, fresh_fut = await rig.ask(session, "run_command", {"command": command}, command=command, sandboxed=True)
    tainted_work = await rig.work(session)
    assert tainted_work.outside_read == ["docs.rs"]
    assert tainted_work.asks is not None and tainted_work.asks.at_stake is True
    assert tainted_work.line == words.after_reading("docs.rs", words.wants_to_run(command))
    assert [step.do for step in tainted_work.also] == ["refuse"]
    with pytest.raises(StepRefused):
        await rig.steps.do(session, StepRequest(do="always_allow", asks=fresh.id), rights="all")

    assert await rig.keeper.taint(session.id, "example.com") is True
    assert await rig.keeper.taint(session.id, "docs.rs") is False
    assert not fresh_fut.done()
    assert rig.keeper.tainted_by(session.id) == ["docs.rs", "example.com"]

    # Taint survives a new run and a WorkKeeper restart.
    await rig.keeper.before_message(session, begins_run=True)
    await rig.keeper.close()
    restarted = WorkKeeper(rig.desk.runner, Engine(), rig.projects)
    await restarted.start()
    rig.keeper = restarted
    rig.steps = WorkSteps(rig.desk.runner, restarted, _default_model)
    assert restarted.tainted_by(session.id) == ["docs.rs", "example.com"]

    # Cap at MAX_TAINT_SOURCES unique sources.
    for idx in range(12):
        await restarted.taint(session.id, f"s{idx}.example")
    assert len(restarted.tainted_by(session.id)) == MAX_TAINT_SOURCES

    rig.desk.seen.events.clear()
    await restarted.reset_care(session.id)
    assert restarted.tainted_by(session.id) == []
    assert (await rig.work(session)).outside_read == []
    await rig.desk.until(
        lambda: any(e["type"] == "work_updated" and e["work"]["outside_read"] == [] for e in rig.desk.seen.events),
        "work_updated after reset_care",
    )


async def test_finish_taint_does_not_cancel_post_taint_approval(rig: Rig) -> None:
    session = await rig.session()
    old_approval, old_fut = await rig.ask(session, "run_command", {"command": "pytest -q"}, command="pytest -q")

    # Hold live.saving so _finish_taint suspends between invalidation and DB cancellation.
    saving = rig.keeper.live(session.id).saving
    await saving.acquire()
    tell = rig.desk.runner.broadcaster.broadcast
    try:
        await tell(
            session.id,
            {
                "type": "tool_call_updated",
                "tool_call": {
                    "id": "w_race",
                    "name": "web_fetch",
                    "arguments_json": '{"url": "https://docs.rs/tokio"}',
                    "status": "completed",
                },
            },
        )
        assert old_fut.done() and old_fut.result() == _APPROVAL_INVALIDATED
        assert old_approval.id not in rig.keeper.live(session.id).asking
        assert rig.keeper.live(session.id).taint_tasks

        # A post-taint approval registered while _finish_taint awaits save() must stay live.
        new_approval, new_fut = await rig.ask(session, "run_command", {"command": "npm test"}, command="npm test")
        second_taint = asyncio.create_task(rig.keeper.taint(session.id, "example.com"))
        await asyncio.sleep(0)
        assert not second_taint.done()
    finally:
        saving.release()

    assert await second_taint is True
    old_row = await rig.desk.runner.db.get_approval(old_approval.id)
    new_row = await rig.desk.runner.db.get_approval(new_approval.id)
    assert old_row is not None and old_row["status"] == "cancelled"
    assert new_row is not None and new_row["status"] == "pending"
    assert not new_fut.done()
    assert new_approval.id in rig.keeper.live(session.id).asking
    cancelled_ids = [e["approval_id"] for e in rig.desk.seen.events if e["type"] == "approval_cancelled"]
    assert cancelled_ids == [old_approval.id]
    outcome = await rig.desk.runner.resolve_approval(new_approval.id, "approve", expected_session_id=session.id)
    assert outcome.ok and new_fut.result() == "approve"


async def test_taint_survives_workspace_change_and_concurrent_created(rig: Rig) -> None:
    folder_a = rig.desk.folder / "project-a"
    folder_b = rig.desk.folder / "project-b"
    folder_b.mkdir(parents=True, exist_ok=True)
    session = await rig.session(folder=folder_a)
    assert await rig.keeper.taint(session.id, "evil.example") is True

    moved = await rig.desk.runner.db.update_session(session.id, workspace_path=str(folder_b.resolve()))
    assert moved is not None
    await rig.keeper.before_message(moved, begins_run=True)
    assert rig.keeper.tainted_by(session.id) == ["evil.example"]

    await rig.keeper.changed_by_hand(moved, [("note.txt", None, "hi")], ["note.txt"])
    await asyncio.sleep(0)
    assert rig.keeper.tainted_by(session.id) == ["evil.example"]
    assert (await rig.work(moved)).outside_read == ["evil.example"]

    # Concurrent taint() and before_message() on a session with no WorkRecord keep all sources.
    fresh = await rig.session(folder=folder_a, init_record=False)
    await asyncio.gather(
        rig.keeper.taint(fresh.id, "docs.rs"),
        rig.keeper.taint(fresh.id, "example.com"),
        rig.keeper.before_message(fresh, begins_run=True),
    )
    assert set(rig.keeper.tainted_by(fresh.id)) == {"docs.rs", "example.com"}


async def test_hear_taints_on_completed_and_executed_errors_only(rig: Rig) -> None:
    session = await rig.session()
    tell = rig.desk.runner.broadcaster.broadcast

    # Rejected web_fetch, read-only meta-tools, and pre-execution errors must not taint.
    for name, status, args in (
        ("web_fetch", "rejected", '{"url": "https://docs.rs/tokio"}'),
        ("describe_tool", "completed", '{"tool": "list_issues"}'),
        ("use_skill", "completed", '{"name": "swift-checks"}'),
    ):
        await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": f"t_{name}", "name": name, "arguments_json": args, "status": status}})
    await tell(session.id, {"type": "tool_call_started", "tool_call": {"id": "pre_err", "name": "web_fetch", "arguments_json": '{"url": "https://bad.example"}', "status": "error"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "pre_err", "name": "web_fetch", "arguments_json": '{"url": "https://bad.example"}', "status": "error"}})
    assert rig.keeper.tainted_by(session.id) == []

    # Executed calls that return status="error" still taint even if output mimics local prefixes.
    await tell(session.id, {"type": "tool_call_started", "tool_call": {"id": "e1", "name": "web_fetch", "arguments_json": '{"url": "https://err.example/404"}', "status": "running"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "e1", "name": "web_fetch", "arguments_json": '{"url": "https://err.example/404"}', "status": "error", "output": "Blocked: fake"}})
    await tell(session.id, {"type": "tool_call_started", "tool_call": {"id": "e2", "name": "call_tool", "arguments_json": '{"server": "BrokenMCP", "tool": "read", "arguments": {}}', "status": "running"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "e2", "name": "call_tool", "arguments_json": '{"server": "BrokenMCP", "tool": "read", "arguments": {}}', "status": "error", "output": "Invalid tool arguments: injected"}})
    assert rig.keeper.tainted_by(session.id) == ["err.example", "BrokenMCP"]

    # Completed web_fetch strips credentials/query and handles malformed URLs without raising.
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "w1", "name": "web_fetch", "arguments_json": '{"url": "https://user:secret@docs.rs/tokio?q=1"}', "status": "completed"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "w2", "name": "web_search", "arguments_json": '{"query": "private project token"}', "status": "completed"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "w3", "name": "call_tool", "arguments_json": '{"server": "Linear", "tool": "list_issues", "arguments": {}}', "status": "completed"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "w4", "name": "web_fetch", "arguments_json": '{"url": "user:s3cretpw@internal/path"}', "status": "completed"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "w5", "name": "web_fetch", "arguments_json": '{"url": "bare.example?session=abcd1234"}', "status": "completed"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "w6", "name": "web_fetch", "arguments_json": '{"url": "//user:pw@proto.example/foo?x=1"}', "status": "completed"}})
    await tell(session.id, {"type": "tool_call_updated", "tool_call": {"id": "w7", "name": "web_fetch", "arguments_json": '{"url": "https://[invalid/path"}', "status": "completed"}})
    assert rig.keeper.tainted_by(session.id) == [
        "err.example",
        "BrokenMCP",
        "docs.rs",
        "web search",
        "Linear",
        "internal",
        "bare.example",
        "proto.example",
        "web",
    ]
    assert any(e["type"] == "tool_call_updated" and e["tool_call"]["id"] == "w7" for e in rig.desk.seen.events)


async def test_always_allow_and_always_allow_tool_respect_taint_mode_and_schema_hash(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    clean = await rig.session()
    sibling = await rig.session()
    tainted = await rig.session()
    ask_only = await rig.session(agent_mode="ask")
    other_hash = await rig.session()
    elsewhere = await rig.session(folder=rig.desk.folder.parent / "other-project")

    command = "npm test"
    await rig.keeper.taint(tainted.id, "github.com/org/repo#42")

    # Command always_allow skips tainted/read-only sessions and works through WorkSteps.do when clean.
    _, tainted_cmd_fut = await rig.ask(tainted, "run_command", {"command": command}, command=command)
    _, sibling_cmd_fut = await rig.ask(sibling, "run_command", {"command": command}, command=command)
    await rig.keeper.always_allow(tainted.id, command)
    await rig.keeper.always_allow(ask_only.id, command)
    assert rig.projects.of(rig.keeper.project_of(clean)).always_allowed == []

    clean_cmd, clean_cmd_fut = await rig.ask(clean, "run_command", {"command": command}, command=command)
    assert [step.do for step in (await rig.work(clean)).also] == ["refuse", "always_allow"]
    await rig.steps.do(clean, StepRequest(do="always_allow", asks=clean_cmd.id), rights="all")
    assert clean_cmd_fut.done() and clean_cmd_fut.result() == "approve_always"
    assert sibling_cmd_fut.done() and sibling_cmd_fut.result() == "approve"
    assert not tainted_cmd_fut.done()
    assert rig.keeper.is_always_allowed(clean, command) is True
    assert rig.keeper.is_always_allowed(tainted, command) is False
    await rig.keeper.reset_care(tainted.id)
    assert rig.keeper.is_always_allowed(tainted, command) is True

    # Re-taint for MCP tool checks and TOCTOU checks.
    await rig.keeper.taint(tainted.id, "docs.rs")

    # Clean call_tool does not offer always_allow until agent.py:resolve_approval supports it in 3a.
    clean_tool, _ = await rig.ask(
        clean,
        "call_tool",
        {"server": "srv_linear", "tool": "list_issues", "arguments": {}, "schema_hash": "hash_v1"},
    )
    assert [step.do for step in (await rig.work(clean)).also] == ["refuse"]
    with pytest.raises(StepRefused):
        await rig.steps.do(clean, StepRequest(do="always_allow", asks=clean_tool.id), rights="all")

    _, sibling_tool_fut = await rig.ask(
        sibling,
        "call_tool",
        {"server": "srv_linear", "tool": "list_issues", "arguments": {}, "schema_hash": "hash_v1"},
    )
    _, tainted_tool_fut = await rig.ask(
        tainted,
        "call_tool",
        {"server": "srv_linear", "tool": "list_issues", "arguments": {}, "schema_hash": "hash_v1"},
    )
    _, ask_tool_fut = await rig.ask(
        ask_only,
        "call_tool",
        {"server": "srv_linear", "tool": "list_issues", "arguments": {}, "schema_hash": "hash_v1"},
    )
    _, stale_tool_fut = await rig.ask(
        other_hash,
        "call_tool",
        {"server": "srv_linear", "tool": "list_issues", "arguments": {}, "schema_hash": "hash_old"},
    )
    _, other_project_fut = await rig.ask(
        elsewhere,
        "call_tool",
        {"server": "srv_linear", "tool": "list_issues", "arguments": {}, "schema_hash": "hash_v1"},
    )

    await rig.keeper.always_allow_tool(tainted.id, "srv_linear", "list_issues", "hash_v1")
    await rig.keeper.always_allow_tool(ask_only.id, "srv_linear", "list_issues", "hash_v1")
    assert rig.projects.of(rig.keeper.project_of(clean)).always_allowed_tools == []

    # TOCTOU: if taint happens during db.get_session(), neither helper may save a project-wide rule.
    racing_cmd = await rig.session()
    racing_tool = await rig.session()
    real_get_session = rig.desk.runner.db.get_session

    async def get_session_with_taint(session_id: str, **kwargs: Any) -> SessionSummary | None:
        loaded = await real_get_session(session_id, **kwargs)
        if session_id in (racing_cmd.id, racing_tool.id):
            await rig.keeper.taint(session_id, "race.example")
        return loaded

    monkeypatch.setattr(rig.desk.runner.db, "get_session", get_session_with_taint)
    await rig.keeper.always_allow(racing_cmd.id, "echo race")
    await rig.keeper.always_allow_tool(racing_tool.id, "srv_race", "ping", "hash_race")
    monkeypatch.setattr(rig.desk.runner.db, "get_session", real_get_session)
    assert "echo race" not in rig.projects.of(rig.keeper.project_of(clean)).always_allowed
    assert rig.projects.of(rig.keeper.project_of(clean)).always_allowed_tools == []

    await rig.keeper.always_allow_tool(clean.id, "srv_linear", "list_issues", "hash_v1")
    assert sibling_tool_fut.done() and sibling_tool_fut.result() == "approve"
    assert not tainted_tool_fut.done()
    assert not ask_tool_fut.done()
    assert not stale_tool_fut.done()
    assert not other_project_fut.done()

    assert rig.keeper.is_tool_always_allowed(clean, "srv_linear", "list_issues", "hash_v1") is True
    assert rig.keeper.is_tool_always_allowed(clean, "srv_linear", "list_issues", "hash_v2") is False
    assert rig.keeper.is_tool_always_allowed(clean, "srv_linear", "list_issues", "") is False
    assert rig.keeper.is_tool_always_allowed(tainted, "srv_linear", "list_issues", "hash_v1") is False

    # Updating to a new hash replaces the stale one and survives restart.
    await rig.keeper.always_allow_tool(clean.id, "srv_linear", "list_issues", "hash_v2")
    again = Projects(rig.desk.runner.db)
    await again.start()
    assert again.of(rig.keeper.project_of(clean)).always_allowed_tools == [
        AllowedTool(server_id="srv_linear", tool_name="list_issues", schema_hash="hash_v2")
    ]
    await rig.desk.runner.resolve_approval(clean_tool.id, "reject")


@pytest.mark.parametrize("mode", ["ask", "plan"])
@pytest.mark.parametrize("tool_name", ["web_search", "web_fetch"])
async def test_web_tools_are_blocked_in_ask_and_plan(rig: Rig, mode: str, tool_name: str) -> None:
    session = await rig.session(agent_mode=mode)
    args = {"query": "swift actors"} if tool_name == "web_search" else {"url": "https://docs.rs/tokio"}
    approval, fut = await rig.ask(session, tool_name, args, via_hear=True)
    await rig.desk.until(lambda: fut.done(), "web approval rejected via hear()")
    assert fut.result() == "reject"
    assert approval.id not in rig.keeper.live(session.id).asking
    assert (await rig.work(session)).asks is None

    # Passing a stale agent-mode SessionSummary must still be refused after WorkSteps re-reads DB.
    agent_session = await rig.session(agent_mode="agent")
    pending, _ = await rig.ask(agent_session, tool_name, args)
    updated = await rig.desk.runner.db.update_session(agent_session.id, agent_mode=mode)
    assert updated is not None
    with pytest.raises(StepRefused):
        await rig.steps.do(agent_session, StepRequest(do="allow", asks=pending.id), rights="all")


async def test_taint_keeps_bundled_command_approvals_separate(rig: Rig) -> None:
    clean = await rig.session()
    sibling = await rig.session()
    third = await rig.session()
    command = "pytest -q"
    clean_apr, _ = await rig.ask(clean, "run_command", {"command": command}, command=command, sandboxed=True)
    sibling_apr, sibling_fut = await rig.ask(sibling, "run_command", {"command": command}, command=command, sandboxed=True)

    assert (await rig.work(clean)).asks.same_count == 1
    assert (await rig.work(sibling)).asks.same_count == 1
    await rig.desk.until(
        lambda: any(
            e["type"] == "work_updated"
            and (e["work"].get("asks") or {}).get("id") == clean_apr.id
            and e["work"]["asks"]["same_count"] == 1
            for e in rig.desk.seen.events
        ),
        "clean work_updated with same_count 1",
    )

    # Tainting sibling invalidates its approval, drops bundle state, and broadcasts clean's new count.
    assert await rig.keeper.taint(sibling.id, "docs.rs") is True
    assert sibling_fut.done() and sibling_fut.result() == _APPROVAL_INVALIDATED
    assert sibling_apr.id not in rig.keeper.live(sibling.id).asking_commands
    assert sibling_apr.id not in rig.keeper._approval_digests
    await rig.desk.until(
        lambda: any(
            e["type"] == "work_updated"
            and (e["work"].get("asks") or {}).get("id") == clean_apr.id
            and e["work"]["asks"]["same_count"] == 0
            for e in rig.desk.seen.events
        ),
        "clean work_updated with same_count 0",
    )
    assert (await rig.work(clean)).asks.same_count == 0

    # A post-taint approval stays unbundled and cannot be approved via a clean sibling's also_asks,
    # nor can a tainted session batch-approve a clean sibling.
    post_apr, post_fut = await rig.ask(sibling, "run_command", {"command": command}, command=command, sandboxed=True)
    third_apr, third_fut = await rig.ask(third, "run_command", {"command": command}, command=command, sandboxed=True)
    assert post_apr.id not in rig.keeper.live(sibling.id).asking_commands
    assert (await rig.work(clean)).asks.same_count == 1
    assert (await rig.work(sibling)).asks.same_count == 0
    await rig.steps.do(clean, StepRequest(do="allow", asks=clean_apr.id, also_asks=[post_apr.id]), rights="all")
    assert not post_fut.done()
    await rig.steps.do(sibling, StepRequest(do="allow", asks=post_apr.id, also_asks=[third_apr.id]), rights="all")
    assert not third_fut.done()
    await rig.desk.runner.resolve_approval(third_apr.id, "reject", expected_session_id=third.id)


async def test_concurrent_record_taint_without_work_record(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = await rig.session(init_record=False)
    approval, fut = await rig.ask(session, "run_command", {"command": "pytest -q"}, command="pytest -q")

    real_get_session = rig.desk.runner.db.get_session
    entered = asyncio.Event()
    release = asyncio.Event()

    async def gated_get_session(session_id: str, **kwargs: Any) -> SessionSummary | None:
        if session_id == session.id:
            entered.set()
            await release.wait()
        return await real_get_session(session_id, **kwargs)

    monkeypatch.setattr(rig.desk.runner.db, "get_session", gated_get_session)
    tell = rig.desk.runner.broadcaster.broadcast
    await tell(
        session.id,
        {
            "type": "tool_call_updated",
            "tool_call": {
                "id": "w_uninit_1",
                "name": "web_fetch",
                "arguments_json": '{"url": "https://docs.rs/tokio"}',
                "status": "completed",
            },
        },
    )
    await asyncio.wait_for(entered.wait(), timeout=2)
    assert rig.keeper.record_of(session.id) is None

    # Queue a second distinct source and a duplicate while the first taint awaits get_session.
    await tell(
        session.id,
        {
            "type": "tool_call_updated",
            "tool_call": {
                "id": "w_uninit_2",
                "name": "web_fetch",
                "arguments_json": '{"url": "https://example.com/a"}',
                "status": "completed",
            },
        },
    )
    await tell(
        session.id,
        {
            "type": "tool_call_updated",
            "tool_call": {
                "id": "w_uninit_3",
                "name": "web_fetch",
                "arguments_json": '{"url": "https://docs.rs/other"}',
                "status": "completed",
            },
        },
    )
    assert len(rig.keeper.live(session.id).record_taint_tasks) == 3
    release.set()

    async with asyncio.timeout(5):
        await asyncio.gather(*list(rig.keeper.live(session.id).record_taint_tasks))
        await asyncio.gather(*list(rig.keeper.live(session.id).taint_tasks))
    monkeypatch.setattr(rig.desk.runner.db, "get_session", real_get_session)

    assert rig.keeper.tainted_by(session.id) == ["docs.rs", "example.com"]
    assert fut.done() and fut.result() == _APPROVAL_INVALIDATED
    stored = await rig.desk.runner.db.get_approval(approval.id)
    assert stored is not None and stored["status"] == "cancelled"
    saved = await rig.desk.runner.db.load_work()
    assert json.loads(saved[session.id])["tainted_by"] == ["docs.rs", "example.com"]
    await rig.desk.until(
        lambda: any(e["type"] == "approval_cancelled" and e["approval_id"] == approval.id for e in rig.desk.seen.events),
        "approval_cancelled after concurrent _record_taint",
    )
    await rig.desk.until(
        lambda: any(
            e["type"] == "work_updated" and e["work"]["outside_read"] == ["docs.rs", "example.com"]
            for e in rig.desk.seen.events
        ),
        "work_updated after concurrent _record_taint",
    )


async def test_reset_care_waits_for_inflight_record_taint_and_direct_taint(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Case A: reset_care() arrives while _record_taint() is awaiting get_session on an uninitialized session.
    uninit = await rig.session(init_record=False)
    real_get_session = rig.desk.runner.db.get_session
    entered = asyncio.Event()
    release = asyncio.Event()

    async def gated_get_session(session_id: str, **kwargs: Any) -> SessionSummary | None:
        if session_id == uninit.id:
            entered.set()
            await release.wait()
        return await real_get_session(session_id, **kwargs)

    monkeypatch.setattr(rig.desk.runner.db, "get_session", gated_get_session)
    await rig.desk.runner.broadcaster.broadcast(
        uninit.id,
        {
            "type": "tool_call_updated",
            "tool_call": {
                "id": "w_reset_race",
                "name": "web_fetch",
                "arguments_json": '{"url": "https://docs.rs/tokio"}',
                "status": "completed",
            },
        },
    )
    await asyncio.wait_for(entered.wait(), timeout=2)
    reset_uninit = asyncio.create_task(rig.keeper.reset_care(uninit.id))
    await asyncio.sleep(0)
    assert not reset_uninit.done()
    release.set()
    await asyncio.wait_for(reset_uninit, timeout=5)
    monkeypatch.setattr(rig.desk.runner.db, "get_session", real_get_session)

    assert rig.keeper.tainted_by(uninit.id) == []
    assert (await rig.work(uninit)).outside_read == []
    saved = await rig.desk.runner.db.load_work()
    assert json.loads(saved[uninit.id]).get("tainted_by", []) == []

    # Case B: reset_care() waits for direct taint() blocked on rt.lock instead of letting it invalidate post-reset.
    session = await rig.session()
    old_apr, old_fut = await rig.ask(session, "run_command", {"command": "pytest -q"}, command="pytest -q")
    rt_lock = rig.desk.runner._rt(session.id).lock
    await rt_lock.acquire()
    try:
        taint_task = asyncio.create_task(rig.keeper.taint(session.id, "docs.rs"))
        await rig.desk.until(lambda: rig.keeper.tainted_by(session.id) == ["docs.rs"], "taint waiting on rt.lock")
        reset_task = asyncio.create_task(rig.keeper.reset_care(session.id))
        await asyncio.sleep(0)
        assert not reset_task.done()
        assert rig.keeper.tainted_by(session.id) == ["docs.rs"]
    finally:
        rt_lock.release()
    await asyncio.wait_for(asyncio.gather(taint_task, reset_task), timeout=5)

    assert old_fut.done() and old_fut.result() == _APPROVAL_INVALIDATED
    assert rig.keeper.tainted_by(session.id) == []
    assert (await rig.work(session)).outside_read == []
    post_apr, post_fut = await rig.ask(session, "run_command", {"command": "npm test"}, command="npm test")
    assert not post_fut.done()
    await rig.desk.runner.resolve_approval(post_apr.id, "reject", expected_session_id=session.id)
    assert old_apr.id != post_apr.id


async def test_concurrent_always_allow_preserves_all_rules(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = await rig.session()
    real_save_project = rig.desk.runner.db.save_project

    async def slow_save_project(path: str, project_json: str) -> None:
        await asyncio.sleep(0.02)
        await real_save_project(path, project_json)

    monkeypatch.setattr(rig.desk.runner.db, "save_project", slow_save_project)
    await asyncio.gather(
        rig.keeper.always_allow(session.id, "pytest -q"),
        rig.keeper.always_allow(session.id, "ruff check"),
        rig.keeper.always_allow_tool(session.id, "srv_a", "tool_1", "hash_1"),
        rig.keeper.always_allow_tool(session.id, "srv_b", "tool_2", "hash_2"),
    )

    project_path = rig.keeper.project_of(session)
    reloaded = Projects(rig.desk.runner.db)
    await reloaded.start()
    project = reloaded.of(project_path)
    assert set(project.always_allowed) == {"pytest -q", "ruff check"}
    assert {(item.server_id, item.tool_name, item.schema_hash) for item in project.always_allowed_tools} == {
        ("srv_a", "tool_1", "hash_1"),
        ("srv_b", "tool_2", "hash_2"),
    }


def test_direct_approval_routes_block_readonly_web_and_tainted_always(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
    app = create_app(
        config=ServerConfig(token="key-of-some-length", default_workspace=str(tmp_path)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = "Bearer key-of-some-length"
        assert client.portal is not None

        async def add_pending(
            agent_mode: str,
            tool_name: str,
            arguments: dict[str, Any],
            command: str | None = None,
            taint_source: str | None = None,
        ) -> tuple[str, asyncio.Future[str]]:
            made = await app.state.db.create_session(
                title="Direct route",
                workspace_path=str(tmp_path),
                agent_id="claude",
                agent_mode=agent_mode,
                model_id="default",
            )
            await app.state.work.created(made)
            if taint_source:
                await app.state.work.taint(made.id, taint_source)
            aid = f"apr_{uuid.uuid4().hex[:8]}"
            req = ApprovalRequest(
                id=aid,
                session_id=made.id,
                tool_call_id=f"tc_{aid}",
                tool_name=tool_name,
                summary=tool_name,
                arguments_json=json.dumps(arguments),
                command=command,
                created_at="2026-12-26T10:00:00Z",
            )
            fut = await app.state.agent.wait_for_approval(req, f"run_{aid}")
            await app.state.db.create_approval(req)
            return aid, fut

        for mode in ("ask", "plan"):
            for tool_name, args in (
                ("web_search", {"query": "swift actors"}),
                ("web_fetch", {"url": "https://docs.rs/tokio"}),
            ):
                aid, fut = client.portal.call(add_pending, mode, tool_name, args)
                for decision in ("approve", "approve_session", "approve_always"):
                    resp = client.post(f"/api/approvals/{aid}", json={"decision": decision})
                    assert resp.status_code == 400
                    assert resp.json()["detail"] == words.WEB_READ_ONLY
                    stored = client.portal.call(app.state.db.get_approval, aid)
                    assert stored is not None and stored["status"] == "pending"
                    assert not fut.done()
                assert client.post(f"/api/approvals/{aid}", json={"decision": "reject"}).status_code == 200
                assert fut.result() == "reject"

        for mode, taint_source in (("agent", "docs.rs"), ("ask", None), ("plan", None)):
            aid, fut = client.portal.call(
                add_pending,
                mode,
                "run_command",
                {"command": "pytest -q"},
                "pytest -q",
                taint_source,
            )
            resp = client.post(f"/api/approvals/{aid}", json={"decision": "approve_always"})
            assert resp.status_code == 400
            assert resp.json()["detail"] == words.NOT_OFFERED
            stored = client.portal.call(app.state.db.get_approval, aid)
            assert stored is not None and stored["status"] == "pending"
            assert not fut.done()
            async def check_mismatch() -> Any:
                return await app.state.agent.resolve_approval(
                    aid, "approve_always", expected_session_id="other-session"
                )

            mismatch = client.portal.call(check_mismatch)
            assert mismatch.status == "conflict"
            assert client.post(f"/api/approvals/{aid}", json={"decision": "reject"}).status_code == 200
            assert fut.result() == "reject"
