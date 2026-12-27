"""The state of a session's work: every case, and the words for it."""

from __future__ import annotations

import itertools
import types
import typing
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server import words, work
from hypergravity_server.models import (
    ApprovalRequest,
    ClashWith,
    LastRun,
    PlanStep,
    SessionSummary,
    ToolCallItem,
    Work,
    WorkAsks,
    WorkLanding,
    WorkRequest,
)
from hypergravity_server.projects import ChosenCheck
from hypergravity_server.work import Checking, CheckResult, Facts, Landed, Now, WorkRecord, work_of
from hypergravity_server.work_details import (
    Limit,
    clock,
    doing,
    failure,
    limit_of,
    line_of,
    question_of,
    stake_of,
    step_of_plan,
)

NOW = datetime(2026, 12, 25, 11, 0).astimezone()
SOON = (NOW + timedelta(hours=3)).isoformat()


@pytest.fixture
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(work.plan_limits, "uses_24_hour_clock", lambda: False)
    monkeypatch.setattr(work, "datetime", Clock)
    monkeypatch.setattr(work, "clock", partial(clock, now=NOW))


def session(outcome: str | None = "completed", detail: str | None = None, **more: Any) -> SessionSummary:
    run = None if outcome is None else LastRun(outcome=outcome, detail=detail, ended_at="2026-12-25T10:00:00.000Z")  # type: ignore[arg-type]
    return SessionSummary(
        **{
            "id": "s1", "title": "Read many rows", "workspace_path": "/work/plums", "agent_mode": "agent",
            "model_id": "default", "created_at": "2026-12-25T09:00:00.000Z",
            "updated_at": "2026-12-25T10:00:00.000Z", "message_count": 2, "last_run": run, **more,
        }
    )  # fmt: skip


def record(**more: Any) -> WorkRecord:
    return WorkRecord(**{"folder": "/work/plums", "root": "/work/plums", "touched": ["a.py"], "seen": False, **more})


def facts(state: str = "open", **more: Any) -> Facts:
    numbers = {"lines": more.pop("lines", 40), "missing": more.pop("missing", 0), "changed": more.pop("changed", 0)}
    landed = Landed(state=state, is_complete=more.pop("is_complete", True), **numbers)  # type: ignore[arg-type]
    return Facts(
        **{
            "branch": "hyg/rows", "is_own_folder": True, "target": "main", "files": 4, "added": 52, "removed": 3,
            "open_files": 4, "landed": landed, "clash": [], "takes_requests": True, **more,
        }
    )  # fmt: skip


def result(check: ChosenCheck, state: str = "passed", **more: Any) -> CheckResult:
    given = {"seconds": 2.5, "ended_at": "2026-12-25T10:00:00Z", "is_counted": "passed" in more or "failed" in more}
    return CheckResult(**{"check": check.id, "name": check.name, "state": state, **given, **more})


PUSHED: dict[str, Any] = {"remote": "origin", "commits": 2, "open_files": 0}


def requested(**more: Any) -> WorkRecord:
    known = more.pop("facts", None) or facts(**PUSHED)
    return record(facts=known, request=WorkRequest(number=214, url="https://github.com/me/plums/pull/214", **more))


def told(work: Work) -> tuple[str, str, str, str, list[str]]:
    step = "" if work.next is None else f"{work.next.do}{' quietly' if work.next.quiet else ''}"
    return work.state, work.why, work.line, step, [other.do for other in work.also]


STAKE = words.deletes_files(14, "dist")
APPROVAL = Now(asks=WorkAsks(kind="approval", id="a1"), asks_line=STAKE, may_always=True)
QUESTION = Now(asks=WorkAsks(kind="question", id="q1"), asks_line="Which colour?")
IS_ACTIVE = {"is_active": True, "active_state": "running_tool"}
PLAN = [
    PlanStep(id=str(number), title=f"Step {number}", status=status)  # type: ignore[arg-type]
    for number, status in enumerate(["done", "skipped", "in_progress", "pending", "pending"])
]
WRITES = Now(step=ToolCallItem(id="t", name="write_file", arguments_json='{"path": "src/importer.py"}'))
LIMIT = Limit(agent="claude", name="Claude Code", until=SOON)
OTHERS = Now(helpers=[("codex", "Codex", 0.71)])
AT = "today at 2:00 PM"
TESTS = ChosenCheck(id="t", name="pytest", command="pytest -q")
BUILD = ChosenCheck(id="b", name="npm run build", command="npm run build")
WEB = ChosenCheck(id="w", name="types (web)", command="npx tsc", folder="web")
CHOSEN = Now(checks=[TESTS, BUILD])
PASSED = [result(TESTS, passed=34), result(BUILD)]
FAILED = [result(TESTS, "failed", passed=32, failed=2, first_failure="test_a"), result(BUILD)]
LANDS = WorkLanding(step="merge", line=words.merges_into("main"), at="2026-12-25T10:00:00Z")
IN_LINE = WorkLanding(step="wait", line=words.waits_for("Rate limits"), place=2, at="2026-12-25T10:00:00Z")
RATES = ClashWith(id="s2", title="Rate limits", files=["router.ts"], kind="lines")

