"""Tests for night shift runner, tainting, journal recovery, morning report, notifications, and 20-task night."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from hypergravity_server import git_work, words
from hypergravity_server.agent import (
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
)
from hypergravity_server.config import ServerConfig, encode_key
from hypergravity_server.db import Database, utc_now
from hypergravity_server.devices import Devices
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import Nets, set_global_source, set_global_values
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import (
    ApprovalRequest,
    Asked,
    ChatMessage,
    LastRun,
    SessionSummary,
    UserQuestion,
)
from hypergravity_server.night_power import PowerProbe
from hypergravity_server.night_report import _proof_for, build_morning_report, load_morning_report
from hypergravity_server.night_runner import NightRunner, taint_sources_for_task
from hypergravity_server.night_store import OWNER_KIND_NIGHT, NightStore
from hypergravity_server.noise import public
from hypergravity_server.notifications import Notifications, PushRegistrationRequest
from hypergravity_server.projects import ChosenCheck, Project, Projects
from hypergravity_server.rules_store import WEBHOOK_GLOBAL_SOURCE, RulesStore
from hypergravity_server.work import CheckResult, Facts, GuardFinding, Landed, WorkRecord
from hypergravity_server.work_details import Guard, Limit
from hypergravity_server.work_keeper import WorkKeeper
from tests.test_notifications import APNS_TOKEN, FakePushServer, FakeRelayControl, _decrypt_box


def _git(folder: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=folder,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "test@localhost")
    _git(path, "config", "user.name", "Test")
    (path / "app.py").write_text("base = 1\n", encoding="utf-8")
    (path / "test_app.py").write_text(
        "def test_ok():\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "init")
    return Path(os.path.realpath(path))


def _all_db_bytes(db: Database) -> bytes:
    data = db.db_path.read_bytes()
    wal = db.db_path.with_name(db.db_path.name + "-wal")
    if wal.exists():
        data += wal.read_bytes()
    return data


def _healthy_probe(
    *,
    disk_gb: float = 42.0,
    batt: str = "Now drawing from 'AC Power'\n -InternalBattery-0\t100%; charged",
    therm: str = "nominal",
    mem_avail: float = 16.0,
    idle: float = 600.0,
    disk_fn: Callable[[str | Path], float | None] | None = None,
    batt_fn: Callable[[], str | None] | None = None,
) -> PowerProbe:
    return PowerProbe(
        disk_reader=disk_fn or (lambda _p: disk_gb),
        battery_reader=batt_fn or (lambda: batt),
        thermal_reader=lambda: therm,
        memory_reader=lambda: {
            "memory_total_gb": 36.0,
            "memory_used_gb": 36.0 - mem_avail,
            "memory_available_gb": mem_avail,
            "swap_used_gb": 0.0,
            "is_memory_short": False,
        },
        idle_reader=lambda: idle,
        presence_reader=lambda: False,
    )


class FakeEngine:
    """In-memory stand-in for the Swift engine binary."""

    def __init__(self) -> None:
        self.is_there = True
        self.on_change: Callable[[str], None] | None = None
        self.watched: list[str] = []
        self.trees: dict[str, str] = {}
        self.files: dict[str, list[str]] = {}
        self.stats: dict[str, tuple[int, int]] = {}
        self.clashes: dict[str, list[str]] = {}
        self.results: dict[str, list[dict[str, Any]]] = {}
        self.check_outcomes: dict[tuple[str, str], dict[str, Any]] = {}
        self.run_check_calls: list[tuple[str, str]] = []

    def _key(self, path: str) -> str:
        return os.path.realpath(path)

    def _tree_for(self, path: str) -> str:
        key = self._key(path)
        if key in self.trees:
            return self.trees[key]
        if os.path.isdir(key):
            try:
                # The guard rebuilds this Git tree and verifies its identity.
                with tempfile.TemporaryDirectory() as scratch:
                    env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index"),
                           "GIT_OBJECT_DIRECTORY": scratch}
                    _git(Path(key), "add", "-A", env=env)
                    return _git(Path(key), "write-tree", env=env)
            except subprocess.CalledProcessError:
                pass
        return "tree-default"

    async def watch(self, folders: list[str]) -> None:
        self.watched = list(folders)

    async def close(self) -> None:
        return None

    async def ask(
        self,
        what: str,
        limit: float | None = 60,
        on_event: Callable[[str, str], None] | None = None,
        **given: Any,
    ) -> dict[str, Any]:
        folder = str(given.get("path") or "")
        key = self._key(folder)
        if what == "touched":
            return {
                "is_repo": True,
                "root": key,
                "tip": _git(Path(key), "rev-parse", "HEAD") if os.path.isdir(key) else "tip-1",
                "gone": [],
                "files": list(self.files.get(key, ())),
                "committed": [],
            }
        if what == "facts":
            tree = self._tree_for(key)
            tip = _git(Path(key), "rev-parse", "HEAD") if os.path.isdir(key) else "tip-1"
            changed = list(self.files.get(key, ()))
            if not changed and os.path.isdir(key):
                try:
                    status = _git(Path(key), "status", "--porcelain")
                    changed = [line[3:].strip() for line in status.splitlines() if line.strip()]
                except subprocess.CalledProcessError:
                    changed = []
            added, removed = self.stats.get(key, (len(changed), 0))
            return {
                "is_repo": True,
                "project": None,
                "branch": "hyg/night",
                "is_own_folder": True,
                "target": given.get("target") or "main",
                "target_tip": tip,
                "tip": tip,
                "tree": tree,
                "base": given.get("from") or tip,
                "files": [{"path": p} for p in changed],
                "more_files": 0,
                "added": added,
                "removed": removed,
                "open_files": len(changed),
                "commits": 0,
                "ahead": 0,
                "behind": 0,
                "remote": None,
                "unpushed": 0,
                "clash": list(self.clashes.get(key, ())),
                "same_files": [],
                "results": list(self.results.get(key, ())),
                "landed": {
                    "state": "open",
                    "lines": 0,
                    "missing": 0,
                    "changed": 0,
                    "is_complete": True,
                    "is_replaced": False,
                },
            }
        if what == "run_check":
            check_id = str(given["check"])
            name = str(given["name"])
            tree = self._tree_for(key)
            self.run_check_calls.append((key, check_id))
            custom = self.check_outcomes.get((key, check_id)) or self.check_outcomes.get(("*", check_id))
            if custom is not None:
                result = {"check": check_id, "name": name, "tree": tree, "where": "copy", **custom}
            else:
                result = {
                    "check": check_id,
                    "name": name,
                    "state": "passed",
                    "is_counted": True,
                    "passed": 4,
                    "failed": 0,
                    "skipped": 0,
                    "seconds": 0.05,
                    "started_at": utc_now(),
                    "ended_at": utc_now(),
                    "where": "copy",
                    "tree": tree,
                }
            bucket = self.results.setdefault(key, [])
            bucket[:] = [r for r in bucket if r.get("check") != check_id]
            bucket.append(result)
            return result
        if what == "clashes":
            return {"clashes": []}
        raise AssertionError(f"Unexpected engine call: {what}")


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_global_values(None)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    trash = home / "Trash"
    trash.mkdir(exist_ok=True)
    monkeypatch.setenv("HYPERGRAVITY_DB", str(home / "test.db"))
    monkeypatch.setenv("HYPERGRAVITY_TRASH", str(trash))
    monkeypatch.setenv("HYPERGRAVITY_ENGINE", "none")
    yield
    set_global_values(None)
    set_global_source(WEBHOOK_GLOBAL_SOURCE, None)


def _make_stack(
    tmp_path: Path,
    *,
    db_path: Path | None = None,
    engine: Any | None = None,
    probe: PowerProbe | None = None,
    notifications: Notifications | None = None,
    config: ServerConfig | None = None,
) -> tuple[Database, RulesStore, NightStore, AgentRunner, Projects, WorkKeeper, NightRunner]:
    db = Database(db_path or (tmp_path / "home" / "test.db"))
    rules_store = RulesStore(db)
    lm = LMStudioClient(base_url="http://127.0.0.1:9")
    agent = AgentRunner(
        db=db,
        lmstudio=lm,
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    store = NightStore(db, rules_store=rules_store, nets=agent.nets)
    projects = Projects(db)
    keeper = WorkKeeper(agent, engine if engine is not None else FakeEngine(), projects)
    if notifications is not None:
        keeper.notifications = notifications
    runner = NightRunner(
        agent=agent,
        keeper=keeper,
        store=store,
        projects=projects,
        probe=probe or _healthy_probe(),
        notifications=notifications,
        poll_interval=0.01,
    )
    return db, rules_store, store, agent, projects, keeper, runner


async def _complete_session(
    db: Database,
    agent: AgentRunner,
    keeper: WorkKeeper,
    session_id: str,
    *,
    outcome: str = "completed",
    detail: str | None = None,
    reply: str = "Done.",
) -> None:
    started = utc_now()
    await db.begin_run(session_id, started)
    await db.add_message(
        ChatMessage(
            id=f"asst-{session_id}-{time_nonce()}",
            session_id=session_id,
            role="assistant",
            content=reply,
            created_at=utc_now(),
        )
    )
    last_run = await db.end_run(session_id, outcome, detail)  # type: ignore[arg-type]
    if last_run is not None:
        await agent.broadcaster.broadcast(
            session_id,
            {
                "type": "status",
                "state": "idle",
                "detail": "",
                "started_at": None,
                "last_run": last_run.model_dump(),
            },
        )
    session = await db.get_session(session_id)
    if session is not None:
        work = keeper.work_for(agent.with_status(session))
        if keeper.night is not None and keeper.night.tracks(session_id):
            await keeper.night.on_work(session, work)


_NONCE = 0


def time_nonce() -> int:
    global _NONCE
    _NONCE += 1
    return _NONCE


# ---------------------------------------------------------------------------
# Copy isolation, policy, taint before turn 1, dispatching journal write
# ---------------------------------------------------------------------------


async def test_night_runs_in_own_copy_with_policy_and_never_lands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    main_before = _git(repo, "rev-parse", "main")
    engine = FakeEngine()
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path, engine=engine)
    await db.init()
    await projects.change(
        str(repo),
        checks=[ChosenCheck(id="pytest", name="pytest", command="pytest").model_dump()],
        checks_by_itself=False,
    )

    for forbidden in ("bring_back", "push", "open_pull_request"):
        async def _boom(*_args: Any, _name: str = forbidden, **_kwargs: Any) -> None:
            raise AssertionError(f"Night shift must never call {_name}")

        monkeypatch.setattr(git_work, forbidden, _boom)

    t1 = await store.add_task(
        project=str(repo),
        prompt="Update app value",
        agent_mode="agent",
        sandbox_policy="workspace",
        auto_approve=True,
        assigned_agent="local",
    )
    t2 = await store.add_task(
        project=str(repo),
        prompt="Run explicit auto task",
        agent_mode="auto",
        sandbox_policy="workspace",
        auto_approve=True,
        assigned_agent="codex",
    )
    seen_sessions: dict[str, dict[str, Any]] = {}

    async def fake_handle(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        session = await db.get_session(session_id)
        assert session is not None
        assert session.is_in_copy is True
        assert os.path.realpath(session.workspace_path) != os.path.realpath(repo)
        assert keeper.live(session_id).checks_follow is True
        seen_sessions[session_id] = {
            "agent_mode": session.agent_mode,
            "bypass": session.bypass,
            "sandbox_policy": session.sandbox_policy,
            "auto_approve": session.auto_approve,
            "copy_path": session.workspace_path,
            "agent_id": session.agent_id,
        }
        await db.add_message(
            ChatMessage(
                id=f"u-{session_id}",
                session_id=session_id,
                role="user",
                content=content,
                asked=asked,
                created_at=utc_now(),
            )
        )
        copy_dir = Path(session.workspace_path)
        (copy_dir / "app.py").write_text(f"base = 2\n# {content}\n", encoding="utf-8")
        engine.stats[os.path.realpath(copy_dir)] = (2, 1)
        await _complete_session(db, agent, keeper, session_id)

    monkeypatch.setattr(agent, "handle_user_message", fake_handle)
    report = await runner.start()
    assert report is not None
    assert len(report.ready) == 2
    assert report.needs_you == []
    assert report.not_done == []
    assert _git(repo, "rev-parse", "main") == main_before
    assert (repo / "app.py").read_text(encoding="utf-8") == "base = 1\n"

    assert not any(v["bypass"] for v in seen_sessions.values())
    modes = {(v["agent_id"], v["agent_mode"], v["sandbox_policy"], v["auto_approve"]) for v in seen_sessions.values()}
    assert modes == {
        ("local", "auto", "workspace", True),
        ("codex", "auto", "workspace", True),
    }

    # Unrestricted policy injected directly in SQLite is refused by NightRunner.
    bad = await store.add_task(project=str(repo), prompt="Unsafe")
    async with db._connect() as conn:
        await conn.execute("UPDATE night_tasks SET sandbox_policy = 'unrestricted' WHERE id = ?", (bad["id"],))
        await conn.commit()
    shift_bad = await store.create_shift(state="draft")
    await store.update_task(str(bad["id"]), shift_id=str(shift_bad["id"]))
    bad_report = await runner.start(str(shift_bad["id"]))
    assert bad_report is not None
    assert [item.task_id for item in bad_report.not_done] == [bad["id"]]
    assert bad_report.not_done[0].reason == words.NIGHT_RESTRICTED_SANDBOX
    await runner.close()
    await keeper.close()


async def test_issue_and_pr_taint_applied_before_turn_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path)
    await db.init()

    t_issue = await store.add_task(
        project=str(repo),
        prompt="Fix the timeout bug from the tracker",
        source="issue",
        source_ref="harbor-api#12",
        agent_mode="auto",
    )
    t_pr = await store.add_task(
        project=str(repo),
        prompt="Apply feedback from https://github.com/org/harbor-api/pull/42 and PR #9",
        source="composer",
        agent_mode="auto",
    )
    observed_taint: dict[str, list[str]] = {}
    observed_dispatch: dict[str, tuple[str, int, str, list[str]]] = {}

    async def fake_handle(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        observed_taint[content] = keeper.tainted_by(session_id)
        loaded_work = await db.load_work()
        rec = WorkRecord.model_validate_json(loaded_work[session_id])
        assert rec.tainted_by == keeper.tainted_by(session_id)
        tasks = await store.list_tasks()
        matched = next(t for t in tasks if t["session_id"] == session_id)
        runs = await rules_store.list_runs(owner_kind=OWNER_KIND_NIGHT, owner_id=str(matched["id"]))
        events = await rules_store.list_journal_events(owner_kind=OWNER_KIND_NIGHT, owner_id=str(matched["id"]))
        observed_dispatch[content] = (
            str(matched["state"]),
            int(matched["dispatch_msg_count"]),
            str(runs[0]["state"]),
            [str(ev["event_kind"]) for ev in events],
        )
        assert keeper.live(session_id).checks_follow is True
        await db.add_message(
            ChatMessage(id=f"u-{session_id}", session_id=session_id, role="user", content=content, created_at=utc_now())
        )
        await _complete_session(db, agent, keeper, session_id)

    monkeypatch.setattr(agent, "handle_user_message", fake_handle)
    report = await runner.start()
    assert report is not None
    assert len(report.ready) == 2

    assert observed_taint[t_issue["prompt"]] == ["issue:harbor-api#12"]
    assert "pr:org/harbor-api#42" in observed_taint[t_pr["prompt"]]
    assert "pr:harbor-api#9" in observed_taint[t_pr["prompt"]]

    for prompt in (t_issue["prompt"], t_pr["prompt"]):
        task_state, msg_count, run_state, event_kinds = observed_dispatch[prompt]
        assert task_state == "dispatching"
        assert msg_count == 0
        assert run_state == "dispatching"
        assert "dispatching" in event_kinds

    # Confirm t5-2c enforcement: tainted auto session still asks approval for run_command.
    tainted_session_id = str((await store.get_task(str(t_issue["id"])))["session_id"])
    tainted_session = await db.get_session(tainted_session_id)
    assert tainted_session is not None and tainted_session.agent_mode == "auto"
    assert keeper.is_tainted(tainted_session_id) is True
    assert agent.is_always_allowed(tainted_session, "pytest") is False
    await runner.close()
    await keeper.close()


# ---------------------------------------------------------------------------
# Restart recovery state machine
# ---------------------------------------------------------------------------


async def test_recover_uses_load_open_runs_night_and_dispatch_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path)
    await db.init()

    rule_run = await rules_store.create_run(
        owner_kind="rule", owner_id="r-1", rule_id="r-1", trigger_kind="schedule", state="running"
    )
    shift = await store.get_or_create_draft_shift()
    sid_shift = str(shift["id"])

    # 1. queued stays queued
    t_queued = await store.add_task(project=str(repo), prompt="Still queued")

    # 2. session_created transitions to dispatching before handle_user_message
    t_created = await store.add_task(project=str(repo), prompt="Created copy")
    s_created_id = "sess-created"
    c_created = await git_work.make_copy(str(repo), s_created_id)
    s_created = await db.create_session(
        session_id=s_created_id, title="Created", workspace_path=c_created, copy_of=str(repo), model_id="m"
    )
    await keeper.created(s_created)
    await db.add_message(
        ChatMessage(id="prior-c", session_id=s_created_id, role="user", content="prior", created_at=utc_now())
    )
    await store.start_task_run(
        str(t_created["id"]), session_id=s_created_id, copy_path=c_created, state="session_created"
    )

    # 3. dispatching WITH user message past dispatch_msg_count -> NEVER double-sends
    t_sent = await store.add_task(project=str(repo), prompt="Already dispatched")
    s_sent_id = "sess-sent"
    c_sent = await git_work.make_copy(str(repo), s_sent_id)
    s_sent = await db.create_session(
        session_id=s_sent_id, title="Sent", workspace_path=c_sent, copy_of=str(repo), model_id="m"
    )
    await keeper.created(s_sent)
    r_sent = await store.start_task_run(
        str(t_sent["id"]), session_id=s_sent_id, copy_path=c_sent, state="session_created"
    )
    await store.mark_dispatching(
        str(t_sent["id"]), run_id=str(r_sent["run_id"]), session_id=s_sent_id, copy_path=c_sent
    )
    await db.add_message(
        ChatMessage(id="msg-sent", session_id=s_sent_id, role="user", content="Already dispatched", created_at=utc_now())
    )
    await db.begin_run(s_sent_id, utc_now())
    await db.end_run(s_sent_id, "completed")

    # 4. dispatching WITH NO user message past dispatch_msg_count -> sends once
    t_unsent = await store.add_task(project=str(repo), prompt="Dispatch unsent")
    s_unsent_id = "sess-unsent"
    c_unsent = await git_work.make_copy(str(repo), s_unsent_id)
    s_unsent = await db.create_session(
        session_id=s_unsent_id, title="Unsent", workspace_path=c_unsent, copy_of=str(repo), model_id="m"
    )
    await keeper.created(s_unsent)
    r_unsent = await store.start_task_run(
        str(t_unsent["id"]), session_id=s_unsent_id, copy_path=c_unsent, state="session_created"
    )
    await store.mark_dispatching(
        str(t_unsent["id"]), run_id=str(r_unsent["run_id"]), session_id=s_unsent_id, copy_path=c_unsent
    )

    # 5. Terminal task with lingering open rule_runs row -> closed, never re-run
    t_done = await store.add_task(project=str(repo), prompt="Already ready")
    await store.start_task_run(str(t_done["id"]), session_id="sess-done", copy_path=str(repo), state="running")
    await store.update_task(str(t_done["id"]), state="ready")

    open_calls: list[str] = []
    real_load = rules_store.load_open_runs

    async def spy_load(owner_kind: str) -> list[dict[str, Any]]:
        open_calls.append(owner_kind)
        return await real_load(owner_kind)

    monkeypatch.setattr(rules_store, "load_open_runs", spy_load)

    sent_calls: list[tuple[str, str]] = []
    dispatch_counts_at_send: dict[str, int] = {}

    async def fake_handle(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        sent_calls.append((session_id, content))
        if session_id == s_created_id:
            row = await store.get_task(str(t_created["id"]))
            assert row is not None
            assert row["state"] == "dispatching"
            dispatch_counts_at_send[session_id] = int(row["dispatch_msg_count"])
        await db.add_message(
            ChatMessage(id=f"u-{session_id}-x", session_id=session_id, role="user", content=content, created_at=utc_now())
        )
        await _complete_session(db, agent, keeper, session_id)

    monkeypatch.setattr(agent, "handle_user_message", fake_handle)
    summary = await runner.recover()
    assert open_calls == ["night"]
    assert t_created["id"] in summary.dispatched
    assert t_unsent["id"] in summary.dispatched
    assert t_sent["id"] in summary.ready
    assert t_done["id"] in summary.closed_terminal
    assert [sid for sid, _ in sent_calls] == [s_created_id, s_unsent_id]
    assert dispatch_counts_at_send[s_created_id] == 1
    assert (await store.get_task(str(t_queued["id"])))["state"] == "queued"
    assert (await store.get_task(str(t_done["id"])))["state"] == "ready"
    assert (await rules_store.get_run(str(rule_run["run_id"])))["ended_at"] is None
    assert (await store.get_shift(sid_shift)) is not None
    await runner.close()
    await keeper.close()


async def test_recover_running_asks_checks_guard_clash_outcomes_and_checking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    engine = FakeEngine()
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path, engine=engine)
    await db.init()
    check_pytest = ChosenCheck(id="pytest", name="pytest", command="pytest")
    check_lint = ChosenCheck(id="lint", name="lint", command="ruff check")
    await projects.change(str(repo), checks=[check_pytest.model_dump(), check_lint.model_dump()])

    async def seed_running(label: str) -> tuple[dict[str, Any], SessionSummary, Path, dict[str, Any]]:
        task = await store.add_task(project=str(repo), prompt=label)
        sid = f"sess-{label}"
        copy_path = Path(await git_work.make_copy(str(repo), sid))
        session = await db.create_session(
            session_id=sid, title=label, workspace_path=str(copy_path), copy_of=str(repo), model_id="m"
        )
        await keeper.created(session)
        run = await store.start_task_run(str(task["id"]), session_id=sid, copy_path=str(copy_path), state="running")
        await store.update_task(str(task["id"]), run_started_at="2026-12-26T01:00:00Z")
        return task, session, copy_path, run

    # A. Cancelled approval after reconcile_startup -> needs_you, copy intact
    t_ap, s_ap, c_ap, _ = await seed_running("ap")
    (c_ap / "kept.txt").write_text("keep approval line\n", encoding="utf-8")
    await db.create_approval(
        ApprovalRequest(
            id="ap-1",
            session_id=s_ap.id,
            tool_call_id="tc-1",
            tool_name="run_command",
            summary="Waiting to run `rm -rf build`",
            arguments_json='{"command": "rm -rf build"}',
            command="rm -rf build",
            created_at="2026-12-26T01:05:00Z",
        )
    )

    # B. Cancelled question after reconcile_startup -> needs_you, copy intact
    t_q, s_q, c_q, _ = await seed_running("q")
    (c_q / "kept.txt").write_text("keep question line\n", encoding="utf-8")
    await db.create_question(
        UserQuestion(
            id="q-1",
            session_id=s_q.id,
            tool_call_id="tc-2",
            question="Which value for empty tax?",
            options=["0", "null"],
            created_at="2026-12-26T01:05:00Z",
        )
    )

    # C. Saved pending_kind/pending_text -> needs_you
    t_saved, s_saved, _, _ = await seed_running("saved")
    await store.update_task(str(t_saved["id"]), pending_kind="secret", pending_text="Waiting for API_KEY")

    # D. Completed with ALL chosen checks passed + guard_tree matching -> ready
    t_ready, s_ready, c_ready, _ = await seed_running("ready")
    (c_ready / "app.py").write_text("base = 2\n", encoding="utf-8")
    tree_ready = engine._tree_for(str(c_ready))
    engine.results[os.path.realpath(c_ready)] = [
        {"check": "pytest", "name": "pytest", "state": "passed", "is_counted": True, "passed": 5, "tree": tree_ready},
        {"check": "lint", "name": "lint", "state": "passed", "is_counted": False, "passed": 0, "tree": tree_ready},
    ]
    rec_ready = keeper.record_of(s_ready.id)
    assert rec_ready is not None
    rec_ready.guard_tree = tree_ready
    rec_ready.facts = Facts(
        is_repo=True,
        files=1,
        added=1,
        removed=1,
        open_files=1,
        tree=tree_ready,
        results=[CheckResult(**r) for r in engine.results[os.path.realpath(c_ready)]],
        landed=Landed(state="open", is_complete=True),
    )
    await keeper.save(s_ready.id)
    await db.begin_run(s_ready.id, "2026-12-26T01:01:00Z")
    await db.end_run(s_ready.id, "completed")

    # E. Completed with only 1 of 2 checks -> enters checking, runs ONLY missing lint, settles ready
    t_check, s_check, c_check, _ = await seed_running("check")
    (c_check / "app.py").write_text("base = 3\n", encoding="utf-8")
    tree_check = engine._tree_for(str(c_check))
    engine.results[os.path.realpath(c_check)] = [
        {"check": "pytest", "name": "pytest", "state": "passed", "is_counted": True, "passed": 5, "tree": tree_check},
    ]
    rec_check = keeper.record_of(s_check.id)
    assert rec_check is not None
    rec_check.guard_tree = tree_check
    rec_check.facts = Facts(
        is_repo=True,
        files=1,
        added=1,
        removed=1,
        open_files=1,
        tree=tree_check,
        results=[CheckResult(**r) for r in engine.results[os.path.realpath(c_check)]],
        landed=Landed(state="open", is_complete=True),
    )
    await keeper.save(s_check.id)
    await db.begin_run(s_check.id, "2026-12-26T01:01:00Z")
    await db.end_run(s_check.id, "completed")

    # F. Clear tests_guard finding -> needs_you (tests_bent)
    t_bent, s_bent, c_bent, _ = await seed_running("bent")
    (c_bent / "app.py").write_text("base = 4\n", encoding="utf-8")
    tree_bent = engine._tree_for(str(c_bent))
    rec_bent = keeper.record_of(s_bent.id)
    assert rec_bent is not None
    rec_bent.guard_tree = tree_bent
    rec_bent.guard_findings = [
        GuardFinding(id="g1", path="test_app.py", name="test_ok", kind="removed", clear=True)
    ]
    rec_bent.facts = Facts(is_repo=True, files=1, tree=tree_bent, landed=Landed(state="open", is_complete=True))
    await keeper.save(s_bent.id)
    await db.begin_run(s_bent.id, "2026-12-26T01:01:00Z")
    await db.end_run(s_bent.id, "completed")

    # G. Clash with main -> needs_you (clash)
    t_clash, s_clash, c_clash, _ = await seed_running("clash")
    (c_clash / "app.py").write_text("base = 5\n", encoding="utf-8")
    engine.clashes[os.path.realpath(c_clash)] = ["app.py"]
    rec_clash = keeper.record_of(s_clash.id)
    assert rec_clash is not None
    rec_clash.facts = Facts(
        is_repo=True, files=1, target="main", clash=["app.py"], landed=Landed(state="open", is_complete=True)
    )
    await keeper.save(s_clash.id)
    await db.begin_run(s_clash.id, "2026-12-26T01:01:00Z")
    await db.end_run(s_clash.id, "completed")

    # H. Record guard -> needs_you (guard)
    t_guard, s_guard, _, _ = await seed_running("guard")
    rec_guard = keeper.record_of(s_guard.id)
    assert rec_guard is not None
    rec_guard.guard = Guard(kind="same_error", count=4, at="2026-12-26T02:14:00Z")
    await keeper.save(s_guard.id)

    # I. Error without uncommitted -> not_done; cut_off with uncommitted -> needs_you; limit without uncommitted -> not_done
    t_err, s_err, _, _ = await seed_running("err")
    await db.begin_run(s_err.id, "2026-12-26T01:01:00Z")
    await db.end_run(s_err.id, "error", "Connection reset.")

    t_cut, s_cut, c_cut, _ = await seed_running("cut")
    (c_cut / "draft.txt").write_text("half written\n", encoding="utf-8")
    await db.begin_run(s_cut.id, "2026-12-26T01:01:00Z")
    await db.end_run(s_cut.id, "cut_off")

    t_lim, s_lim, _, _ = await seed_running("lim")
    rec_lim = keeper.record_of(s_lim.id)
    assert rec_lim is not None
    rec_lim.limit = Limit(agent="codex", name="Codex")
    await keeper.save(s_lim.id)
    await db.begin_run(s_lim.id, "2026-12-26T01:01:00Z")
    await db.end_run(s_lim.id, "completed")

    # J. Failed chosen check -> needs_you (rounds_exhausted)
    t_failchk, s_failchk, c_failchk, _ = await seed_running("failchk")
    (c_failchk / "app.py").write_text("base = 9\n", encoding="utf-8")
    tree_failchk = engine._tree_for(str(c_failchk))
    engine.results[os.path.realpath(c_failchk)] = [
        {"check": "pytest", "name": "pytest", "state": "failed", "is_counted": True, "passed": 3, "failed": 1, "tree": tree_failchk},
    ]
    rec_failchk = keeper.record_of(s_failchk.id)
    assert rec_failchk is not None
    rec_failchk.guard_tree = tree_failchk
    rec_failchk.facts = Facts(
        is_repo=True,
        files=1,
        tree=tree_failchk,
        results=[CheckResult(**r) for r in engine.results[os.path.realpath(c_failchk)]],
        landed=Landed(state="open", is_complete=True),
    )
    await keeper.save(s_failchk.id)
    await db.begin_run(s_failchk.id, "2026-12-26T01:01:00Z")
    await db.end_run(s_failchk.id, "completed")

    await agent.reconcile_startup()
    await runner.recover()

    assert (await store.get_task(str(t_ap["id"])))["state"] == "needs_you"
    assert (await store.get_task(str(t_ap["id"])))["pending_kind"] == "approval"
    assert (c_ap / "kept.txt").read_text(encoding="utf-8") == "keep approval line\n"

    assert (await store.get_task(str(t_q["id"])))["state"] == "needs_you"
    assert (await store.get_task(str(t_q["id"])))["pending_kind"] == "question"
    assert "empty tax" in str((await store.get_task(str(t_q["id"])))["pending_text"])
    assert (c_q / "kept.txt").read_text(encoding="utf-8") == "keep question line\n"

    assert (await store.get_task(str(t_saved["id"])))["pending_kind"] == "secret"
    assert (await store.get_task(str(t_ready["id"])))["state"] == "ready"
    assert (await store.get_task(str(t_check["id"])))["state"] == "ready"
    assert (os.path.realpath(c_check), "lint") in engine.run_check_calls
    assert (os.path.realpath(c_check), "pytest") not in engine.run_check_calls
    assert (await store.get_task(str(t_bent["id"])))["pending_kind"] == "tests_bent"
    assert (await store.get_task(str(t_clash["id"])))["pending_kind"] == "clash"
    assert (await store.get_task(str(t_guard["id"])))["pending_kind"] == "guard"
    assert (await store.get_task(str(t_err["id"])))["state"] == "not_done"
    assert (await store.get_task(str(t_cut["id"])))["state"] == "needs_you"
    assert (await store.get_task(str(t_lim["id"])))["state"] == "not_done"
    assert (await store.get_task(str(t_failchk["id"])))["pending_kind"] == "rounds_exhausted"
    await runner.close()
    await keeper.close()


async def test_recover_interrupted_resumes_once_with_snapshot_and_checks_follow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path)
    await db.init()

    # Task 1: interrupted with uncommitted changes, resumed_count=0 -> resume once
    t1 = await store.add_task(project=str(repo), prompt="First run")
    s1_id = "r1-sess-resume"
    c1 = Path(await git_work.make_copy(str(repo), s1_id))
    (c1 / "wip.txt").write_text("line before crash\n", encoding="utf-8")
    s1 = await db.create_session(session_id=s1_id, title="Resume 1", workspace_path=str(c1), copy_of=str(repo), model_id="m")
    await keeper.created(s1)
    r1 = await store.start_task_run(str(t1["id"]), session_id=s1_id, copy_path=str(c1), state="running")
    await db.begin_run(s1_id, utc_now())

    # Task 2: interrupted with uncommitted changes, resumed_count=1 -> needs_you, never loops
    t2 = await store.add_task(project=str(repo), prompt="Second run")
    s2_id = "r2-sess-resume"
    c2 = Path(await git_work.make_copy(str(repo), s2_id))
    (c2 / "wip.txt").write_text("line already resumed\n", encoding="utf-8")
    s2 = await db.create_session(session_id=s2_id, title="Resume 2", workspace_path=str(c2), copy_of=str(repo), model_id="m")
    await keeper.created(s2)
    await store.start_task_run(str(t2["id"]), session_id=s2_id, copy_path=str(c2), state="running")
    await store.update_task(str(t2["id"]), resumed_count=1)
    await db.begin_run(s2_id, utc_now())

    await agent.reconcile_startup()

    calls: list[tuple[str, str, Asked | None, bool]] = []

    async def fake_handle(session_id: str, content: str, images: Any = None, *, asked: Asked | None = None) -> None:
        calls.append((session_id, content, asked, keeper.live(session_id).checks_follow))
        snap_ref = f"refs/hypergravity/{session_id}/night-recover-{str(r1['run_id'])[:8]}"
        assert _git(c1, "rev-parse", "--verify", snap_ref)
        with (c1 / "wip.txt").open("a", encoding="utf-8") as fh:
            fh.write("line after resume\n")
        await _complete_session(db, agent, keeper, session_id)

    monkeypatch.setattr(agent, "handle_user_message", fake_handle)
    summary = await runner.recover()
    assert summary.resumed == [t1["id"]]
    assert summary.needs_you == [t2["id"]]
    assert len(calls) == 1
    sid, msg, asked, checks_follow = calls[0]
    assert sid == s1_id
    assert msg == words.GO_ON_MESSAGE
    assert asked == Asked(do="go_on")
    assert checks_follow is True
    assert (await store.get_task(str(t1["id"])))["resumed_count"] == 1
    assert (await store.get_task(str(t1["id"])))["state"] == "ready"
    assert (c1 / "wip.txt").read_text(encoding="utf-8") == "line before crash\nline after resume\n"
    assert (await store.get_task(str(t2["id"])))["state"] == "needs_you"
    assert (c2 / "wip.txt").read_text(encoding="utf-8") == "line already resumed\n"
    await runner.close()
    await keeper.close()


# ---------------------------------------------------------------------------
# Scrubbing, morning report, and PushBox night_report notification
# ---------------------------------------------------------------------------


async def test_scrubs_night_rows_journal_report_and_push_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_old = "cobalt-old-998877-secret"
    heard_secret = "emerald-heard-665544-secret"
    query_secret = "night_q_secret_3322"
    assign_secret = "night_pw_8877"
    pem_header = "-----BEGIN PRIVATE KEY-----"

    repo = _make_repo(tmp_path / "billing")
    (repo / ".env").write_text(f"BILLING_TOKEN={env_old}\n", encoding="utf-8")

    mac_priv = X25519PrivateKey.generate()
    phone_priv = X25519PrivateKey.generate()
    secret = bytes(range(1, 33))
    phone_pub = public(phone_priv)
    dev_id = hashlib.sha256(phone_pub).hexdigest()[:16]
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        cfg = ServerConfig(
            token="test-token-value-12345",
            default_workspace=str(tmp_path),
            mac_key=encode_key(mac_priv.private_bytes_raw()),
            wormhole_url=fake.url,
            devices={
                dev_id: {
                    "key": encode_key(phone_pub),
                    "secret": encode_key(secret),
                    "name": "Test Phone",
                    "model": "iPhone",
                    "app": "2.0",
                    "paired_at": utc_now(),
                    "last_seen": utc_now(),
                }
            },
        )
        db = Database(tmp_path / "home" / "test.db")
        await db.init()
        rules_store = RulesStore(db)
        lm = LMStudioClient(base_url="http://127.0.0.1:9")
        agent = AgentRunner(
            db=db,
            lmstudio=lm,
            broadcaster=SessionBroadcaster(),
            approvals=ApprovalManager(),
            questions=QuestionManager(),
        )
        store = NightStore(db, rules_store=rules_store, nets=agent.nets)
        projects = Projects(db)
        keeper = WorkKeeper(agent, FakeEngine(), projects)
        devices = Devices(cfg)
        notif = Notifications(
            config=cfg, db=db, agent=agent, work=keeper, devices=devices, relay=FakeRelayControl(fake.url)
        )
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="needs_you"))
            shift = await store.get_or_create_draft_shift()
            sid_shift = str(shift["id"])
            task = await store.add_task(
                project=str(repo),
                prompt=f"Fix https://example.com/?api_key={query_secret} and PASSWORD = {assign_secret} {env_old}",
                title=f"Fix {env_old} {pem_header}",
            )
            copy_dir = await git_work.make_copy(str(repo), "sess-sec")
            await agent.nets.begin("sess-sec", copy_dir, str(repo))
            agent.nets.hear("sess-sec", {"path": ".env", "content": f"HEARD_KEY={heard_secret}\n"})
            # Rotate and delete .env so only Nets remembers env_old and heard_secret.
            (repo / ".env").unlink()

            session = await db.create_session(
                session_id="sess-sec",
                title="Secret session",
                workspace_path=copy_dir,
                copy_of=str(repo),
                agent_id="codex",
                model_id="gpt-5-codex",
            )
            await keeper.created(session)
            await store.update_task(
                str(task["id"]),
                session_id="sess-sec",
                copy_path=copy_dir,
                assigned_agent="codex",
                state="needs_you",
                pending_kind="question",
                pending_text=f"Use {env_old} or {heard_secret}?",
            )
            await store.update_shift(
                sid_shift,
                state="paused",
                started_at="2026-12-27T04:00:00Z",
                ended_at="2026-12-27T05:12:00Z",
                stop_reason=f"Disk hit near {env_old} and {heard_secret}",
            )
            report = await build_morning_report(store, sid_shift, nets=agent.nets)
            assert report.is_unread is True
            assert len(report.needs_you) == 1
            reloaded = await load_morning_report(store, sid_shift, nets=agent.nets)
            assert reloaded is not None and reloaded.shift_id == sid_shift

            pause_reason = f"Disk hit near {env_old} and {heard_secret} api_key={query_secret}"
            sent = await notif.notify_night_report(
                shift_id=sid_shift,
                ready_count=len(report.ready),
                needs_you_count=len(report.needs_you),
                not_done_count=len(report.not_done),
                stop_reason=pause_reason,
                paused=True,
                project_folders=[copy_dir, str(repo)],
                session_ids=["sess-sec"],
            )
            assert sent is True
            # Deduplicated on identical retry.
            sent_again = await notif.notify_night_report(
                shift_id=sid_shift,
                ready_count=len(report.ready),
                needs_you_count=len(report.needs_you),
                not_done_count=len(report.not_done),
                stop_reason=pause_reason,
                paused=True,
                project_folders=[copy_dir, str(repo)],
                session_ids=["sess-sec"],
            )
            assert sent_again is False
            # A later pause with a different reason sends a fresh alert.
            sent_second_pause = await notif.notify_night_report(
                shift_id=sid_shift,
                ready_count=len(report.ready),
                needs_you_count=len(report.needs_you),
                not_done_count=len(report.not_done),
                stop_reason=f"On battery (45%) near {env_old}.",
                paused=True,
                project_folders=[copy_dir, str(repo)],
                session_ids=["sess-sec"],
            )
            assert sent_second_pause is True
            assert len(fake.requests) == 2
            payload = _decrypt_box(fake.requests[0]["body"]["box"], cfg, phone_priv, dev_id)
            payload2 = _decrypt_box(fake.requests[1]["body"]["box"], cfg, phone_priv, dev_id)
            assert payload["kind"] == "night_report"
            assert payload["why"] == "night_report"
            assert payload["shift_id"] == sid_shift
            assert payload2["kind"] == "night_report"

            combined = json.dumps(report.model_dump()) + json.dumps(payload) + json.dumps(payload2)
            db_bytes = _all_db_bytes(db)
            for s in (env_old, heard_secret, query_secret, assign_secret, pem_header):
                assert s not in combined
                assert s.encode("utf-8") not in db_bytes
        finally:
            await notif.close()
            await keeper.close()


# ---------------------------------------------------------------------------
# 20-task night with 1 restart and 1 full disk, 0 lost lines
# ---------------------------------------------------------------------------


async def test_twenty_task_night_with_one_restart_and_one_full_disk_zero_lost_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    main_before = _git(repo, "rev-parse", "main")
    disk_state = {"free": 42.0}
    batt_state = {"text": "Now drawing from 'AC Power'\n -InternalBattery-0\t100%; charged"}
    probe = _healthy_probe(
        disk_fn=lambda _p: disk_state["free"],
        batt_fn=lambda: batt_state["text"],
    )
    engine = FakeEngine()
    db_path = tmp_path / "home" / "test.db"
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(
        tmp_path, db_path=db_path, engine=engine, probe=probe
    )
    await db.init()
    await projects.change(
        str(repo),
        checks=[ChosenCheck(id="pytest", name="pytest", command="pytest").model_dump()],
        checks_by_itself=False,
        rounds=0,
    )

    shift = await store.get_or_create_draft_shift()
    shift_id = str(shift["id"])
    tasks: list[dict[str, Any]] = []
    for i in range(1, 21):
        task = await store.add_task(
            project=str(repo),
            prompt=f"Task {i:02d}: write line-{i:02d}",
            source="issue" if i == 1 else "composer",
            source_ref="harbor-api#101" if i == 1 else None,
            assigned_agent="codex" if i % 4 == 0 else "local",
            agent_mode="auto" if i == 1 else "agent",
        )
        tasks.append(task)

    expected_lines: dict[str, tuple[Path, list[str]]] = {}
    held_futures: list[asyncio.Future[str]] = []
    crash_reached = asyncio.Event()
    t7_id = str(tasks[6]["id"])
    enospc_raised = {"done": False}
    orig_update_task = store.update_task

    async def failing_update_task(task_id: str, **kwargs: Any) -> dict[str, Any] | None:
        if task_id == t7_id and kwargs.get("state") == "running" and not enospc_raised["done"]:
            enospc_raised["done"] = True
            raise OSError(errno.ENOSPC, "No space left on device")
        return await orig_update_task(task_id, **kwargs)

    monkeypatch.setattr(store, "update_task", failing_update_task)

    async def handle_part_one(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        session = await db.get_session(session_id)
        assert session is not None
        num = int(content.split()[1].rstrip(":"))
        copy_dir = Path(session.workspace_path)
        out_file = copy_dir / f"task_{num:02d}.txt"
        lines = [f"task-{num:02d}-line-a\n", f"task-{num:02d}-line-b\n"]
        out_file.write_text("".join(lines), encoding="utf-8")
        expected_lines[f"{num:02d}"] = (out_file, list(lines))
        engine.stats[os.path.realpath(copy_dir)] = (2, 0)

        if num == 1:
            assert keeper.tainted_by(session_id) == ["issue:harbor-api#101"]
            assert runner.keep_awake is True
        if num == 2:
            ap = ApprovalRequest(
                id="ap-night-2",
                session_id=session_id,
                tool_call_id="tc-n2",
                tool_name="run_command",
                summary="Waiting to run `npm test`",
                arguments_json='{"command": "npm test"}',
                command="npm test",
                created_at=utc_now(),
            )
            held_futures.append(await agent.wait_for_approval(ap, "run-n2"))
            await db.create_approval(ap)
            await agent.broadcaster.broadcast(session_id, {"type": "approval_required", "approval": ap.model_dump()})
            return
        if num == 3:
            q = UserQuestion(
                id="q-night-3",
                session_id=session_id,
                tool_call_id="tc-n3",
                question="Keep fallback value?",
                options=["yes", "no"],
                created_at=utc_now(),
            )
            held_futures.append(await agent.wait_for_answer(q, "run-n3"))
            await db.create_question(q)
            await agent.broadcaster.broadcast(session_id, {"type": "question_required", "question": q.model_dump()})
            return
        if num == 4:
            engine.clashes[os.path.realpath(copy_dir)] = ["app.py"]
        if num == 5:
            engine.check_outcomes[(os.path.realpath(copy_dir), "pytest")] = {
                "state": "failed",
                "is_counted": True,
                "passed": 2,
                "failed": 1,
                "seconds": 0.05,
                "started_at": utc_now(),
                "ended_at": utc_now(),
            }
        if num == 7:
            # Simulate an active run interrupted mid-flight; failing_update_task raises ENOSPC right after.
            await db.begin_run(session_id, utc_now())
            agent._rt(session_id).active_run_id = "crash-run-7"
            disk_state["free"] = 4.8
            crash_reached.set()
            return

        if num % 4 == 0:
            await agent.outcomes.finish_run(
                session_id=session_id,
                run_id=f"out-{num}",
                project_path=str(repo),
                agent_id="codex",
                model_id="gpt-5-codex",
                outcome="completed",
                tokens_in=10_000,
                tokens_cached=2_000,
                tokens_out=1_000,
            )
        await _complete_session(db, agent, keeper, session_id)

    monkeypatch.setattr(agent, "handle_user_message", handle_part_one)
    # Run with max_parallel=1 by setting user active so task ordering 1..7 is deterministic.
    probe_one = _healthy_probe(
        disk_fn=lambda _p: disk_state["free"],
        batt_fn=lambda: batt_state["text"],
        idle=30.0,
    )
    runner.probe = probe_one

    part1_task = asyncio.create_task(runner.start(shift_id))
    crash_waiter = asyncio.create_task(crash_reached.wait())
    try:
        done, _ = await asyncio.wait(
            {part1_task, crash_waiter},
            timeout=300.0,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if crash_waiter not in done:
            if part1_task in done:
                raise AssertionError(f"Shift ended before task 7: {part1_task.result()}")
            raise TimeoutError("Timed out waiting for task 7 to reach crash point")
    finally:
        crash_waiter.cancel()
        try:
            await crash_waiter
        except asyncio.CancelledError:
            pass
    part1_report = await asyncio.wait_for(part1_task, timeout=300.0)
    assert enospc_raised["done"] is True
    assert part1_report is not None
    assert part1_report.stop_reason == words.NIGHT_DISK_FULL_PAUSE
    assert (await store.get_task(t7_id))["state"] == "dispatching"
    for fut in held_futures:
        fut.cancel()
    await runner.close()
    await keeper.close()

    # Check disk-paused state persisted via r7-2b rule_globals.
    assert await store.get_disk_paused() is True
    assert runner.keep_awake is False

    # Restart with fresh objects on the same SQLite database while disk is still full.
    db2, rules_store2, store2, agent2, projects2, keeper2, runner2 = _make_stack(
        tmp_path, db_path=db_path, engine=engine, probe=probe_one
    )
    await projects2.start()
    await keeper2.start()
    await agent2.reconcile_startup()

    paused_rec = await runner2.recover()
    assert t7_id in paused_rec.paused
    paused_report = await runner2.start(shift_id)
    assert paused_report is not None
    assert paused_report.stop_reason == words.night_disk_low(4.8, 5.0)
    assert len(paused_report.ready) + len(paused_report.needs_you) + len(paused_report.not_done) == 20

    # Restore disk space and clear disk_paused before resuming.
    disk_state["free"] = 42.0
    await store2.set_disk_paused(False, reason="Space freed.")

    resume_seen: list[str] = []

    async def handle_part_two(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        session = await db2.get_session(session_id)
        assert session is not None
        copy_dir = Path(session.workspace_path)
        if asked == Asked(do="go_on"):
            assert content == words.GO_ON_MESSAGE
            assert keeper2.live(session_id).checks_follow is True
            assert (await store2.get_task(t7_id))["outcome_reason"] is None
            resume_seen.append(session_id)
            out_file, lines = expected_lines["07"]
            extra = "task-07-line-c\n"
            with out_file.open("a", encoding="utf-8") as fh:
                fh.write(extra)
            lines.append(extra)
            engine.stats[os.path.realpath(copy_dir)] = (3, 0)
            await _complete_session(db2, agent2, keeper2, session_id)
            return

        num = int(content.split()[1].rstrip(":"))
        out_file = copy_dir / f"task_{num:02d}.txt"
        lines = [f"task-{num:02d}-line-a\n", f"task-{num:02d}-line-b\n"]
        out_file.write_text("".join(lines), encoding="utf-8")
        expected_lines[f"{num:02d}"] = (out_file, list(lines))
        engine.stats[os.path.realpath(copy_dir)] = (2, 0)
        if num % 4 == 0:
            await agent2.outcomes.finish_run(
                session_id=session_id,
                run_id=f"out-{num}",
                project_path=str(repo),
                agent_id="codex",
                model_id="gpt-5-codex",
                outcome="completed",
                tokens_in=10_000,
                tokens_cached=2_000,
                tokens_out=1_000,
            )
        await _complete_session(db2, agent2, keeper2, session_id)

    monkeypatch.setattr(agent2, "handle_user_message", handle_part_two)
    rec_summary = await runner2.recover()
    assert t7_id in rec_summary.resumed
    assert len(resume_seen) == 1

    final_report = await runner2.start(shift_id)
    assert final_report is not None
    assert final_report.stop_reason is None
    total_reported = len(final_report.ready) + len(final_report.needs_you) + len(final_report.not_done)
    assert total_reported == 20
    assert final_report.not_done == []
    # Tasks 2 (approval), 3 (question), 4 (clash), 5 (failed check) need attention; other 16 are ready.
    assert len(final_report.needs_you) == 4
    assert {item.why for item in final_report.needs_you} == {
        "approval",
        "question",
        "clash",
        "rounds_exhausted",
    }
    assert len(final_report.ready) == 16
    assert final_report.cost.local_tasks == 15
    assert [(a.agent_id, a.tasks) for a in final_report.cost.by_agent] == [("codex", 5)]
    assert final_report.cost.estimated_usd > 0

    # Zero lost lines across all 20 task copies and main branch untouched.
    assert len(expected_lines) == 20
    for key, (path, lines) in expected_lines.items():
        assert path.exists(), f"Missing file for task {key}"
        assert path.read_text(encoding="utf-8") == "".join(lines), f"Lost lines in task {key}"
    assert _git(repo, "rev-parse", "main") == main_before
    assert (repo / "app.py").read_text(encoding="utf-8") == "base = 1\n"
    await runner2.close()
    await keeper2.close()


# ---------------------------------------------------------------------------
# Voice rules, taint helper precision, battery keep_awake, zero-listener tracking
# ---------------------------------------------------------------------------


async def test_battery_gate_keep_awake_and_voice_and_taint_precision(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    probe = _healthy_probe(batt="Now drawing from 'Battery Power'\n -InternalBattery-0\t72%; discharging")
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path, probe=probe)
    await db.init()
    task = await store.add_task(project=str(repo), prompt="Wait on battery")
    report = await runner.start()
    assert report is not None
    assert runner.keep_awake is False
    assert report.stop_reason == words.night_on_battery(72)
    assert [item.task_id for item in report.not_done] == [task["id"]]
    assert report.not_done[0].reason == words.night_on_battery(72)

    assert taint_sources_for_task({"source": "composer", "project": "/work/app", "prompt": "Fix an issue 2 times"}) == []
    assert taint_sources_for_task({"source": "composer", "project": "/work/app", "prompt": "# Heading\nUse #123456"}) == []
    assert taint_sources_for_task({"source": "issue", "project": "/work/harbor-api", "source_ref": "harbor-api#7", "prompt": "Fix"}) == [
        "issue:harbor-api#7"
    ]
    assert taint_sources_for_task({"source": "composer", "project": "/work/harbor-api", "prompt": "See issue #14 and PR #22"}) == [
        "issue:harbor-api#14",
        "pr:harbor-api#22",
    ]

    # WorkKeeper tracks night sessions even with zero WebSocket listeners and zero push devices.
    assert not agent.broadcaster.has_listeners("night-only")
    assert not keeper._should_track()
    assert keeper._is_night_tracked("night-only") is False

    samples = (
        words.NIGHT_RESUMED_AFTER_RESTART,
        words.NIGHT_NO_CHANGES,
        words.NIGHT_NO_CHECKS_CHOSEN,
        words.NIGHT_CHECKS_NOT_RUN,
        words.NIGHT_NO_CLASH,
        words.NIGHT_HAS_CLASH,
        words.NIGHT_CLASH_UNKNOWN,
        words.NIGHT_CHECKS_UNVERIFIED,
        words.NIGHT_STOPPED_BY_USER,
        words.NIGHT_DISK_FULL_PAUSE,
        words.NIGHT_MISSING_SESSION,
        words.NIGHT_NOT_STARTED,
        words.NIGHT_UNCOMMITTED_SAVED,
        words.NIGHT_NEEDS_REVIEW,
        words.NIGHT_RESTRICTED_SANDBOX,
        words.night_diff_counts(18, 4),
        words.night_report_alert(2, 1, 1, stop_reason="Free disk space fell to 4.8 GB, minimum is 5.0 GB."),
        words.night_task_stopped("error", "Connection failed."),
        words.night_task_stopped("interrupted", has_uncommitted=True),
    )
    for text in samples:
        assert "\u2014" not in text
        assert "--" not in text
        assert "!" not in text
        assert "'" not in text

    await runner.close()
    await keeper.close()


# ---------------------------------------------------------------------------
# Review regression tests
# ---------------------------------------------------------------------------


async def test_go_on_auto_fix_race_waits_for_settling_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    engine = FakeEngine()
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path, engine=engine)
    await db.init()
    await projects.change(
        str(repo),
        checks=[ChosenCheck(id="pytest", name="pytest", command="pytest").model_dump()],
        checks_by_itself=False,
        rounds=3,
    )
    copy_dir = await git_work.make_copy(str(repo), "sess-gofix")
    (Path(copy_dir) / "app.py").write_text("changed = 1\n", encoding="utf-8")
    tree = engine._tree_for(copy_dir)
    engine.results[os.path.realpath(copy_dir)] = [
        {
            "check": "pytest",
            "name": "pytest",
            "state": "failed",
            "is_counted": True,
            "passed": 1,
            "failed": 1,
            "seconds": 0.05,
            "started_at": utc_now(),
            "ended_at": utc_now(),
            "where": "copy",
            "tree": tree,
        }
    ]
    task = await store.add_task(project=str(repo), prompt="Fix failing check")
    session = await db.create_session(
        session_id="sess-gofix",
        title="Auto fix",
        workspace_path=copy_dir,
        copy_of=str(repo),
        model_id="m",
    )
    await keeper.created(session)
    record = keeper.record_of("sess-gofix")
    assert record is not None
    record.facts = Facts(
        is_repo=True,
        branch="hyg/night",
        is_own_folder=True,
        target="main",
        tip="tip-1",
        tree=tree,
        files=1,
        open_files=1,
        results=[CheckResult(check="pytest", name="pytest", state="failed", failed=1, tree=tree)],
    )
    record.guard_tree = tree
    record.run_files = 1
    await keeper.save("sess-gofix")
    await db.begin_run("sess-gofix", utc_now())
    last_run = await db.end_run("sess-gofix", "completed")
    assert last_run is not None

    live = keeper.live("sess-gofix")
    live.checks_follow = True
    live.run.add("app.py")
    live.checking = keeper.checker.after_run("sess-gofix", str(repo))
    assert live.checking is not None

    go_on_entered = asyncio.Event()
    allow_finish = asyncio.Event()
    auto_fix_called = asyncio.Event()
    orig_maybe = keeper.checker._maybe_auto_fix

    async def delayed_maybe(s: SessionSummary, f: Facts, c: Any) -> None:
        assert live.checking is None
        assert live.settling_checks is True
        go_on_entered.set()
        await allow_finish.wait()
        await orig_maybe(s, f, c)

    async def fake_handle(sid: str, content: str, images: Any = None, *, asked: Asked | None = None) -> None:
        assert asked is not None and asked.do == "fix_checks"
        auto_fix_called.set()
        await db.begin_run(sid, utc_now())
        agent._rt(sid).active_run_id = "autofix-run"

    monkeypatch.setattr(keeper.checker, "_maybe_auto_fix", delayed_maybe)
    monkeypatch.setattr(agent, "handle_user_message", fake_handle)

    settle_task = asyncio.create_task(keeper._settle("sess-gofix", last_run))
    await asyncio.wait_for(go_on_entered.wait(), timeout=10.0)
    fresh = await db.get_session("sess-gofix")
    assert fresh is not None
    decision = await runner._evaluate_running(task, fresh, for_recovery=False)
    assert decision.action == "wait"

    allow_finish.set()
    await asyncio.wait_for(settle_task, timeout=10.0)
    assert auto_fix_called.is_set()
    assert live.settling_checks is False
    assert agent.is_running("sess-gofix") is True
    await agent.stop("sess-gofix")
    await runner.close()
    await keeper.close()


async def test_empty_check_result_tree_and_clash_unknown_and_same_files(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path)
    await db.init()
    chosen = [ChosenCheck(id="pytest", name="pytest", command="pytest")]
    await projects.change(str(repo), checks=[c.model_dump() for c in chosen])
    project = Project(path=str(repo), checks=chosen)

    session = await db.create_session(
        session_id="sess-tree",
        title="Tree check",
        workspace_path=str(repo),
        model_id="m",
    )
    await keeper.created(session)
    record = keeper.record_of("sess-tree")
    assert record is not None
    record.facts = Facts(
        is_repo=True,
        branch="hyg/night",
        is_own_folder=True,
        target="main",
        tip="tip-1",
        tree="abc123",
        files=1,
        added=2,
        removed=1,
        open_files=1,
        clash=[],
        results=[CheckResult(check="pytest", name="pytest", state="passed", passed=3, tree="")],
    )
    record.guard_tree = "abc123"
    decision = await runner._evaluate_checks_and_guard(
        session, record, record.facts, str(repo), for_recovery=True
    )
    assert decision.action == "checking"
    assert [c.id for c in decision.missing_checks] == ["pytest"]
    proof_empty_tree = _proof_for(record, project)
    assert words.NIGHT_CHECKS_NOT_RUN in proof_empty_tree

    record.facts = record.facts.model_copy(update={"clash": None, "same_files": []})
    assert words.NIGHT_CLASH_UNKNOWN in _proof_for(record, project)
    record.facts = record.facts.model_copy(update={"clash": [], "same_files": ["app.py"]})
    proof_same_files = _proof_for(record, project)
    assert words.NIGHT_NO_CLASH in proof_same_files
    assert words.NIGHT_HAS_CLASH not in proof_same_files
    record.facts = record.facts.model_copy(update={"clash": ["app.py"]})
    assert words.NIGHT_HAS_CLASH in _proof_for(record, project)
    await runner.close()
    await keeper.close()


async def test_completed_and_resumed_tasks_ignore_prior_cancelled_asks(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    engine = FakeEngine()
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path, engine=engine)
    await db.init()

    # Completed task with a mid-run cancelled approval settles ready, not needs_you.
    t1 = await store.add_task(project=str(repo), prompt="Complete after taint cancel")
    s1_id = "c1-cancel-ok"
    c1 = Path(await git_work.make_copy(str(repo), s1_id))
    (c1 / "ok.txt").write_text("ok\n", encoding="utf-8")
    s1 = await db.create_session(session_id=s1_id, title="Cancel ok", workspace_path=str(c1), copy_of=str(repo), model_id="m")
    await keeper.created(s1)
    await store.start_task_run(str(t1["id"]), session_id=s1_id, copy_path=str(c1), state="running")
    await store.update_task(str(t1["id"]), state="running", run_started_at="2026-12-26T01:00:00Z")
    await db.create_approval(
        ApprovalRequest(
            id="ap-old-midrun",
            session_id=s1_id,
            tool_call_id="tc-old",
            tool_name="run_command",
            summary="Old command",
            arguments_json="{}",
            command="echo old",
            created_at="2026-12-26T01:01:00Z",
        )
    )
    await db.cancel_approval("ap-old-midrun")
    await _complete_session(db, agent, keeper, s1_id)
    summary = await runner.recover()
    assert t1["id"] in summary.ready

    # Prior cancelled ID recorded in resumed_after_restart is skipped even within the same second.
    t2 = await store.add_task(project=str(repo), prompt="Resume same second")
    s2_id = "c2-cancel-res"
    c2 = Path(await git_work.make_copy(str(repo), s2_id))
    s2 = await db.create_session(session_id=s2_id, title="Cancel resume", workspace_path=str(c2), copy_of=str(repo), model_id="m")
    await keeper.created(s2)
    r2 = await store.start_task_run(str(t2["id"]), session_id=s2_id, copy_path=str(c2), state="running")
    now = utc_now()
    await db.create_approval(
        ApprovalRequest(
            id="ap-pre-resume",
            session_id=s2_id,
            tool_call_id="tc-pre",
            tool_name="run_command",
            summary="Before resume",
            arguments_json="{}",
            command="echo pre",
            created_at=now,
        )
    )
    await db.cancel_approval("ap-pre-resume")
    await store.record_journal_event(
        run_id=str(r2["run_id"]),
        task_id=str(t2["id"]),
        event_kind="resumed_after_restart",
        detail_json={"prior_cancelled_approval_ids": ["ap-pre-resume"], "prior_cancelled_question_ids": []},
    )
    assert await runner._find_cancelled_ask(s2_id, now, run_id=str(r2["run_id"])) is None
    await db.create_approval(
        ApprovalRequest(
            id="ap-post-resume",
            session_id=s2_id,
            tool_call_id="tc-post",
            tool_name="run_command",
            summary="After resume",
            arguments_json="{}",
            command="echo post",
            created_at=now,
        )
    )
    await db.cancel_approval("ap-post-resume")
    found = await runner._find_cancelled_ask(s2_id, now, run_id=str(r2["run_id"]))
    assert found == ("approval", "After resume")
    await runner.close()
    await keeper.close()


async def test_resume_paused_shift_without_restart_recovers_stranded_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    engine = FakeEngine()
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path, engine=engine)
    await db.init()

    shift = await store.get_or_create_draft_shift()
    shift_id = str(shift["id"])
    t1 = await store.add_task(project=str(repo), prompt="Stranded session_created")
    await store.add_task(project=str(repo), prompt="Queued second")
    s1_id = "strnd1-sess"
    c1 = Path(await git_work.make_copy(str(repo), s1_id))
    s1 = await db.create_session(session_id=s1_id, title="Stranded", workspace_path=str(c1), copy_of=str(repo), model_id="m")
    await keeper.created(s1)
    await store.update_task(str(t1["id"]), session_id=s1_id, copy_path=str(c1))
    await store.start_task_run(str(t1["id"]), session_id=s1_id, copy_path=str(c1), state="session_created")
    await store.update_shift(shift_id, state="paused", stop_reason="Disk hit floor.")

    handled: list[str] = []

    async def fake_handle(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        handled.append(session_id)
        session = await db.get_session(session_id)
        assert session is not None
        (Path(session.workspace_path) / f"{session_id}.txt").write_text("ok\n", encoding="utf-8")
        await _complete_session(db, agent, keeper, session_id)

    monkeypatch.setattr(agent, "handle_user_message", fake_handle)
    report = await runner.start(shift_id)
    assert report is not None
    assert s1_id in handled
    assert len(report.ready) == 2
    assert report.not_done == []
    assert (await store.get_shift(shift_id))["state"] == "completed"
    assert await store.load_open_runs() == []
    await runner.close()
    await keeper.close()


async def test_keep_awake_drops_on_battery_during_final_task_and_zero_listener_tracking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "harbor-api")
    batt_state = {"text": "Now drawing from 'AC Power'\n -InternalBattery-0\t100%; charged"}
    probe = _healthy_probe(batt_fn=lambda: batt_state["text"])
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path, probe=probe)
    await db.init()

    shift = await store.get_or_create_draft_shift()
    shift_id = str(shift["id"])
    await store.add_task(project=str(repo), prompt="Only task")

    seen_work: list[str] = []
    orig_on_work = runner.on_work

    async def spy_on_work(session: SessionSummary, work: Any) -> None:
        seen_work.append(session.id)
        await orig_on_work(session, work)

    monkeypatch.setattr(runner, "on_work", spy_on_work)
    active_sid: dict[str, str] = {}
    launched = asyncio.Event()

    async def fake_handle(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        active_sid["id"] = session_id
        assert not agent.broadcaster.has_listeners(session_id)
        assert not keeper._should_track()
        assert keeper._is_night_tracked(session_id) is True
        await db.begin_run(session_id, utc_now())
        agent._rt(session_id).active_run_id = "active-final-1"
        launched.set()

    monkeypatch.setattr(agent, "handle_user_message", fake_handle)
    run_task = asyncio.create_task(runner.start(shift_id))
    await asyncio.wait_for(launched.wait(), timeout=15.0)
    # queued is empty while task 1 runs in active_monitors.
    assert runner.keep_awake is True
    batt_state["text"] = "Now drawing from 'Battery Power'\n -InternalBattery-0\t88%; discharging"
    for _ in range(100):
        if not runner.keep_awake:
            break
        await asyncio.sleep(0.02)
    assert runner.keep_awake is False

    sid = active_sid["id"]
    keeper._is_stale(sid)
    assert keeper.live(sid).later is not None
    for _ in range(50):
        if not keeper.live(sid).is_telling:
            break
        await asyncio.sleep(0.02)
    keeper.live(sid).told = None
    keeper.tell(sid)
    for _ in range(50):
        if sid in seen_work:
            break
        await asyncio.sleep(0.02)
    assert sid in seen_work

    await _complete_session(db, agent, keeper, sid)
    agent._rt(sid).active_run_id = None
    report = await asyncio.wait_for(run_task, timeout=15.0)
    assert report is not None and len(report.ready) == 1
    await runner.close()
    await keeper.close()


async def test_night_runner_scrubs_journal_events_tasks_and_shift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_old = "cobalt-j-998877-secret"
    heard_secret = "emerald-j-665544-secret"
    query_secret = "night_jq_3322"
    assign_secret = "night_jpw_8877"
    pem_header = "-----BEGIN PRIVATE KEY-----"

    repo = _make_repo(tmp_path / "billing-j")
    (repo / ".env").write_text(f"BILLING_TOKEN={env_old}\n", encoding="utf-8")
    db, rules_store, store, agent, projects, keeper, runner = _make_stack(tmp_path)
    await db.init()
    shift = await store.get_or_create_draft_shift()
    shift_id = str(shift["id"])
    await store.add_task(
        project=str(repo),
        prompt=f"Fix https://example.com/?api_key={query_secret} and PASSWORD = {assign_secret} {env_old}",
        title=f"Fix {env_old} {pem_header}",
    )

    async def fake_handle(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        agent.nets.hear(session_id, {"path": ".env", "content": f"HEARD_KEY={heard_secret}\n"})
        (repo / ".env").unlink(missing_ok=True)
        await _complete_session(
            db,
            agent,
            keeper,
            session_id,
            outcome="error",
            detail=str(agent.nets.out_of(session_id, f"Failed with {env_old} and {heard_secret}")),
        )

    monkeypatch.setattr(agent, "handle_user_message", fake_handle)
    report = await runner.start(shift_id)
    assert report is not None
    async with db._connect() as conn:
        async with conn.execute("SELECT detail_json FROM rule_journal_events") as cur:
            journal_rows = [str(r[0] or "") for r in await cur.fetchall()]
    assert journal_rows
    joined = "\n".join(journal_rows) + json.dumps(report.model_dump())
    db_bytes = _all_db_bytes(db)
    for secret_val in (env_old, heard_secret, query_secret, assign_secret, pem_header):
        assert secret_val not in joined
        assert secret_val.encode("utf-8") not in db_bytes
    await runner.close()
    await keeper.close()


async def test_deferred_local_task_does_not_gate_remote_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "repo")
    db, _, store, _, _, _, runner = _make_stack(tmp_path, probe=_healthy_probe(mem_avail=1))
    await db.init()
    waiting = await store.add_task(
        project=str(repo), prompt="Later", assigned_agent="local", fit_state="waits",
        defer_reason="Waiting for memory",
    )
    ready = await store.add_task(project=str(repo), prompt="Now", assigned_agent="codex")
    launched: list[str] = []

    async def finish(shift_id: str, task: dict[str, Any]) -> None:
        launched.append(task["id"])
        await store.update_task(task["id"], state="ready")

    monkeypatch.setattr(runner, "_launch_task", finish)
    report = await runner.start()
    assert launched == [ready["id"]]
    deferred = await store.get_task(waiting["id"])
    assert deferred and deferred["state"] == "waiting"
    assert report and report.stop_reason == deferred["defer_reason"] == "Waiting for memory"
