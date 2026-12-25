"""What GitHub says about pull requests, with a stand-in for `gh`."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from office import Desk, Office, client, desk, git, needs_engine, office, own_surroundings, put  # noqa: F401

from hypergravity_server import git_run, git_work, words
from hypergravity_server.models import SessionSummary
from hypergravity_server.work_requests import read

pytestmark = needs_engine
URL = "https://github.com/me/plums/pull/214"


def said(**more: Any) -> dict[str, Any]:
    return {
        "number": 214, "url": URL, "state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "reviewDecision": "",
        "statusCheckRollup": [], "headRefOid": "abc", **more,
    }  # fmt: skip


def check(name: str, conclusion: str = "SUCCESS", at: str = "2026-12-25T10:00:00Z", **more: Any) -> dict[str, Any]:
    return {"__typename": "CheckRun", "name": name, "workflowName": "CI", "conclusion": conclusion, "startedAt": at, **more}


@pytest.mark.parametrize(
    ("answer", "state", "failed", "waits_for"),
    [
        (said(), "open", 0, None),
        (said(statusCheckRollup=[check("tests"), check("lint", "SKIPPED")], reviewDecision="APPROVED"), "open", 0, None),
        (said(statusCheckRollup=[check("tests", "", status="IN_PROGRESS")]), "open", 0, "checks"),
        (said(statusCheckRollup=[{"__typename": "StatusContext", "context": "ci", "state": "PENDING"}]), "open", 0, "checks"),
        (said(statusCheckRollup=[{"__typename": "StatusContext", "context": "ci", "state": "FAILURE"}]), "open", 1, None),
        (said(statusCheckRollup=[check("tests", "FAILURE"), check("lint", "TIMED_OUT")]), "open", 2, None),
        # It ran again, and the last time counts.
        (said(statusCheckRollup=[check("tests", at="2026-12-25T11:00:00Z"), check("tests", "FAILURE")]), "open", 0, None),
        (said(reviewDecision="REVIEW_REQUIRED"), "open", 0, "review"),
        (said(reviewDecision="CHANGES_REQUESTED", statusCheckRollup=[check("tests", "")]), "open", 0, "changes"),
        (said(mergeable="CONFLICTING"), "open", 0, "clash"),
        (said(isDraft=True), "open", 0, "draft"),
        (said(state="MERGED"), "merged", 0, None),
        (said(state="CLOSED"), "closed", 0, None),
    ],
)
def test_what_it_says(answer: dict[str, Any], state: str, failed: int, waits_for: str | None) -> None:
    request = read(answer, "abc")
    assert request is not None and (request.number, request.url) == (214, URL)
    assert (request.state, request.failed, request.waits_for) == (state, failed, waits_for)


def test_a_request_from_before_is_not_the_one_of_new_work() -> None:
    assert read(said(state="MERGED"), "newer") is None and read(said(state="CLOSED"), "newer") is None
    assert read(said(), "newer") is not None


@pytest.fixture
def github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Says what is in this file. Without it there is no pull request."""
    programs, answer = tmp_path / "bin", tmp_path / "answer.json"
    programs.mkdir()
    (programs / "gh").write_text(
        f'#!/bin/sh\necho "$@" >> {tmp_path}/said\n'
        f'if [ "$2" = create ]; then cat > /dev/null; echo {URL}; exit 0; fi\n'
        f'[ -f {answer} ] || {{ echo "no pull requests found for branch \\"$3\\"" >&2; exit 1; }}\ncat {answer}\n'
    )
    (programs / "gh").chmod(0o755)

    async def path() -> str:
        return f"{programs}:/usr/bin:/bin"

    for place in (git_work, git_run):
        monkeypatch.setattr(place, "search_path", path)
    monkeypatch.setattr(git_work, "_plain_remote", lambda remote: "github.com/me/plums" if remote else None)
    return answer