CASES: list[tuple[str, SessionSummary, WorkRecord | None, Now, tuple[str, str, str, str, list[str]]]] = [
    ("nothing asked", session(None, message_count=0), WorkRecord(), Now(),
     ("done", "new", words.NOTHING_ASKED, "", [])),
    ("from an older helper", session(), None, Now(), ("done", "answered", words.ANSWERED, "", [])),
    ("answered", session(), WorkRecord(seen=False), Now(), ("ready", "answered", words.ANSWERED_UNREAD, "", [])),
    ("answered and read", session(), WorkRecord(), Now(), ("done", "answered", words.ANSWERED, "", [])),
    ("asks for a yes", session(has_pending_approval=True, **IS_ACTIVE), record(facts=facts(clash=["a.py"])), APPROVAL,
     ("needs_you", "approval", STAKE, "allow", ["refuse", "always_allow"])),
    ("has a question", session(**IS_ACTIVE), record(), QUESTION, ("needs_you", "question", "Which colour?", "answer", [])),
    # A clash that is found while it works is only a fact.
    ("works", session(plan_steps=PLAN, **IS_ACTIVE), record(facts=facts(clash=["a.py"])), WRITES,
     ("working", "writing", words.with_step(words.writes("importer.py"), words.step_of_plan(3, 5)), "stop", [])),
    # On its way into main, also when a clash is known already.
    ("is merged", session(), record(facts=facts(clash=["a.py"])), Now(landing=LANDS),
     ("working", "landing", words.merges_into("main"), "", [])),
    ("is looked at once more on the way", session(), record(facts=facts()), Now(landing=LANDS.model_copy(update={"step": "clash"})),
     ("working", "landing", words.merges_into("main"), "stop", [])),
    ("its checks run on the way", session(), record(facts=facts()), Now(checks=[TESTS], checking=Checking([TESTS]), landing=LANDS),
     ("working", "landing", words.runs_checks("pytest", 0), "stop", [])),
    ("waits for its turn", session(), record(facts=facts()), Now(landing=IN_LINE),
     ("working", "waiting", words.waits_for("Rate limits"), "stop", [])),
    ("did not get into main", session(), record(facts=facts(takes_requests=True), not_landed=words.IN_THE_MIDDLE), Now(),
     ("needs_you", "not_landed", words.not_landed("main", words.IN_THE_MIDDLE), "land", ["pull_request"])),
    # What stopped it then does not matter any more.
    ("did not get in, now a clash", session(), record(facts=facts(clash=["a.py"]), not_landed=words.IN_THE_MIDDLE), Now(),
     ("needs_you", "clash", words.main_changed_same_lines("main", ["a.py"]), "fix_clash", ["show_clash"])),
    ("got in by hand", session(), record(facts=facts("arrived", open_files=0), not_landed=words.IN_THE_MIDDLE), Now(),
     ("done", "in_main", words.all_in_main(40, "main"), "", [])),
    ("the project prefers pull requests", session(), record(facts=facts(results=PASSED, takes_requests=True)),
     Now(checks=[TESTS, BUILD], lands_by_request=True),
     ("ready", "checked", words.and_no_clash(words.checks_passed(35)), "pull_request", ["land"])),
    ("the project prefers them, but there is no GitHub", session(), record(facts=facts(results=PASSED, takes_requests=False)),
     Now(checks=[TESTS, BUILD], lands_by_request=True),
     ("ready", "checked", words.and_no_clash(words.checks_passed(35)), "land", [])),
    ("limit", session("error"), record(limit=LIMIT), OTHERS,
     ("needs_you", "limit", words.limit_and_usage("Claude Code", AT, "Codex", "29% used"), "switch", ["wait"])),
    ("limit, nobody else", session("error"), record(limit=LIMIT), Now(),
     ("needs_you", "limit", words.limit_starts_again("Claude Code", AT), "wait", [])),
    ("limit without a time", session("error"), record(limit=Limit(agent="codex", name="Codex")), Now(),
     ("needs_you", "limit", words.limit_used_up("Codex"), "retry", [])),
    ("limit is over", session("error"), record(limit=Limit(agent="codex", name="Codex", until=(NOW - timedelta(hours=1)).isoformat())), OTHERS,
     ("needs_you", "limit", words.limit_is_over("Codex"), "go_on", [])),
    ("limit, and another agent was chosen", session("error"), record(limit=LIMIT), Now(helpers=OTHERS.helpers, has_other_agent=True),
     ("needs_you", "limit", words.limit_used_up("Claude Code"), "go_on", [])),
    ("waits for the limit", session("error"), record(limit=LIMIT.model_copy(update={"goes_on": True})), OTHERS,
     ("working", "waiting", words.goes_on_at(AT), "stop", [])),
    ("lines were lost", session(), record(facts=facts("lost", missing=12, open_files=0)), Now(),
     ("needs_you", "lost", words.lines_lost(12, "main"), "show_lost", [])),
    ("lost comes before a limit", session("error"), record(limit=LIMIT, facts=facts("lost", missing=1, open_files=0)), Now(),
     ("needs_you", "lost", words.lines_lost(1, "main"), "show_lost", [])),
    ("clash with main", session(), record(facts=facts(clash=["src/router.ts"])), Now(),
     ("needs_you", "clash", words.main_changed_same_lines("main", ["src/router.ts"]), "fix_clash", ["show_clash"])),
    ("failed", session("error", "The server said no. And more."), record(facts=facts()), Now(),
     ("needs_you", "failed", line_of(words.failed("The server said no.")), "retry", [])),
    ("too many turns", session("turn_limit", "25"), record(), Now(),
     ("needs_you", "failed", words.too_many_turns("25"), "go_on", [])),
    ("answer too long", session("cut_off"), record(), Now(), ("needs_you", "failed", words.CUT_OFF, "go_on", [])),
    ("cut off", session("interrupted"), record(), Now(), ("needs_you", "failed", words.INTERRUPTED, "go_on", [])),
    ("without an answer", session("empty"), record(), Now(),
     ("needs_you", "failed", words.WITHOUT_ANSWER, "retry", [])),
    ("an old failure", session("interrupted"), None, Now(),
     ("done", "stopped", words.INTERRUPTED, "go_on quietly", [])),
    ("stopped", session("stopped", plan_steps=PLAN), record(run_files=2, facts=facts()), Now(),
     ("needs_you", "stopped", words.you_stopped_it(2, words.step_of_plan(3, 5)), "go_on", ["go_back"])),
    ("stopped before anything", session("stopped"), record(touched=[]), Now(),
     ("done", "stopped", words.YOU_STOPPED_IT_EARLY, "go_on quietly", [])),
    ("stopped, from an older helper", session("stopped"), None, Now(),
     ("done", "stopped", words.YOU_STOPPED_IT, "go_on quietly", [])),
    # What it did before is still there.
    ("stopped after earlier work", session("stopped"), record(facts=facts()), Now(),
     ("ready", "no_checks", words.changed_without_checks(4), "land", ["choose_checks", "pull_request"])),
    ("changed on main", session(), record(facts=facts("nothing", branch="main", is_own_folder=False)), Now(),
     ("ready", "no_checks", words.changed_without_checks(4), "commit", ["choose_checks"])),
    ("only on this Mac", session(), record(facts=facts("arrived", branch="main", open_files=0, unpushed=2, remote="origin/main")),
     Now(), ("ready", "committed", words.only_on_this_mac(2), "push", [])),
    ("in main", session(), record(is_copy=True, facts=facts("arrived", lines=55, open_files=0)), Now(),
     ("done", "in_main", words.all_in_main(55, "main"), "clean_up quietly", [])),
    # Another piece of work wrote both wishes into one line, or somebody went on there.
    ("in main, and changed there later", session(), record(facts=facts("arrived", lines=17, changed=3, open_files=0)), Now(),
     ("done", "in_main", words.in_main_and_changed(17, 3, "main"), "", [])),
    ("in main, and all of it changed later", session(), record(facts=facts("arrived", lines=2, changed=2, open_files=0)), Now(),
     ("done", "in_main", words.in_main_and_changed(2, 2, "main"), "", [])),
    # The engine has not looked again since the last step.
    ("changed one more file", session(), record(facts=facts(results=PASSED), touched=["b.py"]),
     Now(checks=[TESTS, BUILD], is_looking=True, unseen=1),
     ("ready", "no_checks", words.changed(5), "land", ["check", "pull_request"])),
    ("went on after it was merged", session(), record(facts=facts("arrived", open_files=0), touched=["b.py"]),
     Now(is_looking=True, unseen=2),
     ("ready", "no_checks", words.changed_without_checks(2), "land", ["choose_checks", "pull_request"])),
    ("in main, not on the server", session(), record(facts=facts("arrived", open_files=0, remote="origin/main", unpushed=1)),
     Now(), ("done", "in_main", words.all_in_main(40, "main"), "", ["push"])),
    ("merged, and there was no time to look for its lines", session(),
     record(is_copy=True, facts=facts("unclear", open_files=0, is_complete=False)), Now(),
     ("done", "in_main", words.merged_and_looks("main"), "", [])),
    ("merged and changed a lot since", session(), record(facts=facts("unclear", open_files=0)), Now(),
     ("done", "in_main", words.merged_but_unclear("main"), "", [])),
    # Its pull request, once nothing is open on this Mac.
    ("checks run on GitHub", session(), requested(waits_for="checks"), Now(),
     ("working", "request_open", words.request_waits_for_checks(214), "open_request quietly", [])),
    ("somebody looks at it", session(), requested(waits_for="review"), Now(),
     ("working", "request_open", words.request_waits_for_review(214), "open_request quietly", [])),
    ("it can be merged", session(), requested(), Now(),
     ("ready", "request_open", words.request_can_be_merged(214), "open_request", [])),
    ("it can be merged, and was not checked here", session(), requested(), Now(checks=[TESTS]),
     ("ready", "request_open", words.request_can_be_merged(214), "open_request", ["check"])),
    ("a draft", session(), requested(waits_for="draft"), Now(),
     ("ready", "request_open", words.request_is_draft(214), "open_request", [])),
    ("changes are asked for", session(), requested(waits_for="changes"), Now(),
     ("needs_you", "request_open", words.request_needs_changes(214), "open_request", [])),
    ("it clashes on GitHub", session(), requested(waits_for="clash"), Now(),
     ("needs_you", "request_open", words.request_clashes(214, "main"), "open_request", [])),
    ("checks failed on GitHub", session(), requested(failed=2, waits_for="review"), Now(checks=[TESTS]),
     ("needs_you", "checks_failed", words.request_checks_failed(2, 214), "open_request", ["check"])),
    ("merged on GitHub", session(), requested(state="merged"), Now(),
     ("done", "in_main", words.request_was_merged(214), "", [])),
    ("closed on GitHub", session(), requested(state="closed"), Now(),
     ("ready", "no_checks", words.changed_without_checks(4), "land", ["choose_checks", "pull_request"])),
    ("something is new since the request", session(), requested(facts=facts(**PUSHED | {"open_files": 1})), Now(),
     ("ready", "no_checks", words.changed_without_checks(4), "land", ["choose_checks", "pull_request"])),
    ("checks failed here", session(), requested(facts=facts(**PUSHED, results=[result(TESTS, "failed")])), Now(checks=[TESTS]),
     ("needs_you", "checks_failed", words.check_failed("pytest", 0), "fix_checks", ["show_checks"])),
    # What cannot be done is not offered.
    ("not on GitHub", session(), record(facts=facts(takes_requests=False)), Now(),
     ("ready", "no_checks", words.changed_without_checks(4), "land", ["choose_checks"])),
    ("checks run", session(), record(facts=facts()), Now(checks=[TESTS, BUILD], checking=Checking([TESTS, BUILD])),
     ("working", "checking", words.runs_checks("pytest", 1), "stop", [])),
    ("one has ended", session(), record(facts=facts()),
     Now(checks=[TESTS, BUILD], checking=Checking([TESTS, BUILD], ended={"t": PASSED[0]})),
     ("working", "checking", words.runs_checks("npm run build", 0), "stop", [])),
    ("one waits", session(), record(facts=facts()),
     Now(checks=[TESTS, BUILD], checking=Checking([TESTS, BUILD], waiting={"t"})),
     ("working", "checking", words.runs_checks("npm run build", 1), "stop", [])),
    ("all wait", session(), record(facts=facts()), Now(checks=[TESTS], checking=Checking([TESTS], waiting={"t"})),
     ("working", "waiting", words.WAITS_FOR_CHECKS, "stop", [])),
    # It is under way, so a clash is only a fact.
    ("checks run, with a clash", session(), record(facts=facts(clash=["a.py"])), Now(checks=[TESTS], checking=Checking([TESTS])),
     ("working", "checking", words.runs_checks("pytest", 0), "stop", [])),
    ("checks passed", session(), record(facts=facts(results=PASSED)), CHOSEN,
     ("ready", "checked", words.and_no_clash(words.checks_passed(35)), "land", ["pull_request"])),
    ("one that does not count passed", session(), record(facts=facts(results=PASSED[1:])), Now(checks=[BUILD]),
     ("ready", "checked", words.and_no_clash(words.check_passed("npm run build")), "land", ["pull_request"])),
    ("checks passed on main", session(), record(facts=facts("nothing", branch="main", results=PASSED)), CHOSEN,
     ("ready", "checked", words.checks_passed(35), "commit", [])),
    # Whoever goes first has no problem.
    ("checks passed, clash with another", session(), record(facts=facts(results=PASSED)), Now(checks=[TESTS, BUILD], others=[RATES]),
     ("ready", "checked", words.but_clashes(words.checks_passed(35), "Rate limits"), "land", ["pull_request"])),
    ("checks failed", session(), record(facts=facts(results=FAILED)), CHOSEN,
     ("needs_you", "checks_failed", words.checks_failed(2, 35), "fix_checks", ["show_checks"])),
    ("the build failed", session(), record(facts=facts(results=[PASSED[0], result(BUILD, "failed")])), CHOSEN,
     ("needs_you", "checks_failed", words.check_failed("npm run build", 0), "fix_checks", ["show_checks"])),
    ("two failed", session(), record(facts=facts(results=[result(BUILD, "failed"), result(WEB, "failed")])), Now(checks=[BUILD, WEB]),
     ("needs_you", "checks_failed", words.check_failed("npm run build", 1), "fix_checks", ["show_checks"])),
    ("took too long", session(), record(facts=facts(results=[result(TESTS, "failed", reason="time")])), Now(checks=[TESTS]),
     ("needs_you", "checks_failed", words.check_took_too_long("pytest"), "fix_checks", ["show_checks"])),
    ("not installed", session(), record(facts=facts(results=[result(BUILD, "blocked", reason="no_program")])), Now(checks=[BUILD]),
     ("needs_you", "checks_failed", words.not_installed("npm"), "fix_checks", ["show_checks"])),
    ("its folder is gone", session(), record(facts=facts(results=[result(WEB, "blocked", reason="no_folder")])), Now(checks=[WEB]),
     ("needs_you", "checks_failed", words.check_folder_is_gone("web"), "fix_checks", ["show_checks"])),
    ("could not start", session(), record(facts=facts(results=[result(WEB, "blocked")])), Now(checks=[WEB]),
     ("needs_you", "checks_failed", words.check_did_not_start("types (web)"), "fix_checks", ["show_checks"])),
    ("failed, and an error after that", session("error", "No."), record(facts=facts(results=FAILED)), CHOSEN,
     ("needs_you", "checks_failed", words.checks_failed(2, 35), "fix_checks", ["show_checks"])),
    ("clash comes before failed checks", session(), record(facts=facts(clash=["a.py"], results=FAILED)), CHOSEN,
     ("needs_you", "clash", words.main_changed_same_lines("main", ["a.py"]), "fix_clash", ["show_clash"])),
    # One of two is not known for these files, so nobody can say that it is fine.
    ("not checked", session(), record(facts=facts(results=PASSED[:1])), CHOSEN,
     ("ready", "unchecked", words.changed_not_checked(4), "check", ["land", "pull_request"])),
    ("not checked yet, on main", session(), record(facts=facts("nothing", branch="main")), CHOSEN,
     ("ready", "unchecked", words.changed_not_checked(4), "check", ["commit"])),
    ("someone stopped the checks", session(), record(facts=facts()), Now(checks=[TESTS], checks_were_stopped=True),
     ("ready", "unchecked", words.changed_checks_stopped(4), "check", ["land", "pull_request"])),
    # A result of one that is not chosen says nothing.
    ("another one failed", session(), record(facts=facts(results=[*PASSED, result(WEB, "failed")])), CHOSEN,
     ("ready", "checked", words.and_no_clash(words.checks_passed(35)), "land", ["pull_request"])),
    ("looks after a run", session(), record(facts=facts(results=PASSED)), Now(checks=[TESTS], is_looking=True),
     ("ready", "no_checks", words.changed(4), "land", ["check", "pull_request"])),
    ("failed, only on this Mac", session(),
     record(facts=facts("arrived", branch="main", open_files=0, unpushed=2, remote="origin/main", results=FAILED)), CHOSEN,
     ("needs_you", "checks_failed", words.checks_failed(2, 35), "fix_checks", ["show_checks"])),
    ("not checked, only on this Mac", session(),
     record(facts=facts("arrived", branch="main", open_files=0, unpushed=2, remote="origin/main")), CHOSEN,
     ("ready", "committed", words.only_on_this_mac(2), "push", ["check"])),
    # It is where it was meant to go. Nothing is to be done about it here.
    ("failed, but in main", session(), record(facts=facts("arrived", open_files=0, results=FAILED)), CHOSEN,
     ("done", "in_main", words.all_in_main(40, "main"), "", [])),
    # Something new was changed after the merge.
    ("in main, and more", session(), record(facts=facts("arrived", open_files=1, files=1)), Now(),
     ("ready", "no_checks", words.changed_without_checks(1), "land", ["choose_checks", "pull_request"])),
    ("no Git", session(), record(touched=["a.txt", "b.txt"], facts=Facts(is_repo=False)), Now(),
     ("ready", "changed", words.changed_in_folder(2, "plums"), "show_changes", ["go_back"])),
    ("no Git, read", session(), record(seen=True, facts=Facts(is_repo=False)), Now(),
     ("done", "changed", words.changed_in_folder(1, "plums"), "show_changes quietly", ["go_back"])),
    ("no engine", session(), record(), Now(has_engine=False),
     ("ready", "changed", words.changed_in_folder(1, "plums"), "show_changes", ["go_back"])),
    ("the engine has not looked yet", session(), record(), Now(is_looking=True),
     ("ready", "no_checks", words.changed(1), "show_changes", [])),
]  # fmt: skip


