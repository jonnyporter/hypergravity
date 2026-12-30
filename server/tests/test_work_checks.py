"""Checks of a project: chosen by a person, run by themselves, with the real engine."""

from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from office import Desk, Office, client, desk, git, make_repo, needs_engine, office, own_surroundings, put  # noqa: F401
from support.programs import shell_program

from hypergravity_server import tools, words
from hypergravity_server.db import utc_now
from hypergravity_server.models import Asked, SessionSummary, Work
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import Checking
from hypergravity_server.work_checks import CheckProblem, WorkChecker, WrittenCheck
from hypergravity_server.work_steps import StepRefused


async def _choose(office: Office, session: SessionSummary, *commands: str, **more: Any) -> list[str]:
    chosen = await office.keeper.checker.choose(session, [WrittenCheck(command=command, **more) for command in commands])
    return [check.id for check in chosen]


async def _checked(office: Office, session: SessionSummary) -> Work:
    return await office.until(session, lambda work: work.state != "working" and "looking" not in work.model_dump_json(), 20 if sys.platform != "win32" else 60)


async def test_checks_run_by_themselves_after_a_change(office: Office) -> None:
    session = await office.copy()
    await _choose(office, session, "echo '3 passed in 0.1s'; test -f hello.txt")
    # Nothing was changed yet, so there is nothing to say about it.
    assert (await office.work(session)).why == "new"

    office.desk.seen.events.clear()
    await office.writes(session)
    work = await _checked(office, session)
    assert (work.state, work.why, work.line) == ("ready", "checked", words.and_no_clash(words.checks_passed(3)))
    assert work.checks is not None and (work.checks.state, work.checks.passed, work.checks.where) == ("passed", 3, "copy")
    assert not work.seen and work.next is not None and work.next.do == "land"
    # On the way there it never looked finished.
    await office.heard("checked")
    told = [event["work"]["why"] for event in office.desk.seen.events if event["type"] == "work_updated"]
    assert told.count("checked") == 1 and "checking" in told
    assert not {"no_checks", "unchecked", "answered"} & set(told)
    assert any(event["type"] == "check_output" and "3 passed" in event["text"] for event in office.desk.seen.events)

    # The result is for exactly these files.
    folder = Path(session.workspace_path)
    (folder / "hello.txt").write_text("other\n")
    work = await office.until(session, lambda work: work.why == "unchecked")
    assert (work.next and work.next.do, [step.do for step in work.also]) == ("check", ["land"])
    # Everything as it was, and so is the result.
    (folder / "hello.txt").write_text("hello\n")
    (folder / "hello.txt").write_text((folder / "hello.txt").read_text())
    await office.do(session, "check")
    assert (await _checked(office, session)).why == "checked"


async def test_a_failed_check_never_looks_ready(office: Office) -> None:
    session = await office.copy()
    failing = "test -f fixed.txt || { echo 'FAILED tests/test_a.py::test_plums - assert 1 == 2'; echo '1 failed, 2 passed in 0.1s'; exit 1; }"
    await _choose(office, session, failing, "true")
    await office.writes(session)
    work = await _checked(office, session)
    assert (work.state, work.why, work.line) == ("needs_you", "checks_failed", words.checks_failed(1, 4))
    assert work.checks is not None and "test_plums" in (work.checks.first_failure or "")
    assert (work.next and work.next.do, [step.do for step in work.also]) == ("fix_checks", ["show_checks"])
    await office.heard("checks_failed")
    # It is kept, for a helper that starts again.
    facts = office.keeper.facts_of(session.id)
    assert facts is not None and sorted(result.state for result in facts.results) == ["failed", "passed"]

    office.desk.seen.events.clear()
    await office.do(session, "fix_checks", why="checks_failed")
    assert await office.desk.done(session) == "completed"
    said = [message for message in await office.desk.runner.db.list_messages(session.id) if message.role == "user"][-1]
    assert "test_plums" in said.content and failing in said.content and "`true`" not in said.content
    # The apps show such a message as what it is, not as something that the person has written.
    assert said.asked == Asked(do="fix_checks")
    created = [event["message"] for event in office.desk.seen.events if event["type"] == "message_created"]
    assert [message["asked"] for message in created if message["role"] == "user"] == [{"do": "fix_checks", "branch": None}]
    # Nothing was changed, so the old result still holds and nothing runs.
    assert (await office.settled(session)).why == "checks_failed"

    # Someone fixes it by hand.
    (Path(session.workspace_path) / "fixed.txt").write_text("")
    await office.until(session, lambda work: work.why == "unchecked")
    await office.do(session, "check")
    assert (await _checked(office, session)).line == words.and_no_clash(words.checks_passed(2))


