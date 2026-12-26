"""Batch approval for identical sandboxed commands in the same project."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from office import make_repo, own_surroundings  # noqa: F401

from hypergravity_server import work_keeper as work_keeper_module
from hypergravity_server import words
from hypergravity_server.agent import AgentRunner
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database, utc_now
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import (
    ApprovalRequest,
    LastRun,
    SessionSummary,
    WorkAsks,
)
from hypergravity_server.work import Now, WorkRecord, can_bundle_approval, work_of

KEY = "test-key-of-some-length"


def _make_app(tmp_path: Path) -> Any:
    return create_app(
        config=ServerConfig(token=KEY, default_workspace=str(tmp_path)),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(_make_app(tmp_path), client=("127.0.0.1", 50000)) as test_client:
        test_client.headers["Authorization"] = f"Bearer {KEY}"
        yield test_client


class _Listener:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)


def _command_approval(
    approval_id: str,
    session_id: str,
    command: str,
    *,
    sandboxed: bool | None = True,
) -> ApprovalRequest:
    return ApprovalRequest(
        id=approval_id,
        session_id=session_id,
        tool_call_id=f"tc-{approval_id}",
        tool_name="run_command",
        summary=f"Run shell command: {command}",
        arguments_json=json.dumps({"command": command}),
        command=command,
        sandboxed=sandboxed,
        created_at=utc_now(),
    )


def _file_approval(
    approval_id: str,
    session_id: str,
    tool_name: str = "write_file",
    path: str = "hello.txt",
) -> ApprovalRequest:
    return ApprovalRequest(
        id=approval_id,
        session_id=session_id,
        tool_call_id=f"tc-{approval_id}",
        tool_name=tool_name,
        summary=f"Write {path}",
        arguments_json=json.dumps({"path": path, "content": "hi\n"}),
        diff_preview="+hi\n",
        command=None,
        sandboxed=None,
        created_at=utc_now(),
    )


async def _ask(
    app: Any,
    approval: ApprovalRequest,
    *,
    run_id: str | None = None,
) -> asyncio.Future[str]:
    agent: AgentRunner = app.state.agent
    db: Database = app.state.db
    work = app.state.work
    rid = run_id or f"run-{approval.id}"
    agent._rt(approval.session_id).active_run_id = rid
    fut = await agent.wait_for_approval(approval, run_id=rid)
    await db.create_approval(approval)
    await agent.broadcaster.broadcast(
        approval.session_id,
        {"type": "approval_required", "approval": approval.model_dump()},
    )
    for _ in range(500):
        if approval.id in work.live(approval.session_id).asking:
            return fut
        await asyncio.sleep(0.01)
    raise AssertionError(f"Approval {approval.id} was not noted")


async def _cleanup(app: Any, *session_ids: str) -> None:
    agent: AgentRunner = app.state.agent
    work = app.state.work
    for sid in session_ids:
        agent.approvals.cancel_for_session(sid)
        agent._rt(sid).active_run_id = None
        live = work.live(sid)
        live.asking.clear()
        live.asking_commands.clear()


def _session_by_id(client: TestClient, session_id: str) -> dict[str, Any]:
    rows = client.get("/api/sessions").json()["sessions"]
    return next(row for row in rows if row["id"] == session_id)


def _create_session(
    client: TestClient,
    workspace: Path,
    title: str,
    *,
    own_copy: bool = False,
    sandbox_policy: str = "workspace",
) -> dict[str, Any]:
    resp = client.post(
        "/api/sessions",
        json={
            "workspace_path": str(workspace),
            "title": title,
            "own_copy": own_copy,
            "sandbox_policy": sandbox_policy,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_identical_sandboxed_command_bundles_across_same_project_and_copy(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    s1 = _create_session(client, repo, "Rate limits")
    s2 = _create_session(client, repo, "Auth fix", own_copy=True)
    s3 = _create_session(client, repo, "Billing")
    app = client.app
    assert client.portal is not None

    a1 = _command_approval("a1", s1["id"], "npm test")
    a2 = _command_approval("a2", s2["id"], "npm test")
    a3 = _command_approval("a3", s3["id"], "npm test")
    listener = _Listener()
    listener3 = _Listener()

    async def setup() -> tuple[asyncio.Future[str], asyncio.Future[str], asyncio.Future[str]]:
        app.state.broadcaster.connect(s1["id"], listener)
        app.state.broadcaster.connect(s3["id"], listener3)
        f1 = await _ask(app, a1)
        f2 = await _ask(app, a2)
        for _ in range(200):
            if any(
                e["type"] == "work_updated"
                and e["work"].get("asks")
                and e["work"]["asks"].get("same_count") == 1
                for e in listener.events
            ):
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError(f"Expected same_count=1 update, got {listener.events}")
        f3 = await _ask(app, a3)
        for _ in range(200):
            if any(
                e["type"] == "work_updated"
                and e["work"].get("asks")
                and e["work"]["asks"].get("same_count") == 2
                for e in listener3.events
            ):
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError(f"Expected same_count=2 update, got {listener3.events}")
        listener3.events.clear()
        return f1, f2, f3

    f1, f2, f3 = client.portal.call(setup)
    try:
        pending = client.get("/api/pending").json()
        assert sorted(pending["same_in_project"]["a1"], key=lambda x: x["id"]) == [
            {"id": "a2", "session_id": s2["id"], "title": "Auth fix"},
            {"id": "a3", "session_id": s3["id"], "title": "Billing"},
        ]
        assert all(item["id"] != "a1" for item in pending["same_in_project"]["a1"])
        assert sorted(pending["same_in_project"]["a2"], key=lambda x: x["id"]) == [
            {"id": "a1", "session_id": s1["id"], "title": "Rate limits"},
            {"id": "a3", "session_id": s3["id"], "title": "Billing"},
        ]

        assert _session_by_id(client, s1["id"])["work"]["asks"]["same_count"] == 2
        assert _session_by_id(client, s2["id"])["work"]["asks"]["same_count"] == 2
        assert _session_by_id(client, s3["id"])["work"]["asks"]["same_count"] == 2

        resp = client.post(
            f"/api/sessions/{s1['id']}/do",
            json={
                "do": "allow",
                "why": "approval",
                "asks": "a1",
                "also_asks": ["a2"],
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["asks"] is None
        assert f1.done() and f1.result() == "approve"
        assert f2.done() and f2.result() == "approve"
        assert not f3.done()

        db: Database = app.state.db
        for aid, status in (("a1", "approved"), ("a2", "approved"), ("a3", "pending")):
            row = client.portal.call(db.get_approval, aid)
            assert row is not None and row["status"] == status

        after = client.get("/api/pending").json()
        assert [a["id"] for a in after["approvals"]] == ["a3"]
        assert after["same_in_project"] == {}
        assert _session_by_id(client, s3["id"])["work"]["asks"]["same_count"] == 0

        async def wait_drop() -> None:
            for _ in range(200):
                if any(
                    e["type"] == "work_updated"
                    and e["work"].get("asks")
                    and e["work"]["asks"].get("same_count") == 0
                    for e in listener3.events
                ):
                    return
                await asyncio.sleep(0.01)
            raise AssertionError(f"Expected same_count=0 update, got {listener3.events}")

        client.portal.call(wait_drop)
    finally:
        client.portal.call(_cleanup, app, s1["id"], s2["id"], s3["id"])
        app.state.broadcaster.disconnect(s1["id"], listener)
        app.state.broadcaster.disconnect(s3["id"], listener3)


def test_different_project_command_sandbox_or_file_edit_never_bundles(
    client: TestClient, tmp_path: Path
) -> None:
    repo_a = make_repo(tmp_path / "repo-a")
    repo_b = make_repo(tmp_path / "repo-b")
    s_main = _create_session(client, repo_a, "Main")
    s_other_proj = _create_session(client, repo_b, "Other project")
    s_other_cmd = _create_session(client, repo_a, "Other cmd")
    s_unsandboxed = _create_session(client, repo_a, "Unsandboxed")
    s_unknown_sb = _create_session(client, repo_a, "Unknown sandbox")
    s_file_a = _create_session(client, repo_a, "File A")
    s_file_b = _create_session(client, repo_a, "File B")
    app = client.app
    assert client.portal is not None

    approvals = [
        _command_approval("main", s_main["id"], "npm test", sandboxed=True),
        _command_approval("other-proj", s_other_proj["id"], "npm test", sandboxed=True),
        _command_approval("other-cmd", s_other_cmd["id"], "npm  test", sandboxed=True),
        _command_approval("unsandboxed", s_unsandboxed["id"], "npm test", sandboxed=False),
        _command_approval("unknown-sb", s_unknown_sb["id"], "npm test", sandboxed=None),
        _file_approval("file-a", s_file_a["id"], "write_file", "hello.txt"),
        _file_approval("file-b", s_file_b["id"], "write_file", "hello.txt"),
    ]
    futures: dict[str, asyncio.Future[str]] = {}

    async def seed() -> None:
        for approval in approvals:
            futures[approval.id] = await _ask(app, approval)

    client.portal.call(seed)
    try:
        pending = client.get("/api/pending").json()
        assert pending["same_in_project"] == {}
        for s in (s_main, s_other_proj, s_other_cmd, s_unsandboxed, s_unknown_sb, s_file_a, s_file_b):
            assert _session_by_id(client, s["id"])["work"]["asks"]["same_count"] == 0

        # Approving a matching primary must leave every non-matching extra pending.
        resp = client.post(
            f"/api/sessions/{s_main['id']}/do",
            json={
                "do": "allow",
                "why": "approval",
                "asks": "main",
                "also_asks": [
                    "other-proj",
                    "other-cmd",
                    "unsandboxed",
                    "unknown-sb",
                    "file-a",
                ],
            },
        )
        assert resp.status_code == 200
        assert futures["main"].done() and futures["main"].result() == "approve"
        for aid in ("other-proj", "other-cmd", "unsandboxed", "unknown-sb", "file-a", "file-b"):
            assert not futures[aid].done(), aid

        # File edits never bundle with each other.
        resp = client.post(
            f"/api/sessions/{s_file_a['id']}/do",
            json={"do": "allow", "why": "approval", "asks": "file-a", "also_asks": ["file-b"]},
        )
        assert resp.status_code == 200
        assert futures["file-a"].done() and futures["file-a"].result() == "approve"
        assert not futures["file-b"].done()
    finally:
        client.portal.call(
            _cleanup,
            app,
            s_main["id"],
            s_other_proj["id"],
            s_other_cmd["id"],
            s_unsandboxed["id"],
            s_unknown_sb["id"],
            s_file_a["id"],
            s_file_b["id"],
        )


def test_unsandboxed_primary_never_bundles_sandboxed_sibling(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    s1 = _create_session(client, repo, "Unsandboxed primary")
    s2 = _create_session(client, repo, "Sandboxed sibling")
    app = client.app
    assert client.portal is not None

    async def seed() -> tuple[asyncio.Future[str], asyncio.Future[str]]:
        f1 = await _ask(app, _command_approval("p1", s1["id"], "npm test", sandboxed=False))
        f2 = await _ask(app, _command_approval("p2", s2["id"], "npm test", sandboxed=True))
        return f1, f2

    f1, f2 = client.portal.call(seed)
    try:
        assert client.get("/api/pending").json()["same_in_project"] == {}
        resp = client.post(
            f"/api/sessions/{s1['id']}/do",
            json={"do": "allow", "why": "approval", "asks": "p1", "also_asks": ["p2"]},
        )
        assert resp.status_code == 200
        assert f1.done() and f1.result() == "approve"
        assert not f2.done()
    finally:
        client.portal.call(_cleanup, app, s1["id"], s2["id"])


def test_stale_extra_ids_refuse_and_same_session_are_handled_safely(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    s1 = _create_session(client, repo, "One")
    s2 = _create_session(client, repo, "Two")
    s3 = _create_session(client, repo, "Three")
    s4 = _create_session(client, repo, "Four")
    app = client.app
    db: Database = app.state.db
    assert client.portal is not None

    async def seed() -> dict[str, asyncio.Future[str]]:
        f1 = await _ask(app, _command_approval("a1", s1["id"], "pytest -q"))
        f2 = await _ask(app, _command_approval("a2", s2["id"], "pytest -q"))
        # DB row marked pending with no live waiter must be ignored safely.
        await db.create_approval(_command_approval("ghost", s3["id"], "pytest -q"))
        # A second pending approval in s1 itself must never bundle with a1.
        await db.create_approval(_command_approval("a1-own", s1["id"], "pytest -q"))
        f4 = await _ask(app, _command_approval("a4", s4["id"], "pytest -q"))
        return {"a1": f1, "a2": f2, "a4": f4}

    futures = client.portal.call(seed)
    try:
        pending = client.get("/api/pending").json()
        a1_siblings = {item["id"] for item in pending["same_in_project"]["a1"]}
        assert "a1" not in a1_siblings
        assert "a1-own" not in a1_siblings
        assert a1_siblings == {"a2", "a4"}
        assert "ghost" not in pending["same_in_project"]
        assert "ghost" in {item["id"] for item in pending["approvals"]}
        assert _session_by_id(client, s1["id"])["work"]["asks"]["same_count"] == 2

        # Pausing a sibling removes it from both same_in_project and same_count.
        client.portal.call(app.state.work.pause, s2["id"])
        try:
            paused_pending = client.get("/api/pending").json()
            assert {item["id"] for item in paused_pending["same_in_project"]["a1"]} == {"a4"}
            assert "a2" not in paused_pending["same_in_project"]
            assert _session_by_id(client, s1["id"])["work"]["asks"]["same_count"] == 1
        finally:
            client.portal.call(app.state.work.resume, s2["id"])

        # Wrong primary asks returns 409 and changes nothing.
        bad = client.post(
            f"/api/sessions/{s1['id']}/do",
            json={"do": "allow", "why": "approval", "asks": "wrong", "also_asks": ["a2"]},
        )
        assert bad.status_code == 409
        assert not futures["a1"].done() and not futures["a2"].done()

        # Refuse only acts on the primary session, never on also_asks.
        refuse = client.post(
            f"/api/sessions/{s4['id']}/do",
            json={"do": "refuse", "why": "approval", "asks": "a4", "also_asks": ["a2"]},
        )
        assert refuse.status_code == 200
        assert futures["a4"].done() and futures["a4"].result() == "reject"
        assert not futures["a2"].done()

        # Over-long also_asks list and oversized approval IDs fail validation cleanly.
        too_many = client.post(
            f"/api/sessions/{s1['id']}/do",
            json={
                "do": "allow",
                "why": "approval",
                "asks": "a1",
                "also_asks": [f"id-{i}" for i in range(51)],
            },
        )
        assert too_many.status_code == 422

        too_long_id = client.post(
            f"/api/sessions/{s1['id']}/do",
            json={
                "do": "allow",
                "why": "approval",
                "asks": "a1",
                "also_asks": ["x" * 101],
            },
        )
        assert too_long_id.status_code == 422

        # Stale, duplicate, empty, self, same-session, and ghost IDs are ignored while valid a2 succeeds.
        resp = client.post(
            f"/api/sessions/{s1['id']}/do",
            json={
                "do": "allow",
                "why": "approval",
                "asks": "a1",
                "also_asks": ["missing", "", "a1", "a1-own", "ghost", "a4", "a2", "a2"],
            },
        )
        assert resp.status_code == 200
        assert futures["a1"].done() and futures["a1"].result() == "approve"
        assert futures["a2"].done() and futures["a2"].result() == "approve"
        assert client.portal.call(db.get_approval, "ghost")["status"] == "pending"
        assert client.portal.call(db.get_approval, "a1-own")["status"] == "pending"
    finally:
        client.portal.call(_cleanup, app, s1["id"], s2["id"], s3["id"], s4["id"])


def test_scrubbed_secret_commands_never_collide_or_bundle(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / ".env").write_text("API_KEY=alpha123456\n")
    s1 = _create_session(client, repo, "Alpha")
    s2 = _create_session(client, repo, "Beta", own_copy=True)
    (Path(s2["workspace_path"]) / ".env").write_text("API_KEY=beta987654\n")
    s3 = _create_session(client, repo, "Literal")
    app = client.app
    db: Database = app.state.db
    assert client.portal is not None

    cmd_alpha = 'curl -H "X-Key: alpha123456" https://api.example.com/reset'
    cmd_beta = 'curl -H "X-Key: beta987654" https://api.example.com/reset'
    cmd_literal = 'curl -H "X-Key: (hidden: API_KEY)" https://api.example.com/reset'

    async def seed() -> tuple[asyncio.Future[str], asyncio.Future[str], asyncio.Future[str]]:
        await app.state.agent.nets.begin(s1["id"], s1["workspace_path"])
        await app.state.agent.nets.begin(s2["id"], s2["workspace_path"], str(repo))
        await app.state.agent.nets.begin(s3["id"], s3["workspace_path"])
        f1 = await _ask(app, _command_approval("sec-1", s1["id"], cmd_alpha))
        f2 = await _ask(app, _command_approval("sec-2", s2["id"], cmd_beta))
        f3 = await _ask(app, _command_approval("sec-3", s3["id"], cmd_literal))
        return f1, f2, f3

    f1, f2, f3 = client.portal.call(seed)
    try:
        # Confirm all three rows collided on the scrubbed DB command text.
        for aid in ("sec-1", "sec-2", "sec-3"):
            row = client.portal.call(db.get_approval, aid)
            assert row is not None and row["command"] == cmd_literal

        pending = client.get("/api/pending").json()
        assert pending["same_in_project"] == {}
        for s in (s1, s2, s3):
            assert _session_by_id(client, s["id"])["work"]["asks"]["same_count"] == 0

        r1 = client.post(
            f"/api/sessions/{s1['id']}/do",
            json={"do": "allow", "why": "approval", "asks": "sec-1", "also_asks": ["sec-2", "sec-3"]},
        )
        assert r1.status_code == 200
        assert f1.done() and f1.result() == "approve"
        assert not f2.done() and not f3.done()

        r3 = client.post(
            f"/api/sessions/{s3['id']}/do",
            json={"do": "allow", "why": "approval", "asks": "sec-3", "also_asks": ["sec-2"]},
        )
        assert r3.status_code == 200
        assert f3.done() and f3.result() == "approve"
        assert not f2.done()
    finally:
        client.portal.call(_cleanup, app, s1["id"], s2["id"], s3["id"])


def test_read_only_and_workspace_sandbox_policies_never_bundle(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    s_ro1 = _create_session(client, repo, "Read only 1", sandbox_policy="read_only")
    s_ro2 = _create_session(client, repo, "Read only 2", sandbox_policy="read_only")
    s_ws = _create_session(client, repo, "Workspace", sandbox_policy="workspace")
    app = client.app
    assert client.portal is not None

    async def seed() -> tuple[asyncio.Future[str], asyncio.Future[str], asyncio.Future[str]]:
        f1 = await _ask(app, _command_approval("ro-1", s_ro1["id"], "rm -rf dist", sandboxed=True))
        f2 = await _ask(app, _command_approval("ro-2", s_ro2["id"], "rm -rf dist", sandboxed=True))
        f3 = await _ask(app, _command_approval("ws-1", s_ws["id"], "rm -rf dist", sandboxed=True))
        return f1, f2, f3

    f1, f2, f3 = client.portal.call(seed)
    try:
        pending = client.get("/api/pending").json()
        assert pending["same_in_project"]["ro-1"] == [
            {"id": "ro-2", "session_id": s_ro2["id"], "title": "Read only 2"}
        ]
        assert pending["same_in_project"]["ro-2"] == [
            {"id": "ro-1", "session_id": s_ro1["id"], "title": "Read only 1"}
        ]
        assert "ws-1" not in pending["same_in_project"]
        assert _session_by_id(client, s_ro1["id"])["work"]["asks"]["same_count"] == 1
        assert _session_by_id(client, s_ws["id"])["work"]["asks"]["same_count"] == 0

        resp = client.post(
            f"/api/sessions/{s_ro1['id']}/do",
            json={"do": "allow", "why": "approval", "asks": "ro-1", "also_asks": ["ro-2", "ws-1"]},
        )
        assert resp.status_code == 200
        assert f1.done() and f1.result() == "approve"
        assert f2.done() and f2.result() == "approve"
        assert not f3.done()
    finally:
        client.portal.call(_cleanup, app, s_ro1["id"], s_ro2["id"], s_ws["id"])


def test_same_count_and_same_in_project_count_unique_sessions(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    s1 = _create_session(client, repo, "One")
    s2 = _create_session(client, repo, "Two")
    app = client.app
    assert client.portal is not None

    async def seed() -> tuple[asyncio.Future[str], asyncio.Future[str], asyncio.Future[str]]:
        f1 = await _ask(app, _command_approval("u1", s1["id"], "npm test"))
        f2 = await _ask(app, _command_approval("u2a", s2["id"], "npm test"))
        f3 = await _ask(app, _command_approval("u2b", s2["id"], "npm test"))
        return f1, f2, f3

    client.portal.call(seed)
    try:
        pending = client.get("/api/pending").json()
        assert len(pending["same_in_project"]["u1"]) == 1
        assert pending["same_in_project"]["u1"][0]["session_id"] == s2["id"]
        assert _session_by_id(client, s1["id"])["work"]["asks"]["same_count"] == 1
        assert len(pending["same_in_project"]["u2a"]) == 1
        assert len(pending["same_in_project"]["u2b"]) == 1
        assert _session_by_id(client, s2["id"])["work"]["asks"]["same_count"] == 1
    finally:
        client.portal.call(_cleanup, app, s1["id"], s2["id"])


def test_note_approval_skips_session_query_when_project_known(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    s1 = _create_session(client, repo, "One")
    app = client.app
    db: Database = app.state.db
    assert client.portal is not None

    lookups = 0
    orig_get_session = db.get_session

    async def counting_get_session(session_id: str, **kwargs: Any) -> Any:
        nonlocal lookups
        if session_id == s1["id"]:
            lookups += 1
        return await orig_get_session(session_id, **kwargs)

    db.get_session = counting_get_session  # type: ignore[method-assign]
    try:
        client.portal.call(_ask, app, _file_approval("no-query", s1["id"], "write_file", "a.txt"))
        assert lookups == 0
    finally:
        db.get_session = orig_get_session  # type: ignore[method-assign]
        client.portal.call(_cleanup, app, s1["id"])


def test_note_approval_handles_close_and_taint_during_session_lookup(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    s1 = _create_session(client, repo, "One")
    s2 = _create_session(client, repo, "Two")
    s3 = _create_session(client, repo, "Three")
    app = client.app
    db: Database = app.state.db
    work = app.state.work
    agent: AgentRunner = app.state.agent
    assert client.portal is not None

    async def scenario() -> None:
        orig_get_session = db.get_session
        await _ask(app, _command_approval("g1", s1["id"], "npm test"))
        s1_obj = await orig_get_session(s1["id"])
        assert s1_obj is not None
        r1 = work.record_of(s1["id"])
        r2 = work.record_of(s2["id"])
        r3 = work.record_of(s3["id"])
        assert r1 is not None and r2 is not None and r3 is not None
        r1.seen = r2.seen = r3.seen = True

        # Approval stays out of live.asking until get_session finishes, so same_count is never 0.
        s2_entered = asyncio.Event()
        s2_release = asyncio.Event()

        async def gated_s2(session_id: str, **kwargs: Any) -> Any:
            if session_id == s2["id"]:
                s2_entered.set()
                await s2_release.wait()
            return await orig_get_session(session_id, **kwargs)

        db.get_session = gated_s2  # type: ignore[method-assign]
        try:
            a2 = _command_approval("g2", s2["id"], "npm test")
            agent._rt(s2["id"]).active_run_id = "run-g2"
            await agent.wait_for_approval(a2, run_id="run-g2")
            await db.create_approval(a2)
            await agent.broadcaster.broadcast(
                s2["id"], {"type": "approval_required", "approval": a2.model_dump()}
            )
            await asyncio.wait_for(s2_entered.wait(), timeout=2.0)
            assert "g2" not in work.live(s2["id"]).asking
            assert "g2" not in work.live(s2["id"]).asking_commands
            s2_release.set()
            for _ in range(500):
                if "g2" in work.live(s2["id"]).asking:
                    break
                await asyncio.sleep(0.01)
            assert "g2" in work.live(s2["id"]).asking
            assert "g2" in work.live(s2["id"]).asking_commands
            assert work.work_for(s1_obj).asks.same_count == 1
        finally:
            s2_release.set()
            db.get_session = orig_get_session  # type: ignore[method-assign]

        # Closing while get_session is pending leaves no asking_commands leak and does not tell or mark unseen.
        s3_entered = asyncio.Event()
        s3_release = asyncio.Event()
        s1_tells = 0
        s3_tells = 0
        orig_tell = work.tell

        def counting_tell(session_id: str) -> None:
            nonlocal s1_tells, s3_tells
            if session_id == s1["id"]:
                s1_tells += 1
            elif session_id == s3["id"]:
                s3_tells += 1
            orig_tell(session_id)

        async def gated_s3_close(session_id: str, **kwargs: Any) -> Any:
            if session_id == s3["id"]:
                s3_entered.set()
                await s3_release.wait()
            return await orig_get_session(session_id, **kwargs)

        db.get_session = gated_s3_close  # type: ignore[method-assign]
        work.tell = counting_tell  # type: ignore[method-assign]
        try:
            a3 = _command_approval("g3", s3["id"], "npm test")
            agent._rt(s3["id"]).active_run_id = "run-g3"
            await agent.wait_for_approval(a3, run_id="run-g3")
            await db.create_approval(a3)
            await agent.broadcaster.broadcast(
                s3["id"], {"type": "approval_required", "approval": a3.model_dump()}
            )
            await asyncio.wait_for(s3_entered.wait(), timeout=2.0)
            agent.approvals.cancel_for_session(s3["id"])
            work.clear_approval(s3["id"], "g3")
            s1_tells = 0
            s3_tells = 0
            s3_release.set()
            await asyncio.gather(*list(work._work), return_exceptions=True)
            assert "g3" not in work.live(s3["id"]).asking
            assert "g3" not in work.live(s3["id"]).asking_commands
            assert r3.seen is True
            assert s1_tells == 0
            assert s3_tells == 0
        finally:
            s3_release.set()
            db.get_session = orig_get_session  # type: ignore[method-assign]
            work.tell = orig_tell  # type: ignore[method-assign]

        # Taint arriving while get_session is pending sets at_stake, disables may_always, and skips bundling.
        s4_entered = asyncio.Event()
        s4_release = asyncio.Event()

        async def gated_s3_taint(session_id: str, **kwargs: Any) -> Any:
            if session_id == s3["id"]:
                s4_entered.set()
                await s4_release.wait()
            return await orig_get_session(session_id, **kwargs)

        db.get_session = gated_s3_taint  # type: ignore[method-assign]
        try:
            a4 = _command_approval("g4", s3["id"], "npm test")
            agent._rt(s3["id"]).active_run_id = "run-g4"
            await agent.wait_for_approval(a4, run_id="run-g4")
            await db.create_approval(a4)
            await agent.broadcaster.broadcast(
                s3["id"], {"type": "approval_required", "approval": a4.model_dump()}
            )
            await asyncio.wait_for(s4_entered.wait(), timeout=2.0)
            r3.tainted_by.append("docs.rs")
            s4_release.set()
            await asyncio.gather(*list(work._work), return_exceptions=True)
            asks4, line4, may_always4 = work.live(s3["id"]).asking["g4"]
            assert line4 == words.after_reading("docs.rs", words.wants_to_run("npm test"))
            assert asks4.at_stake is True
            assert may_always4 is False
            assert "g4" not in work.live(s3["id"]).asking_commands
        finally:
            s4_release.set()
            db.get_session = orig_get_session  # type: ignore[method-assign]

    try:
        client.portal.call(scenario)
    finally:
        client.portal.call(_cleanup, app, s1["id"], s2["id"], s3["id"])


def test_note_approval_resets_line_and_bundles_when_taint_clears_during_stake_of(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    s1 = _create_session(client, repo, "Tainted")
    s2 = _create_session(client, repo, "Clean sibling")
    app = client.app
    db: Database = app.state.db
    work = app.state.work
    agent: AgentRunner = app.state.agent
    assert client.portal is not None

    async def scenario() -> None:
        s1_obj = await db.get_session(s1["id"])
        s2_obj = await db.get_session(s2["id"])
        assert s1_obj is not None and s2_obj is not None
        await _ask(app, _command_approval("sb-clean", s2["id"], "pytest -q"))
        loop = asyncio.get_running_loop()
        orig_stake_of = work_keeper_module.stake_of

        # Case 1: taint cleared during the first stake_of call fetches session and bundles.
        await work.taint(s1["id"], "docs.rs")
        c1_entered = asyncio.Event()
        c1_release = threading.Event()
        c1_calls = 0

        def gate_first(approval: ApprovalRequest, folder: str, **kwargs: Any) -> str:
            nonlocal c1_calls
            if approval.id == "rc-first":
                c1_calls += 1
                if c1_calls == 1:
                    loop.call_soon_threadsafe(c1_entered.set)
                    assert c1_release.wait(timeout=5.0)
            return orig_stake_of(approval, folder, **kwargs)

        monkeypatch.setattr(work_keeper_module, "stake_of", gate_first)
        try:
            a1 = _command_approval("rc-first", s1["id"], "pytest -q")
            agent._rt(s1["id"]).active_run_id = "run-rc-first"
            await agent.wait_for_approval(a1, run_id="run-rc-first")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(
                s1["id"], {"type": "approval_required", "approval": a1.model_dump()}
            )
            await asyncio.wait_for(c1_entered.wait(), timeout=2.0)
            await work.reset_care(s1["id"])
            c1_release.set()
            await asyncio.gather(*list(work._work), return_exceptions=True)
            asks1, line1, may_always1 = work.live(s1["id"]).asking["rc-first"]
            assert line1 == words.wants_to_run("pytest -q")
            assert asks1.at_stake is False
            assert may_always1 is True
            assert "rc-first" in work.live(s1["id"]).asking_commands
            assert work.work_for(s1_obj).asks.same_count == 1
            assert work.work_for(s2_obj).asks.same_count == 1
            work.clear_approval(s1["id"], "rc-first")
            agent.approvals.cancel_for_session(s1["id"])
        finally:
            c1_release.set()
            monkeypatch.setattr(work_keeper_module, "stake_of", orig_stake_of)

        # Case 2: second taint during first stake_of, then reset_care during second stake_of.
        await work.taint(s1["id"], "docs.rs")
        s1_call_1 = asyncio.Event()
        s1_rel_1 = threading.Event()
        s1_call_2 = asyncio.Event()
        s1_rel_2 = threading.Event()
        c2_calls = 0

        def gate_second(approval: ApprovalRequest, folder: str, **kwargs: Any) -> str:
            nonlocal c2_calls
            if approval.id == "rc-second":
                c2_calls += 1
                if c2_calls == 1:
                    loop.call_soon_threadsafe(s1_call_1.set)
                    assert s1_rel_1.wait(timeout=5.0)
                elif c2_calls == 2:
                    loop.call_soon_threadsafe(s1_call_2.set)
                    assert s1_rel_2.wait(timeout=5.0)
            return orig_stake_of(approval, folder, **kwargs)

        monkeypatch.setattr(work_keeper_module, "stake_of", gate_second)
        try:
            a2 = _command_approval("rc-second", s1["id"], "pytest -q")
            agent._rt(s1["id"]).active_run_id = "run-rc-second"
            await agent.wait_for_approval(a2, run_id="run-rc-second")
            await db.create_approval(a2)
            await agent.broadcaster.broadcast(
                s1["id"], {"type": "approval_required", "approval": a2.model_dump()}
            )
            await asyncio.wait_for(s1_call_1.wait(), timeout=2.0)
            await work.taint(s1["id"], "example.com")
            s1_rel_1.set()
            await asyncio.wait_for(s1_call_2.wait(), timeout=2.0)
            await work.reset_care(s1["id"])
            s1_rel_2.set()
            await asyncio.gather(*list(work._work), return_exceptions=True)
            asks2, line2, may_always2 = work.live(s1["id"]).asking["rc-second"]
            assert line2 == words.wants_to_run("pytest -q")
            assert asks2.at_stake is False
            assert may_always2 is True
            assert "rc-second" in work.live(s1["id"]).asking_commands
            assert work.work_for(s1_obj).asks.same_count == 1
            assert work.work_for(s2_obj).asks.same_count == 1
        finally:
            s1_rel_1.set()
            s1_rel_2.set()
            monkeypatch.setattr(work_keeper_module, "stake_of", orig_stake_of)

    try:
        client.portal.call(scenario)
    finally:
        client.portal.call(_cleanup, app, s1["id"], s2["id"])


async def test_concurrent_cross_batch_allow_does_not_deadlock(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        headers = {"Authorization": f"Bearer {KEY}"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as ac:
            s1 = (await ac.post("/api/sessions", json={"workspace_path": str(repo), "title": "One"})).json()
            s2 = (await ac.post("/api/sessions", json={"workspace_path": str(repo), "title": "Two"})).json()
            s3 = (await ac.post("/api/sessions", json={"workspace_path": str(repo), "title": "Three"})).json()
            f1 = await _ask(app, _command_approval("c1", s1["id"], "pytest"))
            f2 = await _ask(app, _command_approval("c2", s2["id"], "pytest"))
            f3 = await _ask(app, _command_approval("c3", s3["id"], "pytest"))

            primary_entered = 0
            both_primary = asyncio.Event()
            also_entered = 0
            both_also = asyncio.Event()
            primary_locks_held: dict[str, bool] = {}

            orig_resolve = app.state.agent.resolve_approval
            orig_allow_also = app.state.steps._allow_also

            async def synced_resolve(
                approval_id: str,
                decision: str,
                *,
                expected_session_id: str | None = None,
            ) -> Any:
                nonlocal primary_entered
                if approval_id in ("c1", "c2") and expected_session_id in (s1["id"], s2["id"]):
                    primary_entered += 1
                    if primary_entered == 2:
                        both_primary.set()
                    await asyncio.wait_for(both_primary.wait(), timeout=2.0)
                return await orig_resolve(
                    approval_id, decision, expected_session_id=expected_session_id
                )

            async def synced_allow_also(session_id: str, *args: Any) -> None:
                nonlocal also_entered
                primary_locks_held[session_id] = app.state.steps.lock_for(session_id).locked()
                also_entered += 1
                if also_entered == 2:
                    both_also.set()
                await asyncio.wait_for(both_also.wait(), timeout=2.0)
                await orig_allow_also(session_id, *args)

            app.state.agent.resolve_approval = synced_resolve
            app.state.steps._allow_also = synced_allow_also
            try:
                r1, r2 = await asyncio.wait_for(
                    asyncio.gather(
                        ac.post(
                            f"/api/sessions/{s1['id']}/do",
                            json={"do": "allow", "why": "approval", "asks": "c1", "also_asks": ["c2", "c3"]},
                        ),
                        ac.post(
                            f"/api/sessions/{s2['id']}/do",
                            json={"do": "allow", "why": "approval", "asks": "c2", "also_asks": ["c1"]},
                        ),
                    ),
                    timeout=5.0,
                )
                assert r1.status_code == 200
                assert r2.status_code == 200
                assert primary_locks_held == {s1["id"]: False, s2["id"]: False}
                assert f1.done() and f1.result() == "approve"
                assert f2.done() and f2.result() == "approve"
                assert f3.done() and f3.result() == "approve"
            finally:
                app.state.agent.resolve_approval = orig_resolve
                app.state.steps._allow_also = orig_allow_also
                await _cleanup(app, s1["id"], s2["id"], s3["id"])


def test_work_of_same_count_and_bundle_predicate() -> None:
    assert can_bundle_approval("run_command", "npm test", True) is True
    assert can_bundle_approval("run_command", "npm test", False) is False
    assert can_bundle_approval("run_command", "npm test", None) is False
    assert can_bundle_approval("run_command", "", True) is False
    assert can_bundle_approval("run_command", "   ", True) is False
    assert can_bundle_approval("write_file", "npm test", True) is False

    session = SessionSummary(
        id="s1",
        title="One",
        workspace_path="/work/repo",
        agent_mode="agent",
        model_id="default",
        created_at="2026-12-25T09:00:00Z",
        updated_at="2026-12-25T10:00:00Z",
        has_pending_approval=True,
        last_run=LastRun(outcome="completed"),
    )
    with_override = work_of(
        session,
        WorkRecord(),
        Now(asks=WorkAsks(kind="approval", id="a1", same_count=5), asks_line="Run npm test", same_count=1),
    )
    assert with_override.asks is not None and with_override.asks.same_count == 1

    without_override = work_of(
        session,
        WorkRecord(),
        Now(asks=WorkAsks(kind="approval", id="a1", same_count=2), asks_line="Run npm test"),
    )
    assert without_override.asks is not None and without_override.asks.same_count == 2