async def pushed(office: Office, tmp_path: Path) -> SessionSummary:  # noqa: F811
    git(tmp_path, "init", "-q", "--bare", "server.git")
    git(office.repo, "remote", "add", "origin", str(tmp_path / "server.git"))
    git(office.repo, "push", "-q", "origin", "main")
    session = await office.copy()
    assert await office.desk.says(session, "hello") == "completed"
    folder = Path(session.workspace_path)
    await office.step(session, "edit_file", '{"path": "a.txt"}', lambda: put(folder, 5, "Limited"))
    git(folder, "commit", "-qam", "Limit the rate")
    git(folder, "push", "-q", "-u", "origin", git(folder, "symbolic-ref", "--short", "HEAD"))
    return session


async def test_from_waiting_to_merged(
    office: Office, github: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    session = await pushed(office, tmp_path)
    folder, requests = Path(session.workspace_path), office.keeper.requests
    await office.until(session, lambda work: work.main and work.main.state == "open" and not work.changes.open_files)
    assert (await office.work(session)).request is None
    tip = git(folder, "rev-parse", "HEAD")

    async def says(**more: Any) -> None:
        """The next time it is asked, which is right away here."""
        github.write_text(json.dumps(said(headRefOid=tip, **more)))
        requests._asked.clear()
        if requests._loop is not None:
            requests._loop.cancel()
            await asyncio.gather(requests._loop, return_exceptions=True)
        requests.begin()

    await says(statusCheckRollup=[check("tests", "")])
    work = await office.until(session, lambda work: work.why == "request_open")
    assert (work.state, work.line) == ("working", words.request_waits_for_checks(214))
    assert work.request is not None and (work.request.number, work.request.url) == (214, URL)
    await office.keeper.seen(session.id)

    await says(statusCheckRollup=[check("tests", "FAILURE")])
    work = await office.until(session, lambda work: work.why == "checks_failed")
    assert (work.state, work.line, work.seen) == ("needs_you", words.request_checks_failed(1, 214), False)
    assert work.next is not None and work.next.do == "open_request"

    await says(statusCheckRollup=[check("tests")])
    assert (await office.until(session, lambda work: work.state == "ready")).line == words.request_can_be_merged(214)
    # Something new on this Mac comes first, and what was said about the request stays known.
    put(folder, 9, "Something new")
    office.keeper.look_soon(session.id)
    work = await office.until(session, lambda work: work.why == "no_checks")
    assert work.request is not None and work.changes is not None and work.changes.open_files == 1
    git(folder, "checkout", "-q", "--", "a.txt")
    office.keeper.look_soon(session.id)
    await office.until(session, lambda work: work.why == "request_open")

    await says(state="MERGED")
    work = await office.until(session, lambda work: work.state == "done")
    assert (work.why, work.line, work.next) == ("in_main", words.request_was_merged(214), None)
    assert requests._next() is None, "nothing comes after that"
    # The commits of main are here now, so the lines are looked for.
    git(office.repo, "merge", "-q", "--no-ff", "-m", "Merge pull request 214", tip)
    work = await office.until(session, lambda work: work.main and work.main.state == "in_main")
    assert work.line == words.all_in_main(1, "main")


async def test_opening_one(office: Office, github: Path, tmp_path: Path) -> None:  # noqa: F811
    session = await pushed(office, tmp_path)
    await office.until(session, lambda work: work.main and work.main.state == "open" and not work.changes.open_files)
    made = await git_work.open_pull_request(session.workspace_path, "Limit the rate", "", draft=False)
    await office.keeper.requests.opened(session.id, made)
    work = await office.work(session)
    assert (work.why, work.line) == ("request_open", words.request_waits_for_checks(214))
    calls = (tmp_path / "said").read_text().splitlines()
    assert all("--json" in call or call.startswith("pr create") for call in calls)


async def test_nobody_asks_without_a_reason(office: Office, github: Path) -> None:  # noqa: F811
    session = await office.copy()
    assert await office.desk.says(session, "hello") == "completed"
    folder = Path(session.workspace_path)
    await office.step(session, "edit_file", '{"path": "a.txt"}', lambda: put(folder, 5, "Limited"))
    await office.until(session, lambda work: work.main and work.main.state == "open")
    assert office.keeper.requests._next() is None and not (github.parent / "said").exists()