async def test_a_check_that_could_not_start_stays_visible(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:
    session = await office.copy()
    await office.keeper.look(session.id)
    await office.desk.runner.db.begin_run(session.id, utc_now())
    (Path(session.workspace_path) / "change.txt").write_text("new\n")
    await office.desk.runner.db.end_run(session.id, "completed")
    checker = office.keeper.checker
    checks = await checker.choose(session, [WrittenCheck(command="true", name="Build")])
    with monkeypatch.context() as patch:
        patch.setattr("hypergravity_server.work_checks.command_profile", Mock(side_effect=tools.WorkspaceSecurityError()))
        await checker.run(session, checks)
    work = await office.work(session)
    assert work.why == "checks_failed" and work.line == words.check_did_not_start("Build")
    result = (await checker.listed(session)).checks[0].result
    assert result and result.state == "failed" and result.reason == "no_start"
    await office.keeper.look(session.id)
    assert (await office.work(session)).why == "checks_failed"
    await checker.run(session, checks)
    assert (await office.work(session)).why == "checked"
    passed = (await checker.listed(session)).checks[0].result
    assert passed and passed.state == "passed"


async def test_stopping_and_starting_again(office: Office) -> None:
    session = await office.copy()
    mark = office.repo.parent / "went-on"
    await _choose(office, session, f"echo began; sleep 20; touch '{mark}'")
    await office.writes(session)
    await office.desk.until(lambda: office.desk.event("check_output"), "the check")
    work = await office.work(session)
    assert (work.state, work.why, work.next and work.next.do) == ("working", "checking", "stop")
    listed = (await office.keeper.checker.listed(session)).checks[0]
    assert listed.result is not None and (listed.result.state, listed.result.output) == ("running", "began\n")
    with pytest.raises(CheckProblem, match=words.CHECKS_ARE_RUNNING):
        await office.keeper.checker.start(session)

    began = time.monotonic()
    await office.do(session, "stop")
    work = await office.work(session)
    assert (work.state, work.line) == ("ready", words.changed_checks_stopped(1)) and time.monotonic() - began < 2

    # A message to the agent ends them too. What they would say is about files that will not stay.
    office.desk.seen.events.clear()
    await office.do(session, "check")
    await office.desk.until(lambda: office.desk.event("check_output"), "the check")
    await office.desk.runner.handle_user_message(session.id, "hello")
    assert office.keeper.live(session.id).checking is None
    assert await office.desk.done(session) == "completed"
    assert (await office.settled(session)).line == words.changed_not_checked(1)


async def test_only_what_a_person_wants_runs_by_itself(office: Office) -> None:
    session, log = await office.copy(), office.repo.parent / "log"
    ids = await _choose(office, session, "true")
    await office.projects.change(str(office.repo), checks_by_itself=False)
    assert not (await office.keeper.checker.listed(session)).by_itself
    await office.writes(session)
    assert (await office.settled(session)).why == "unchecked"
    # One of the list, chosen or not. Without the sandbox it may write anywhere.
    await office.desk.runner.db.update_session(session.id, sandbox_policy="unrestricted")
    free = await office.desk.runner.db.get_session(session.id)
    assert free is not None
    await _choose(office, free, f"echo more >> '{log}'")
    await office.keeper.checker.start(free, ids[0])
    await office.until(session, lambda work: work.why != "checking")
    assert not log.exists() and (await office.work(session)).why == "unchecked"
    await office.keeper.checker.start(free)
    assert (await _checked(office, session)).why == "checked" and log.read_text() == "more\n"
    with pytest.raises(CheckProblem, match=words.NO_SUCH_CHECK):
        await office.keeper.checker.start(session, "nothing")
    with pytest.raises(CheckProblem, match=words.NO_SUCH_CHECK):
        await office.keeper.checker.choose(session, ["nothing"])


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has this sandbox")
async def test_checks_stop_if_the_key_cannot_be_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    key = tmp_path / "key.json"
    key.write_text("secret")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(key))
    monkeypatch.setattr(tools, "_sandbox_probe_cache", False)
    engine = Mock()
    engine.ask = AsyncMock(return_value={"check": "one", "name": "Test", "state": "passed"})
    checker = WorkChecker(Mock(), engine, Mock(), Mock())
    session = SessionSummary(id="s", title="Test", workspace_path=str(tmp_path), model_id="m", created_at="", updated_at="")
    check = ChosenCheck(id="one", name="echo private-text", command="echo private-text")
    checking = Checking([check])
    await checker._one(session, checking, check)
    engine.ask.assert_not_awaited()
    assert checking.ended[check.id].state == "blocked"
    assert "private-text" not in caplog.text


async def test_a_check_has_the_rules_of_the_session(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    key = office.repo.parent / "key.json"
    key.write_text("secret")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(key))
    session = await office.copy()
    (Path(session.workspace_path) / "mine.txt").write_text("mine\n")
    # It works in its copy, and cannot read the key that approves steps. Only macOS can keep a command from a file.
    tries = f" && if cat '{key}'; then exit 1; fi" if sys.platform == "darwin" else ""
    await _choose(office, session, f"echo x > inside.txt && rm mine.txt{tries}")
    await office.desk.runner.handle_user_message(session.id, "hello")
    assert await office.desk.done(session) == "completed"
    # Nothing was changed in this run.
    await office.until(session, lambda work: work.why == "unchecked")
    await office.do(session, "check")
    assert (await _checked(office, session)).why == "checked"
    assert sorted(path.name for path in Path(session.workspace_path).glob("*.txt")) == ["a.txt", "b.txt", "mine.txt"]