@pytest.mark.parametrize(("made", "known", "now", "expected"), [case[1:] for case in CASES], ids=[case[0] for case in CASES])
@pytest.mark.usefixtures("fixed_clock")
def test_every_case(made: SessionSummary, known: WorkRecord | None, now: Now, expected: Any) -> None:
    assert told(work_of(made, known, now)) == expected


# What the texts are given in the test below. Names in it are as long as they get.
GIVEN: dict[str, list[Any]] = {
    "check": ["npm run typecheck"], "checks": [1, 1234], "failed": [1, 12], "failure": ["1 is not 2", None],
    "path": ["src/router.ts"], "how": ["marks", "deleted_here", "deleted_there", "whole"],
    "failures": [[words.failed_check("npm test", "", 2, 34, "1 is not 2")]], "others": [0, 2],
    "passed": [words.checks_passed(34), words.check_passed("npm run typecheck")], "program": ["npm"],
    "at": [words.at_a_time("12:45 PM", None), words.at_a_time("12:45 PM", words.TOMORROW)], "branch": ["main", "develop", None],
    "command": ["npm test", None], "commits": [1, 12], "day": [None, words.TOMORROW], "doing": ["Thinking"],
    "file": ["importer.py", None], "files": [1, 1234], "folder": ["website", None], "is_more": [False],
    "usage": ["29% used"], "left": [71], "lines": [0, 1, 12_345], "name": ["Claude Code", "Antigravity"], "number": [3], "of": [12], "one": ["dist"],
    "other": ["Codex"], "page": ["example.com/plums", None], "paths": [["router.ts"], ["router.ts", "b", "c"]],
    "reason": ["The server said no."], "second": [words.PUSHES], "stake": [words.deletes_file("notes.txt")],
    "step": [words.step_of_plan(3, 12)], "task": ["the tests", None], "time": ["12:45 PM"], "title": ["Rate limits"],
    "pieces": [0, 1, 34], "lost": [0, 2], "ports": [[], [5173], [3000, 5173]], "port": [5173], "cores": [3.0], "gigabytes": [2.4],
    "tool": ["Notebook"], "turns": ["25", ""], "two": ["build"], "what": ["plums", None], "where": ["dist", None],
    # Who can work here, and signing in.
    "app": ["ChatGPT"], "cause": ["Missing optional dependency. " * 3], "maker": ["OpenAI", "Google"], "minutes": [10],
    "part": ["--include-partial-messages"], "version": ["2.1.352"],
    "typed": ["claude auth login", "/Applications/Gemini.app/Contents/Helpers/agy login"],
    "host": ["example.com", None], "phones": [1, 2], "rounds": [1, 3],
}  # fmt: skip


