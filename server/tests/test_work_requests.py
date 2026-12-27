"""What GitHub says about pull requests, with a stand-in for `gh`."""

from __future__ import annotations

import asyncio
import json
import shutil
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
        git_bin = Path(shutil.which("git") or "/usr/bin/git").parent
        return f"{programs}:{git_bin}:/usr/bin:/bin"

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


async def test_watch_taints_scrubs_and_goes_on_until_nothing_moves(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from hypergravity_server.hosts import (
        CheckItem,
        PullRequestDetail,
        ReviewThread,
    )

    session = await pushed(office, tmp_path)
    folder, requests = Path(session.workspace_path), office.keeper.requests
    await office.until(session, lambda work: work.main and work.main.state == "open" and not work.changes.open_files)
    record = office.keeper.record_of(session.id)
    assert record is not None
    tip = git(folder, "rev-parse", "HEAD")

    secret_val = "cobalt-meadow-lantern"
    (folder / ".env").write_text(f"API_SECRET={secret_val}\n")

    sent: list[tuple[str, str, Any, list[str]]] = []
    emit_started = True
    on_logs: Any = None

    async def fake_handle(session_id: str, content: str, images: Any = None, *, asked: Any = None) -> None:
        if emit_started:
            office.keeper.hear(session_id, {
                "type": "message_created",
                "message": {"role": "user", "asked": asked.model_dump() if asked else None},
            })
        sent.append((session_id, content, asked, list(office.keeper.tainted_by(session_id))))

    monkeypatch.setattr(office.desk.runner, "handle_user_message", fake_handle)

    class FakeHost:
        kind = "github"
        cli = "gh"
        name = "GitHub"

        def __init__(self) -> None:
            self.actions: list[str] = []

        async def check_logs(self, _folder: str, _detail: PullRequestDetail, *, account: str | None = None) -> str:
            if on_logs is not None:
                on_logs()
            return f"FAIL test_auth\nleaked={secret_val}\ntoken=ghp_1234567890abcdef1234567890abcdef1234"

    fake = FakeHost()

    def make_detail(sha: str, thread_id: str, body: str | None = None, check_name: str = "tests") -> PullRequestDetail:
        return PullRequestDetail(
            number=214,
            url=URL,
            title="Limit the rate",
            state="open",
            head=record.facts.branch or "hyg/rate",  # type: ignore[union-attr]
            base="main",
            head_sha=sha,
            failed=1,
            waits_for="changes",
            unresolved_comments=1,
            checks=[CheckItem(name=check_name, workflow="CI", state="failed", conclusion="failure", run_id="99")],
            threads=[
                ReviewThread(
                    id=thread_id,
                    path="a.txt",
                    line=5,
                    author="sam",
                    body=body if body is not None else f"Avoid {secret_val} here",
                    resolved=False,
                )
            ],
            host="github",
        )

    detail1 = make_detail(tip, "PRRT_1")
    assert requests.watch_enabled(session.id) is False
    # Off by default: never wakes.
    assert await requests._maybe_wake(session.id, record, fake, detail1) is False  # type: ignore[arg-type]
    assert not sent and not office.keeper.is_tainted(session.id)

    # Fails closed when secret net initialization fails.
    requests.set_watch(session.id, True)
    original_begin = office.desk.runner.nets.begin

    async def fail_begin(*_args: Any) -> None:
        raise OSError("disk read failed")

    monkeypatch.setattr(office.desk.runner.nets, "begin", fail_begin)
    assert await requests._maybe_wake(session.id, record, fake, detail1) is False  # type: ignore[arg-type]
    assert not sent
    monkeypatch.setattr(office.desk.runner.nets, "begin", original_begin)

    # Disabling watch during check_logs aborts before tainting or waking.
    def disable_mid_flight() -> None:
        requests.set_watch(session.id, False)

    on_logs = disable_mid_flight
    assert await requests._maybe_wake(session.id, record, fake, detail1) is False  # type: ignore[arg-type]
    assert not sent and not office.keeper.is_tainted(session.id)
    assert requests.watch_rounds(session.id) == 0
    on_logs = None
    requests.set_watch(session.id, True)

    # Silent failure (send.started stays False) rolls back round and fingerprint.
    emit_started = False
    assert await requests._maybe_wake(session.id, record, fake, detail1) is False  # type: ignore[arg-type]
    assert requests.watch_rounds(session.id) == 0
    sent.clear()
    emit_started = True

    # Round 1 wakes after tainting and scrubbing.
    assert await requests._maybe_wake(session.id, record, fake, detail1) is True  # type: ignore[arg-type]
    assert len(sent) == 1
    _, msg, asked, taint_at_send = sent[0]
    assert taint_at_send == ["GitHub PR #214"]
    assert asked is not None and asked.do == "go_on"
    assert secret_val not in msg
    assert "ghp_1234567890abcdef1234567890abcdef1234" not in msg
    assert "Do not push" in msg
    assert "Watch round 1." in msg
    assert requests.watch_rounds(session.id) == 1
    assert (await office.work(session)).outside_read == ["GitHub PR #214"]

    # Same snapshot does not wake again.
    assert await requests._maybe_wake(session.id, record, fake, detail1) is False  # type: ignore[arg-type]
    assert len(sent) == 1

    # A new reply and another failing check are news.
    assert await requests._maybe_wake(session.id, record, fake, make_detail(tip, "PRRT_1", body="Follow-up reply")) is True  # type: ignore[arg-type]
    other = make_detail(tip, "PRRT_1", body="Follow-up reply", check_name="lint")
    assert await requests._maybe_wake(session.id, record, fake, other) is True  # type: ignore[arg-type]

    # The same failures and the same words after our push, also in a new thread and at another commit:
    # two more tries, then it stops and says so.
    async def woke(sha: str, thread: str, body: str) -> bool:
        return await requests._maybe_wake(session.id, record, fake, make_detail(sha, thread, body=body, check_name="lint"))  # type: ignore[arg-type]

    said = "Follow-up reply\n\nSeen at {0} on 2026-12-27 10:{1}: https://example.com/{0}"
    assert await woke("1111111a", "PRRT_2", "Follow-up reply") is True
    assert await woke("2222222b", "PRRT_3", "Follow-up reply\n\nFollow-up reply") is False
    assert requests.watch_rounds(session.id) == 4 and len(sent) == 4
    await office.keeper.seen(session.id)
    view = requests._to_session_detail(session.id, make_detail(tip, "PRRT_3"), scrub=str)
    assert view.watch_stopped is True and view.watch_rounds >= 3
    assert not fake.actions

    # A push keeps what was tried. A new comment of a person goes on by itself.
    await requests.opened(session.id, git_work.PullRequest(url=URL, number=214, state="OPEN"))
    assert requests.watch_rounds(session.id) == 0 and record.watch_seen
    assert await woke("3333333c", "PRRT_3", "Follow-up reply") is False
    assert requests.watch_stopped(session.id)
    assert await woke("4444444d", "PRRT_3", "Please also handle the empty list") is True
    assert not requests.watch_stopped(session.id)

    # Switching it on again is the button that goes on.
    assert await woke("5555555e", "PRRT_3", "Please also handle the empty list") is True
    assert await woke("6666666f", "PRRT_3", "Please also handle the empty list") is False
    assert requests.watch_stopped(session.id)
    requests.set_watch(session.id, True)
    assert not requests.watch_stopped(session.id)
    assert await woke("6666666f", "PRRT_3", "Please also handle the empty list") is True

    # While the checks are still running, only something new that was said wakes it.
    waiting = make_detail("7777777a", "PRRT_3", body="Please also handle the empty list")
    waiting.checks = [CheckItem(name="lint", workflow="CI", state="pending")]
    waiting.failed = 0
    before = len(sent)
    assert await requests._maybe_wake(session.id, record, fake, waiting) is False  # type: ignore[arg-type]
    assert len(sent) == before and not requests.watch_stopped(session.id)


async def test_watch_rollback_preserves_taint_on_error(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from hypergravity_server.hosts import PullRequestDetail

    session = await pushed(office, tmp_path)
    await office.until(session, lambda work: work.main and work.main.state == "open" and not work.changes.open_files)
    record = office.keeper.record_of(session.id)
    assert record is not None
    requests = office.keeper.requests
    requests.set_watch(session.id, True)

    async def boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("agent down")

    monkeypatch.setattr(office.desk.runner, "handle_user_message", boom)

    class FakeHost:
        name = "GitHub"

        async def check_logs(self, *_args: Any, **_kwargs: Any) -> str:
            return "failed"

    detail = PullRequestDetail(number=214, url=URL, state="open", head_sha="abc", failed=1, host="github")
    with pytest.raises(RuntimeError, match="agent down"):
        await requests._maybe_wake(session.id, record, FakeHost(), detail)  # type: ignore[arg-type]
    assert requests.watch_rounds(session.id) == 0
    assert office.keeper.is_tainted(session.id) is True


async def test_act_head_sha_and_secret_scrubbing(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from hypergravity_server.hosts import (
        HostConflict,
        HostProblem,
        Issue,
        IssuePage,
        PullRequestDetail,
        ReviewThread,
    )

    session = await pushed(office, tmp_path)
    folder, requests = Path(session.workspace_path), office.keeper.requests
    await office.until(session, lambda work: work.main and work.main.state == "open" and not work.changes.open_files)
    await requests.opened(session.id, git_work.PullRequest(url=URL, number=214, state="OPEN"))
    env_secret = "amber-harbor-quartz"
    (folder / ".env").write_text(f"SERVICE_TOKEN={env_secret}\n")

    class RecordingHost:
        kind = "github"
        cli = "gh"
        name = "GitHub"

        def __init__(self) -> None:
            self.sha = "sha-1"
            self.calls: list[tuple[str, Any]] = []

        async def view_request(self, *_args: Any, **_kwargs: Any) -> PullRequestDetail:
            from hypergravity_server.hosts import CheckItem

            return PullRequestDetail(
                number=214,
                url=f"{URL}?k={env_secret}",
                title=f"Fix {env_secret}",
                body=f"Uses {env_secret}",
                state="open",
                base="main",
                head="hyg/rate",
                head_sha=self.sha,
                checks=[CheckItem(name="tests", workflow=f"wf-{env_secret}", state="failed", conclusion="failure")],
                threads=[ReviewThread(id="PRRT_1", author="sam", body=f"Check {env_secret}")],
                unresolved_comments=1,
                host="github",
            )

        async def merge_request(self, _folder: str, number: int, *, head_sha: str | None = None, squash: bool = False, account: str | None = None) -> None:
            if head_sha != self.sha:
                raise HostConflict("moved")
            self.calls.append(("merge", (number, head_sha, squash)))

        async def set_ready(self, _folder: str, number: int, *, head_sha: str | None = None, account: str | None = None) -> None:
            self.calls.append(("ready", number))

        async def close_request(self, _folder: str, number: int, *, head_sha: str | None = None, account: str | None = None) -> None:
            self.calls.append(("close", number))

        async def reopen_request(self, _folder: str, number: int, *, head_sha: str | None = None, account: str | None = None) -> None:
            self.calls.append(("reopen", number))

        async def set_auto_merge(self, _folder: str, number: int, enabled: bool, *, head_sha: str | None = None, squash: bool = False, account: str | None = None) -> None:
            self.calls.append(("auto_merge", enabled))

        async def reply_to_thread(self, _folder: str, number: int, thread_id: str, body: str, *, head_sha: str | None = None, account: str | None = None) -> None:
            if "sk-" in body:
                raise HostProblem("secret")
            self.calls.append(("reply", (thread_id, body)))

        async def set_reviewers(self, _folder: str, number: int, reviewers: list[str], *, head_sha: str | None = None, account: str | None = None) -> None:
            self.calls.append(("reviewers", reviewers))

        async def update_base(self, _folder: str, number: int, base: str, *, head_sha: str | None = None, account: str | None = None) -> None:
            self.calls.append(("update_base", base))

        async def list_issues(self, *_args: Any, **_kwargs: Any) -> IssuePage:
            return IssuePage(issues=[Issue(number=88, title="Dates before 1970")], host="github")

        async def create_issue(self, _folder: str, title: str, body: str = "", *, labels: list[str] | None = None, account: str | None = None) -> Issue:
            return Issue(number=89, title=title, labels=labels or [])

        async def update_issue(self, _folder: str, number: int, *, state: str | None = None, labels: list[str] | None = None, account: str | None = None) -> Issue:
            return Issue(number=number, title="Dates before 1970", state="closed" if state == "closed" else "open", labels=labels or [])

    host = RecordingHost()

    async def fake_require(_path: str, **_kwargs: Any) -> tuple[Any, str | None]:
        return host, None

    monkeypatch.setattr(requests, "_require_host", fake_require)

    view = await requests.detail(session.id)
    assert env_secret not in view.title and env_secret not in view.body
    assert env_secret not in view.threads[0].body
    assert env_secret not in view.checks[0].workflow
    assert env_secret not in view.request.url
    assert view.watch_auto_fix is False and view.watch_rounds == 0

    # detail() fails closed when secret scanning fails.
    original_begin = office.desk.runner.nets.begin

    async def fail_begin(*_args: Any) -> None:
        raise OSError("scan failed")

    monkeypatch.setattr(office.desk.runner.nets, "begin", fail_begin)
    with pytest.raises(HostProblem):
        await requests.detail(session.id)
    monkeypatch.setattr(office.desk.runner.nets, "begin", original_begin)

    with pytest.raises(HostConflict):
        await requests.act(session.id, "merge")
    with pytest.raises(HostConflict):
        await requests.act(session.id, "merge", head_sha="stale")
    for unpinned in (
        requests.act(session.id, "reply", thread_id="PRRT_1", body="Fixed"),
        requests.act(session.id, "reviewers", reviewers=["sam"]),
        requests.act(session.id, "update_base", base="main"),
    ):
        with pytest.raises(HostConflict):
            await unpinned
    assert not host.calls

    await requests.act(session.id, "merge", head_sha="sha-1")
    await requests.act(session.id, "squash", head_sha="sha-1")
    await requests.act(session.id, "ready", head_sha="sha-1")
    await requests.act(session.id, "auto_merge", head_sha="sha-1", enabled=True)
    await requests.act(session.id, "reply", head_sha="sha-1", thread_id="PRRT_1", body="Fixed")
    await requests.act(session.id, "reviewers", head_sha="sha-1", reviewers=["sam"])
    await requests.act(session.id, "update_base", head_sha="sha-1", base="main")
    await requests.act(session.id, "close", head_sha="sha-1")
    await requests.act(session.id, "reopen", head_sha="sha-1")
    assert [c[0] for c in host.calls] == [
        "merge", "merge", "ready", "auto_merge", "reply", "reviewers", "update_base", "close", "reopen",
    ]
    assert host.calls[0][1] == (214, "sha-1", False)
    assert host.calls[1][1] == (214, "sha-1", True)

    # Plain .env values are blocked on outgoing replies, issues, and labels before calling the host.
    host.calls.clear()
    with pytest.raises(HostProblem, match="may contain secrets"):
        await requests.act(session.id, "reply", head_sha="sha-1", thread_id="PRRT_1", body=f"Use {env_secret}")
    with pytest.raises(HostProblem, match="may contain secrets"):
        await requests.act(session.id, "reply", head_sha="sha-1", thread_id="PRRT_1", body="sk-1234567890abcdef123456")
    (office.repo / ".env").write_text(f"SERVICE_TOKEN={env_secret}\n")
    with pytest.raises(HostProblem, match="may contain secrets"):
        await requests.create_issue(str(office.repo), f"Fix {env_secret}")
    with pytest.raises(HostProblem, match="may contain secrets"):
        await requests.create_issue(str(office.repo), "Bug", f"Details {env_secret}")
    with pytest.raises(HostProblem, match="may contain secrets"):
        await requests.update_issue(str(office.repo), 88, labels=[env_secret])
    assert not host.calls

    await requests.act(session.id, "watch", enabled=True)
    assert requests.watch_enabled(session.id) is True

    page = await requests.list_issues(str(office.repo))
    assert [item.number for item in page.issues] == [88]
    created = await requests.create_issue(str(office.repo), "New bug", labels=["bug"])
    assert created.number == 89 and created.labels == ["bug"]
    updated = await requests.update_issue(str(office.repo), 88, state="closed", labels=["done"])
    assert updated.state == "closed" and updated.labels == ["done"]


async def test_open_request_and_attach_issue_taint_session(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from hypergravity_server.hosts import PullRequestDetail

    requests = office.keeper.requests
    tip = git(office.repo, "rev-parse", "HEAD")

    class FakeHost:
        kind = "github"
        cli = "gh"
        name = "GitHub"

        async def view_request(self, *_args: Any, **_kwargs: Any) -> PullRequestDetail:
            return PullRequestDetail(
                number=214,
                url=URL,
                title="Add rate limits",
                state="open",
                head="feat/rates",
                base="main",
                head_sha=tip,
                host="github",
            )

    async def fake_require(_path: str, **_kwargs: Any) -> tuple[Any, str | None]:
        return FakeHost(), None

    monkeypatch.setattr(requests, "_require_host", fake_require)

    session, detail = await requests.open_request(str(office.repo), 214, own_copy=True)
    assert detail.number == 214
    assert session.is_in_copy is True
    assert office.desk.runner.is_running(session.id) is False
    assert office.keeper.tainted_by(session.id) == ["GitHub PR #214"]
    record = office.keeper.record_of(session.id)
    assert record is not None and record.request is not None and record.request.number == 214

    source = await requests.attach_issue(session.id, 88, host_name="GitHub")
    assert source == "GitHub issue #88"
    assert office.keeper.tainted_by(session.id) == ["GitHub PR #214", "GitHub issue #88"]


async def test_open_request_fetches_pr_ref_refuses_missing_commit_and_cleans_up(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from hypergravity_server.hosts import HostProblem, PullRequestDetail

    requests = office.keeper.requests
    bare = tmp_path / "upstream.git"
    git(tmp_path, "init", "-q", "--bare", str(bare))
    git(office.repo, "remote", "add", "upstream", str(bare))
    git(office.repo, "push", "-q", "upstream", "main")

    # Make a PR commit available only under refs/pull/214/head on the non-origin remote.
    fork = tmp_path / "fork"
    git(tmp_path, "clone", "-q", str(bare), str(fork))
    git(fork, "checkout", "-qb", "fork-branch")
    put(fork, 1, "from fork")
    git(fork, "commit", "-qam", "Fork change")
    fork_sha = git(fork, "rev-parse", "HEAD")
    git(fork, "push", "-q", str(bare), "HEAD:refs/pull/214/head")

    state = {"sha": "0" * 40}

    class FakeHost:
        kind = "github"
        cli = "gh"
        name = "GitHub"

        async def view_request(self, *_args: Any, **_kwargs: Any) -> PullRequestDetail:
            return PullRequestDetail(
                number=214,
                url=URL,
                title="Fork PR",
                state="open",
                head="fork-branch",
                base="main",
                head_sha=state["sha"],
                host="github",
            )

    async def fake_require(_path: str, **_kwargs: Any) -> tuple[Any, str | None]:
        return FakeHost(), None

    monkeypatch.setattr(requests, "_require_host", fake_require)

    # Missing commit fails instead of opening local HEAD.
    before_worktrees = git(office.repo, "worktree", "list")
    with pytest.raises(HostProblem):
        await requests.open_request(str(office.repo), 214, own_copy=True)
    assert git(office.repo, "worktree", "list") == before_worktrees

    # DB failure removes the newly created worktree.
    state["sha"] = fork_sha
    original_create = office.desk.runner.db.create_session

    async def fail_create(**_kwargs: Any) -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr(office.desk.runner.db, "create_session", fail_create)
    with pytest.raises(RuntimeError, match="db down"):
        await requests.open_request(str(office.repo), 214, own_copy=True)
    assert git(office.repo, "worktree", "list") == before_worktrees
    monkeypatch.setattr(office.desk.runner.db, "create_session", original_create)

    # Successful fetch from non-origin refs/pull/214/head checks out exact PR commit.
    session, _ = await requests.open_request(str(office.repo), 214, own_copy=True)
    assert git(Path(session.workspace_path), "rev-parse", "HEAD") == fork_sha
