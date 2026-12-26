"""Faults in what the helper says about Git when the target branch is unknown."""

from __future__ import annotations

import re
from typing import Any

import pytest

from hypergravity_server import words
from hypergravity_server.models import LastRun, SessionSummary, WorkRequest
from hypergravity_server.work import Facts, Landed, Now, WorkRecord, work_of


def _session() -> SessionSummary:
    return SessionSummary(
        id="s1",
        title="Read many rows",
        workspace_path="/work/plums",
        agent_mode="agent",
        model_id="default",
        created_at="2026-12-25T09:00:00.000Z",
        updated_at="2026-12-25T10:00:00.000Z",
        message_count=2,
        last_run=LastRun(outcome="completed", ended_at="2026-12-25T10:00:00.000Z"),
    )


def _record(facts: Facts, **more: Any) -> WorkRecord:
    return WorkRecord(folder="/work/plums", root="/work/plums", touched=["a.py"], seen=False, facts=facts, **more)


def _facts(target: str | None, state: str = "open", **more: Any) -> Facts:
    landed = Landed(
        state=state,
        lines=more.pop("lines", 40),
        missing=more.pop("missing", 0),
        changed=more.pop("changed", 0),
        is_complete=more.pop("is_complete", True),
        is_replaced=more.pop("is_replaced", False),
    )
    defaults = {
        "branch": "hyg/rows",
        "is_own_folder": True,
        "target": target,
        "files": 4,
        "added": 52,
        "removed": 3,
        "open_files": 4,
        "landed": landed,
        "clash": [],
        "takes_requests": True,
    }
    return Facts(**(defaults | more))


def _has_no_branch_name(text: str) -> None:
    assert text and text == text.strip()
    assert "None" not in text
    assert not re.search(r"\bmain\b", text, re.IGNORECASE), text
    assert not re.search(r"\bnone\b", text, re.IGNORECASE), text
    assert "  " not in text


@pytest.mark.parametrize("missing", [None, ""])
def test_named_branch_texts_do_without_a_name_when_unknown(missing: str | None) -> None:
    texts = [
        words.piece_arrived(missing),
        words.piece_changed_later(missing),
        words.has_arrived(missing),
        words.copy_stays(missing),
        words.all_in_main(0, missing),
        words.all_in_main(1, missing),
        words.all_in_main(12, missing),
        words.in_main_and_changed(12, 3, missing),
        words.in_main_and_changed(12, 12, missing),
        words.request_clashes(214, missing),
        words.merged_and_looks(missing),
        words.merged_but_unclear(missing),
        words.lines_lost(3, missing),
        words.main_changed_same_lines(missing, ["src/router.ts"]),
        words.not_landed(missing, words.IN_THE_MIDDLE),
        words.kept_moving(missing),
        words.compares_with(missing),
        words.takes_in(2, missing),
        words.merges_into(missing),
        words.looks_for_every_line(missing),
        words.on_their_way(3, 1, missing),
        words.everything_is_in(missing),
        words.arrived_this_week(2, missing),
        words.changes_on(missing),
        words.commits_on(missing),
        words.merge_into(missing),
        words.push_branch(missing),
        words.takes_in_first(2, missing),
        words.disputed_file("src/router.ts", "deleted_here", missing),
        words.disputed_file("src/router.ts", "deleted_there", missing),
        words.fix_clash_message(missing, [words.disputed_file("src/router.ts", "marks", missing)], ["Limit the rate"]),
    ]
    for text in texts:
        _has_no_branch_name(text)


@pytest.mark.parametrize("own_branch", ["hyg/rows", None])
def test_work_state_does_not_invent_main_when_target_is_unknown(own_branch: str | None) -> None:
    cases = [
        _record(_facts(None, branch=own_branch), not_landed=words.IN_THE_MIDDLE),
        _record(_facts(None, "lost", branch=own_branch, missing=4, open_files=0)),
        _record(_facts(None, "lost", branch=own_branch, missing=4, open_files=0, is_replaced=True)),
        _record(_facts(None, branch=own_branch, clash=["src/router.ts"])),
        _record(_facts(None, branch=own_branch, same_files=["src/router.ts"])),
        _record(_facts(None, "arrived", branch=own_branch, lines=12, open_files=0, remote="origin", unpushed=1)),
        _record(_facts(None, "arrived", branch=own_branch, lines=12, changed=3, open_files=0)),
        _record(_facts(None, "arrived", branch=own_branch, lines=12, open_files=0, is_complete=False)),
        _record(_facts(None, "unclear", branch=own_branch, open_files=0)),
    ]
    for known in cases:
        work = work_of(_session(), known, Now())
        _has_no_branch_name(work.line)
        if own_branch is not None:
            assert own_branch not in work.line
        if work.next is not None:
            _has_no_branch_name(work.next.title)
        for other in work.also:
            _has_no_branch_name(other.title)
            if own_branch is not None:
                assert own_branch not in other.title
        if work.clash is not None:
            for item in work.clash.others:
                if item.is_main:
                    _has_no_branch_name(item.title)


def test_request_clash_does_not_name_its_own_branch_when_target_is_unknown() -> None:
    known = _record(
        _facts(None, branch="hyg/rows", remote="origin", commits=2, open_files=0),
        request=WorkRequest(number=214, url="https://github.com/me/plums/pull/214", waits_for="clash"),
    )
    work = work_of(_session(), known, Now())
    _has_no_branch_name(work.line)
    assert "hyg/rows" not in work.line
    assert work.line == words.request_clashes(214, None)