SPECIAL: dict[str, dict[str, list[Any]]] = {
    "main_changed_same_lines": {"files": GIVEN["paths"]},
    "open_changes_in": {"files": GIVEN["paths"]},
    "differ_in_capitals": {"files": GIVEN["paths"]},
    "request_checks_failed": {"number": [214]},
    "in_main_and_changed": {"lines": [17, 12_345], "changed": [3, 17]},
    "and_in_trash": {"line": [words.all_in_main(12_345, "main")]},
    "not_landed": {"reason": [words.open_changes_in(["router.ts", "b"]), words.IN_THE_MIDDLE, words.said_nothing("npm test")]},
    "part_excluded": {"parts": [1, 12], "paths": [["router.ts"]]},
    "copy_in_trash": {"file": ["settings.local.json"]},
    "stash_on": {"branch": ["main", None]},
    "with_command": {"command": ["hyg land"]},
    "and_more": {"command": ["hyg project --all", ""]},
    "lost_in": {"commit": ["1a2b3c4d"]},
    "same_lines_as": {"files": ["router.ts, limits.ts"]},
    "on_ports": {"ports": [[5173], [3000, 5173]]},
    "names_no_check": {"named": ["router"]},
    "names_many_checks": {"named": ["router"]},
    "still_runs_there": {"port": [5173, None]},
    "ended_but_port_is_used": {"other": ["node"]},
    "fix_clash_message": {"files": [[words.disputed_file("router.ts", "marks", "main")]], "commits": [["Limit the rate"], []]},
    "guard_same_error": {"at": [*GIVEN["at"], ""], "times": [2, 4, 20]},
    "guard_same_error_saved": {"at": [words.at_a_time("12:45 PM", None), ""], "times": [2, 4, 20]},
    "guard_no_progress": {"at": [*GIVEN["at"], ""], "turns": [3, 7, 30]},
    "guard_stall": {"at": [*GIVEN["at"], ""], "seconds": [60, 180, 1799, 1800]},
    "guard_file_emptied": {"file": ["importer.py", "src/router.ts", ""], "before": [True, False]},
    "guard_disk_low": {"at": [*GIVEN["at"], words.at_a_time("12:45 PM", words.YESTERDAY), ""], "free_gb": [0.5, 1.8, 2.0, 12.4, 50.0]},
    "guard_disk_dropped": {"at": [*GIVEN["at"], words.at_a_time("12:45 PM", words.YESTERDAY), ""], "drop_gb": [1.0, 5.0, 12.4, 100.0]},
    "guard_blocked_write_lines": {"file": ["importer.py", "src/router.ts", ""], "old_lines": [200, 5000], "new_lines": [0, 3]},
    "guard_blocked_write_bytes": {"file": ["importer.py", "src/router.ts", ""], "old_bytes": [8192, 1_048_576], "new_bytes": [0, 10]},
    "after_reading": {"source": ["docs.rs", "Linear"], "action": ["Waiting to run `npm test`", "Pushes to remote"]},
    "wants_to_run_tool": {"tool": ["list_issues", None], "server": ["Linear", None]},
    "wants_to_check_tool": {"tool": ["list_issues", None]},
    "wants_to_load_skill": {"skill": ["swift-checks", None]},
    "checks_tool": {"tool": ["list_issues", None]},
    "uses_on": {"tool": ["list_issues", None], "server": ["Linear", None]},
    "loads_skill": {"skill": ["swift-checks", None]},
    "read_outside_text": {"source": ["docs.rs", "example.com"]},
    "fix_checks_message": {
        "findings": [None, [words.guard_finding_note("auth.test.ts", "test_valid", "always_true", True, 42, "assert x", "assert True", "Passes regardless.")]],
        "round_number": [None, 2],
        "of_rounds": [None, 3],
    },
    "guard_finding_note": {
        "clear": [True, False],
        "line": [42, None],
        "before": ["expect(valid).toBe(true)", ""],
        "after": ["expect(true).toBe(true)", ""],
        "fact": ["Passes regardless.", ""],
        "kind": ["always_true"],
    },
}


