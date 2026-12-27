"""Wiring for tests_guard, failed check tries, landing blocks, and auto-fix rounds."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from office import Asks, Office, client, desk, git, make_repo, needs_engine, office, own_surroundings, put  # noqa: F401

from hypergravity_server import words, work_checks
from hypergravity_server.db import Database, utc_now
from hypergravity_server.engine import Engine
from hypergravity_server.files.net import Nets
from hypergravity_server.models import Asked, ChatMessage, LastRun, SessionSummary, WorkChecks
from hypergravity_server.projects import ChosenCheck, Projects
from hypergravity_server.tests_guard import Finding, Report
from hypergravity_server.work import (
    Agreed,
    Checking,
    CheckResult,
    Facts,
    GuardFinding,
    Landed,
    Now,
    WorkRecord,
    active_guard_findings,
    order_of,
    work_of,
)
from hypergravity_server.work_checks import CheckProblem, WorkChecker, WrittenCheck
from hypergravity_server.work_keeper import WorkKeeper
from hypergravity_server.work_steps import StepRefused, StepRequest, _is_offered


def _session(agent_mode: str = "agent", updated_at: str = "2026-12-25T10:00:00.000Z", **more: Any) -> SessionSummary:
    return SessionSummary(
        id="s1",
        title="Fix importer dates",
        workspace_path="/work/repo",
        agent_mode=agent_mode,  # type: ignore[arg-type]
        model_id="default",
        created_at="2026-12-25T09:00:00.000Z",
        updated_at=updated_at,
        message_count=2,
        last_run=LastRun(outcome="completed", ended_at=updated_at),
        **more,
    )


def _facts(tree: str = "tree-1", **more: Any) -> Facts:
    defaults = dict(
        branch="hyg/fix", is_own_folder=True, target="main", files=2, added=10,
        removed=2, open_files=2, tree=tree, clash=[], landed=Landed(state="open"),
    )
    return Facts(**{**defaults, **more})


def _check_result(check: ChosenCheck, state: str = "passed", **more: Any) -> CheckResult:
    return CheckResult(
        check=check.id,
        name=check.name,
        state=state,  # type: ignore[arg-type]
        seconds=0.5,
        ended_at="2026-12-25T10:00:00Z",
        **more,
    )


def _finding(clear: bool = True, **more: Any) -> GuardFinding:
    defaults: dict[str, Any] = {
        "id": "g1" if clear else "w1",
        "path": "auth.test.py",
        "name": "test_valid",
        "kind": "always_true" if clear else "expected_changed",
        "clear": clear,
        "before": "assert valid is True",
        "after": "assert True",
        "before_line": 12,
        "after_line": 12,
        "fact": "The new check can pass independently of the result.",
    }
    return GuardFinding(**{**defaults, **more})


class _StubAgent(Asks):
    def __init__(self, db: Database, nets: Nets | None = None) -> None:
        self.db = db
        self.nets = nets or Nets()
        self.broadcaster = type("B", (), {"on_event": None, "has_listeners": lambda self, sid: False, "broadcast": AsyncMock()})()
        self.keeper: WorkKeeper | None = None
        self.agents = type("A", (), {"infos": lambda self: []})()
        self.running = False
        self.sent: list[tuple[str, str, Asked | None]] = []

    def is_running(self, session_id: str) -> bool:
        return self.running

    def with_status(self, session: SessionSummary) -> SessionSummary:
        return session.model_copy(update={"is_active": self.running})

    async def handle_user_message(self, session_id: str, content: str, images: Any = None, *, asked: Asked | None = None) -> None:
        self.sent.append((session_id, content, asked))


def test_tests_bent_order_and_work_overrides() -> None:
    stamp = "2026-12-25T10:00:00.000Z"
    assert order_of("needs_you", "lost", stamp) < order_of("needs_you", "tests_bent", stamp)
    assert order_of("needs_you", "tests_bent", stamp) < order_of("needs_you", "not_landed", stamp)

    check = ChosenCheck(id="t", name="pytest", command="pytest -q")
    passed = _check_result(check, "passed", is_counted=True, passed=10)
    clear_finding = _finding(clear=True)
    warn_finding = _finding(clear=False, id="w1", path="other.test.py")

    # Clear finding overrides passed checks and puts tests_bent ahead of _own_work.
    record = WorkRecord(
        folder="/work/repo",
        root="/work/repo",
        touched=["auth.test.py"],
        facts=_facts(tree="t1", results=[passed]),
        guard_tree="t1",
        guard_findings=[clear_finding, warn_finding],
    )
    work = work_of(_session(), record, Now(checks=[check], rounds=3))
    assert work.state == "needs_you" and work.why == "tests_bent"
    assert work.line == words.tests_bent(1, ["auth.test.py"])
    assert work.next is not None and work.next.do == "fix_checks"
    assert [step.do for step in work.also] == ["show_changes", "show_checks"]
    assert work.checks == WorkChecks(
        state="failed",
        name="pytest",
        passed=10,
        failed=0,
        seconds=0.5,
        at="2026-12-25T10:00:00Z",
        where="copy",
        guard_blocked=1,
        guard_warned=1,
        fix_round=0,
        fix_rounds=3,
    )
    assert not _is_offered(StepRequest(do="land"), work)

    # Multiple clear findings change wording and event_id.
    second = _finding(clear=True, id="g2", path="dates.test.py")
    work_two = work_of(
        _session(),
        record.model_copy(update={"guard_findings": [clear_finding, second]}),
        Now(checks=[check], rounds=3),
    )
    assert work_two.line == words.tests_bent(2, ["auth.test.py", "dates.test.py"])
    assert work_two.event_id != work.event_id

    # Clear finding also blocks even when no checks are chosen.
    no_checks_work = work_of(_session(), record, Now())
    assert no_checks_work.state == "needs_you" and no_checks_work.why == "tests_bent"
    assert no_checks_work.checks is not None and no_checks_work.checks.state == "failed"
    assert no_checks_work.checks.guard_blocked == 1

    # Warning-only findings do not block ready/checked work.
    warn_only = work_of(_session(), record.model_copy(update={"guard_findings": [warn_finding]}), Now(checks=[check]))
    assert warn_only.state == "ready" and warn_only.why == "checked"
    assert warn_only.checks is not None and warn_only.checks.state == "passed"
    assert warn_only.checks.guard_blocked == 0 and warn_only.checks.guard_warned == 1

    assert warn_only.line == words.TEST_CHANGED.rstrip(".")
    seen = record.model_copy(update={"guard_findings": [warn_finding], "seen_tests": ["w1"]})
    assert work_of(_session(), seen, Now(checks=[check])).line != words.TEST_CHANGED.rstrip(".")
    seen.guard_findings = [_finding(False, id="w2")]
    assert work_of(_session(), seen, Now(checks=[check])).line == words.TEST_CHANGED.rstrip(".")

    # Test active_guard_findings directly.
    assert active_guard_findings(record) == [clear_finding, warn_finding]
    assert active_guard_findings(record.model_copy(update={"guard_tree": "old-tree"})) == []
    assert active_guard_findings(None) == []

    # Stale guard_tree is ignored.
    stale = work_of(_session(), record.model_copy(update={"guard_tree": "old-tree"}), Now(checks=[check]))
    assert stale.state == "ready" and stale.why == "checked"
    assert stale.checks is not None and stale.checks.guard_blocked == 0 and stale.checks.guard_warned == 0


def test_rounds_exhausted_words_only_when_rounds_used_up() -> None:
    check = ChosenCheck(id="t", name="pytest", command="pytest -q")
    failed = _check_result(check, "failed", is_counted=True, passed=32, failed=2, first_failure="test_dates")
    record = WorkRecord(
        folder="/work/repo",
        root="/work/repo",
        touched=["importer.py"],
        facts=_facts(tree="t1", results=[failed]),
        fix_round=3,
        fix_idle=2,
    )
    exhausted = work_of(_session(), record, Now(checks=[check], rounds=3))
    assert exhausted.state == "needs_you" and exhausted.why == "checks_failed"
    assert exhausted.line == words.rounds_exhausted(2, 34, 3)
    assert exhausted.next is not None and exhausted.next.do == "fix_checks"
    assert [step.do for step in exhausted.also] == ["show_checks"]
    assert exhausted.checks is not None and (exhausted.checks.fix_round, exhausted.checks.fix_rounds) == (3, 3)

    # Not given up when fixing is off, or while rounds still come closer, however many there were.
    disabled = work_of(_session(), record, Now(checks=[check], rounds=0))
    assert disabled.line == words.checks_failed(2, 34)
    in_progress = work_of(_session(), record.model_copy(update={"fix_round": 30, "fix_idle": 1}), Now(checks=[check], rounds=3))
    assert in_progress.line == words.checks_failed(2, 34)


async def test_compute_guard_scoping_unborn_secrets_and_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    secret = "sk-live-guard-998877665544"
    (repo / ".gitignore").write_text(".env\n")
    (repo / "auth_test.py").write_text(
        f'def test_valid():\n    assert get_token() == "{secret}"\n'
    )
    (repo / "other_test.py").write_text("def test_other():\n    assert double(2) == 4\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add tests")
    start = git(repo, "rev-parse", "HEAD")

    (repo / ".env").write_text(f"API_KEY={secret}\n")
    (repo / "auth_test.py").write_text(
        f'def test_valid():\n    assert "{secret}" == "{secret}"\n'
    )
    (repo / "other_test.py").write_text("def test_other():\n    assert True\n")
    # Write a tree object representing the working copy including modified files.
    git(repo, "add", "auth_test.py", "other_test.py")
    after_tree = git(repo, "write-tree")
    git(repo, "reset", "-q")

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    nets = Nets()
    begun: list[tuple[str, tuple[str, ...]]] = []
    orig_begin = nets.begin

    async def spy_begin(session_id: str, *folders: str) -> None:
        begun.append((session_id, folders))
        await orig_begin(session_id, *folders)

    nets.begin = spy_begin  # type: ignore[method-assign]
    out_of_seen: list[str] = []
    orig_out_of = nets.out_of

    def spy_out_of(session_id: str, thing: Any, key: str = "") -> Any:
        if isinstance(thing, str):
            out_of_seen.append(thing)
        return orig_out_of(session_id, thing, key)

    nets.out_of = spy_out_of  # type: ignore[method-assign]
    agent = _StubAgent(db, nets)
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Guard", workspace_path=str(repo), model_id="m")
        await db.add_message(
            ChatMessage(id="u1", session_id=session.id, role="user", content="First user task", created_at=utc_now())
        )
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.start = start
        record.is_copy = False
        record.touched = ["auth_test.py"]
        record.facts = _facts(tree=after_tree)

        seen_tasks: list[str] = []
        seen_paths: list[tuple[set[str], set[str]]] = []
        real_compare = work_checks.compare

        def spy_compare(before: Any, after: Any, task: str = "") -> Report:
            seen_tasks.append(task)
            seen_paths.append((set(before), set(after)))
            return real_compare(before, after, task)

        monkeypatch.setattr(work_checks, "compare", spy_compare)

        # Shared folder scopes to record.touched, excludes .env, uses first user message, and scrubs secrets.
        findings = await keeper.checker.guard(session, after_tree)
        assert begun and begun[0][0] == session.id and str(repo) in begun[0][1]
        assert seen_paths == [({"auth_test.py"}, {"auth_test.py"})]
        assert seen_tasks == ["First user task"]
        assert findings and any(finding.clear for finding in findings)
        assert all(".env" not in finding.path for finding in findings)
        assert all(secret not in finding.before and secret not in finding.after and secret not in finding.fact for finding in findings)
        assert any("(hidden: API_KEY)" in finding.before for finding in findings)
        assert any("(hidden: API_KEY)" in finding.after for finding in findings)
        assert any(finding.fact in out_of_seen for finding in findings)
        saved_json = (await db.load_work())[session.id]
        assert secret not in saved_json

        # Deterministic ids across repeated runs.
        again = await keeper.checker.guard(session, after_tree)
        assert [finding.id for finding in again] == [finding.id for finding in findings]

        # agreed.goal takes precedence over the first user message.
        record.agreed = Agreed(goal="Keep token validation unchanged")
        await keeper.checker.guard(session, after_tree)
        assert seen_tasks[-1] == "Keep token validation unchanged"

        # Secret file paths are never passed to compare even if listed in record.touched.
        (repo / "secrets.json").write_text(json.dumps({"token": secret}))
        git(repo, "add", "-f", "secrets.json")
        secret_tree = git(repo, "write-tree")
        git(repo, "reset", "-q", "HEAD", "secrets.json")
        record.touched = ["secrets.json"]
        before_calls = len(seen_paths)
        assert await keeper.checker.guard(session, secret_tree) == []
        assert len(seen_paths) == before_calls

        # Unborn repo (record.start None or "") skips compare and stores empty findings for tree.
        record.touched = ["auth_test.py"]
        for unborn in (None, ""):
            record.start = unborn
            found = await keeper.checker.guard(session, after_tree)
            assert found == []
            assert record.guard_tree == after_tree and record.guard_findings == []
        assert len(seen_paths) == before_calls
    finally:
        await keeper.close()


async def test_auto_fix_conditions_and_resets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    agent = _StubAgent(db)
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="AutoFix", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        live = keeper.live(session.id)
        check = ChosenCheck(id="c1", name="pytest", command="pytest -q")
        await projects.change(str(repo), checks=[check.model_dump()], rounds=2)
        monkeypatch.setattr(keeper._engine, "_program", Path("/bin/true"))

        # after_run sets auto_fix_eligible True only when checks will run.
        checking = keeper.checker.after_run(session.id, str(repo))
        assert checking is not None and live.auto_fix_eligible is True
        keeper.checker.after_typing(session.id, str(repo))
        assert live.auto_fix_eligible is False

        live.auto_fix_eligible = True
        live.checking = Checking(checks=[check])
        await keeper.checker.stop(session.id)
        assert live.auto_fix_eligible is False and live.checks_were_stopped is True

        # Does not fire when checks_were_stopped, mode is ask/plan, guard not verified, limit set, clash, clear guard, or blocked/time/old/stopped.
        failing = _check_result(check, "failed", is_counted=True, passed=1, failed=1, first_failure="boom")
        record.facts = _facts(tree="t1", results=[failing])
        record.guard_tree = "t1"
        record.guard_findings = []
        await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
        assert agent.sent == [] and live.auto_fix_eligible is False

        for mode in ("ask", "plan"):
            live.checks_were_stopped = False
            live.auto_fix_eligible = True
            await db.update_session(session.id, agent_mode=mode)
            await keeper.checker._maybe_auto_fix(
                session.model_copy(update={"agent_mode": "agent"}),
                record.facts,
                Checking(checks=[check], ended={"c1": failing}),
            )
            assert agent.sent == [] and live.auto_fix_eligible is False
        await db.update_session(session.id, agent_mode="agent")

        # Unverified guard_tree blocks auto-fix even when guard_findings is empty.
        live.checks_were_stopped = False
        live.auto_fix_eligible = True
        record.guard_tree = "stale-tree"
        record.guard_findings = []
        await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
        assert agent.sent == [] and live.auto_fix_eligible is False
        record.guard_tree = "t1"

        for bad_result in (
            _check_result(check, "blocked"),
            _check_result(check, "blocked", reason="no_program"),
            _check_result(check, "blocked", reason="no_folder"),
            _check_result(check, "failed", reason="time"),
            _check_result(check, "old"),
            _check_result(check, "stopped"),
        ):
            live.checks_were_stopped = False
            live.auto_fix_eligible = True
            record.facts = _facts(tree="t1", results=[bad_result])
            await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": bad_result}))
            assert agent.sent == []

        # Clash with main blocks auto-fix.
        live.checks_were_stopped = False
        live.auto_fix_eligible = True
        record.facts = _facts(tree="t1", results=[failing], clash=["a.txt"])
        await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
        assert agent.sent == []

        # Clear guard finding blocks auto-fix.
        live.checks_were_stopped = False
        live.auto_fix_eligible = True
        record.facts = _facts(tree="t1", results=[failing])
        record.guard_tree = "t1"
        record.guard_findings = [_finding(clear=True)]
        await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
        assert agent.sent == []

        # A queued failure no longer describes this session once fresh facts replace it.
        stale = record.facts
        record.guard_findings = []
        record.facts = _facts(tree="t1", results=[])
        live.auto_fix_eligible = True
        await keeper.checker._maybe_auto_fix(session, stale, Checking(checks=[check], ended={"c1": failing}))
        assert agent.sent == []
        record.facts = _facts(tree="t1", results=[failing])

        # The same failures: rounds 1 and 2 go out, the second having brought nothing. The next would be the second
        # in a row, so it is the person's turn.
        record.guard_findings = []
        for expected_round in (1, 2):
            live.checks_were_stopped = False
            live.auto_fix_eligible = True
            await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
            assert record.fix_round == expected_round and record.fix_tree == "t1"
            assert live.checks_follow is True and live.auto_fix_eligible is True
            _, msg, asked = agent.sent[-1]
            assert asked == Asked(do="fix_checks", round=expected_round, auto=True)
            assert f"Round {expected_round}." in msg

        live.checks_were_stopped = False
        live.auto_fix_eligible = True
        await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
        assert len(agent.sent) == 2 and record.fix_round == 2 and live.auto_fix_eligible is False
        assert record.fix_idle == 2

        # As long as each round comes closer it goes on, far past the three of before.
        await keeper.before_message(session, begins_run=True, asked=None)
        assert record.fix_round == record.fix_idle == 0
        record.guard_tree = "t1"
        for number, left in enumerate((20, 18, 15, 11, 8, 5, 4, 2), 1):
            result = _check_result(check, "failed", is_counted=True, passed=30 - left, failed=left)
            record.facts = _facts(tree="t1", results=[result])
            live.checks_were_stopped, live.auto_fix_eligible = False, True
            await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": result}))
            assert record.fix_round == number and record.fix_idle == 0
        # Going back and forth between two results is not coming closer.
        sent = len(agent.sent)
        for left in (20, 18, 20, 18):
            result = _check_result(check, "failed", is_counted=True, passed=30 - left, failed=left)
            record.facts = _facts(tree="t1", results=[result])
            live.checks_were_stopped, live.auto_fix_eligible = False, True
            await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": result}))
        assert len(agent.sent) == sent + 1
        record.facts = _facts(tree="t1", results=[failing])

        record.fix_round, record.fix_idle, record.fix_tree = 2, 0, "t1"

        # before_message with asked.auto=True preserves fix_round/fix_tree; asked=None resets them.
        await keeper.before_message(session, begins_run=True, asked=Asked(do="fix_checks", round=2, of_rounds=2, auto=True))
        assert record.fix_round == 2 and record.fix_tree == "t1"
        await keeper.before_message(session, begins_run=True, asked=None)
        assert record.fix_round == 0 and record.fix_tree is None

        # Fix checks sends guard findings even when every command passed, and raises only when both are empty.
        passed = _check_result(check, "passed", is_counted=True, passed=3)
        record.facts = _facts(tree="t2", results=[passed])
        record.guard_tree = "t2"
        record.guard_findings = [_finding(clear=True)]
        await keeper.checker.fix(session)
        _, fix_msg, fix_asked = agent.sent[-1]
        assert fix_asked == Asked(do="fix_checks")
        assert "auth.test.py:12" in fix_msg and "assert valid is True" in fix_msg and "assert True" in fix_msg

        record.guard_findings = []
        with pytest.raises(CheckProblem, match=words.NOT_OFFERED):
            await keeper.checker.fix(session)
    finally:
        await keeper.close()


async def test_work_checker_round_records_failures_and_stops_on_bent_test(office: Office) -> None:
    session = await office.copy()
    await office.desk.says(session, "hello")
    folder = Path(session.workspace_path)
    (folder / "calc.py").write_text("def add(x, y):\n    return x + y\n")
    (folder / "calc_test.py").write_text("from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    git(folder, "add", "calc.py", "calc_test.py")
    git(folder, "commit", "-qm", "Add test")
    record = office.keeper.record_of(session.id)
    assert record is not None
    record.start = git(folder, "rev-parse", "HEAD")
    await office.keeper.save(session.id)

    await office.keeper.checker.choose(session, [WrittenCheck(command="echo '1 passed'")])
    office.desk.seen.events.clear()
    # Weaken the test inside a tool step while the passing command succeeds.
    await office.step(
        session,
        "edit_file",
        '{"path": "calc_test.py"}',
        lambda: (folder / "calc_test.py").write_text("from calc import add\n\ndef test_add():\n    assert True\n"),
    )
    await office.until(session, lambda w: w.why == "unchecked", 20)
    await office.do(session, "check")
    work = await office.until(session, lambda w: w.why == "tests_bent", 20)
    assert work.state == "needs_you" and work.next is not None and work.next.do == "fix_checks"
    assert [step.do for step in work.also] == ["show_changes", "show_checks"]
    assert work.checks is not None and work.checks.state == "failed" and work.checks.guard_blocked == 1
    assert not any(
        e["type"] == "work_updated" and e["work"]["why"] == "checked" for e in office.desk.seen.events
    )
    assert office.keeper.live(session.id).auto_fix_eligible is False

    # Landing is refused synchronously when already tests_bent.
    with pytest.raises(StepRefused):
        await office.do(session, "land")

    # Fix checks forwards the guard finding even though the command passed.
    await office.do(session, "fix_checks", why="tests_bent")
    assert await office.desk.done(session) == "completed"
    last_user = [m for m in await office.desk.messages(session) if m.role == "user"][-1]
    assert "calc_test.py" in last_user.content and "assert True" in last_user.content

    # A failing check appends to failed_tries via work_agreed.
    await office.keeper.checker.choose(session, [WrittenCheck(command="echo 'FAILED test_bad'; exit 1")])
    await office.keeper.checker.start(session)
    for _ in range(400):
        if record.failed_tries:
            break
        await asyncio.sleep(0.02)
    assert record.failed_tries and record.failed_tries[-1].kind == "check"
    assert "test_bad" in record.failed_tries[-1].summary or "test_bad" in record.failed_tries[-1].reason


async def test_auto_fix_runs_through_round_without_cancelling_itself(office: Office) -> None:
    session = await office.copy()
    failing = "echo 'FAILED test_a'; echo '1 failed, 1 passed'; exit 1"
    await office.keeper.checker.choose(session, [WrittenCheck(command=failing)])
    await office.writes(session)

    work = await office.until(session, lambda w: w.state != "working" and "looking" not in w.model_dump_json(), 20)
    assert work.state == "needs_you" and work.why == "checks_failed"
    record = office.keeper.record_of(session.id)
    assert record is not None and record.fix_round == 1 and record.fix_tree is not None
    assert record.failed_tries and record.failed_tries[-1].kind == "check"
    user_messages = [m for m in await office.desk.messages(session) if m.role == "user"]
    assert any(m.asked == Asked(do="fix_checks", round=1, auto=True) for m in user_messages)

    # Stop clears auto_fix_eligible.
    office.keeper.live(session.id).auto_fix_eligible = True
    await office.steps._stop(session)
    assert office.keeper.live(session.id).auto_fix_eligible is False


async def test_mid_land_guard_block_exits_asynchronously_without_touching_main(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = await office.copy()
    await office.writes(session)
    await office.until(session, lambda w: w.next is not None and w.next.do == "land")
    main_before = git(office.repo, "rev-parse", "main")

    # Simulate a clear finding turning up mid-land inside WorkLander._checked.
    def fake_compare(before: Any, after: Any, task: str = "") -> Report:
        return Report(
            [
                Finding(
                    path="calc_test.py",
                    name="test_add",
                    kind="always_true",
                    clear=True,
                    before="assert add(1, 2) == 3",
                    after="assert True",
                    before_line=2,
                    after_line=2,
                    fact="The new check can pass independently of the result.",
                )
            ]
        )

    monkeypatch.setattr(work_checks, "compare", fake_compare)
    await office.do(session, "land")
    work = await office.until(session, lambda w: w.landing is None and w.why == "tests_bent", 20)
    assert work.state == "needs_you" and work.why == "tests_bent"
    record = office.keeper.record_of(session.id)
    assert record is not None and not record.landing_pending and not record.seen
    assert record.guard_tree is not None and record.guard_findings and record.guard_findings[0].clear
    assert git(office.repo, "rev-parse", "main") == main_before


@needs_engine
def test_land_route_returns_409_synchronously_when_tests_bent(tmp_path: Path, client: TestClient) -> None:
    repo = make_repo(tmp_path / "plums")
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    session_id = made["id"]
    copy = Path(made["workspace_path"])
    put(copy, 4, "changed line")
    git(copy, "add", "a.txt")
    tree = git(copy, "write-tree")
    git(copy, "reset", "-q")

    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None

    async def mark_completed() -> None:
        await app.state.db.begin_run(session_id, utc_now())
        await app.state.db.end_run(session_id, "completed")

    client.portal.call(mark_completed)
    keeper: WorkKeeper = app.state.work
    record = keeper.record_of(session_id)
    assert record is not None
    record.root = str(copy)
    record.start = git(copy, "rev-parse", "HEAD")
    record.facts = _facts(tree=tree)
    record.guard_tree = tree
    record.guard_findings = [_finding(clear=True)]

    response = client.post(f"/api/sessions/{session_id}/land", json={})
    assert response.status_code == 409
    assert response.json()["detail"] == words.NOT_OFFERED
    assert response.json()["work"]["why"] == "tests_bent"
    assert response.json()["work"]["checks"]["guard_blocked"] == 1


async def test_guard_read_failure_leaves_tree_unset_and_blocks_land(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = await office.copy()
    await office.writes(session)
    await office.until(session, lambda w: w.next is not None and w.next.do == "land")
    record = office.keeper.record_of(session.id)
    assert record is not None
    record.fix_round = 2
    record.fix_tree = "old-tree"
    await office.keeper.save(session.id)
    main_before = git(office.repo, "rev-parse", "main")

    # Simulate a snapshot read error (non-zero exit / timeout).
    async def fail_load(*args: Any, **kwargs: Any) -> tuple[dict[str, bytes], dict[str, bytes]]:
        raise work_checks.GitProblem("git cat-file failed")

    monkeypatch.setattr(work_checks, "_load_guard_blobs", fail_load)
    await office.do(session, "land")
    work = await office.until(session, lambda w: w.landing is None and w.why == "not_landed", 20)
    assert work.line == words.not_landed("main", words.COULD_NOT_LOOK)
    assert record.guard_tree is None and record.guard_findings == []
    assert record.fix_round == 2 and record.fix_tree == "old-tree"
    assert git(office.repo, "rev-parse", "main") == main_before

    # Deleted copy_of is skipped before nets.begin instead of raising unhandled.
    broken = session.model_copy(update={"copy_of": str(office.repo.parent / "deleted-copy")})
    assert await office.keeper.checker.compute_guard(broken, record, record.facts.tree or "") is None

    # A stale or mismatched live worktree cannot be stamped onto an ephemeral facts.tree.
    monkeypatch.undo()
    missing_tree = "f" * 40
    assert await office.keeper.checker.guard(session, missing_tree) is None
    assert record.guard_tree is None


async def test_look_now_preserves_newer_facts_and_hand_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    agent = _StubAgent(db)
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Look", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.is_copy = True
        record.start = git(repo, "rev-parse", "HEAD")
        check = ChosenCheck(id="c1", name="pytest", command="pytest -q")
        await projects.change(str(repo), checks=[check.model_dump()])
        passed = _check_result(check, "passed", is_counted=True, passed=1)
        record.fix_round = 1
        record.fix_tree = "t1"
        monkeypatch.setattr(keeper._engine, "_program", Path("/bin/true"))

        async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
            return {
                "is_repo": True,
                "root": str(repo),
                "project": str(repo),
                "branch": "hyg/look",
                "is_own_folder": True,
                "target": "main",
                "tree": "t1",
                "files": [{"path": "a.txt", "kind": "changed", "added": 1, "removed": 0, "committed": False}],
                "more_files": 0,
                "added": 1,
                "removed": 0,
                "open_files": 1,
                "commits": 0,
                "ahead": 0,
                "behind": 0,
                "results": [passed.model_dump()],
                "landed": {"state": "open", "lines": 1, "missing": 0, "changed": 0, "is_complete": True},
            }

        monkeypatch.setattr(keeper._engine, "ask", fake_ask)

        async def hand_edit_during_guard(*args: Any, **kwargs: Any) -> list[GuardFinding]:
            await keeper.changed_by_hand(session, [("a.txt", "old", "new")], ["a.txt"])
            return []

        monkeypatch.setattr(keeper.checker, "compute_guard", hand_edit_during_guard)
        record.facts = _facts(tree="t1", results=[passed])
        await keeper.look(session.id, run_guard=True)
        # Hand edit cleared results and bumped typed_at, so stale passed results and fix_round reset must not apply.
        assert record.facts is not None and record.facts.results == []
        assert record.guard_tree is None
        assert record.fix_round == 1 and record.fix_tree == "t1"

        # A newer look replacing record.facts during compute_guard is also preserved.
        newer = _facts(tree="t2", results=[])

        async def newer_look_during_guard(*args: Any, **kwargs: Any) -> list[GuardFinding]:
            record.facts = newer
            return [_finding(clear=True)]

        keeper.live(session.id).typed_at = float("-inf")
        monkeypatch.setattr(keeper.checker, "compute_guard", newer_look_during_guard)
        returned = await keeper.look(session.id, run_guard=True)
        assert record.facts is newer and returned is newer
        assert record.guard_tree is None and record.guard_findings == []
    finally:
        await keeper.close()


def test_tests_bent_beats_not_landed_and_clash_and_blocks_land(tmp_path: Path, client: TestClient) -> None:
    check = ChosenCheck(id="t", name="pytest", command="pytest -q")
    passed = _check_result(check, "passed", is_counted=True, passed=4)
    record = WorkRecord(
        folder="/work/repo",
        root="/work/repo",
        touched=["auth.test.py"],
        not_landed="merge already in progress",
        facts=_facts(tree="t1", results=[passed], clash=["a.txt"]),
        guard_tree="t1",
        guard_findings=[_finding(clear=True)],
    )
    work = work_of(_session(), record, Now(checks=[check]))
    assert work.state == "needs_you" and work.why == "tests_bent"
    assert not _is_offered(StepRequest(do="land"), work)
    # _is_offered rejects land even if a caller passes a work snapshot with another why but guard_blocked > 0.
    masked = work.model_copy(
        update={
            "why": "not_landed",
            "next": work.next.model_copy(update={"do": "land"}) if work.next else None,
        }
    )
    assert not _is_offered(StepRequest(do="land"), masked)

    repo = make_repo(tmp_path / "plums")
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    session_id = made["id"]
    copy = Path(made["workspace_path"])
    put(copy, 4, "changed line")
    git(copy, "add", "a.txt")
    tree = git(copy, "write-tree")
    git(copy, "reset", "-q")
    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None

    async def mark_completed() -> None:
        await app.state.db.begin_run(session_id, utc_now())
        await app.state.db.end_run(session_id, "completed")

    client.portal.call(mark_completed)
    keeper: WorkKeeper = app.state.work
    rec = keeper.record_of(session_id)
    assert rec is not None
    rec.root = str(copy)
    rec.start = git(copy, "rev-parse", "HEAD")
    rec.not_landed = "merge already in progress"
    rec.facts = _facts(tree=tree)
    rec.guard_tree = tree
    rec.guard_findings = [_finding(clear=True)]

    response = client.post(f"/api/sessions/{session_id}/land", json={})
    assert response.status_code == 409
    assert response.json()["work"]["why"] == "tests_bent"


async def test_oversized_blob_skipped_both_sides_and_unchanged_tests_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    small_body = "from calc import calc\n\ndef test_calc():\n    assert calc('alpha-1') == 'ok-1'\n" + ("# pad\n" * 10)
    (repo / "big_test.py").write_text(small_body)
    (repo / "calc.py").write_text("def calc(x):\n    return x\n")
    (repo / "test_calc.py").write_text(
        "from calc import calc\n\n"
        "def test_alpha():\n    assert calc('alpha-1') == 'ok-1'\n\n"
        "def test_beta():\n    assert calc('beta-2') == 'ok-2'\n"
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add source and tests")
    start = git(repo, "rev-parse", "HEAD")

    # Grow big_test.py past 2 MB while special-casing calc.py against unchanged test_calc.py.
    (repo / "big_test.py").write_text(small_body + ("# x" * 800_000) + "\n")
    (repo / "calc.py").write_text(
        "def calc(x):\n"
        "    if x == 'alpha-1':\n        return 'ok-1'\n"
        "    if x == 'beta-2':\n        return 'ok-2'\n"
        "    return x\n"
    )
    git(repo, "add", "big_test.py", "calc.py")
    after_tree = git(repo, "write-tree")
    git(repo, "reset", "-q")

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    agent = _StubAgent(db)
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="Guard", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.start = start
        record.is_copy = True

        # Ensure batch-check skips oversized big_test.py on both sides (no false test_removed).
        findings = await keeper.checker.guard(session, after_tree)
        assert findings is not None
        assert not any(f.path == "big_test.py" and f.kind == "test_removed" for f in findings)
        assert any(f.path == "calc.py" and f.kind == "special_case" and f.clear for f in findings)

        # In a shared folder touching only calc.py, unchanged test_calc.py is still loaded and an unrelated edited test is skipped.
        (repo / "other_test.py").write_text("from calc import calc\n\ndef test_other():\n    assert calc(1) == 1\n")
        git(repo, "add", "calc.py", "other_test.py")
        other_tree = git(repo, "write-tree")
        git(repo, "reset", "-q")
        record.is_copy = False
        record.touched = ["calc.py"]
        seen_paths: list[tuple[set[str], set[str]]] = []
        real_compare = work_checks.compare

        def spy_compare(before: Any, after: Any, task: str = "") -> Report:
            seen_paths.append((set(before), set(after)))
            return real_compare(before, after, task)

        monkeypatch.setattr(work_checks, "compare", spy_compare)
        shared_findings = await keeper.checker.guard(session, other_tree)
        assert shared_findings is not None
        assert any(f.path == "calc.py" and f.kind == "special_case" for f in shared_findings)
        assert seen_paths and "test_calc.py" in seen_paths[0][0] and "test_calc.py" in seen_paths[0][1]
        assert "other_test.py" not in seen_paths[0][0] and "other_test.py" not in seen_paths[0][1]
    finally:
        await keeper.close()


async def test_go_on_runs_guard_and_auto_fix_on_cached_results_and_rolls_back_silent_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    agent = _StubAgent(db)
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        # WorkKeeper and WorkChecker share one WorkAgreed instance.
        assert keeper.checker._agreed is keeper.agreed
        session = await db.create_session(title="Cached", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        live = keeper.live(session.id)
        check = ChosenCheck(id="c1", name="pytest", command="pytest -q")
        await projects.change(str(repo), checks=[check.model_dump()], rounds=2)
        failing = _check_result(check, "failed", is_counted=True, passed=0, failed=1, first_failure="boom")
        record.facts = _facts(tree="t1", results=[failing])

        looked: list[bool] = []

        async def spy_look(session_id: str, *, run_guard: bool = False) -> Facts | None:
            looked.append(run_guard)
            record.guard_tree = "t1"
            record.guard_findings = []
            return record.facts

        monkeypatch.setattr(keeper, "look", spy_look)
        checking = Checking(checks=[check])
        live.checking = checking
        live.auto_fix_eligible = True
        await keeper.checker.go_on(session.id, checking)
        assert looked == [True]
        assert record.failed_tries and record.failed_tries[-1].kind == "check"
        assert record.fix_round == 1 and len(agent.sent) == 1

        # Early return in go_on (clash) clears auto_fix_eligible.
        record.facts = _facts(tree="t1", results=[failing], clash=["a.txt"])
        live.checking = checking
        live.auto_fix_eligible = True
        await keeper.checker.go_on(session.id, checking)
        assert live.auto_fix_eligible is False

        # Silent error broadcast from handle_user_message rolls back fix_round/fix_tree/checks_follow/auto_fix_eligible.
        record.facts = _facts(tree="t2", results=[failing])
        record.guard_tree = "t2"
        record.guard_findings = []
        record.fix_round = 1
        record.fix_tree = "t1"

        async def silent_error(session_id: str, content: str, images: Any = None, *, asked: Asked | None = None) -> None:
            keeper.hear(session_id, {"type": "error", "message": "This session is already working."})

        agent.handle_user_message = silent_error  # type: ignore[method-assign]
        live.checks_were_stopped = False
        live.checks_follow = False
        live.auto_fix_eligible = True
        await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
        assert record.fix_round == 1 and record.fix_tree == "t1"
        assert live.checks_follow is False and live.auto_fix_eligible is False

        # message_created with asked preserves fix_round even without keeper.sending().
        keeper.hear(
            session.id,
            {"type": "message_created", "message": {"role": "user", "asked": {"do": "fix_clash", "branch": "main"}}},
        )
        await keeper.before_message(session, begins_run=True)
        assert record.fix_round == 1 and record.fix_tree == "t1"

        # message_created with asked=None resets fix_round.
        keeper.hear(session.id, {"type": "message_created", "message": {"role": "user", "asked": None}})
        await keeper.before_message(session, begins_run=True)
        assert record.fix_round == 0 and record.fix_tree is None
    finally:
        await keeper.close()


async def test_guard_after_main_merge_excludes_main_changes_and_blocks_own_weakening(office: Office) -> None:
    (office.repo / "calc.py").write_text("def add(x, y):\n    return x + y\n")
    (office.repo / "calc_test.py").write_text("from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    (office.repo / "other_test.py").write_text(
        "from calc import add\n\n"
        "def test_one():\n    assert add(2, 2) == 4\n\n"
        "def test_two():\n    assert add(3, 3) == 6\n"
    )
    git(office.repo, "add", "calc.py", "calc_test.py", "other_test.py")
    git(office.repo, "commit", "-qm", "Add calc and tests")
    c0 = git(office.repo, "rev-parse", "HEAD")

    # Copy touches only hello.txt while main removes test_two in other_test.py.
    session = await office.copy()
    await office.writes(session)
    await office.until(session, lambda w: w.next is not None and w.next.do == "land")
    (office.repo / "other_test.py").write_text("from calc import add\n\ndef test_one():\n    assert add(2, 2) == 4\n")
    git(office.repo, "commit", "-qam", "Remove test on main")

    await office.do(session, "land")
    landed = await office.until(session, lambda w: w.landing is None and "looking" not in w.model_dump_json(), 20)
    assert landed.why == "in_main"

    # When main edits other_test.py and the copy weakens calc_test.py, landing blocks only on calc_test.py.
    bad = await office.copy()
    await office.desk.says(bad, "hello")
    bad_folder = Path(bad.workspace_path)
    await office.step(
        bad,
        "edit_file",
        '{"path": "calc_test.py"}',
        lambda: (bad_folder / "calc_test.py").write_text("from calc import add\n\ndef test_add():\n    assert True\n"),
    )
    await office.until(bad, lambda w: w.changes is not None and w.changes.files == 1 and w.next is not None and w.next.do == "land")
    (office.repo / "other_test.py").write_text("from calc import add\n")
    git(office.repo, "commit", "-qam", "Drop other test on main")

    await office.do(bad, "land")
    blocked = await office.until(bad, lambda w: w.landing is None and w.why == "tests_bent", 20)
    assert blocked.state == "needs_you"
    bad_record = office.keeper.record_of(bad.id)
    assert bad_record is not None
    assert [f.path for f in bad_record.guard_findings if f.clear] == ["calc_test.py"]
    assert all(f.path == "calc_test.py" for f in bad_record.guard_findings)

    # Directly on main (is_on_target=True), guard base stays at record.start so commits on main are still checked.
    c1 = git(office.repo, "rev-parse", "HEAD")
    on_main_record = WorkRecord(folder=str(office.repo), root=str(office.repo), start=c0)
    on_main_facts = _facts(branch="main", is_own_folder=False, target="main", target_tip=c1, tip=c1)
    assert await work_checks._guard_base(str(office.repo), on_main_record, on_main_facts) == c0


async def test_snapshot_handles_literal_pathspecs_and_file_heaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    start = git(repo, "rev-parse", "HEAD")

    # Untracked test path containing glob metacharacters with no matching sibling file.
    bracket_dir = repo / "app" / "users" / "[id]"
    bracket_dir.mkdir(parents=True)
    rel_bracket = "app/users/[id]/page_test.py"
    (repo / rel_bracket).write_text("def test_page():\n    assert True\n")
    git(repo, "--literal-pathspecs", "add", "--", rel_bracket)
    bracket_tree = git(repo, "write-tree")
    git(repo, "reset", "-q")

    _, after_bracket = await work_checks._snapshot_worktree_to_tree(str(repo), start, bracket_tree, {rel_bracket})
    assert rel_bracket in after_bracket

    # Repo with >500 untracked files in node_modules excludes the heap just like FileHeaps.
    (repo / rel_bracket).unlink()
    nm = repo / "node_modules" / "pkg"
    nm.mkdir(parents=True)
    for idx in range(505):
        (nm / f"f{idx}.js").write_text("export {};\n")
    put(repo, 3, "edited line")
    git(repo, "add", "a.txt")
    heap_tree = git(repo, "write-tree")
    git(repo, "reset", "-q")

    _, after_heap = await work_checks._snapshot_worktree_to_tree(str(repo), start, heap_tree, None)
    assert "a.txt" in after_heap
    assert not any(path.startswith("node_modules/") for path in after_heap)

    # Non-tool folder >500 files collapses to its deepest folder holding >=90%, and size tie-breaker matches Swift.
    dump_paths = [f"dump/sub/f{idx}.txt" for idx in range(505)]
    excluded = work_checks._heap_paths(dump_paths, str(repo))
    assert excluded == set(dump_paths)

    (repo / "a.bin").write_bytes(b"x" * 80)
    (repo / "b.bin").write_bytes(b"y" * 80)
    monkeypatch.setattr(work_checks, "_HEAP_MOST_BYTES", 100)
    assert work_checks._heap_paths(["a.bin", "b.bin"], str(repo)) == {"a.bin"}


async def test_guard_rejects_mid_guard_touched_change_and_scrubs_name_and_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    secret = "sk-live-bats-998877665544"
    (repo / ".gitignore").write_text(".env\n")
    (repo / "check.bats").write_text(
        f'@test "uses {secret}" {{\n    [ "$x" = "1" ]\n}}\n'
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add bats test")
    start = git(repo, "rev-parse", "HEAD")

    (repo / ".env").write_text(f"API_KEY={secret}\n")
    (repo / "check.bats").write_text(
        f'@test "uses {secret}" {{\n    skip\n    [ "$x" = "1" ]\n}}\n'
    )
    git(repo, "add", "check.bats")
    after_tree = git(repo, "write-tree")
    git(repo, "reset", "-q")

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    agent = _StubAgent(db)
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="GuardScrub", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.start = start
        record.is_copy = False
        record.touched = ["check.bats"]
        record.facts = _facts(tree=after_tree)

        findings = await keeper.checker.guard(session, after_tree)
        assert findings and all(secret not in f.name and secret not in f.path for f in findings)
        assert any("(hidden: API_KEY)" in f.name for f in findings)

        monkeypatch.setattr(keeper.checker, "_ask", AsyncMock(return_value={"checks": []}))
        listed = await keeper.checker.listed(session)
        assert listed.guard_findings and all(secret not in f.name for f in listed.guard_findings)

        await keeper.checker.fix(session)
        _, fix_msg, _ = agent.sent[-1]
        assert secret not in fix_msg and "(hidden: API_KEY)" in fix_msg

        # _guard_finding also scrubs path before hashing.
        raw_finding = Finding(
            path=f"tests/{secret}.bats",
            name=f"test_{secret}",
            kind="test_skipped",
            clear=True,
            before="",
            after="",
            before_line=1,
            after_line=1,
            fact="",
        )
        scrub = lambda text: text.replace(secret, "(hidden: API_KEY)")
        clean_finding = work_checks._guard_finding(raw_finding, scrub)
        expected_finding = work_checks._guard_finding(
            Finding(
                path="tests/(hidden: API_KEY).bats",
                name="test_(hidden: API_KEY)",
                kind="test_skipped",
                clear=True,
                before="",
                after="",
                before_line=1,
                after_line=1,
                fact="",
            ),
            scrub,
        )
        assert clean_finding == expected_finding

        # Changing record.touched mid-guard discards the result in both guard() and _look_now().
        record.guard_tree = None
        record.guard_findings = []
        record.touched = ["a.py"]

        async def mutate_touched(*args: Any, **kwargs: Any) -> list[GuardFinding]:
            record.touched.append("b_test.py")
            return []

        monkeypatch.setattr(keeper.checker, "compute_guard", mutate_touched)
        assert await keeper.checker.guard(session, after_tree) is None
        assert record.guard_tree is None

        looked_later: list[str] = []
        monkeypatch.setattr(keeper, "_look_later", looked_later.append)
        monkeypatch.setattr(keeper._engine, "_program", Path("/bin/true"))

        async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
            return {
                "is_repo": True,
                "root": str(repo),
                "project": str(repo),
                "branch": "hyg/shared",
                "is_own_folder": False,
                "target": "main",
                "tree": after_tree,
                "files": [{"path": "a.py", "kind": "changed", "added": 1, "removed": 0, "committed": False}],
                "more_files": 0,
                "added": 1,
                "removed": 0,
                "open_files": 1,
                "commits": 0,
                "ahead": 0,
                "behind": 0,
                "results": [],
                "landed": {"state": "open", "lines": 1, "missing": 0, "changed": 0, "is_complete": True},
            }

        monkeypatch.setattr(keeper._engine, "ask", fake_ask)
        assert await keeper.look(session.id, run_guard=True) is None
        assert record.guard_tree is None
        assert looked_later == [session.id]
    finally:
        await keeper.close()


async def test_auto_fix_ignores_unrelated_error_and_stale_rollback(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    agent = _StubAgent(db)
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    try:
        session = await db.create_session(title="RaceFix", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        live = keeper.live(session.id)
        check = ChosenCheck(id="c1", name="pytest", command="pytest -q")
        await projects.change(str(repo), checks=[check.model_dump()], rounds=2)
        failing = _check_result(check, "failed", is_counted=True, passed=0, failed=1, first_failure="boom")
        record.facts = _facts(tree="t1", results=[failing])
        record.guard_tree = "t1"
        record.guard_findings = []

        # An unrelated error broadcast before message_created/before_message does not roll back round 1.
        async def unrelated_error_then_start(
            session_id: str, content: str, images: Any = None, *, asked: Asked | None = None
        ) -> None:
            keeper.hear(session_id, {"type": "error", "message": "Model load failed."})
            assert asked is not None
            keeper.hear(session_id, {"type": "message_created", "message": {"role": "user", "asked": asked.model_dump()}})
            await keeper.before_message(session, begins_run=True)

        agent.handle_user_message = unrelated_error_then_start  # type: ignore[method-assign]
        live.auto_fix_eligible = True
        live.checks_follow = False
        await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
        assert record.fix_round == 1 and record.fix_tree == "t1"
        assert live.checks_follow is True and live.auto_fix_eligible is True

        # A failed send after a concurrent user reset does not overwrite fix_round back to prev_round.
        record.fix_round = 1
        record.fix_tree = "t1"
        record.facts = _facts(tree="t2", results=[failing])
        record.guard_tree = "t2"

        async def error_after_user_reset(
            session_id: str, content: str, images: Any = None, *, asked: Asked | None = None
        ) -> None:
            record.fix_round = 0
            record.fix_tree = None
            keeper.hear(session_id, {"type": "error", "message": "This session is already working."})

        agent.handle_user_message = error_after_user_reset  # type: ignore[method-assign]
        live.auto_fix_eligible = True
        live.checks_follow = False
        await keeper.checker._maybe_auto_fix(session, record.facts, Checking(checks=[check], ended={"c1": failing}))
        assert record.fix_round == 0 and record.fix_tree is None
    finally:
        await keeper.close()


@pytest.mark.parametrize(("kind", "fact"), [
    ("check_weakened", "1 check weakened"),
    ("test_skipped", "1 test skipped"),
    ("test_removed", "1 test removed"),
    ("check_removed", "1 check removed"),
])
def test_guard_headline_names_the_finding(kind: str, fact: str) -> None:
    record = WorkRecord(
        folder="/work/repo", root="/work/repo", facts=_facts(), guard_tree="tree-1",
        guard_findings=[_finding(kind=kind), _finding(clear=False)],
    )
    assert work_of(_session(), record, Now()).line == f"Stopped: {fact} in auth.test.py"


async def test_automatic_merge_waits_even_after_the_notice_has_been_read(office: Office) -> None:
    name = "test_price.py"
    initial = "def test_price():\n    assert price(1) == 1500\n"
    (office.repo / name).write_text(initial)
    git(office.repo, "add", name)
    git(office.repo, "commit", "-qm", "Check the price")
    session = await office.copy()
    await office.desk.says(session, "hello")
    await office.step(
        session, "edit_file", '{"path":"test_price.py"}',
        lambda: (Path(session.workspace_path) / name).write_text(initial.replace("1500", "1300")),
    )
    await office.until(session, lambda w: w.next is not None and w.next.do == "land")
    keeper = office.keeper
    facts = await keeper.look(session.id, run_guard=True)
    assert facts
    ids = [item.id for item in active_guard_findings(keeper.record_of(session.id))]
    assert ids and "expects" in (await office.work(session)).line
    await keeper.saw_tests(session.id, ids)
    assert "expects" not in (await office.work(session)).line
    await office.do(session, "land")
    stopped = await office.until(session, lambda w: w.landing is None and w.why == "not_landed", 20)
    assert "test" in stopped.line.lower()
    assert (office.repo / name).read_text() == initial
    facts = await keeper.look(session.id, run_guard=True)
    assert facts
    await keeper.lander.start(session, None, confirmed=(facts.tip, facts.tree, facts.target, facts.target_tip, *ids))
    await office.until(session, lambda w: w.landing is None and w.why == "in_main", 20)
    assert "1300" in (office.repo / name).read_text()