async def test_one_that_is_gone_fails_instead_of_vanishing(office: Office) -> None:
    (office.repo / "package.json").write_text('{"scripts": {"test": "true"}}')
    git(office.repo, "add", "-A")
    git(office.repo, "commit", "-qm", "Scripts")
    session = await office.copy()
    found = [check for check in (await office.keeper.checker.listed(session)).checks if check.name == "npm test"]
    assert len(found) == 1 and not found[0].is_ours
    await office.keeper.checker.choose(session, [found[0].id])
    (Path(session.workspace_path) / "package.json").write_text("{}")
    listed = (await office.keeper.checker.listed(session)).checks
    assert [(check.name, check.is_chosen) for check in listed] == [("npm test", True)]
    await office.writes(session)
    work = await _checked(office, session)
    assert (work.state, work.line) == ("needs_you", words.check_failed("npm test", 0))


async def test_checks_wait_for_each_other(office: Office, tmp_path: Path) -> None:
    sessions = [await office.copy() for _ in range(3)]
    # Hold both slots until the third check can be observed, even on a busy Mac.
    gate = tmp_path / "hold"
    gate.touch()
    await _choose(office, sessions[0], f"while test -f {shlex.quote(str(gate))}; do sleep 0.1; done")
    try:
        for session in sessions:
            (Path(session.workspace_path) / "new.txt").write_text(session.id)
            await office.keeper.look(session.id)
            await office.keeper.checker.start(session)
        waiting = await office.until(sessions[2], lambda work: work.why == "waiting")
        assert (waiting.line, waiting.next and waiting.next.do) == (words.WAITS_FOR_CHECKS, "stop")
        listed = (await office.keeper.checker.listed(sessions[2])).checks[0]
        assert listed.result is not None and listed.result.state == "waiting"
    finally:
        gate.unlink()
    for session in sessions:
        await _checked(office, session)
        facts = office.keeper.facts_of(session.id)
        assert facts is not None and [result.state for result in facts.results] == ["passed"]


@needs_engine
def test_the_routes(tmp_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    if not shutil.which("make"):  # Few have it on Windows, and only what can run is offered.
        programs = tmp_path / "programs"
        programs.mkdir()
        shell_program(programs / "make", "echo '2 passed'")
        monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    repo = make_repo(tmp_path / "repo")
    (repo / "Makefile").write_text("test:\n\techo '2 passed'\n")
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "model_id": "m"}).json()
    checks = f"/api/sessions/{made['id']}/checks"
    answer = client.get(checks).json()
    assert [(check["name"], check["is_chosen"], check["result"]) for check in answer["checks"]] == [("make test", False, None)]
    assert answer["by_itself"] is False and answer["work"]["why"] == "new"

    assert client.post(checks, json={}).status_code == 409
    assert client.post(checks, json={"trust": ["nothing"]}).status_code == 409
    wanted = [answer["checks"][0]["id"], {"command": "exit 3", "name": "Lint"}]
    answer = client.post(checks, json={"trust": wanted}).json()
    assert answer["by_itself"] and answer["work"]["state"] == "working"
    assert {check["name"]: check["is_chosen"] for check in answer["checks"]} == {"make test": True, "Lint": True}

    end = time.monotonic() + 20
    while (answer := client.get(checks).json())["work"]["state"] == "working":
        assert time.monotonic() < end
        time.sleep(0.05)
    results = {check["name"]: check["result"] for check in answer["checks"]}
    assert (results["make test"]["state"], results["make test"]["passed"], results["make test"]["is_old"]) == ("passed", 2, False)
    assert results["make test"]["line"] == words.checked_files_only(words.checks_passed(2))
    assert "secret file changes excluded" in results["make test"]["line"]
    assert "2 passed" in results["make test"]["output"] and results["make test"]["at"]
    assert (results["Lint"]["state"], results["Lint"]["line"]) == ("failed", words.check_failed("Lint", 0))
    assert client.delete(checks).status_code == 200
    assert client.post(f"/api/sessions/{made['id']}/fix", json={"what": "checks"}).status_code == 409


async def test_a_folder_without_git_has_no_checks(desk: Desk) -> None:  # noqa: F811
    from hypergravity_server.engine import Engine
    from hypergravity_server.projects import Projects
    from hypergravity_server.work_keeper import WorkKeeper

    keeper = WorkKeeper(desk.runner, Engine(), Projects(desk.runner.db))
    try:
        assert (await keeper.checker.listed(await desk.session("claude"))).checks == []
    finally:
        await keeper.close()


async def test_refused_when_it_is_not_offered(office: Office) -> None:
    session = await office.copy()
    for step in ("check", "fix_checks"):
        with pytest.raises(StepRefused):
            await office.do(session, step)
    await asyncio.sleep(0)