def _fits(value: Any, kind: Any) -> bool:
    """Would a type checker let this value through?"""
    inside = typing.get_args(kind)
    match typing.get_origin(kind):
        case types.UnionType | typing.Union:
            return any(_fits(value, one) for one in inside)
        case typing.Literal:
            return value in inside
        case None:
            return value is None if kind in (None, types.NoneType) else isinstance(value, (int, float) if kind is float else kind) and (kind is bool or not isinstance(value, bool))
        case origin:
            return isinstance(value, origin) and (origin is dict or not inside or all(_fits(one, inside[0]) for one in value))


def _example(kind: Any) -> list[Any]:
    """For something that has no example of its own, or whose name means something else elsewhere: what fits its type."""
    inside = typing.get_args(kind)
    match typing.get_origin(kind):
        case types.UnionType | typing.Union:
            return [value for one in inside for value in _example(one)]
        case typing.Literal:
            return list(inside)
        case None:
            simple: dict[Any, list[Any]] = {bool: [True, False], int: [1, 12], float: [2.4], str: ["one"], types.NoneType: [None], None: [None]}
            return simple[kind]
        case origin if origin is dict:
            return [{key: value for key in _example(inside[0])[:1] for value in _example(inside[1])[:1]}]
        case origin:
            values = ["one", "two", "three"] if inside[0] is str else _example(inside[0]) * 2
            return [origin(values[:1]), origin(values)]


