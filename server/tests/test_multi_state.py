"""Tests for multi-repository `RepoRecord`, `WorkRecord.repos`, aggregate proof, and words."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from hypergravity_server import words
from hypergravity_server.models import (
    ClashWith,
    LastRun,
    SessionSummary,
    WorkAsks,
    WorkLanding,
    WorkRequest,
)
from hypergravity_server.multi_state import (
    MultiLandingState,
    PROOF_RANK,
    RepoNow,
    aggregate_changes,
    aggregate_checks,
    aggregate_clash,
    aggregate_proof,
    aggregate_request,
    build_work_repos,
    proof_state_of,
)
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import (
    GOES_TO_ITS_END,
    Checking,
    CheckResult,
    Facts,
    Landed,
    Now,
    RepoRecord,
    WorkRecord,
    work_of,
)

API_TEST = ChosenCheck(id="api-t", name="pytest", command="pytest -q")
APP_TEST = ChosenCheck(id="app-t", name="swift test", command="swift test")
WEB_TEST = ChosenCheck(id="web-t", name="npm test", command="npm test")


def _session(outcome: str | None = "completed", **more: Any) -> SessionSummary:
    run = (
        None
        if outcome is None
        else LastRun(outcome=outcome, ended_at="2026-12-26T10:00:00.000Z")  # type: ignore[arg-type]
    )
    return SessionSummary(
        id="s1",
        title="Update billing response",
        workspace_path="/work/copies/harbor-123",
        copy_of="/work/harbor",
        agent_mode="agent",
        model_id="default",
        created_at="2026-12-26T09:00:00.000Z",
        updated_at="2026-12-26T10:00:00.000Z",
        message_count=2,
        last_run=run,
        **more,
    )


def _facts(state: str = "open", **more: Any) -> Facts:
    landed = Landed(
        state=state,  # type: ignore[arg-type]
        lines=more.pop("lines", 40),
        missing=more.pop("missing", 0),
        changed=more.pop("changed", 0),
        at=more.pop("at", None),
        is_complete=more.pop("is_complete", True),
        is_replaced=more.pop("is_replaced", False),
    )
    defaults: dict[str, Any] = {
        "branch": "hyg/billing",
        "is_own_folder": True,
        "target": "main",
        "files": 1,
        "added": 42,
        "removed": 5,
        "open_files": 0,
        "commits": 1,
        "clash": [],
        "landed": landed,
        "takes_requests": True,
    }
    defaults.update(more)
    return Facts(**defaults)


def _repo(
    repo_id: str,
    *,
    name: str | None = None,
    rel_path: str | None = None,
    kind: str = "git",
    facts: Facts | None = None,
    read_only: bool = False,
    remote: str | None = None,
    push_state: str | None = None,
    push_error: str | None = None,
    request: WorkRequest | None = None,
    target: str | None = "main",
    touched: list[str] | None = None,
    parent_repo_id: str | None = None,
) -> RepoRecord:
    rel = rel_path or repo_id
    return RepoRecord(
        id=repo_id,
        name=name or repo_id,
        rel_path=rel,
        path=f"/work/harbor/{rel}",
        kind=kind,  # type: ignore[arg-type]
        folder="" if read_only or kind == "plain" else f"/work/copies/harbor-123/{rel}",
        target=None if kind == "plain" else target,
        touched=touched or [],
        facts=facts,
        request=request,
        remote=None if kind == "plain" else remote,
        read_only=read_only,
        push_state=push_state,
        push_error=push_error,
        parent_repo_id=parent_repo_id,
    )


def _result(check: ChosenCheck, state: str = "passed", **more: Any) -> CheckResult:
    given: dict[str, Any] = {
        "seconds": 1.2,
        "ended_at": "2026-12-26T10:00:00Z",
        "is_counted": "passed" in more or "failed" in more,
    }
    given.update(more)
    return CheckResult(check=check.id, name=check.name, state=state, **given)  # type: ignore[arg-type]


# ------------------------------------------------------------------ models


def test_repo_record_and_work_record_defaults_and_validation() -> None:
    empty = WorkRecord()
    assert empty.repos == []
    assert empty.landing_id is None
    assert empty.repo_by_hand == {}

    rec = _repo(
        "api",
        rel_path="api/",
        facts=_facts("arrived", open_files=0),
        remote="github.com/org/api",
        push_state="pushed",
    )
    assert rec.rel_path == "api"
    assert rec.is_in_main is True
    assert rec.push_state == "pushed"

    work_rec = WorkRecord(
        folder="/work/copies/harbor-123",
        root="/work/harbor",
        project="/work/harbor",
        is_copy=True,
        repos=[rec, _repo("app", facts=_facts("open"))],
        landing_id="land-1",
        repo_by_hand={"api": {"billing.py": "abc"}, "app": {"RetryClient.swift": None}},
    )
    roundtripped = WorkRecord.model_validate_json(work_rec.model_dump_json())
    assert roundtripped == work_rec

    with pytest.raises(ValidationError):
        RepoRecord(id="bad", name="bad", rel_path="../escape", path="/escape")


def test_single_repo_emits_byte_identical_work() -> None:
    session = _session()
    single_facts = _facts("nothing", files=4, added=52, removed=3, open_files=4, commits=0)
    plain_record = WorkRecord(
        folder="/work/plums",
        root="/work/plums",
        touched=["a.py"],
        seen=False,
        facts=single_facts,
    )
    with_one_repo = plain_record.model_copy(update={"repos": [_repo("plums", facts=single_facts)]})
    now = Now(checks=[API_TEST])

    work_plain = work_of(session, plain_record, now)
    work_one = work_of(session, with_one_repo, now)

    assert work_one.repos is None
    assert work_one.model_dump_json() == work_plain.model_dump_json()
    assert "repos" not in json.loads(work_one.model_dump_json())


def test_apply_local_cannot_be_stopped() -> None:
    assert "apply_local" in GOES_TO_ITS_END
    landing = WorkLanding(step=WorkLanding.Step.APPLY_LOCAL, line=words.merges_into("main"))
    rec = WorkRecord(
        is_copy=True,
        repos=[_repo("api", facts=_facts()), _repo("app", facts=_facts())],
    )
    work = work_of(_session(), rec, Now(landing=landing))
    assert work.state == "working"
    assert work.why == "landing"
    assert work.next is None


# ------------------------------------------------------------------ proof aggregation


def test_proof_rank_ordering() -> None:
    assert (
        PROOF_RANK["lost"]
        < PROOF_RANK["open"]
        == PROOF_RANK["not_landed"]
        < PROOF_RANK["looking"]
        < PROOF_RANK["unclear"]
        < PROOF_RANK["in_main"]
    )


@pytest.mark.parametrize(
    ("states", "expected_state", "expected_weakest"),
    [
        ([("api", "arrived", True), ("app", "arrived", True)], "in_main", "api"),
        ([("api", "arrived", True), ("app", "unclear", True)], "unclear", "app"),
        ([("api", "unclear", True), ("app", "arrived", False)], "looking", "app"),
        ([("api", "arrived", False), ("app", "nothing", True)], "open", "app"),
        ([("api", "arrived", True), ("app", "lost", True)], "lost", "app"),
        ([("api", "nothing", True), ("app", "lost", True)], "lost", "app"),
        ([("api", "unclear", True), ("app", "lost", True)], "lost", "app"),
    ],
)
def test_weakest_wins_aggregate_proof(
    states: list[tuple[str, str, bool]],
    expected_state: str,
    expected_weakest: str,
) -> None:
    repos = [
        _repo(rid, facts=_facts(landed_state, is_complete=complete, missing=3 if landed_state == "lost" else 0))
        for rid, landed_state, complete in states
    ]
    main, weakest = aggregate_proof(repos)
    assert main is not None and weakest is not None
    assert main.state == expected_state
    assert weakest.id == expected_weakest


def test_not_landed_beats_looking_and_unclear_in_aggregate_proof() -> None:
    api = _repo("api", facts=_facts("arrived", is_complete=False))
    app = _repo("app", facts=None)
    state, rank = proof_state_of(app, not_landed=True)
    assert state == "not_landed"
    assert rank == PROOF_RANK["open"] < PROOF_RANK["looking"]

    main, weakest = aggregate_proof([api, app], not_landed_ids=["app"])
    assert main is not None and weakest is not None
    assert main.state == "open"
    assert weakest.id == "app"


def test_mixed_target_branches_yield_none_aggregate_branch() -> None:
    api = _repo("api", target="main", facts=_facts("arrived", target="main", lines=10))
    web = _repo("web", target="develop", facts=_facts("arrived", target="develop", lines=20))
    main, _ = aggregate_proof([api, web])
    assert main is not None
    assert main.branch is None
    assert main.lines == 30

    rec = WorkRecord(is_copy=True, repos=[api, web])
    work = work_of(_session(), rec, Now())
    assert work.state == "done"
    assert work.why == "in_main"
    assert work.line == "All 30 lines merged across 2 repositories"


def test_all_in_main_with_clean_sibling_and_plain_folder() -> None:
    api = _repo("api", facts=_facts("arrived", lines=42, added=42, removed=5))
    app = _repo("app", facts=_facts("arrived", lines=22, added=22, removed=6))
    web = _repo("web", facts=_facts("nothing", files=0, added=0, removed=0, open_files=0, commits=0, lines=0))
    notes = _repo("notes", kind="plain", touched=["todo.md"])
    vendor = _repo("vendor", kind="git", read_only=True)

    rec = WorkRecord(is_copy=True, repos=[api, app, web, notes, vendor])
    work = work_of(_session(), rec, Now())
    assert work.state == "done"
    assert work.why == "in_main"
    assert work.main is not None and work.main.state == "in_main"
    assert work.main.lines == 64
    assert work.line == "All 64 lines in main across 2 repositories"
    assert work.next is not None and work.next.do == "clean_up" and work.next.quiet is True
    assert work.repos is not None and len(work.repos) == 5

    notes_row = work.repos[3]
    assert notes_row.kind == "plain"
    assert notes_row.changes is not None
    assert notes_row.changes.files == 1
    assert notes_row.changes.added is None
    assert notes_row.changes.removed is None
    assert notes_row.checks is None
    assert notes_row.clash is None
    assert notes_row.main is None
    assert notes_row.request is None
    assert notes_row.remote is None

    vendor_row = work.repos[4]
    assert vendor_row.read_only is True
    assert vendor_row.changes is None
    assert vendor_row.checks is None
    assert vendor_row.clash is None
    assert vendor_row.main is None


def test_proof_unclear_and_lost_lines_and_hide_remove_copy() -> None:
    api = _repo("api", facts=_facts("arrived", lines=40))
    app_unclear = _repo("app", facts=_facts("unclear", lines=24))
    rec_unclear = WorkRecord(is_copy=True, repos=[api, app_unclear])
    w_unclear = work_of(_session(), rec_unclear, Now())
    assert w_unclear.state == "done"
    assert w_unclear.why == "in_main"
    assert w_unclear.main is not None and w_unclear.main.state == "unclear"
    assert w_unclear.line == "Merged, couldn’t verify all lines in app"
    assert w_unclear.next is None

    app_lost = _repo("app", facts=_facts("lost", lines=24, missing=3))
    rec_lost = WorkRecord(is_copy=True, repos=[api, app_lost])
    w_lost = work_of(_session(), rec_lost, Now())
    assert w_lost.state == "needs_you"
    assert w_lost.why == "lost"
    assert w_lost.main is not None and w_lost.main.state == "lost"
    assert w_lost.line == "3 lines missing from main in app"
    assert w_lost.next is not None and w_lost.next.do == "show_lost"


def test_group_merge_stays_in_verification_while_a_fresh_check_is_running() -> None:
    repos = [_repo(name, facts=_facts("arrived")) for name in ("api", "app")]
    record = WorkRecord(is_copy=True, repos=repos)
    landing = MultiLandingState(phase="landed", landing_id="both", applied_repos=["api", "app"])
    looking = Now(multi_landing=landing, is_looking=True)
    work = work_of(_session(), record, looking)
    assert work.main and work.main.state == "looking"
    assert work.state == "working" and work.why == "landing"
    assert work.landing and work.landing.step == "prove" and work.landing.landing_id == "both"
    assert work.next is None

    verified = work_of(_session(), record, Now(multi_landing=landing))
    assert verified.landing is None and verified.main and verified.main.state == "in_main"
    record.repos[1].facts = _facts("lost", missing=1)
    lost = work_of(_session(), record, looking)
    assert lost.landing is None and lost.why == "lost"


def test_looking_after_merge_vs_initial_scan() -> None:
    merged_api = _repo("api", facts=_facts("arrived", is_complete=True))
    looking_app = _repo("app", facts=_facts("arrived", is_complete=False))
    rec_merged = WorkRecord(is_copy=True, repos=[merged_api, looking_app])
    w_merged = work_of(_session(), rec_merged, Now())
    assert w_merged.state == "done"
    assert w_merged.main is not None and w_merged.main.state == "looking"
    assert w_merged.line == words.merged_and_looks("main")
    assert w_merged.next is None

    fresh_api = _repo("api", facts=None, touched=["a.py"])
    fresh_app = _repo("app", facts=None, touched=["b.py"])
    rec_fresh = WorkRecord(is_copy=True, repos=[fresh_api, fresh_app])
    w_fresh = work_of(_session(), rec_fresh, Now(is_looking=True))
    assert w_fresh.state == "ready"
    assert w_fresh.why == "no_checks"
    assert w_fresh.main is not None and w_fresh.main.state == "looking"
    assert w_fresh.line == "2 repositories changed"
    assert "merged" not in w_fresh.line.lower()


# ------------------------------------------------------------------ checks, clash, PR


def test_weakest_check_summary_and_running_checks() -> None:
    api = _repo("api", facts=_facts(results=[_result(API_TEST, passed=18)]))
    app = _repo("app", facts=_facts(results=[_result(APP_TEST, "failed", passed=9, failed=1, first_failure="test_x")]))
    web = _repo("web", facts=_facts(results=[]))
    rnow = {
        "api": RepoNow(checks=[API_TEST]),
        "app": RepoNow(checks=[APP_TEST]),
        "web": RepoNow(checks=[]),
    }

    checks, weakest = aggregate_checks([api, app, web], repo_now=rnow)
    assert checks is not None and weakest is not None
    assert checks.state == "failed"
    assert checks.passed == 27
    assert checks.failed == 1
    assert checks.first_failure == "test_x"
    assert weakest.id == "app"

    rec = WorkRecord(is_copy=True, repos=[api, app, web])
    work = work_of(_session(), rec, Now(repo_now=rnow))
    assert work.state == "needs_you"
    assert work.why == "checks_failed"
    assert work.line == "Checks failed in app, nothing merged"

    # Running wins over waiting, stopped, and old.
    run_now = {
        "api": RepoNow(checks=[API_TEST], checking=Checking([API_TEST])),
        "app": RepoNow(checks=[APP_TEST], checking=Checking([APP_TEST], waiting={"app-t"})),
    }
    w_run = work_of(_session(), WorkRecord(is_copy=True, repos=[api, app]), Now(repo_now=run_now))
    assert w_run.state == "working"
    assert w_run.why == "checking"
    assert w_run.line == "Running checks in api"

    # Passed beats none when a sibling has no chosen checks.
    pass_now = {"api": RepoNow(checks=[API_TEST]), "web": RepoNow(checks=[])}
    passed_agg, passed_repo = aggregate_checks([api, web], repo_now=pass_now)
    assert passed_agg is not None and passed_repo is not None
    assert passed_agg.state == "passed"
    assert passed_agg.passed == 18
    assert passed_repo.id == "api"


def test_weakest_clash_and_pr_summary() -> None:
    api = _repo(
        "api",
        facts=_facts(same_files=["billing.py"]),
        request=WorkRequest(number=42, url="https://github.com/org/api/pull/42", waits_for="review"),
    )
    app = _repo(
        "app",
        facts=_facts(clash=["RetryClient.swift"]),
        request=WorkRequest(number=19, url="https://github.com/org/app/pull/19", waits_for="changes"),
    )
    web = _repo(
        "web",
        facts=_facts(),
        request=WorkRequest(number=7, url="https://github.com/org/web/pull/7", state="closed"),
    )
    clash, weakest_clash = aggregate_clash([api, app, web])
    assert clash is not None and weakest_clash is not None
    assert clash.state == "lines"
    assert weakest_clash.id == "app"
    assert clash.others[0].kind == "lines"
    assert clash.others[0].files == ["app/RetryClient.swift"]
    assert clash.others[1].kind == "same_file"
    assert clash.others[1].files == ["api/billing.py"]

    req = aggregate_request([api, app, web])
    assert req is not None and req.number == 19

    # Closed-only returns None.
    assert aggregate_request([web]) is None

    # Order: clash > changes > failed > draft > checks > review > ready > merged.
    ranked = [
        _repo("r1", request=WorkRequest(number=1, url="u", state="merged")),
        _repo("r2", request=WorkRequest(number=2, url="u")),
        _repo("r3", request=WorkRequest(number=3, url="u", waits_for="review")),
        _repo("r4", request=WorkRequest(number=4, url="u", waits_for="checks")),
        _repo("r5", request=WorkRequest(number=5, url="u", waits_for="draft")),
        _repo("r6", request=WorkRequest(number=6, url="u", failed=2, waits_for="review")),
        _repo("r7", request=WorkRequest(number=7, url="u", waits_for="changes")),
        _repo("r8", request=WorkRequest(number=8, url="u", waits_for="clash")),
    ]
    for count in range(1, len(ranked) + 1):
        picked = aggregate_request(ranked[:count])
        assert picked is not None and picked.number == count


def test_all_repos_on_pull_requests_uses_weakest_pr() -> None:
    pushed = {"remote": "origin", "commits": 1, "open_files": 0, "unpushed": 0}
    api = _repo(
        "api",
        facts=_facts(**pushed),
        request=WorkRequest(number=42, url="https://github.com/org/api/pull/42"),
    )
    app = _repo(
        "app",
        facts=_facts(**pushed),
        request=WorkRequest(number=19, url="https://github.com/org/app/pull/19", waits_for="clash"),
    )
    rec = WorkRecord(is_copy=True, repos=[api, app])
    work = work_of(_session(), rec, Now())
    assert work.state == "needs_you"
    assert work.why == "request_open"
    assert work.line == words.request_clashes(19, "main")


# ------------------------------------------------------------------ landing states


def test_clash_rollback_partial_push_refused_and_crash_states() -> None:
    api = _repo("api", facts=_facts(added=42, removed=5), remote="github.com/org/api")
    app = _repo("app", facts=_facts(added=22, removed=6), remote="github.com/org/app")
    rec = WorkRecord(is_copy=True, repos=[api, app])

    # Clash before apply (even before engine refreshes facts.clash).
    w_clash = work_of(
        _session(),
        rec,
        Now(multi_landing=MultiLandingState(phase="aborted", clash_repos=["app"])),
    )
    assert w_clash.state == "needs_you"
    assert w_clash.why == "clash"
    assert w_clash.line == "Clash in app, api wasn’t merged"
    assert w_clash.next is not None and w_clash.next.do == "fix_clash"
    assert w_clash.next.note == "Both repositories are waiting until app is resolved"
    assert [other.do for other in w_clash.also] == ["show_clash"]

    # Rollback after mid-apply failure.
    w_rollback = work_of(
        _session(),
        rec,
        Now(
            multi_landing=MultiLandingState(
                phase="rolled_back",
                reverted_repos=["api"],
                errors={"app": "disk full"},
            )
        ),
    )
    assert w_rollback.state == "needs_you"
    assert w_rollback.why == "not_landed"
    assert w_rollback.line == "Not merged into main, app failed, api reverted"
    assert w_rollback.next is not None and w_rollback.next.do == "land"

    # Partial merge (safe revert available).
    w_partial = work_of(
        _session(),
        rec,
        Now(
            multi_landing=MultiLandingState(
                phase="partial",
                applied_repos=["api"],
                errors={"app": "disk full"},
            )
        ),
    )
    assert w_partial.state == "needs_you"
    assert w_partial.why == "not_landed"
    assert w_partial.line == "api merged, app didn’t"
    assert w_partial.next is not None and w_partial.next.do == "land"
    assert w_partial.next.title == "Retry remaining"
    assert w_partial.next.note == "Review each repository before retrying."
    assert [other.do for other in w_partial.also] == ["undo_merge"]

    # Partial merge where earlier repo cannot safely revert hides Revert merged.
    w_unsafe = work_of(
        _session(),
        rec,
        Now(
            multi_landing=MultiLandingState(
                phase="partial",
                applied_repos=["api"],
                errors={"app": "disk full"},
                unsafe_repos=["api"],
            )
        ),
    )
    assert w_unsafe.next is not None
    assert w_unsafe.next.note == "Couldn’t revert api because main moved. Nothing was overwritten."
    assert w_unsafe.also == []

    # Push refused after api went through.
    rec_push = WorkRecord(
        is_copy=True,
        repos=[
            _repo("api", facts=_facts("arrived"), remote="github.com/org/api", push_state="pushed"),
            _repo(
                "app",
                facts=_facts("arrived"),
                remote="github.com/org/app",
                push_state="refused",
                push_error="non-fast-forward",
            ),
        ],
    )
    w_push = work_of(_session(), rec_push, Now())
    assert w_push.state == "needs_you"
    assert w_push.why == "not_landed"
    assert w_push.line == "Pushed api, app push refused"
    assert w_push.next is not None and w_push.next.do == "push_all"
    assert w_push.next.title == "Retry app"
    assert w_push.next.note == "The remote for api wasn’t reverted."
    assert [other.do for other in w_push.also] == ["pull_request"]

    # Crash interrupted cleanly before any branch moved.
    w_crash_clean = work_of(
        _session(),
        WorkRecord(is_copy=True, landing_pending=True, repos=[api, app]),
        Now(multi_landing=MultiLandingState(phase="aborted", interrupted=True)),
    )
    assert w_crash_clean.state == "needs_you"
    assert w_crash_clean.why == "not_landed"
    assert w_crash_clean.line == words.MULTI_INTERRUPTED_LINE
    assert len(w_crash_clean.line) <= 60
    assert w_crash_clean.next is not None and w_crash_clean.next.do == "land"

    # Crash interrupted partly applied.
    w_crash_partial = work_of(
        _session(),
        WorkRecord(is_copy=True, landing_pending=True, repos=[api, app]),
        Now(
            multi_landing=MultiLandingState(
                phase="partial",
                interrupted=True,
                applied_repos=["api"],
                errors={"app": "interrupted"},
            )
        ),
    )
    assert w_crash_partial.state == "needs_you"
    assert w_crash_partial.why == "not_landed"
    assert w_crash_partial.line == "Merge interrupted, api merged, app didn’t"
    assert [other.do for other in w_crash_partial.also] == ["undo_merge"]


def test_plain_only_changes_have_zero_git_terms() -> None:
    notes = _repo("notes", kind="plain", touched=["draft.md"])
    api = _repo("api", facts=_facts("nothing", files=0, added=0, removed=0, open_files=0, commits=0))
    rec = WorkRecord(is_copy=True, seen=False, repos=[api, notes])
    work = work_of(_session(), rec, Now())
    assert work.state == "ready"
    assert work.why == "changed"
    assert work.line == "1 file changed in notes"
    assert work.checks is None
    assert work.clash is None
    assert work.main is None
    assert work.request is None
    assert work.changes is not None
    assert work.changes.files == 1
    assert work.changes.added is None
    assert work.changes.removed is None
    for banned in ("git", "commit", "branch", "merge", "main", "clash", "check", "pull request"):
        assert banned not in work.line.lower()

    changes = aggregate_changes([api, notes])
    assert changes is not None and changes.added is None and changes.removed is None


def test_asks_in_multi_repo_keeps_aggregate_facts_and_repos() -> None:
    api = _repo("api", facts=_facts(added=42, removed=5))
    app = _repo("app", facts=_facts(added=22, removed=6))
    rec = WorkRecord(is_copy=True, repos=[api, app])
    work = work_of(
        _session(has_pending_approval=True, is_active=True, active_state="running_tool"),
        rec,
        Now(asks=WorkAsks(kind="approval", id="a1"), asks_line="Waiting to run `pytest`", may_always=True),
    )
    assert work.state == "needs_you"
    assert work.why == "approval"
    assert work.changes is not None and work.changes.added == 64 and work.changes.removed == 11
    assert work.repos is not None and len(work.repos) == 2


def test_long_names_stay_within_line_cap() -> None:
    long_name = "billing-service-eu-west-payments-core-v2"
    line = words.multi_clash([long_name], ["api"])
    assert len(line) <= 60
    assert line.startswith("Clash in billing-")
    assert "api wasn’t merged" in line

    rolled = words.multi_rolled_back("release-2026-12-main", [long_name], ["payments-api-service"])
    assert len(rolled) <= 60
    assert not rolled.endswith(".")

    lost = words.multi_lines_lost(1234, "very-long-release-branch-name", long_name)
    assert len(lost) <= 60

    built = build_work_repos(
        WorkRecord(
            repos=[
                _repo("api", push_state="refused", push_error="secret sk-1234567890"),
                _repo("app", facts=_facts()),
            ]
        ),
        Now(),
        scrub=lambda text: text.replace("sk-1234567890", "[hidden]"),
    )
    assert built[0].push_error == "secret [hidden]"


def test_multi_repo_event_id_and_by_hand_and_200_repos() -> None:
    repos = [
        _repo(f"svc-{i}", facts=_facts("arrived", lines=1))
        for i in range(200)
    ]
    rec = WorkRecord(
        is_copy=True,
        repos=repos,
        repo_by_hand={"svc-0": {"a.py": None}, "svc-1": {"b.py": "abc"}},
    )
    work = work_of(_session(), rec, Now())
    assert work.repos is not None and len(work.repos) == 200
    assert work.main is not None and work.main.state == "in_main"
    assert work.main.lines == 200
    assert work.by_hand == ["svc-0/a.py", "svc-1/b.py"]
    assert work.line == "All 200 lines in main across 200 repositories"

    # Event ID changes when a single repo tip changes.
    rec_a = WorkRecord(is_copy=True, repos=[_repo("api", facts=_facts(tip="a" * 40)), _repo("app", facts=_facts())])
    rec_b = WorkRecord(is_copy=True, repos=[_repo("api", facts=_facts(tip="b" * 40)), _repo("app", facts=_facts())])
    w_a = work_of(_session(), rec_a, Now())
    w_b = work_of(_session(), rec_b, Now())
    assert w_a.event_id is not None and w_b.event_id is not None
    assert w_a.event_id != w_b.event_id

    # Clash with other session lines across repos.
    other = ClashWith(id="s2", title="Auth headers", files=["auth.py"], kind="lines")
    w_other = work_of(
        _session(),
        WorkRecord(is_copy=True, repos=[_repo("api", facts=_facts(results=[_result(API_TEST, passed=10)])), _repo("app", facts=_facts(results=[_result(APP_TEST, passed=10)]))]),
        Now(repo_now={"api": RepoNow(checks=[API_TEST], others=[other]), "app": RepoNow(checks=[APP_TEST])}),
    )
    assert w_other.state == "ready"
    assert w_other.why == "checked"
    assert w_other.clash is not None and w_other.clash.state == "lines"
    assert w_other.clash.others[0].files == ["api/auth.py"]


def test_multi_repo_words_match_contract_drafts_and_avoid_banned_jargon() -> None:
    banned = ("worktree", "head", "reflog", "cherry-pick", "staging area", "hunk", "rebase", "conflict", "land", "repo ")
    samples = [
        words.multi_clash(["app"], ["api"]),
        words.multi_clash_note(["app"]),
        words.multi_checks_failed(["api"]),
        words.multi_rolled_back("main", ["app"], ["api"]),
        words.multi_partial(["api"], ["app"]),
        words.MULTI_PARTIAL_NOTE,
        words.multi_unsafe_note(["api"], "main"),
        words.multi_push_refused(["api"], ["app"]),
        words.multi_push_refused_note(["api"]),
        words.MULTI_INTERRUPTED_CLEAN,
        words.MULTI_INTERRUPTED_LINE,
        words.multi_interrupted_partial(["api"], ["app"]),
        words.multi_all_in_main(64, "main", 3),
        words.multi_unclear("app"),
        words.multi_lines_lost(3, "main", "app"),
        words.multi_merge_title(3, "main"),
        words.MULTI_MERGE_NOTE,
        words.multi_merge_button(3),
        words.multi_undo_push_blocked("api", "origin"),
        words.multi_undo_moved_blocked("api", "main"),
        words.multi_commit_partial(["api"], "app", "billing.env may contain secrets."),
        words.multi_pr_partial("api#42", "app", "not signed in to GitHub."),
        words.multi_plain_row("notes", 1),
        words.multi_readonly_row("vendor"),
        words.multi_overflow_row(196),
        words.multi_changes_summary(2, 1),
        words.NO_REMOTE_LOCAL_ONLY,
    ]
    assert samples[0] == "Clash in app, api wasn’t merged"
    assert samples[2] == "Checks failed in api, nothing merged"
    assert samples[3] == "Not merged into main, app failed, api reverted"
    assert samples[4] == "api merged, app didn’t"
    assert samples[5] == "Review each repository before retrying."
    assert samples[6] == "Couldn’t revert api because main moved. Nothing was overwritten."
    assert samples[7] == "Pushed api, app push refused"
    assert samples[8] == "The remote for api wasn’t reverted."
    assert samples[9] == "Merge interrupted before any branch changed. Ready to retry."
    assert samples[11] == "Merge interrupted, api merged, app didn’t"
    assert samples[12] == "All 64 lines in main across 3 repositories"
    assert samples[13] == "Merged, couldn’t verify all lines in app"
    assert samples[14] == "3 lines missing from main in app"
    assert samples[15] == "Merge 3 repositories into main?"
    assert samples[16] == "Merges all or none, verifying every added line."
    assert samples[17] == "Merge 3"
    assert samples[18] == "Can’t undo after pushing api to origin."
    assert samples[19] == "Couldn’t undo merge because main moved in api. Nothing was changed."
    assert samples[20] == "Committed api. Stopped at app: billing.env may contain secrets."
    assert samples[21] == "Opened api#42. Stopped at app: not signed in to GitHub."
    assert samples[22] == "notes, 1 file changed"
    assert samples[23] == "vendor, read only, excluded from merges"
    assert samples[24] == "196 unchanged, show all"
    assert samples[25] == "2 repositories changed, 1 unchanged"
    assert samples[26] == "No remote, local only"

    for sample in samples:
        assert not set(sample) & set("\u2014\u2013!")
        lowered = sample.lower()
        for word in banned:
            assert word not in lowered, (word, sample)


def test_review_missing_facts_and_unrun_checks_and_unknown_clash() -> None:
    api = _repo("api", facts=_facts(clash=[], results=[_result(API_TEST, passed=18)]))
    app_missing = _repo("app", facts=None, touched=["b.py"])
    rnow = {
        "api": RepoNow(checks=[API_TEST]),
        "app": RepoNow(checks=[APP_TEST], is_looking=False),
    }
    checks, weakest = aggregate_checks([api, app_missing], repo_now=rnow)
    assert checks is not None and weakest is not None
    assert checks.state == "old"
    assert weakest.id == "app"

    w_missing = work_of(_session(), WorkRecord(is_copy=True, repos=[api, app_missing]), Now(repo_now=rnow))
    assert w_missing.state == "ready"
    assert w_missing.why == "no_checks"
    assert w_missing.next is not None and w_missing.next.do == "show_changes"
    assert "no clash" not in w_missing.line.lower()

    rnow_stopped = {
        "api": RepoNow(checks=[API_TEST]),
        "app": RepoNow(checks=[APP_TEST], is_looking=False, checks_were_stopped=True),
    }
    stopped_checks, _ = aggregate_checks([api, app_missing], repo_now=rnow_stopped)
    assert stopped_checks is not None and stopped_checks.state == "stopped"

    app_unknown_clash = _repo("app", facts=_facts(clash=None, results=[_result(APP_TEST, passed=5)]))
    w_unknown_clash = work_of(
        _session(),
        WorkRecord(is_copy=True, repos=[api, app_unknown_clash]),
        Now(repo_now={"api": RepoNow(checks=[API_TEST]), "app": RepoNow(checks=[APP_TEST])}),
    )
    assert w_unknown_clash.state == "ready"
    assert w_unknown_clash.why == "checked"
    assert w_unknown_clash.line == "23 checks passed across 2 repositories"
    assert "no clash" not in w_unknown_clash.line.lower()


def test_review_unpushed_on_target_does_not_skip_failed_checks_or_clashes() -> None:
    on_target = {
        "branch": "main",
        "target": "main",
        "remote": "origin",
        "unpushed": 2,
        "open_files": 0,
        "commits": 2,
        "lines": 10,
    }
    api = _repo("api", facts=_facts("arrived", **on_target, results=[_result(API_TEST, "failed", failed=1)]))
    app = _repo("app", facts=_facts("arrived", **on_target, results=[_result(APP_TEST, passed=5)]))
    assert proof_state_of(api) == ("open", PROOF_RANK["open"])
    rnow = {"api": RepoNow(checks=[API_TEST]), "app": RepoNow(checks=[APP_TEST])}
    work = work_of(_session(), WorkRecord(is_copy=True, repos=[api, app]), Now(repo_now=rnow))
    assert work.state == "needs_you"
    assert work.why == "checks_failed"
    assert work.line == "Checks failed in api, nothing merged"

    api_ok = _repo("api", facts=_facts("arrived", **on_target, results=[_result(API_TEST, passed=5)]))
    w_push = work_of(_session(), WorkRecord(is_copy=True, repos=[api_ok, app]), Now(repo_now=rnow))
    assert w_push.state == "ready"
    assert w_push.why == "committed"
    assert w_push.line == words.only_on_this_mac(4)
    assert w_push.next is not None and w_push.next.do == "push_all"


def test_review_pushing_crash_reports_interrupted_instead_of_in_main() -> None:
    api = _repo("api", facts=_facts("arrived", lines=20), remote="github.com/org/api", push_state="pushed")
    app = _repo("app", facts=_facts("arrived", lines=20), remote="github.com/org/app", push_state="pending")
    work = work_of(
        _session(),
        WorkRecord(is_copy=True, repos=[api, app]),
        Now(multi_landing=MultiLandingState(phase="pushing", interrupted=True, applied_repos=["api", "app"])),
    )
    assert work.state == "needs_you"
    assert work.why == "not_landed"
    assert work.line == "Push interrupted, api pushed, app didn’t"
    assert work.next is not None and work.next.do == "push_all"
    assert work.next.title == "Retry app"
    assert work.next.note == "The remote for api wasn’t reverted."


def test_review_aborted_errors_partial_unreached_sibling_and_zero_counts() -> None:
    api = _repo("api", facts=_facts(added=10, removed=2))
    app = _repo("app", facts=_facts(added=5, removed=1))
    w_aborted = work_of(
        _session(),
        WorkRecord(is_copy=True, repos=[api, app]),
        Now(multi_landing=MultiLandingState(phase="aborted", errors={"app": "disk full"})),
    )
    assert w_aborted.state == "needs_you"
    assert w_aborted.why == "not_landed"
    assert w_aborted.line == "Not merged into main, app: disk full"
    assert w_aborted.next is not None and w_aborted.next.do == "land"

    web_unreached = _repo("web", facts=None, touched=["w.py"])
    w_partial = work_of(
        _session(),
        WorkRecord(
            is_copy=True,
            repos=[_repo("api", facts=_facts("arrived")), app, web_unreached],
        ),
        Now(
            repo_now={"web": RepoNow(is_looking=True)},
            multi_landing=MultiLandingState(
                phase="partial",
                applied_repos=["api"],
                errors={"app": "disk full"},
            ),
        ),
    )
    assert w_partial.repos is not None
    assert w_partial.repos[2].main is not None
    assert w_partial.repos[2].main.state == "open"

    assert words.multi_interrupted_partial(["api", "app"], []) == "Merge interrupted, api, app merged"
    assert words.multi_interrupted_partial([], ["app"]) == "Merge interrupted, app didn’t merge"
    assert "0 " not in words.multi_interrupted_partial(["api", "app"], [])
    assert "0 " not in words.multi_interrupted_partial([], ["app"])


def test_review_event_id_distinguishes_repeated_occurrences() -> None:
    from hypergravity_server.work_details import Guard, Limit

    api_v1 = _repo("api", facts=_facts(clash=["a.py"], target_tip="1" * 40))
    api_v2 = _repo("api", facts=_facts(clash=["a.py"], target_tip="2" * 40))
    app = _repo("app", facts=_facts())

    assert (
        work_of(_session(), WorkRecord(repos=[api_v1, app]), Now()).event_id
        != work_of(_session(), WorkRecord(repos=[api_v2, app]), Now()).event_id
    )
    s1 = _session("error")
    s2 = s1.model_copy(
        update={"last_run": LastRun(outcome="error", ended_at="2026-12-26T11:00:00.000Z")}
    )
    rec = WorkRecord(repos=[_repo("api"), _repo("app")])
    assert work_of(s1, rec, Now()).event_id != work_of(s2, rec, Now()).event_id

    rec_lim1 = WorkRecord(repos=[_repo("api"), _repo("app")], limit=Limit(agent="claude", name="Claude Code", until="2026-12-26T12:00:00Z"))
    rec_lim2 = WorkRecord(repos=[_repo("api"), _repo("app")], limit=Limit(agent="claude", name="Claude Code", until="2026-12-26T14:00:00Z"))
    assert work_of(s1, rec_lim1, Now()).event_id != work_of(s1, rec_lim2, Now()).event_id

    rec_g1 = WorkRecord(repos=[_repo("api"), _repo("app")], guard=Guard(kind="same_error", count=3, at="2026-12-26T10:00:00Z"))
    rec_g2 = WorkRecord(repos=[_repo("api"), _repo("app")], guard=Guard(kind="same_error", count=3, at="2026-12-26T10:05:00Z"))
    assert work_of(s1, rec_g1, Now()).event_id != work_of(s1, rec_g2, Now()).event_id

    r_f1 = _repo("api", facts=_facts(results=[_result(API_TEST, "failed", failed=1, ended_at="2026-12-26T10:00:00Z")]))
    r_f2 = _repo("api", facts=_facts(results=[_result(API_TEST, "failed", failed=1, ended_at="2026-12-26T10:10:00Z")]))
    rnow = {"api": RepoNow(checks=[API_TEST]), "app": RepoNow(checks=[APP_TEST])}
    assert (
        work_of(_session(), WorkRecord(repos=[r_f1, app]), Now(repo_now=rnow)).event_id
        != work_of(_session(), WorkRecord(repos=[r_f2, app]), Now(repo_now=rnow)).event_id
    )


def test_review_arrived_sibling_stale_failed_check_does_not_block_unmerged_repo() -> None:
    api = _repo("api", facts=_facts("arrived", open_files=0, results=[_result(API_TEST, "failed", failed=1)]))
    app = _repo("app", facts=_facts("nothing", open_files=0, results=[_result(APP_TEST, passed=10)]))
    rnow = {"api": RepoNow(checks=[API_TEST]), "app": RepoNow(checks=[APP_TEST])}
    work = work_of(_session(), WorkRecord(is_copy=True, repos=[api, app]), Now(repo_now=rnow))
    assert work.state == "ready"
    assert work.why == "checked"
    assert work.line == "10 checks passed, no clash"
    assert work.next is not None and work.next.do == "land"


def test_review_word_truncation_clash_count_and_sentence_endings() -> None:
    clash_line = words.multi_clash(["apps/payments-api", "apps/web"], ["one", "two", "three", "four"])
    assert len(clash_line) <= 60
    assert clash_line.endswith("merged")

    rolled = words.multi_rolled_back("a" * 16, ["x" * 10], ["y" * 10, "z"])
    assert len(rolled) <= 60
    assert rolled.endswith("reverted")

    assert words.multi_clash_note(["app"], repo_count=2) == "Both repositories are waiting until app is resolved"
    assert words.multi_clash_note(["app"], repo_count=3) == "All 3 repositories are waiting until app is resolved"
    assert len(words.multi_clash_note(["app"], repo_count=3)) <= 60

    long_commit = words.multi_commit_partial(["api"], "app", "word " * 40)
    assert len(long_commit) <= 160
    assert long_commit.endswith(".")
    assert not long_commit.endswith("\u2026.")

    long_pr = words.multi_pr_partial("api#42", "app", "word " * 40)
    assert len(long_pr) <= 160
    assert long_pr.endswith(".")
    assert not long_pr.endswith("\u2026.")


def test_review_by_hand_uses_rel_path_not_repo_id() -> None:
    root_repo = _repo("harbor", rel_path=".", facts=_facts())
    nested_repo = _repo("api-2", name="api", rel_path="services/api", facts=_facts())
    rec = WorkRecord(
        is_copy=True,
        repos=[root_repo, nested_repo],
        repo_by_hand={"harbor": {"README.md": None}, "api-2": {"billing.py": "abc"}},
    )
    work = work_of(_session(), rec, Now())
    assert work.by_hand == ["README.md", "services/api/billing.py"]
