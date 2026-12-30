"""Split plans, integration branch merges, target landing, and part-copy protection."""

from __future__ import annotations

import sqlite3
import subprocess
import time
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from hypergravity_server import git_merge, git_work, groups as groups_mod, words
from hypergravity_server.agent import AgentRunner
from hypergravity_server.agents.checks import AgentInfo
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.git_run import GitProblem
from hypergravity_server.groups import (
    GroupConflict,
    Groups,
    _PartRow,
    _compute_clashes,
    _infer_touches,
    _validate_dag,
)
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import LastRun, OtherStep, Work, WorkAsks, WorkChecks, WorkMain, WorkStep
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import Facts, GuardFinding, Landed, WorkRecord, order_of

KEY = "test-key-of-some-length"


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _git_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = tmp_path / "gitconfig"
    settings.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n"
        "[commit]\ngpgsign = false\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture(autouse=True)
def _roomy_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    """What this Mac has free is not what these tests are about."""
    monkeypatch.setattr(groups_mod, "_default_memory_gb", lambda: 64.0)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "harbor"
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / "app.py").write_text("base\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "Initial")
    return folder.resolve()


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "home" / "test.db"


def _make_app(db_path: Path, repo: Path) -> Any:
    return create_app(
        config=ServerConfig(token=KEY, default_workspace=str(repo)),
        db=Database(db_path),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )


@pytest.fixture
def client(db_path: Path, repo: Path) -> Iterator[TestClient]:
    with TestClient(_make_app(db_path, repo), client=("127.0.0.1", 50000)) as test_client:
        test_client.headers["Authorization"] = f"Bearer {KEY}"
        yield test_client


def _local_is_there(app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stands in for the model runner, which is not running in a test."""
    async def fine(parts: Any) -> None:
        return None

    monkeypatch.setattr(app.state.groups, "_validate_agents", fine)


def _set_agent(app: Any, agent_id: str, name: str, state: str = "ready", detail: str | None = None) -> None:
    known = app.state.agent.agents._known[agent_id]
    known.info = AgentInfo(id=agent_id, name=name, state=state, detail=detail)  # type: ignore[arg-type]
    known.checked_at = time.monotonic()


def _stub_start(app: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def fake_send(
        session_id: str, content: str, images: list[str] | None = None, *, asked: Any = None
    ) -> None:
        sent.append((session_id, content))

    monkeypatch.setattr(app.state.agent, "handle_user_message", fake_send)
    return sent


def _finish_part(db_path: Path, session_id: str, outcome: str = "completed") -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE sessions SET run_outcome = ?, run_started_at = ?, run_ended_at = ? WHERE id = ?",
            (outcome, "2026-12-26T01:00:00Z", "2026-12-26T01:01:00Z", session_id),
        )
        conn.commit()


def _wait_group(
    client: TestClient, group_id: str, predicate: Any, timeout: float = 60.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"/api/groups/{group_id}").json()
        if predicate(data):
            return data
        time.sleep(0.02)
    raise AssertionError(f"Group did not reach expected state: {client.get(f'/api/groups/{group_id}').json()}")


def test_propose_validates_git_and_steps_and_infers_deps_without_starting(
    client: TestClient, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _set_agent(app, "claude", "Claude Code", "ready")
    sent = _stub_start(app, monkeypatch)

    plain = tmp_path / "plain"
    plain.mkdir()
    non_git = client.post(
        "/api/groups/propose",
        json={
            "project": str(plain),
            "plan_steps": [{"title": "Update a.py"}, {"title": "Update b.py"}],
        },
    )
    assert non_git.status_code == 409
    assert non_git.json()["detail"] == words.GROUP_NEEDS_GIT

    too_short = client.post(
        "/api/groups/propose",
        json={"project": str(repo), "plan_steps": [{"title": "Only one step"}]},
    )
    assert too_short.status_code == 409
    assert too_short.json()["detail"] == words.GROUP_NEEDS_STEPS

    assert _infer_touches("Fix parser.py", "Skip https://example.com/a.py and v1.2.3") == ["parser.py"]

    # Overlapping parser.py is serialized; disjoint docs/readme.md stays parallel.
    # Also verify pacing routes routine work away from a behind plan when a ready fallback exists.
    now = time.time()
    app.state.agent.agents.pacer.saw(
        "codex",
        [{"name": "Week", "used": 0.85, "resets_at": now + 5 * 86400}],
        now,
    )
    app.state.agent.agents.pacer.saw(
        "claude",
        [{"name": "Week", "used": 0.10, "resets_at": now + 5 * 86400}],
        now,
    )

    reply = client.post(
        "/api/groups/propose",
        json={
            "project": str(repo),
            "title": "Search rewrite",
            "plan_steps": [
                {"title": "Parse input in parser.py"},
                {"title": "Fix parser.py edge cases"},
                {"title": "Document search in docs/readme.md"},
            ],
        },
    )
    assert reply.status_code == 200
    group = reply.json()
    assert group["state"] == "draft"
    assert group["integration_branch"].startswith("hyg/group-")
    assert group["target"] == "main"
    assert sent == []
    assert client.get("/api/sessions").json()["sessions"] == []
    assert git(repo, "worktree", "list").count("\n") == 0

    p1, p2, p3 = group["parts"]
    assert p1["touches"] == ["parser.py"]
    assert p2["touches"] == ["parser.py"]
    assert p3["touches"] == ["docs/readme.md"]
    assert p1["after"] == []
    assert p2["after"] == [p1["id"]]
    assert p3["after"] == []
    assert p1["clash_with"] == []
    assert p2["clash_with"] == []
    assert p3["clash_with"] == []
    # Pacing prefers claude over behind codex for routine work.
    assert p1["agent_id"] == "claude"

    # Explicit after=[] keeps overlapping parts unordered and surfaces clash hints.
    explicit = client.post(
        "/api/groups/propose",
        json={
            "project": str(repo),
            "title": "Parallel overlap",
            "plan_steps": [
                {"id": "a", "title": "Edit app.py", "after": []},
                {"id": "b", "title": "Also edit app.py", "after": []},
            ],
        },
    )
    assert explicit.status_code == 200
    ea, eb = explicit.json()["parts"]
    assert ea["after"] == [] and eb["after"] == []
    assert ea["clash_with"] == ["b"]
    assert eb["clash_with"] == ["a"]

    # Directory overlap must wait for every overlapping prior part, not break after the newest one.
    dir_overlap = client.post(
        "/api/groups/propose",
        json={
            "project": str(repo),
            "title": "Directory overlap",
            "plan_steps": [
                {"id": "p1", "title": "Edit src/a.py", "touches": ["src/a.py"]},
                {"id": "p2", "title": "Edit src/b.py", "touches": ["src/b.py"]},
                {"id": "p3", "title": "Refactor src", "touches": ["src"]},
            ],
        },
    )
    assert dir_overlap.status_code == 200
    d1, d2, d3 = dir_overlap.json()["parts"]
    assert d3["after"] == ["p1", "p2"]
    assert d1["clash_with"] == [] and d2["clash_with"] == [] and d3["clash_with"] == []

    # When p2 has explicit after=[], p3 must still depend on both p1 and p2.
    explicit_dir = client.post(
        "/api/groups/propose",
        json={
            "project": str(repo),
            "title": "Explicit dir overlap",
            "plan_steps": [
                {"id": "p1", "title": "Edit src/a.py", "touches": ["src/a.py"]},
                {"id": "p2", "title": "Refactor src", "touches": ["src"], "after": []},
                {"id": "p3", "title": "Patch src/a.py", "touches": ["src/a.py"]},
            ],
        },
    )
    assert explicit_dir.status_code == 200
    assert explicit_dir.json()["parts"][2]["after"] == ["p1", "p2"]


def test_group_scrubs_project_secrets_and_writes_via_run_write(
    client: TestClient, repo: Path, db_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    secret = "sk-proj-GroupSecret99887766"
    shared_env = tmp_path / "shared.env"
    shared_env.write_text(f"OPENAI_API_KEY={secret}\n")
    (repo / ".env").symlink_to(shared_env)
    assert not app.state.agent.nets._of

    original_run_write = app.state.db._run_write
    write_names: list[str] = []

    async def count_writes(fn: Any) -> Any:
        write_names.append(getattr(fn, "__qualname__", ""))
        return await original_run_write(fn)

    monkeypatch.setattr(app.state.db, "_run_write", count_writes)

    fresh = Groups(app.state.agent, app.state.work, lambda _: None)  # type: ignore[arg-type, return-value]
    assert client.portal is not None
    client.portal.call(fresh.start)
    assert any("Groups._ensure_schema." in name for name in write_names)

    write_names.clear()
    created = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": f"Rotate {secret}",
            "parts": [
                {
                    "id": "p1",
                    "title": f"Clean {secret}",
                    "prompt": f"Replace {secret} with env lookup",
                    "agent_id": "codex",
                }
            ],
        },
    )
    assert created.status_code == 200
    assert any("Groups._insert_group." in name for name in write_names)
    group = created.json()
    assert secret not in group["title"]
    assert "(hidden: OPENAI_API_KEY)" in group["title"]
    assert secret not in group["parts"][0]["prompt"]
    assert "(hidden: OPENAI_API_KEY)" in group["parts"][0]["prompt"]
    # 1-part group uses singular wording.
    assert group["line"] == "Draft, 1 part"

    write_names.clear()
    updated = client.patch(
        f"/api/groups/{group['id']}",
        json={
            "title": f"Rotate {secret} now",
            "parts": [{"id": "p1", "title": "Clean keys", "prompt": f"Drop {secret}", "agent_id": "codex"}],
        },
    )
    assert updated.status_code == 200
    assert any("Groups._replace_group." in name for name in write_names)

    with sqlite3.connect(db_path) as conn:
        raw_title = conn.execute("SELECT title FROM plan_groups WHERE id = ?", (group["id"],)).fetchone()[0]
        raw_prompt = conn.execute("SELECT prompt FROM plan_parts WHERE group_id = ?", (group["id"],)).fetchone()[0]
        assert secret not in raw_title
        assert secret not in raw_prompt
        assert "(hidden: OPENAI_API_KEY)" in raw_title
        assert "(hidden: OPENAI_API_KEY)" in raw_prompt


def test_dag_validation_and_patch_locked_after_start(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)

    # Pure unit checks for cycle detection and clash calculation.
    with pytest.raises(GroupConflict, match="cycle"):
        _validate_dag(
            [
                _PartRow("a", "g", 0, None, "A", "A", "codex", "default", None, None, [], ["b"], "draft"),
                _PartRow("b", "g", 1, None, "B", "B", "codex", "default", None, None, [], ["a"], "draft"),
            ]
        )
    clashes = _compute_clashes(
        [
            _PartRow("a", "g", 0, None, "A", "A", "codex", "default", None, None, ["src/x.py"], [], "draft"),
            _PartRow("b", "g", 1, None, "B", "B", "codex", "default", None, None, ["src"], [], "draft"),
        ]
    )
    assert clashes == {"a": ["b"], "b": ["a"]}

    # Route rejects cycle and bad dependency with 409.
    cycle = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Cycle",
            "parts": [
                {"id": "p1", "title": "One", "agent_id": "codex", "after": ["p2"]},
                {"id": "p2", "title": "Two", "agent_id": "codex", "after": ["p1"]},
            ],
        },
    )
    assert cycle.status_code == 409
    assert cycle.json()["detail"] == words.GROUP_CYCLE

    missing_dep = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Missing",
            "parts": [{"id": "p1", "title": "One", "agent_id": "codex", "after": ["nope"]}],
        },
    )
    assert missing_dep.status_code == 409
    assert missing_dep.json()["detail"] == words.GROUP_BAD_DEP

    draft = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Valid",
            "parts": [{"id": "p1", "title": "One", "agent_id": "codex"}],
        },
    ).json()
    started = client.post(f"/api/groups/{draft['id']}/start")
    assert started.status_code == 200
    assert client.patch(f"/api/groups/{draft['id']}", json={"title": "Too late"}).status_code == 409
    assert client.post(f"/api/groups/{draft['id']}/start").status_code == 409


def test_start_validates_agents_and_rolls_back_on_failure(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "signed_out", "Codex isn’t signed in.")
    _stub_start(app, monkeypatch)

    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Rollback test",
            "parts": [
                {"id": "p1", "title": "One", "agent_id": "codex"},
                {"id": "p2", "title": "Two", "agent_id": "codex"},
            ],
        },
    ).json()
    unready = client.post(f"/api/groups/{group['id']}/start")
    assert unready.status_code == 409
    assert "Codex" in unready.json()["detail"]
    assert git(repo, "worktree", "list").count("\n") == 0
    assert client.get("/api/sessions").json()["sessions"] == []

    # Settle checking state and roll back if creating the second part copy fails.
    _set_agent(app, "codex", "Codex", "checking")

    async def fake_settled() -> list[AgentInfo]:
        _set_agent(app, "codex", "Codex", "ready")
        return app.state.agent.agents.infos()

    monkeypatch.setattr(app.state.agent.agents, "settled", fake_settled)
    real_make_copy = git_work.make_copy
    calls = 0

    async def fail_third(*args: Any, **kwargs: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise GitProblem("Disk full.")
        return await real_make_copy(*args, **kwargs)

    monkeypatch.setattr(git_work, "make_copy", fail_third)
    failed = client.post(f"/api/groups/{group['id']}/start")
    assert failed.status_code == 409
    assert "Disk full." in failed.json()["detail"]
    assert client.get("/api/sessions").json()["sessions"] == []
    assert git(repo, "worktree", "list").count("\n") == 0
    assert git(repo, "branch", "--list", "hyg/*") == ""
    reloaded = client.get(f"/api/groups/{group['id']}").json()
    assert reloaded["state"] == "draft"
    assert all(p["session_id"] is None and p["stage"] == "draft" for p in reloaded["parts"])


def test_full_lifecycle_blocks_cleanup_and_in_main_until_landed_and_survives_restart(
    db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    branch_calls: list[str | None] = []
    real_make_copy = git_work.make_copy

    async def record_make_copy(*args: Any, **kwargs: Any) -> str:
        branch_calls.append(kwargs.get("branch_name"))
        return await real_make_copy(*args, **kwargs)

    monkeypatch.setattr(git_work, "make_copy", record_make_copy)

    with TestClient(_make_app(db_path, repo), client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        app = client.app
        _set_agent(app, "codex", "Codex", "ready")
        _set_agent(app, "claude", "Claude Code", "ready")
        _stub_start(app, monkeypatch)

        with client.websocket_connect("/ws/events", headers={"Authorization": f"Bearer {KEY}"}) as ws:
            created = client.post(
                "/api/groups",
                json={
                    "project": str(repo),
                    "title": "Search rewrite",
                    "parts": [
                        {"id": "p1", "title": "Parse input", "agent_id": "codex", "touches": ["parser.py"]},
                        {"id": "p2", "title": "Add docs", "agent_id": "claude", "touches": ["docs.md"]},
                        {"id": "p3", "title": "Wire cli", "agent_id": "codex", "touches": ["cli.py"]},
                        {
                            "id": "p4",
                            "title": "Use parser",
                            "agent_id": "codex",
                            "touches": ["parser.py", "use.py"],
                            "after": ["p1"],
                        },
                    ],
                },
            ).json()
            group_id = created["id"]
            assert ws.receive_json()["type"] == "group_updated"

            started_reply = client.post(f"/api/groups/{group_id}/start")
            assert started_reply.status_code == 200
            started = started_reply.json()
            assert started["state"] == "working"
            assert started["line"] == "3 working, 1 waiting for Parse input"
            start_event = ws.receive_json()
            assert start_event == {
                "type": "group_updated",
                "group": {"id": group_id, "state": "working", "line": "3 working, 1 waiting for Parse input"},
            }
            assert started["integration_branch"] in branch_calls

            p1, p2, p3, p4 = started["parts"]
            assert p1["stage"] == "working"
            assert p2["stage"] == "working"
            assert p3["stage"] == "working"
            assert p4["stage"] == "waiting" and p4["session_id"] is None

            s1 = client.get(f"/api/sessions/{p1['session_id']}").json()["session"]
            assert s1["work"]["group"] == {
                "id": group_id,
                "title": "Search rewrite",
                "part": 1,
                "of": 4,
                "waits_for": None,
            }

            # Even if facts claim arrived before group.state == "landed", "In main" and clean_up stay blocked.
            rec1 = app.state.work.record_of(p1["session_id"])
            assert rec1 is not None
            rec1.facts = Facts(
                branch="hyg/group-part",
                is_own_folder=True,
                target="main",
                files=1,
                added=1,
                removed=0,
                landed=Landed(state="arrived", lines=1, is_complete=True),
            )
            assert client.portal is not None
            monkeypatch.setattr(app.state.work._engine, "_program", repo / "app.py")
            s1_model = client.portal.call(app.state.db.get_session, p1["session_id"])
            assert s1_model is not None
            blocked_work = app.state.work.work_for(
                app.state.agent.with_status(s1_model).model_copy(
                    update={"last_run": LastRun(outcome="completed")}
                )
            )
            assert blocked_work.why != "in_main"
            assert blocked_work.main is not None and blocked_work.main.state != "in_main"
            assert "in main" not in blocked_work.line.lower()
            assert blocked_work.next is None or blocked_work.next.do != "clean_up"

            blocked_cleanup = client.post(f"/api/sessions/{p1['session_id']}/clean-up")
            assert blocked_cleanup.status_code == 409
            assert blocked_cleanup.json()["detail"] == words.GROUP_PART_STILL_IN_GROUP

            # Also verify attach_work_to blocks clean_up in both next and also on synthetic work,
            # while recomputing order/also/event_id for why="in_main" and preserving active states.
            stale_order = order_of("done", "in_main", "2026-12-26T01:00:00Z")
            synthetic = Work(
                state="done",
                why="in_main",
                line=words.all_in_main(2, "main"),
                order=stale_order,
                event_id="stale",
                main=WorkMain(state="in_main", branch="main", lines=2),
                next=WorkStep(do="clean_up", title=words.REMOVE_COPY, quiet=True),
                also=[OtherStep(do="push", title="Push"), OtherStep(do="clean_up", title=words.REMOVE_COPY)],
            )
            rewritten = app.state.groups.attach_work_to(p1["session_id"], synthetic)
            assert rewritten.why != "in_main"
            assert rewritten.main is not None and rewritten.main.state == "open"
            assert rewritten.next is None
            assert rewritten.also == []
            assert rewritten.order < order_of("done", "in_main", "1970-01-01T00:00:00Z")
            assert rewritten.event_id is None

            approval = Work(
                state="needs_you",
                why="approval",
                line="Allow pytest",
                order=order_of("needs_you", "approval", "2026-12-26T01:00:00Z"),
                event_id="approval:a1",
                asks=WorkAsks(kind="approval", id="a1"),
                main=WorkMain(state="in_main", branch="main", lines=2),
                next=WorkStep(do="allow", title=words.ALLOW),
                also=[OtherStep(do="refuse", title=words.REFUSE)],
            )
            kept_approval = app.state.groups.attach_work_to(p1["session_id"], approval)
            assert kept_approval.state == "needs_you"
            assert kept_approval.why == "approval"
            assert kept_approval.main is not None and kept_approval.main.state == "open"
            assert kept_approval.next is not None and kept_approval.next.do == "allow"
            assert kept_approval.also == [OtherStep(do="refuse", title=words.REFUSE)]
            assert kept_approval.order == approval.order
            assert kept_approval.event_id == "approval:a1"

            running = Work(
                state="working",
                why="writing",
                line="Writing parser.py",
                main=WorkMain(state="in_main", branch="main", lines=2),
                next=WorkStep(do="stop", title=words.STOP),
            )
            kept_running = app.state.groups.attach_work_to(p1["session_id"], running)
            assert kept_running.state == "working"
            assert kept_running.why == "writing"
            assert kept_running.main is not None and kept_running.main.state == "open"
            assert kept_running.next is not None and kept_running.next.do == "stop"

            # Finish p1, p2, p3 in their own copies and trigger advancement.
            for part, rel, content in (
                (p1, "parser.py", "def parse():\n    return 1\n"),
                (p2, "docs.md", "# Docs\n"),
                (p3, "cli.py", "print('cli')\n"),
            ):
                ses = client.get(f"/api/sessions/{part['session_id']}").json()["session"]
                (Path(ses["workspace_path"]) / rel).write_text(content)
                _finish_part(db_path, part["session_id"])
                assert client.portal is not None
                client.portal.call(app.state.work.tell, part["session_id"])

            wave2 = _wait_group(client, group_id, lambda g: g["parts"][3]["stage"] == "working")
            assert wave2["parts"][0]["stage"] == "merged"
            assert wave2["parts"][1]["stage"] == "merged"
            assert wave2["parts"][2]["stage"] == "merged"
            assert not (repo / "parser.py").exists()  # main is still untouched.

            # p4 branched from integration_branch after p1 merged, so parser.py is already present.
            s4 = client.get(f"/api/sessions/{wave2['parts'][3]['session_id']}").json()["session"]
            p4_copy = Path(s4["workspace_path"])
            assert (p4_copy / "parser.py").read_text() == "def parse():\n    return 1\n"
            (p4_copy / "use.py").write_text("from parser import parse\n")
            _finish_part(db_path, s4["id"])
            assert client.portal is not None
            client.portal.call(app.state.work.tell, s4["id"])

            ready = _wait_group(client, group_id, lambda g: g["state"] == "ready")
            assert ready["line"] == "All 4 parts ready to merge"
            assert not (repo / "use.py").exists()

            # Persist rec1 facts claiming arrived so restart check tests unlanded group before any /api/groups call.
            assert client.portal is not None
            client.portal.call(app.state.work.save, p1["session_id"])

            # Capture the session id before exiting to check restart behavior.
            p1_sid = p1["session_id"]

    # Restart with a fresh app pointing at the same SQLite DB:
    # before any /api/groups call, GET /api/sessions/{p1_sid} attaches work.group,
    # blocks "In main", and clean_up() refuses.
    with TestClient(_make_app(db_path, repo), client=("127.0.0.1", 50000)) as restarted:
        restarted.headers["Authorization"] = f"Bearer {KEY}"
        app2 = restarted.app
        monkeypatch.setattr(app2.state.work._engine, "_program", repo / "app.py")
        ses_after = restarted.get(f"/api/sessions/{p1_sid}").json()["session"]
        assert ses_after["work"]["group"]["id"] == group_id
        assert ses_after["work"]["why"] != "in_main"
        assert ses_after["work"]["main"]["state"] == "open"
        assert ses_after["work"]["next"]["do"] == "land_group"
        assert restarted.post(f"/api/sessions/{p1_sid}/clean-up").status_code == 409

        # Advance main on a disjoint file so land_branch merges cleanly via take_in + put_into.
        (repo / "unrelated.txt").write_text("main moved\n")
        git(repo, "add", "unrelated.txt")
        git(repo, "commit", "-qm", "Main moved")

        put_into_calls: list[str] = []
        real_put_into = git_merge.put_into

        async def watch_put_into(root: str, branch: str, tip: str, checked: str | None = None, **kw: Any) -> str:
            put_into_calls.append(branch)
            return await real_put_into(root, branch, tip, checked, **kw)

        monkeypatch.setattr(git_merge, "put_into", watch_put_into)

        looked_soon: list[str] = []
        real_look_soon = app2.state.work.look_soon

        def watch_look_soon(sid: str) -> None:
            looked_soon.append(sid)
            real_look_soon(sid)

        monkeypatch.setattr(app2.state.work, "look_soon", watch_look_soon)

        with restarted.websocket_connect("/ws/events", headers={"Authorization": f"Bearer {KEY}"}) as ws2:
            landed_reply = restarted.post(f"/api/groups/{group_id}/land")
            assert landed_reply.status_code == 200
            landed = landed_reply.json()
            assert landed["state"] == "landed"
            assert landed["line"] == "All 4 parts in main"
            assert all(p["stage"] == "landed" for p in landed["parts"])
            assert sorted(looked_soon) == sorted(p["session_id"] for p in landed["parts"])
            assert "main" in put_into_calls
            assert (repo / "parser.py").exists()
            assert (repo / "docs.md").exists()
            assert (repo / "cli.py").exists()
            assert (repo / "use.py").exists()
            assert (repo / "unrelated.txt").exists()

            seen_events = [ws2.receive_json()["group"]["state"], ws2.receive_json()["group"]["state"]]
            assert seen_events == ["landing", "landed"]

        # Un-forged part p2 starts with no cached arrived state; land() requested look_soon on it.
        p2_sid = next(p["session_id"] for p in landed["parts"] if p["id"] == "p2")
        rec2 = app2.state.work.record_of(p2_sid)
        assert rec2 is None or rec2.facts is None

        # Once landed, "In main" and clean_up() are no longer blocked by the group.
        assert not app2.state.groups.blocks_session(p1_sid)
        assert restarted.get(f"/api/sessions/{p1_sid}").json()["session"]["work"]["why"] == "in_main"
        assert restarted.portal is not None

        # Confirm ready-state metadata rewrite sets order outside _DONE and refreshes event_id.
        ready_synthetic = Work(
            state="done",
            why="in_main",
            line=words.all_in_main(2, "main"),
            order=order_of("done", "in_main", "2026-12-26T01:00:00Z"),
            event_id="stale",
            main=WorkMain(state="in_main", branch="main", lines=2),
        )
        orig_state = app2.state.groups._groups[group_id].state
        app2.state.groups._groups[group_id] = app2.state.groups._groups[group_id].model_copy(
            update={"state": "ready"}
        )
        try:
            ready_rewritten = app2.state.groups.attach_work_to(p1_sid, ready_synthetic)
        finally:
            app2.state.groups._groups[group_id] = app2.state.groups._groups[group_id].model_copy(
                update={"state": orig_state}
            )
        assert ready_rewritten.state == "ready"
        assert ready_rewritten.why == "checked"
        assert ready_rewritten.also == []
        assert ready_rewritten.order < order_of("done", "in_main", "1970-01-01T00:00:00Z")
        assert ready_rewritten.event_id is not None and ready_rewritten.event_id != "stale"
        assert ready_rewritten.event_id.startswith(f"work:{p1_sid}:checked:")

        async def fake_look_in_main(sid: str) -> Facts:
            rec = app2.state.work.record_of(sid)
            assert rec is not None and rec.facts is not None
            return rec.facts

        monkeypatch.setattr(app2.state.work, "look", fake_look_in_main)
        session_to_clean = restarted.portal.call(app2.state.db.get_session, p1_sid)
        assert session_to_clean is not None
        restarted.portal.call(app2.state.work.lander.clean_up, session_to_clean)
        assert not Path(ses_after["workspace_path"]).exists()


def test_low_memory_caps_parallel_parts_to_one(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)
    _local_is_there(app, monkeypatch)
    monkeypatch.setattr(app.state.groups, "_memory_available_gb", lambda: 4.5)

    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Low memory",
            "parts": [
                {"id": "p1", "title": "First", "agent_id": "local", "model_id": "small"},
                {"id": "p2", "title": "Second", "agent_id": "local", "model_id": "large"},
            ],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    stages = [p["stage"] for p in started["parts"]]
    assert stages == ["working", "waiting"]
    assert started["waiting_for_memory"] == 1 and "1 waiting for memory" in started["line"]

    p1 = started["parts"][0]
    _finish_part(db_path, p1["session_id"])
    assert client.portal is not None
    client.portal.call(app.state.work.tell, p1["session_id"])
    advanced = _wait_group(client, group["id"], lambda g: g["parts"][1]["stage"] == "working")
    assert advanced["parts"][0]["stage"] == "merged"



@pytest.mark.parametrize(
    "parts",
    [
        [("codex", "default"), ("codex", "default")],
        [("local", "small"), ("codex", "default")],
        [("local", "small"), ("local", "small")],
    ],
)
def test_parts_that_need_no_more_memory_start_side_by_side(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch, parts: list[tuple[str, str]]
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)
    _local_is_there(app, monkeypatch)
    monkeypatch.setattr(app.state.groups, "_memory_available_gb", lambda: 1.0)
    group = client.post("/api/groups", json={
        "project": str(repo), "title": "Side by side",
        "parts": [{"id": f"p{i}", "title": f"Part {i}", "agent_id": a, "model_id": m} for i, (a, m) in enumerate(parts)],
    }).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    assert [p["stage"] for p in started["parts"]] == ["working", "working"]
    assert started["waiting_for_memory"] == 0


def test_a_part_waiting_for_memory_starts_when_the_person_says_so(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _stub_start(app, monkeypatch)
    _local_is_there(app, monkeypatch)
    monkeypatch.setattr(app.state.groups, "_memory_available_gb", lambda: 1.0)
    group = client.post("/api/groups", json={
        "project": str(repo), "title": "Anyway",
        "parts": [{"id": "p1", "title": "One", "agent_id": "local", "model_id": "small"},
                  {"id": "p2", "title": "Two", "agent_id": "local", "model_id": "large"}],
    }).json()
    held = client.post(f"/api/groups/{group['id']}/start").json()
    assert held["waiting_for_memory"] == 1
    anyway = client.post(f"/api/groups/{group['id']}/start").json()
    assert [p["stage"] for p in anyway["parts"]] == ["working", "working"]

def test_land_branch_checks_failure_clash_and_temp_worktree(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    assert client.portal is not None
    lander = app.state.work.lander

    # Create branch with no checked-out worktree.
    git(repo, "checkout", "-qb", "hyg/group-solo")
    (repo / "app.py").write_text("from group\n")
    git(repo, "commit", "-qam", "Group change")
    git(repo, "checkout", "-q", "main")
    main_before = git(repo, "rev-parse", "main")

    # Chosen check leaves an untracked file behind and fails; temp worktree is force-removed so retry works.
    check = ChosenCheck(id="pytest", name="pytest", command="pytest")
    client.portal.call(partial(app.state.projects.change, str(repo), checks=[check.model_dump()]))
    monkeypatch.setattr(app.state.work._engine, "_program", repo / "app.py")

    async def fail_check(*args: Any, **kwargs: Any) -> dict[str, Any]:
        (Path(kwargs["path"]) / "check-artifact.log").write_text("left behind\n")
        return {"check": "pytest", "name": "pytest", "state": "failed", "is_counted": True, "passed": 1, "failed": 1}

    monkeypatch.setattr(app.state.work._engine, "ask", fail_check)
    with pytest.raises(GitProblem, match="failed"):
        client.portal.call(lander.land_branch, str(repo), "hyg/group-solo", "main")
    assert git(repo, "rev-parse", "main") == main_before
    assert git(repo, "worktree", "list").count("\n") == 0

    # Retrying land_branch on the same branch succeeds after dirty check failure.
    async def pass_check(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"check": "pytest", "name": "pytest", "state": "passed", "is_counted": True, "passed": 2, "failed": 0}

    monkeypatch.setattr(app.state.work._engine, "ask", pass_check)
    retried_sha = client.portal.call(lander.land_branch, str(repo), "hyg/group-solo", "main")
    assert len(retried_sha) == 40
    assert (repo / "app.py").read_text() == "from group\n"
    assert git(repo, "worktree", "list").count("\n") == 0

    # Clash with main stops merge and leaves main untouched.
    git(repo, "checkout", "-qb", "hyg/group-clash", main_before)
    (repo / "app.py").write_text("from clash branch\n")
    git(repo, "commit", "-qam", "Clash branch")
    git(repo, "checkout", "-q", "main")
    main_clash = git(repo, "rev-parse", "main")
    with pytest.raises(git_merge.Clash):
        client.portal.call(lander.land_branch, str(repo), "hyg/group-clash", "main")
    assert git(repo, "rev-parse", "main") == main_clash
    assert git(repo, "worktree", "list").count("\n") == 0

    # On a clean non-clashing branch, land_branch merges via put_into using a temp worktree and removes it.
    git(repo, "checkout", "-qb", "hyg/group-clean")
    (repo / "clean.txt").write_text("ok\n")
    git(repo, "add", "clean.txt")
    git(repo, "commit", "-qm", "Clean change")
    git(repo, "checkout", "-q", "main")
    merged_sha = client.portal.call(lander.land_branch, str(repo), "hyg/group-clean", "main")
    assert len(merged_sha) == 40
    assert (repo / "clean.txt").read_text() == "ok\n"
    assert git(repo, "worktree", "list").count("\n") == 0


def test_part_clash_into_group_marks_failed_and_scrubs_error(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)

    secret = "sk-proj-PartErrorSecret12345"
    (repo / ".env").write_text(f"API_KEY={secret}\n")
    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Clash test",
            "parts": [
                {"id": "p1", "title": "First", "agent_id": "codex", "after": []},
                {"id": "p2", "title": f"Second {secret}", "agent_id": "codex", "after": []},
            ],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    p1, p2 = started["parts"]
    c1 = Path(client.get(f"/api/sessions/{p1['session_id']}").json()["session"]["workspace_path"])
    c2 = Path(client.get(f"/api/sessions/{p2['session_id']}").json()["session"]["workspace_path"])
    (c1 / "app.py").write_text("part one\n")
    (c2 / "app.py").write_text("part two\n")

    assert client.portal is not None
    _finish_part(db_path, p1["session_id"])
    client.portal.call(app.state.work.tell, p1["session_id"])
    _wait_group(client, group["id"], lambda g: g["parts"][0]["stage"] == "merged")

    _finish_part(db_path, p2["session_id"])
    client.portal.call(app.state.work.tell, p2["session_id"])
    failed = _wait_group(client, group["id"], lambda g: g["parts"][1]["stage"] == "failed")
    assert failed["state"] == "failed"
    assert failed["error"] is not None
    assert "clashes" in failed["error"]
    assert secret not in failed["error"]
    assert "clashes" in failed["line"]
    assert secret not in failed["line"]
    assert (repo / "app.py").read_text() == "base\n"


def test_direct_lander_cleanup_blocks_without_groups_attached(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)

    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Direct block",
            "parts": [{"id": "p1", "title": "One", "agent_id": "codex"}],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    sid = started["parts"][0]["session_id"]
    assert client.portal is not None
    session = client.portal.call(app.state.db.get_session, sid)
    assert session is not None

    # Simulate a standalone WorkLander with no Groups object attached.
    app.state.work.lander.groups = None
    try:
        with pytest.raises(GitProblem, match="split plan"):
            client.portal.call(app.state.work.lander.clean_up, session)
    finally:
        app.state.work.lander.groups = app.state.groups

    # Simulate the pre-load window while Groups is attached but _loaded is still False.
    app.state.groups._loaded = False
    try:
        with pytest.raises(GitProblem, match="split plan"):
            client.portal.call(app.state.work.lander.clean_up, session)
    finally:
        app.state.groups._loaded = True


def test_start_group_does_not_lose_wakeup_when_parts_finish_mid_start(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    started_ids: list[str] = []

    async def finish_during_second_start(
        session_id: str, content: str, images: list[str] | None = None, *, asked: Any = None
    ) -> None:
        started_ids.append(session_id)
        if len(started_ids) == 2:
            for sid in started_ids:
                _finish_part(db_path, sid)
                app.state.agent.broadcaster.on_event(sid, {"type": "status", "state": "idle"})
                app.state.work.tell(sid)

    monkeypatch.setattr(app.state.agent, "handle_user_message", finish_during_second_start)

    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Fast finish",
            "parts": [
                {"id": "p1", "title": "One", "agent_id": "codex"},
                {"id": "p2", "title": "Two", "agent_id": "codex"},
            ],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start")
    assert started.status_code == 200
    ready = _wait_group(client, group["id"], lambda g: g["state"] == "ready")
    assert all(part["stage"] == "merged" for part in ready["parts"])


def test_advance_persists_merged_and_started_when_next_part_raises_runtime_error(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)

    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Partial wave",
            "parts": [
                {"id": "p1", "title": "First", "agent_id": "codex"},
                {"id": "p2", "title": "Second", "agent_id": "codex", "after": ["p1"]},
                {"id": "p3", "title": "Third", "agent_id": "codex", "after": ["p1"]},
            ],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    p1_sid = started["parts"][0]["session_id"]

    real_start_one = app.state.groups._start_one_part
    wave_calls = 0

    async def fail_third_part(*args: Any, **kwargs: Any) -> tuple[str, str]:
        nonlocal wave_calls
        wave_calls += 1
        if wave_calls == 2:
            raise RuntimeError("sqlite boom")
        return await real_start_one(*args, **kwargs)

    monkeypatch.setattr(app.state.groups, "_start_one_part", fail_third_part)
    _finish_part(db_path, p1_sid)
    assert client.portal is not None
    client.portal.call(app.state.work.tell, p1_sid)

    after = _wait_group(client, group["id"], lambda g: g["parts"][2]["stage"] == "failed")
    assert after["state"] == "working"
    assert after["parts"][0]["stage"] == "merged"
    assert after["parts"][1]["stage"] == "working"
    p2_sid = after["parts"][1]["session_id"]
    assert p2_sid is not None
    assert "sqlite boom" in (after["error"] or "")

    with sqlite3.connect(db_path) as conn:
        saved_p1, saved_p2, saved_p3 = conn.execute(
            "SELECT stage, session_id FROM plan_parts WHERE group_id = ? ORDER BY position ASC",
            (group["id"],),
        ).fetchall()
    assert saved_p1[0] == "merged"
    assert saved_p2 == ("working", p2_sid)
    assert saved_p3[0] == "failed"
    assert client.post(f"/api/sessions/{p2_sid}/clean-up").status_code == 409


def test_group_rejects_secret_ids_targets_and_scrubs_secret_shaped_text(
    client: TestClient, db_path: Path, repo: Path
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    env_secret = "sk-proj-EnvSecretID99887766"
    (repo / ".env").write_text(f"OPENAI_API_KEY={env_secret}\n")

    bad_id = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Bad id",
            "parts": [{"id": env_secret, "title": "One", "agent_id": "codex"}],
        },
    )
    assert bad_id.status_code == 409
    assert bad_id.json()["detail"] == words.GROUP_SECRET_IN_FIELD

    bad_target = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Bad target",
            "target": env_secret,
            "parts": [{"id": "p1", "title": "One", "agent_id": "codex"}],
        },
    )
    assert bad_target.status_code == 409
    assert bad_target.json()["detail"] == words.GROUP_SECRET_IN_FIELD

    raw_key = "sk-FakeNotInEnv1234567890"
    raw_url = "https://user:SuperSecretPass99@example.com/api"
    created = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": f"Rotate OPENAI_API_KEY={raw_key}",
            "parts": [
                {
                    "id": "p1",
                    "title": "Update client",
                    "prompt": f"Check {raw_url} and remove {raw_key}",
                    "agent_id": "codex",
                }
            ],
        },
    )
    assert created.status_code == 200
    group = created.json()
    assert raw_key not in group["title"]
    assert raw_key not in group["parts"][0]["prompt"]
    assert "SuperSecretPass99" not in group["parts"][0]["prompt"]
    with sqlite3.connect(db_path) as conn:
        raw_title = conn.execute("SELECT title FROM plan_groups WHERE id = ?", (group["id"],)).fetchone()[0]
        raw_prompt = conn.execute("SELECT prompt FROM plan_parts WHERE group_id = ?", (group["id"],)).fetchone()[0]
    assert raw_key not in raw_title
    assert raw_key not in raw_prompt
    assert "SuperSecretPass99" not in raw_prompt


def test_group_land_dirty_check_runs_in_temp_worktree_with_env_and_retries(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)

    env_text = "CHECK_SECRET=ok-value\n"
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore env")
    (repo / ".env").write_text(env_text)

    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Dirty check retry",
            "parts": [{"id": "p1", "title": "Add feature", "agent_id": "codex"}],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    p1 = started["parts"][0]
    p1_copy = Path(client.get(f"/api/sessions/{p1['session_id']}").json()["session"]["workspace_path"])
    (p1_copy / "feature.py").write_text("value = 1\n")
    _finish_part(db_path, p1["session_id"])
    assert client.portal is not None
    client.portal.call(app.state.work.tell, p1["session_id"])
    _wait_group(client, group["id"], lambda g: g["state"] == "ready")

    row = client.portal.call(app.state.groups._load_group, group["id"])
    assert row is not None and row.integration_copy is not None
    integration_copy = Path(row.integration_copy)
    integration_branch = row.integration_branch

    check = ChosenCheck(id="pytest", name="pytest", command="pytest")
    client.portal.call(partial(app.state.projects.change, str(repo), checks=[check.model_dump()]))
    monkeypatch.setattr(app.state.work._engine, "_program", repo / "app.py")

    seen_paths: list[Path] = []
    main_before = git(repo, "rev-parse", "main")

    async def fail_dirty_check(*args: Any, **kwargs: Any) -> dict[str, Any]:
        check_dir = Path(kwargs["path"])
        seen_paths.append(check_dir)
        assert check_dir != integration_copy
        assert (check_dir / ".env").read_text() == env_text
        (check_dir / "check-artifact.log").write_text("left behind\n")
        return {"check": "pytest", "name": "pytest", "state": "failed", "is_counted": True, "passed": 0, "failed": 1}

    monkeypatch.setattr(app.state.work._engine, "ask", fail_dirty_check)
    failed = client.post(f"/api/groups/{group['id']}/land")
    assert failed.status_code == 409
    assert git(repo, "rev-parse", "main") == main_before
    assert git(integration_copy, "status", "--porcelain") == ""
    assert not seen_paths[0].exists()

    async def pass_dirty_check(*args: Any, **kwargs: Any) -> dict[str, Any]:
        check_dir = Path(kwargs["path"])
        seen_paths.append(check_dir)
        assert check_dir != integration_copy
        assert (check_dir / ".env").read_text() == env_text
        (check_dir / "check-artifact-2.log").write_text("also left behind\n")
        return {"check": "pytest", "name": "pytest", "state": "passed", "is_counted": True, "passed": 1, "failed": 0}

    monkeypatch.setattr(app.state.work._engine, "ask", pass_dirty_check)
    landed = client.post(f"/api/groups/{group['id']}/land")
    assert landed.status_code == 200
    assert landed.json()["state"] == "landed"
    assert (repo / "feature.py").read_text() == "value = 1\n"
    assert not seen_paths[1].exists()
    assert not integration_copy.exists()
    assert git(repo, "branch", "--list", integration_branch) == ""


def test_tests_bent_and_failed_checks_block_advance_and_land_branch(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)
    assert client.portal is not None

    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    git(repo, "add", "calc.py", "test_calc.py")
    git(repo, "commit", "-qm", "Add calc and test")

    # _advance() fails a part whose work has why == "tests_bent" and checks.state == "failed".
    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Guard advance",
            "parts": [{"id": "p1", "title": "Weaken test", "agent_id": "codex"}],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    p1_sid = started["parts"][0]["session_id"]
    rec = app.state.work.record_of(p1_sid)
    assert rec is not None
    rec.facts = Facts(
        branch="hyg/group-bent-part",
        is_own_folder=True,
        target="main",
        files=1,
        tree="tree-bent",
        landed=Landed(state="open"),
    )
    rec.guard_tree = "tree-bent"
    rec.guard_findings = [
        GuardFinding(
            id="g1",
            path="test_calc.py",
            name="test_add",
            kind="check_removed",
            clear=True,
        )
    ]
    monkeypatch.setattr(app.state.work._engine, "_program", repo / "app.py")
    _finish_part(db_path, p1_sid)
    client.portal.call(app.state.work.tell, p1_sid)
    failed = _wait_group(client, group["id"], lambda g: g["parts"][0]["stage"] == "failed")
    assert failed["state"] == "failed"
    assert failed["error"] is not None
    assert "check" in failed["error"].lower()

    # _advance() also fails a part when checks.state == "failed" even if why is not in _TERMINAL_NEEDS_YOU.
    group2 = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Failed checks advance",
            "parts": [{"id": "p1", "title": "Break check", "agent_id": "codex"}],
        },
    ).json()
    started2 = client.post(f"/api/groups/{group2['id']}/start").json()
    p2_sid = started2["parts"][0]["session_id"]
    prior_work_for = app.state.work.work_for

    def work_with_failed_checks(session: Any) -> Work:
        if session.id == p2_sid:
            return Work(
                state="ready",
                why="checked",
                line="1 of 2 checks failed",
                checks=WorkChecks(state="failed", passed=1, failed=1),
            )
        return prior_work_for(session)

    monkeypatch.setattr(app.state.work, "work_for", work_with_failed_checks)
    _finish_part(db_path, p2_sid)
    client.portal.call(app.state.work.tell, p2_sid)
    failed2 = _wait_group(client, group2["id"], lambda g: g["parts"][0]["stage"] == "failed")
    assert failed2["state"] == "failed"
    assert failed2["error"] == "1 of 2 checks failed"

    # land_branch() runs tests_guard and refuses a branch that removes an assertion.
    main_before = git(repo, "rev-parse", "main")
    git(repo, "checkout", "-qb", "hyg/group-bent")
    (repo / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    pass\n")
    git(repo, "commit", "-qam", "Drop assertion")
    git(repo, "checkout", "-q", "main")
    with pytest.raises(GitProblem, match="check"):
        client.portal.call(app.state.work.lander.land_branch, str(repo), "hyg/group-bent", "main")
    assert git(repo, "rev-parse", "main") == main_before


def test_excluded_parts_block_merge_into_group_branch(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)

    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Excluded hunk",
            "parts": [{"id": "p1", "title": "Edit app", "agent_id": "codex"}],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    p1 = started["parts"][0]
    p1_copy = Path(client.get(f"/api/sessions/{p1['session_id']}").json()["session"]["workspace_path"])
    (p1_copy / "app.py").write_text("excluded change\n")

    rec = app.state.work.record_of(p1["session_id"])
    assert rec is not None
    rec.excluded_parts = {"app.py": ["hunk-1"]}

    _finish_part(db_path, p1["session_id"])
    assert client.portal is not None
    client.portal.call(app.state.work.tell, p1["session_id"])
    failed = _wait_group(client, group["id"], lambda g: g["parts"][0]["stage"] == "failed")
    assert failed["state"] == "failed"
    assert failed["error"] is not None and "discarded" in failed["error"]
    assert git(repo, "show", f"{failed['integration_branch']}:app.py") == "base"
    assert (p1_copy / "app.py").read_text() == "excluded change\n"


def test_unlanded_group_blocks_individual_part_land(
    client: TestClient, db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    _stub_start(app, monkeypatch)
    assert client.portal is not None

    group = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "No solo land",
            "parts": [
                {"id": "p1", "title": "One", "agent_id": "codex"},
                {"id": "p2", "title": "Two", "agent_id": "codex"},
            ],
        },
    ).json()
    started = client.post(f"/api/groups/{group['id']}/start").json()
    p1_sid = started["parts"][0]["session_id"]

    # While working, attach_work_to strips land from next and also.
    land_work = Work(
        state="ready",
        why="checked",
        line="1 check passed, no clash",
        next=WorkStep(do="land", title=words.merge_into("main")),
        also=[OtherStep(do="land", title=words.merge_into("main")), OtherStep(do="show_checks", title=words.SHOW_CHECKS)],
    )
    working_rewritten = app.state.groups.attach_work_to(p1_sid, land_work)
    assert working_rewritten.next is None
    assert working_rewritten.also == [OtherStep(do="show_checks", title=words.SHOW_CHECKS)]

    # When ready, next=land becomes next=land_group and also drops land.
    orig = app.state.groups._groups[group["id"]]
    app.state.groups._groups[group["id"]] = orig.model_copy(update={"state": "ready"})
    try:
        ready_rewritten = app.state.groups.attach_work_to(p1_sid, land_work)
    finally:
        app.state.groups._groups[group["id"]] = orig
    assert ready_rewritten.next is not None and ready_rewritten.next.do == "land_group"
    assert ready_rewritten.also == [OtherStep(do="show_checks", title=words.SHOW_CHECKS)]

    # Both HTTP land route and direct WorkLander.start() refuse while group is unlanded.
    assert client.post(f"/api/sessions/{p1_sid}/land", json={}).status_code == 409
    session = client.portal.call(app.state.db.get_session, p1_sid)
    assert session is not None
    with pytest.raises(GitProblem, match=words.GROUP_PART_LAND_BLOCKED):
        client.portal.call(app.state.work.lander.start, session, None)


def test_land_survives_project_values_error_and_start_reconciles_persisted_states(
    db_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Part 1: land() falls back to loaded values when _project_values fails in except.
    with TestClient(_make_app(db_path, repo), client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        app = client.app
        _set_agent(app, "codex", "Codex", "ready")
        _stub_start(app, monkeypatch)
        assert client.portal is not None

        secret = "sk-proj-LandFallbackSecret42"
        (repo / ".env").write_text(f"API_KEY={secret}\n")

        g1 = client.post(
            "/api/groups",
            json={
                "project": str(repo),
                "title": "Fallback values",
                "parts": [{"id": "p1", "title": "One", "agent_id": "codex"}],
            },
        ).json()
        s1 = client.post(f"/api/groups/{g1['id']}/start").json()
        p1_sid = s1["parts"][0]["session_id"]
        c1 = Path(client.get(f"/api/sessions/{p1_sid}").json()["session"]["workspace_path"])
        (c1 / "unmerged.txt").write_text("not in main yet\n")
        _finish_part(db_path, p1_sid)
        client.portal.call(app.state.work.tell, p1_sid)
        _wait_group(client, g1["id"], lambda g: g["state"] == "ready")

        async def fail_land(*args: Any, **kwargs: Any) -> str:
            raise GitProblem(f"merge failed {secret}")

        real_project_values = groups_mod._project_values
        calls = 0

        async def fail_second_project_values(project: str) -> Any:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise GitProblem("git timeout")
            return await real_project_values(project)

        monkeypatch.setattr(app.state.work.lander, "land_branch", fail_land)
        monkeypatch.setattr(groups_mod, "_project_values", fail_second_project_values)
        reply = client.post(f"/api/groups/{g1['id']}/land")
        assert reply.status_code == 409
        after_fail = client.get(f"/api/groups/{g1['id']}").json()
        assert after_fail["state"] == "failed"
        assert secret not in (after_fail["error"] or "")
        assert "(hidden: API_KEY)" in (after_fail["error"] or "")

        # Part 2: prepare a "landing" group not yet merged into main.
        with sqlite3.connect(db_path) as conn:
            conn.execute("UPDATE plan_groups SET state = 'landing' WHERE id = ?", (g1["id"],))
            conn.commit()

        # Part 3: prepare a "landing" group already merged into main.
        g2 = client.post(
            "/api/groups",
            json={
                "project": str(repo),
                "title": "Already merged landing",
                "parts": [{"id": "p1", "title": "Add file", "agent_id": "codex"}],
            },
        ).json()
        s2 = client.post(f"/api/groups/{g2['id']}/start").json()
        p2_sid = s2["parts"][0]["session_id"]
        c2 = Path(client.get(f"/api/sessions/{p2_sid}").json()["session"]["workspace_path"])
        (c2 / "already.txt").write_text("merged\n")
        _finish_part(db_path, p2_sid)
        client.portal.call(app.state.work.tell, p2_sid)
        _wait_group(client, g2["id"], lambda g: g["state"] == "ready")
        row2 = client.portal.call(app.state.groups._load_group, g2["id"])
        assert row2 is not None and row2.integration_copy is not None
        g2_copy = Path(row2.integration_copy)
        git(repo, "merge", "--no-ff", "-qm", "Pre-restart merge", row2.integration_branch)
        with sqlite3.connect(db_path) as conn:
            conn.execute("UPDATE plan_groups SET state = 'landing' WHERE id = ?", (g2["id"],))
            conn.commit()

        # Part 4: prepare a "working" group whose first part finishes right before restart.
        g3 = client.post(
            "/api/groups",
            json={
                "project": str(repo),
                "title": "Resume working",
                "parts": [
                    {"id": "p1", "title": "First", "agent_id": "codex"},
                    {"id": "p2", "title": "Second", "agent_id": "codex", "after": ["p1"]},
                ],
            },
        ).json()
        s3 = client.post(f"/api/groups/{g3['id']}/start").json()
        _finish_part(db_path, s3["parts"][0]["session_id"])

        g1_id, g2_id, g3_id = g1["id"], g2["id"], g3["id"]

    async def fake_class_send(
        self: Any,
        session_id: str,
        content: str,
        images: list[str] | None = None,
        *,
        asked: Any = None,
    ) -> None:
        return None

    monkeypatch.setattr(AgentRunner, "handle_user_message", fake_class_send)
    with TestClient(_make_app(db_path, repo), client=("127.0.0.1", 50000)) as restarted:
        restarted.headers["Authorization"] = f"Bearer {KEY}"
        _set_agent(restarted.app, "codex", "Codex", "ready")

        rec1 = restarted.get(f"/api/groups/{g1_id}").json()
        assert rec1["state"] == "failed"
        assert rec1["error"] == words.LANDING_INTERRUPTED
        assert words.LANDING_INTERRUPTED.rstrip(".") in rec1["line"]

        rec2 = restarted.get(f"/api/groups/{g2_id}").json()
        assert rec2["state"] == "landed"
        assert all(part["stage"] == "landed" for part in rec2["parts"])
        assert not g2_copy.exists()
        assert not restarted.app.state.groups.blocks_session(p2_sid)

        resumed = _wait_group(restarted, g3_id, lambda g: g["parts"][1]["stage"] == "working")
        assert resumed["parts"][0]["stage"] == "merged"


def test_group_rejects_secret_model_id_and_invalid_source_session_id(
    client: TestClient, db_path: Path, repo: Path
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")
    env_secret = "sk-proj-EnvModelSecret112233"
    (repo / ".env").write_text(f"OPENAI_API_KEY={env_secret}\n")

    bad_model = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Bad model",
            "parts": [{"id": "p1", "title": "One", "agent_id": "codex", "model_id": env_secret}],
        },
    )
    assert bad_model.status_code == 409
    assert bad_model.json()["detail"] == words.GROUP_SECRET_IN_FIELD

    bad_source = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Bad source secret",
            "source_session_id": env_secret,
            "parts": [{"id": "p1", "title": "One", "agent_id": "codex"}],
        },
    )
    assert bad_source.status_code == 409
    assert bad_source.json()["detail"] == words.GROUP_SECRET_IN_FIELD

    missing_source = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Missing source",
            "source_session_id": "no-such-session",
            "parts": [{"id": "p1", "title": "One", "agent_id": "codex"}],
        },
    )
    assert missing_source.status_code == 409
    assert missing_source.json()["detail"] == words.GROUP_NEED_SOURCE

    with sqlite3.connect(db_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM plan_groups").fetchone()[0]
    assert count == 0

    real_session = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    ok = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Good source",
            "source_session_id": real_session["id"],
            "parts": [{"id": "p1", "title": "One", "agent_id": "codex"}],
        },
    )
    assert ok.status_code == 200
    assert ok.json()["source_session_id"] == real_session["id"]

    bad_patch_model = client.patch(
        f"/api/groups/{ok.json()['id']}",
        json={"parts": [{"id": "p1", "title": "One", "agent_id": "codex", "model_id": env_secret}]},
    )
    assert bad_patch_model.status_code == 409
    assert bad_patch_model.json()["detail"] == words.GROUP_SECRET_IN_FIELD


def test_part_id_normalization_maps_after_and_rejects_duplicate_explicit_ids(
    client: TestClient, repo: Path
) -> None:
    app = client.app
    _set_agent(app, "codex", "Codex", "ready")

    mapped = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Mapped IDs",
            "parts": [
                {"id": "step 2", "title": "Use", "agent_id": "codex", "after": ["step 1"]},
                {"id": "step 1", "title": "Parse", "agent_id": "codex"},
            ],
        },
    )
    assert mapped.status_code == 200
    p_use, p_parse = mapped.json()["parts"]
    assert p_use["id"] == "step-2"
    assert p_parse["id"] == "step-1"
    assert p_use["after"] == ["step-1"]

    dup = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Duplicate",
            "parts": [
                {"id": "p1", "title": "A", "agent_id": "codex"},
                {"id": "p1", "title": "B", "agent_id": "codex"},
            ],
        },
    )
    assert dup.status_code == 409
    assert dup.json()["detail"] == words.GROUP_DUPLICATE_PART

    colliding = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Colliding",
            "parts": [
                {"id": "step 1", "title": "A", "agent_id": "codex"},
                {"id": "step/1", "title": "B", "agent_id": "codex"},
            ],
        },
    )
    assert colliding.status_code == 409
    assert colliding.json()["detail"] == words.GROUP_DUPLICATE_PART

    auto_and_explicit = client.post(
        "/api/groups",
        json={
            "project": str(repo),
            "title": "Auto plus explicit",
            "parts": [
                {"title": "Auto first", "agent_id": "codex"},
                {"id": "p1", "title": "Explicit p1", "agent_id": "codex"},
            ],
        },
    )
    assert auto_and_explicit.status_code == 200
    ids = [part["id"] for part in auto_and_explicit.json()["parts"]]
    assert len(set(ids)) == 2
    assert ids[1] == "p1"