def _texts() -> list[tuple[str, str, str]]:
    """Every text in words.py with its name and its kind."""
    texts = []
    for name, kind in words.__annotations__.items():
        found = getattr(words, name)
        kind = kind.removeprefix("dict[str, ").removeprefix("tuple[").removesuffix("]").removesuffix(", ...")
        several = found.values() if isinstance(found, dict) else found if isinstance(found, tuple) else [found]
        texts += [(name, kind, text() if callable(text) else text) for text in several]
    for name, function in vars(words).items():
        kind = getattr(function, "__annotations__", {}).get("return")
        if name.startswith("_") or kind not in ("Line", "Button", "Note", "Part", "Sentence", "Question", "Message"):
            continue
        wanted = {key: of for key, of in typing.get_type_hints(function).items() if key != "return"}
        given = {key: values for key, values in GIVEN.items() if key in wanted and all(_fits(value, wanted[key]) for value in values)}
        given |= SPECIAL.get(name, {})
        choices = [given[key] if key in given else _example(of) for key, of in wanted.items()]
        texts += [(name, kind, function(**dict(zip(wanted, values, strict=True)))) for values in itertools.product(*choices)]
    return texts


@pytest.mark.parametrize(("name", "kind", "text"), _texts())
def test_every_text_fits(name: str, kind: str, text: str) -> None:
    assert text == text.strip() and text and not set(text) & set("\u2014\u2013!"), "no long dashes, no exclamation marks"
    assert "\n" not in text or kind == "Message"
    if kind == "Button":
        assert len(text.split()) <= (3 if name != "go_on_at" else 6) and not text.endswith(".")
    elif name == "limit_and_usage" and words.TOMORROW in text:
        pass  # Is only shown when it fits.
    elif kind in ("Line", "Note"):
        assert len(text) <= 60 and (not text.endswith(".") or name == "failed")
    elif kind in ("Sentence", "Question"):
        assert len(text) <= 160 and text.endswith("." if kind == "Sentence" else "?")


@pytest.mark.usefixtures("fixed_clock")
def test_the_order_puts_what_needs_a_person_first() -> None:
    old = {"updated_at": "2026-12-20T10:00:00.000Z"}
    listed = [
        work_of(session(has_pending_approval=True, **IS_ACTIVE, **old), record(), APPROVAL),
        work_of(session(**IS_ACTIVE), record(), QUESTION),
        work_of(session("error"), record(limit=LIMIT), Now()),
        work_of(session(), record(facts=facts("lost", missing=2)), Now()),
        work_of(session(), record(facts=facts(clash=["a"])), Now()),
        work_of(session("error", "No."), record(), Now()),
        work_of(session("stopped"), record(run_files=1), Now()),
        work_of(session(), record(facts=facts()), Now()),
        work_of(session(**old), record(facts=facts()), Now()),
        work_of(session(**IS_ACTIVE), record(), Now()),
        work_of(session(), WorkRecord(), Now()),
    ]
    assert [work.order for work in listed] == sorted(work.order for work in listed)
    assert len({work.order for work in listed}) == len(listed)


def test_what_the_checks_say() -> None:
    def checks(results: list[CheckResult], now: Now = CHOSEN) -> dict[str, Any]:
        work = work_of(session(), record(facts=facts(results=results)), now)
        assert work.checks is not None
        return work.checks.model_dump(exclude_defaults=True)

    ended = "2026-12-25T10:00:00Z"
    assert checks(PASSED) == {"state": "passed", "passed": 35, "seconds": 5.0, "at": ended, "where": "copy"}
    assert checks(FAILED) == {
        "state": "failed", "name": "pytest", "passed": 33, "failed": 2, "seconds": 5.0, "at": ended,
        "first_failure": "test_a", "where": "copy",
    }  # fmt: skip
    # One that ran in the folder itself says less than one that had a copy.
    assert checks([PASSED[0], result(BUILD, where="folder")])["where"] == "folder"
    # What is known already counts while the rest runs.
    run = Checking([BUILD], at="2026-12-25T10:01:00Z")
    assert checks(FAILED[:1], Now(checks=[TESTS, BUILD], checking=run)) == {
        "state": "running", "name": "npm run build", "passed": 32, "failed": 2, "at": "2026-12-25T10:01:00Z",
        "first_failure": "test_a", "where": "copy",
    }  # fmt: skip
    assert checks([]) == {"state": "old"}
    assert checks(PASSED, Now()) == {}


def test_a_finished_lookup_without_git_facts_does_not_keep_the_terminal_waiting() -> None:
    changed = record(touched=["new.txt"])
    pending = work_of(session(), changed, Now(is_looking=True))
    assert pending.checks and pending.checks.state == "looking"
    finished = work_of(session(), changed, Now())
    assert finished.changes and finished.changes.files == 1
    assert finished.next and finished.next.do == "show_changes"
    assert finished.checks is finished.clash is finished.main is None


def test_the_four_facts() -> None:
    known = record(start="b" * 40, facts=facts(clash=["a.py"], ahead=2, behind=1, commits=2, tip="a" * 40))
    work = work_of(session(), known, Now())
    told = work.model_dump()
    assert told["changes"] == {"files": 4, "added": 52, "removed": 3, "open_files": 4, "commits": 2, "left_out": None}
    assert told["checks"]["state"] == "none"
    assert told["clash"] == {
        "state": "lines",
        "with": [{"id": None, "title": "main", "files": ["a.py"], "kind": "lines", "is_main": True}],
    }
    assert (told["main"]["state"], told["main"]["ahead"], told["main"]["behind"]) == ("open", 2, 1)
    assert told["main"]["piece"] == "worktree:/work/plums"

    same = work_of(session(), record(facts=facts(same_files=["b.py"])), Now())
    assert (same.state, same.clash and same.clash.state) == ("ready", "same_file")
    # Right after a run the old answer may be wrong, so it says that it is looking.
    looking = work_of(session(), record(facts=facts()), Now(is_looking=True))
    assert looking.main and looking.clash and (looking.main.state, looking.clash.state) == ("looking", "looking")
    # A session that only answered has none of them.
    assert work_of(session(), WorkRecord(seen=False), Now()).changes is None


DIST = words.deletes_files(14, "dist")


@pytest.mark.parametrize(
    ("command", "line"),
    [
        ("rm -rf dist", DIST),
        ("rm -rf dist && npm run build", words.stake_then_runs(DIST, "npm run build")),
        ("cd dist && rm *.js", words.deletes_files(14, None)),
        ("rm notes.txt", words.deletes_file("notes.txt")),
        ("rm -rf empty", words.deletes_empty_folder("empty")),
        ("rm -rf dist notes.txt", words.deletes_files(15, words.in_two_places("dist", "notes.txt"))),
        ("rm -rf dist notes.txt empty", words.deletes_files(15, words.in_places(3))),
        ("rm -rf dist; ls; pwd", DIST),
        ("rm -rf dist && git push", words.stake_then_stake(DIST, words.PUSHES)),
        ("git push --force origin main", words.OVERWRITES_SERVER),
        ("git reset --hard HEAD~1", words.THROWS_AWAY),
        ("git add -A && git commit -m x && git push", words.stake_and_more(words.PUSHES)),
        # What cannot be known for sure is shown as it is.
        ("rm -rf $OUT", words.wants_to_run("rm -rf $OUT")),
        ("rm -rf nothing", words.wants_to_run("rm -rf nothing")),
        ("npm test", words.wants_to_run("npm test")),
    ],
)
def test_what_is_at_stake(tmp_path: Path, command: str, line: str) -> None:
    (tmp_path / "dist").mkdir()
    (tmp_path / "empty").mkdir()
    (tmp_path / "notes.txt").write_text("")
    for number in range(14):
        (tmp_path / "dist" / f"{number}.js").write_text("")
    assert stake_of(_approval("run_command", command=command), str(tmp_path)) == line


def test_what_other_steps_want(tmp_path: Path) -> None:
    def wants(tool: str, arguments: str, diff: str | None = None) -> str:
        return stake_of(_approval(tool, arguments, diff_preview=diff), str(tmp_path))

    assert wants("write_file", '{"path": "src/new.py"}', "+one\n") == words.wants_to_write("new.py")
    assert wants("write_file", '{"path": "old.py"}', "-one\n+two\n") == words.wants_to_change("old.py")
    # Outside of its folder it matters where.
    assert wants("edit_file", '{"path": "/etc/hosts"}') == words.wants_to_change("/etc/hosts")
    assert wants("web_fetch", '{"url": "https://example.com/a/"}') == words.wants_to_open("example.com/a")
    assert wants("web_search", '{"query": "plums"}') == words.wants_to_search_web("plums")
    assert wants("other", '{"tool": "Notebook"}') == words.wants_to_use("Notebook")


def _approval(tool: str, arguments: str = "{}", **more: Any) -> ApprovalRequest:
    return ApprovalRequest(
        id="a1", session_id="s1", tool_call_id="t1", tool_name=tool, summary="", arguments_json=arguments,
        created_at="", **more,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("said", "until"),
    [
        ("Claude AI usage limit reached|1798239600", "2026-12-25T23:00:00Z"),
        ("You've hit your limit · resets 3pm (America/New_York)", "2026-12-25T20:00:00Z"),
        ("You've hit your weekly limit · resets Dec 28, 5pm (America/Denver)", "2026-12-29T00:00:00Z"),
        ("You've hit your usage limit. Upgrade or try again in 5 days 3 hours 28 minutes.", 5 * 86400 + 3 * 3600 + 28 * 60),
        ("RESOURCE_EXHAUSTED: Your quota will reset after 3h12m9s.", 3 * 3600 + 12 * 60 + 9),
        # Without a time in the words, the one that the agent told about earlier.
        ("You've hit your usage limit.", 7200),
    ],
)
def test_reads_when_a_limit_starts_over(said: str, until: str | int) -> None:
    usage: list[tuple[float, float | None]] = [(1.0, NOW.timestamp() + 7200), (0.4, NOW.timestamp() + 90000)]
    found = limit_of(said, "claude", "Claude Code", usage, NOW)
    if isinstance(until, int):
        until = (NOW + timedelta(seconds=until)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert found is not None and found.until == until


@pytest.mark.parametrize(
    "said", ["Prompt is too long: 210000 tokens > 200000 limit", "API Error: 529 Overloaded", "401 Unauthorized", "", None]
)
def test_other_errors_are_no_used_up_limit(said: str | None) -> None:
    assert limit_of(said, "claude", "Claude Code", [(1.0, NOW.timestamp() + 7200)], NOW) is None


def test_what_it_does() -> None:
    def tool(name: str, arguments: str = "{}") -> ToolCallItem:
        return ToolCallItem(id="t", name=name, arguments_json=arguments)

    plan = step_of_plan(PLAN)
    assert plan == words.step_of_plan(3, 5)
    thinks = "Thinking, 12K tokens so far"
    assert doing("thinking", "Thinking, 12K tokens so far", None, plan) == words.with_step(thinks, plan)
    assert doing("loading_model", "Loading a-model...", None, None) == "Loading a-model"
    assert doing("streaming", "Writing", None, None) == words.WRITES_ANSWER
    command = tool("run_command", '{"command": "cd /x && npm test"}')
    assert doing("running_tool", "", command, None) == words.runs("npm test")
    assert doing("running_tool", "", tool("read_file"), None) == words.reads(None)
    assert doing("running_tool", "Running write_file...", None, None) == words.writes(None)
    assert doing("running_tool", "Running npm test...", None, None) == "Running npm test"
    assert doing("running_tool", "", tool("other", '{"tool": "Notebook"}'), None) == words.uses("Notebook")
    long = doing("running_tool", "", tool("run_command", '{"command": "npm run ' + "very-" * 20 + 'long"}'), plan)
    # What is cut still ends as code, and how far it is stays.
    assert len(long) <= 60 and long.count("`") == 2 and long.endswith(plan)
    assert doing("thinking", None, None, None) == words.WORKS


def test_only_the_question_of_a_question() -> None:
    assert question_of("Which colour?\nRed: Warm\nBlue") == "Which colour?"
    assert question_of("There are two ways.\n\nWhich one do you want?") == "Which one do you want?"
    assert question_of("Tell me the name.") == "Tell me the name"


def test_lines_are_cut_at_a_word() -> None:
    line = line_of("Should the importer keep the rows that have no date, or leave them out of the report?")
    assert line == "Should the importer keep the rows that have no date, or…" and len(line) <= 60
    assert line_of("One\ntwo   three.") == "One two three"


def test_a_clock_has_the_day_when_it_is_not_today() -> None:
    def at(**later: int) -> str | None:
        return clock((NOW + timedelta(**later)).isoformat(), NOW)

    assert at(hours=5) == words.at_a_time("4:00 PM", None)
    assert at(hours=23, minutes=5) == words.at_a_time("10:05 AM", words.TOMORROW)
    assert at(days=3) == words.at_a_time("11:00 AM", "Monday")
    assert at(days=10) == words.at_a_time("11:00 AM", "Jan 4")
    assert clock(None) is None


def test_failure_keeps_reason_after_program_failed_prefix() -> None:
    wrapped = words.program_failed("LM Studio couldn’t finish replying.", "The model crashed")
    assert failure(LastRun(outcome="error", detail=wrapped)) == ("Stopped: The model crashed.", True)
    assert work_of(session("error", wrapped), WorkRecord(), Now()).line == "Stopped: The model crashed"
    multi = words.program_failed("Codex couldn’t finish replying.", "Connection refused. Try again.")
    assert work_of(session("error", multi), WorkRecord(), Now()).line == "Stopped: Connection refused"
    assert failure(LastRun(outcome="error", detail="LM Studio failed. It said: ")) == (
        "Stopped: LM Studio failed.",
        True,
    )
