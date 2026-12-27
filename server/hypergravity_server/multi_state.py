"""Aggregate proof, facts, and work state for sessions spanning several repositories.

All helpers here are pure functions over `RepoRecord` and `Now` so list endpoints stay fast.
Single-repository sessions never enter this module and keep their exact existing `Work` output.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from . import words
from .models import (
    ClashWith,
    LeftOut,
    OtherStep,
    SessionSummary,
    Work,
    WorkChanges,
    WorkChecks,
    WorkClash,
    WorkLanding,
    WorkMain,
    WorkRepo,
    WorkRequest,
    WorkStep,
)
from .projects import MAX_ROUNDS, ChosenCheck
from .work import (
    _choose_checks_step,
    _fix_checks_step,
    _go_back_step,
    _go_on_step,
    _retry_step,
    _run_checks_step,
    _show_changes_step,
    _show_checks_step,
    _stop_step,
    Checking,
    Facts,
    Now,
    RepoRecord,
    WorkRecord,
    _beside,
    _checks,
    _guard,
    _landing,
    _limit,
    _quiet,
    _requested,
    _waiting_for_limit,
    _with_unseen,
)
from .work_details import LONGEST, doing, failure, folder_name, step_of_plan

# Weakest-wins order for proof across repositories (`lost` is weakest, `in_main` is strongest).
PROOF_RANK: dict[str, int] = {
    "lost": 0,
    "open": 1,
    "not_landed": 1,
    "looking": 2,
    "unclear": 3,
    "in_main": 4,
}

# Weakest-wins order for checks (most urgent or least settled first).
_CHECK_RANK: dict[str, int] = {
    "failed": 0,
    "running": 1,
    "waiting": 2,
    "stopped": 3,
    "old": 4,
    "looking": 5,
    "passed": 6,
    "none": 7,
}

_CLASH_RANK: dict[str, int] = {
    "lines": 0,
    "same_file": 1,
    "looking": 2,
    "none": 3,
}

_REFUSED_PUSH_STATES = frozenset({"refused", "failed"})
_ACTIVE_LANDING_PHASES = frozenset({"preparing", "prepared", "applying", "proving", "pushing"})
_MOST_CLASH_PLACES = 20

LandingPhase = Literal[
    "preparing",
    "prepared",
    "applying",
    "proving",
    "pushing",
    "aborted",
    "rolled_back",
    "partial",
    "landed",
]


@dataclass
class RepoNow:
    """Ephemeral per-repository runtime state passed via `Now.repo_now`."""

    is_looking: bool = False
    unseen: int = 0
    checks: list[ChosenCheck] = field(default_factory=list)
    checking: Checking | None = None
    checks_were_stopped: bool = False
    rounds: int | None = None
    others: list[ClashWith] = field(default_factory=list)


@dataclass
class MultiLandingState:
    """Summary of the latest `multi_landings` row for a multi-repository session."""

    landing_id: str | None = None
    phase: LandingPhase = "aborted"
    interrupted: bool = False
    applied_repos: list[str] = field(default_factory=list)
    reverted_repos: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    clash_repos: list[str] = field(default_factory=list)
    failed_check_repos: list[str] = field(default_factory=list)
    unsafe_repos: list[str] = field(default_factory=list)
    target: str | None = None


def _effective_facts(repo: RepoRecord, rnow: RepoNow) -> Facts | None:
    if repo.facts is None:
        return None
    if rnow.unseen:
        return _with_unseen(repo.facts, rnow.unseen)
    return repo.facts


def _repo_now_for(repo: RepoRecord, now: Now) -> RepoNow:
    if now.repo_now:
        found = now.repo_now.get(repo.id)
        if found is not None:
            return found
        return RepoNow(rounds=now.rounds)
    return RepoNow(
        is_looking=now.is_looking,
        checks=now.checks,
        checking=now.checking,
        checks_were_stopped=now.checks_were_stopped,
        rounds=now.rounds,
    )


def _repo_piece(repo: RepoRecord, facts: Facts) -> str | None:
    if facts.is_own_folder and repo.folder:
        return f"worktree:{repo.folder}"
    if repo.start and facts.tip and repo.start != facts.tip:
        return f"range:{repo.start}..{facts.tip}"
    return f"branch:{facts.branch}" if facts.branch and not facts.is_on_target else None


def _repo_target(repo: RepoRecord) -> str | None:
    if repo.facts is not None and repo.facts.target is not None:
        return repo.facts.target
    return repo.target


def _shared_branch(repos: Sequence[RepoRecord]) -> str | None:
    targets = {_repo_target(repo) for repo in repos if _repo_target(repo)}
    return next(iter(targets)) if len(targets) == 1 else None


def _names_of(ids: Sequence[str], by_id: Mapping[str, RepoRecord]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for repo_id in ids:
        if repo_id in seen:
            continue
        seen.add(repo_id)
        repo = by_id.get(repo_id)
        names.append(repo.name if repo is not None else repo_id)
    return names


def _prefix_path(repo: RepoRecord, path: str) -> str:
    return path if repo.rel_path == "." else f"{repo.rel_path}/{path}"


def _plain_files(repo: RepoRecord, rnow: RepoNow) -> int:
    if repo.facts is not None and repo.facts.files:
        return repo.facts.files + rnow.unseen
    return len(repo.touched) + rnow.unseen


def _is_writable_git(repo: RepoRecord) -> bool:
    return repo.kind != "plain" and not repo.read_only


def _effective_remote(repo: RepoRecord, facts: Facts | None) -> str | None:
    if repo.remote is not None:
        return repo.remote
    return facts.remote if facts is not None else None


def _is_unpushed_on_target(repo: RepoRecord, facts: Facts | None) -> bool:
    if facts is None:
        return False
    return bool(facts.is_on_target and _effective_remote(repo, facts) and facts.unpushed > 0)


def _has_repo_arrived(repo: RepoRecord, facts: Facts | None) -> bool:
    if facts is None:
        return False
    if facts.landed.state not in ("arrived", "unclear") or facts.open_files > 0:
        return False
    return not _is_unpushed_on_target(repo, facts)


def _repo_participates(
    repo: RepoRecord,
    rnow: RepoNow,
    landing: MultiLandingState | None,
) -> bool:
    if not _is_writable_git(repo):
        return False
    if repo.push_state in ("pushed", "refused", "failed", "pending"):
        return True
    if repo.request is not None and repo.request.state != "closed":
        return True
    if landing is not None:
        mentioned = {
            *landing.applied_repos,
            *landing.reverted_repos,
            *landing.errors.keys(),
            *landing.clash_repos,
            *landing.failed_check_repos,
            *landing.unsafe_repos,
        }
        if repo.id in mentioned:
            return True
    facts = _effective_facts(repo, rnow)
    if facts is None:
        return bool(repo.touched)
    if not facts.is_repo:
        return False
    return bool(
        facts.files
        or facts.open_files
        or facts.commits
        or facts.landed.state != "nothing"
        or (repo.touched and rnow.is_looking)
    )


def proof_state_of(
    repo: RepoRecord,
    *,
    is_looking: bool = False,
    not_landed: bool = False,
) -> tuple[str, int]:
    """Return `(proof_state, rank)` for one writable Git repository.

    Weakest-wins ordering: `lost` (0) < `open`/`not_landed` (1) < `looking` (2) <
    `unclear` (3) < `in_main` (4).
    """
    facts = repo.facts
    if facts is None:
        if is_looking and not not_landed:
            return "looking", PROOF_RANK["looking"]
        key = "not_landed" if not_landed else "open"
        return key, PROOF_RANK[key]
    if facts.landed.state == "lost" or facts.landed.missing:
        return "lost", PROOF_RANK["lost"]
    if facts.open_files > 0 or _is_unpushed_on_target(repo, facts):
        return "open", PROOF_RANK["open"]
    if not_landed and facts.landed.state != "arrived":
        return "not_landed", PROOF_RANK["not_landed"]
    if facts.landed.state == "nothing":
        return "open", PROOF_RANK["open"]
    if is_looking or not facts.landed.is_complete:
        return "looking", PROOF_RANK["looking"]
    if facts.landed.state == "unclear":
        return "unclear", PROOF_RANK["unclear"]
    if facts.landed.state == "arrived":
        return "in_main", PROOF_RANK["in_main"]
    return "open", PROOF_RANK["open"]


def _main_state_from_proof(state: str) -> Literal["open", "in_main", "lost", "unclear", "looking"]:
    if state == "not_landed":
        return "open"
    if state in ("open", "in_main", "lost", "unclear", "looking"):
        return state  # type: ignore[return-value]
    return "open"


def _repo_main(repo: RepoRecord, rnow: RepoNow, *, not_landed: bool = False) -> WorkMain:
    facts = _effective_facts(repo, rnow)
    proof_state, _ = proof_state_of(
        repo.model_copy(update={"facts": facts}) if facts is not repo.facts else repo,
        is_looking=rnow.is_looking,
        not_landed=not_landed,
    )
    main_state = _main_state_from_proof(proof_state)
    if facts is None:
        return WorkMain(state=main_state, branch=repo.target)
    return WorkMain(
        state=main_state,
        branch=facts.target or repo.target,
        ahead=facts.ahead,
        behind=facts.behind,
        lines=facts.landed.lines,
        missing=facts.landed.missing,
        changed=facts.landed.changed,
        at=facts.landed.at,
        piece=_repo_piece(repo, facts),
    )


def _repo_checks(repo: RepoRecord, rnow: RepoNow, default_rounds: int) -> WorkChecks:
    facts = _effective_facts(repo, rnow)
    rounds = rnow.rounds if rnow.rounds is not None else default_rounds
    check_now = Now(
        is_looking=rnow.is_looking,
        checks=rnow.checks,
        checking=rnow.checking,
        checks_were_stopped=rnow.checks_were_stopped,
        rounds=rounds,
    )
    if facts is None:
        if rnow.checking is not None:
            return WorkChecks(
                state="waiting" if rnow.checking.is_waiting else "running",
                name=(rnow.checking.open_ones or rnow.checking.checks)[0].name,
                at=rnow.checking.at or None,
                fix_rounds=rounds,
            )
        if rnow.is_looking:
            return WorkChecks(state="looking", fix_rounds=rounds)
        if rnow.checks:
            return WorkChecks(state="stopped" if rnow.checks_were_stopped else "old", fix_rounds=rounds)
        return WorkChecks(state="none", fix_rounds=rounds)
    result = _checks(facts, check_now, record=None)
    if repo.guard_tree and repo.guard_tree == facts.tree:
        result.guard_blocked = sum(f.clear for f in repo.guard_findings)
        result.guard_warned = len(repo.guard_findings) - result.guard_blocked
        if result.guard_blocked:
            result.state = "failed"
    return result


def _repo_clash(repo: RepoRecord, rnow: RepoNow) -> WorkClash:
    facts = _effective_facts(repo, rnow)
    others = list(rnow.others)
    if facts is not None and (facts.clash or facts.same_files):
        others.insert(
            0,
            ClashWith(
                title=facts.target or repo.target or words.TARGET_BRANCH,
                files=facts.clash or facts.same_files,
                kind="lines" if facts.clash else "same_file",
                is_main=True,
            ),
        )
    kinds = {other.kind for other in others}
    if "lines" in kinds:
        state: Literal["none", "lines", "same_file", "looking"] = "lines"
    elif kinds:
        state = "same_file"
    elif rnow.is_looking:
        state = "looking"
    else:
        state = "none"
    return WorkClash(state=state, others=others)


def aggregate_proof(
    repos: Sequence[RepoRecord],
    *,
    repo_now: Mapping[str, RepoNow] | None = None,
    is_looking: bool = False,
    not_landed_ids: Sequence[str] = (),
) -> tuple[WorkMain | None, RepoRecord | None]:
    """Compute weakest-wins aggregate `WorkMain` across writable Git repositories."""
    not_landed = set(not_landed_ids)
    candidates: list[tuple[int, int, RepoRecord, str, WorkMain]] = []
    for index, repo in enumerate(repos):
        if not _is_writable_git(repo):
            continue
        rnow = repo_now.get(repo.id, RepoNow()) if repo_now is not None else RepoNow(is_looking=is_looking)
        facts = _effective_facts(repo, rnow)
        effective = repo.model_copy(update={"facts": facts}) if facts is not repo.facts else repo
        state, rank = proof_state_of(
            effective,
            is_looking=rnow.is_looking,
            not_landed=repo.id in not_landed,
        )
        candidates.append((rank, index, repo, state, _repo_main(repo, rnow, not_landed=repo.id in not_landed)))
    if not candidates:
        return None, None
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, _, weakest_repo, weakest_state, _ = candidates[0]
    mains = [item[4] for item in candidates]
    branch = _shared_branch([item[2] for item in candidates])
    at_values = [item.at for item in mains if item.at]
    aggregate = WorkMain(
        state=_main_state_from_proof(weakest_state),
        branch=branch,
        ahead=sum(item.ahead for item in mains),
        behind=sum(item.behind for item in mains),
        lines=sum(item.lines for item in mains),
        missing=sum(item.missing for item in mains),
        changed=sum(item.changed for item in mains),
        at=max(at_values) if at_values else None,
        piece=None,
    )
    return aggregate, weakest_repo


def aggregate_changes(
    repos: Sequence[RepoRecord],
    *,
    repo_now: Mapping[str, RepoNow] | None = None,
) -> WorkChanges | None:
    """Combine changed file counts across Git and plain repositories without adding Git stats to plain rows."""
    total_files = 0
    total_open = 0
    total_commits = 0
    added_values: list[int] = []
    removed_values: list[int] = []
    left_out_files = 0
    left_out_places: list[str] = []
    has_any = False

    for repo in repos:
        if repo.read_only:
            continue
        rnow = repo_now.get(repo.id, RepoNow()) if repo_now is not None else RepoNow()
        if repo.kind == "plain":
            files = _plain_files(repo, rnow)
            if files > 0:
                has_any = True
                total_files += files
            continue
        facts = _effective_facts(repo, rnow)
        if facts is None:
            touched = len(repo.touched) + rnow.unseen
            if touched > 0:
                has_any = True
                total_files += touched
                total_open += touched
            continue
        if not facts.is_repo:
            if facts.files > 0:
                has_any = True
                total_files += facts.files
            continue
        if facts.files or facts.open_files or facts.commits:
            has_any = True
            total_files += facts.files
            total_open += facts.open_files
            total_commits += facts.commits
            added_values.append(facts.added)
            removed_values.append(facts.removed)
            if facts.left_out is not None:
                left_out_files += facts.left_out.files
                for place in facts.left_out.places:
                    prefixed = _prefix_path(repo, place)
                    if prefixed not in left_out_places and len(left_out_places) < _MOST_CLASH_PLACES:
                        left_out_places.append(prefixed)

    if not has_any:
        return None
    left_out = LeftOut(files=left_out_files, places=left_out_places) if left_out_files else None
    return WorkChanges(
        files=total_files,
        added=sum(added_values) if added_values else None,
        removed=sum(removed_values) if removed_values else None,
        open_files=total_open,
        commits=total_commits,
        left_out=left_out,
    )


def aggregate_checks(
    repos: Sequence[RepoRecord],
    *,
    repo_now: Mapping[str, RepoNow] | None = None,
    default_checks: Sequence[ChosenCheck] = (),
    default_checking: Checking | None = None,
    default_stopped: bool = False,
    default_is_looking: bool = False,
    default_rounds: int = MAX_ROUNDS,
) -> tuple[WorkChecks | None, RepoRecord | None]:
    """Compute weakest-wins aggregate `WorkChecks` across writable Git repositories."""
    entries: list[tuple[int, int, RepoRecord, WorkChecks]] = []
    for index, repo in enumerate(repos):
        if not _is_writable_git(repo):
            continue
        if repo_now is not None:
            rnow = repo_now.get(repo.id, RepoNow(rounds=default_rounds))
        else:
            rnow = RepoNow(
                is_looking=default_is_looking,
                checks=list(default_checks),
                checking=default_checking,
                checks_were_stopped=default_stopped,
                rounds=default_rounds,
            )
        checked = _repo_checks(repo, rnow, default_rounds)
        entries.append((_CHECK_RANK.get(checked.state, 7), index, repo, checked))
    if not entries:
        return None, None
    entries.sort(key=lambda item: (item[0], item[1]))
    _, _, weakest_repo, weakest = entries[0]
    all_checks = [item[3] for item in entries]
    seconds = [item.seconds for item in all_checks if item.seconds is not None]
    at_values = [item.at for item in all_checks if item.at]
    wheres = [item.where for item in all_checks if item.where is not None]
    where: Literal["copy", "folder"] | None = (
        None if not wheres else "folder" if any(item == "folder" for item in wheres) else "copy"
    )
    aggregate = WorkChecks(
        state=weakest.state,
        name=weakest.name,
        passed=sum(item.passed for item in all_checks),
        failed=sum(item.failed for item in all_checks),
        seconds=round(sum(seconds), 1) if seconds else None,
        at=max(at_values) if at_values else None,
        first_failure=next((item.first_failure for item in all_checks if item.first_failure), None),
        where=where,
        guard_blocked=sum(item.guard_blocked for item in all_checks),
        guard_warned=sum(item.guard_warned for item in all_checks),
        fix_round=max(item.fix_round for item in all_checks),
        fix_rounds=max(item.fix_rounds for item in all_checks),
    )
    return aggregate, weakest_repo if weakest.state != "none" else None


def aggregate_clash(
    repos: Sequence[RepoRecord],
    *,
    repo_now: Mapping[str, RepoNow] | None = None,
    default_is_looking: bool = False,
) -> tuple[WorkClash | None, RepoRecord | None]:
    """Compute weakest-wins aggregate `WorkClash` across writable Git repositories."""
    entries: list[tuple[int, int, RepoRecord, WorkClash]] = []
    merged: dict[tuple[str | None, str, str, bool], list[str]] = {}
    for index, repo in enumerate(repos):
        if not _is_writable_git(repo):
            continue
        rnow = repo_now.get(repo.id, RepoNow()) if repo_now is not None else RepoNow(is_looking=default_is_looking)
        clash = _repo_clash(repo, rnow)
        entries.append((_CLASH_RANK.get(clash.state, 3), index, repo, clash))
        for other in clash.others:
            key = (other.id, other.title, other.kind, other.is_main)
            bucket = merged.setdefault(key, [])
            for path in other.files:
                prefixed = _prefix_path(repo, path)
                if prefixed not in bucket and len(bucket) < _MOST_CLASH_PLACES:
                    bucket.append(prefixed)
    if not entries:
        return None, None
    entries.sort(key=lambda item: (item[0], item[1]))
    _, _, weakest_repo, weakest = entries[0]
    ordered = sorted(
        merged.items(),
        key=lambda item: (0 if item[0][2] == "lines" else 1, 0 if item[0][3] else 1),
    )
    others = [
        ClashWith(id=key[0], title=key[1], files=files, kind=key[2], is_main=key[3])  # type: ignore[arg-type]
        for key, files in ordered
    ]
    return WorkClash(state=weakest.state, others=others), weakest_repo if weakest.state != "none" else None


def _request_rank(request: WorkRequest) -> tuple[int, int]:
    if request.state == "merged":
        return 7, 0
    if request.waits_for == "clash":
        return 0, -request.failed
    if request.waits_for == "changes":
        return 1, -request.failed
    if request.failed > 0:
        return 2, -request.failed
    if request.waits_for == "draft":
        return 3, 0
    if request.waits_for == "checks":
        return 4, 0
    if request.waits_for == "review":
        return 5, 0
    return 6, 0


def weakest_request(repos: Sequence[RepoRecord]) -> tuple[RepoRecord, WorkRequest] | None:
    """Return the `(repo, request)` pair needing attention first across non-closed PRs."""
    candidates: list[tuple[tuple[int, int], int, RepoRecord, WorkRequest]] = []
    for index, repo in enumerate(repos):
        if not _is_writable_git(repo):
            continue
        req = repo.request
        if req is None or req.state == "closed":
            continue
        candidates.append((_request_rank(req), index, repo, req))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, _, repo, req = candidates[0]
    return repo, req


def aggregate_request(repos: Sequence[RepoRecord]) -> WorkRequest | None:
    """Return the weakest non-closed `WorkRequest` across writable Git repositories."""
    found = weakest_request(repos)
    return found[1] if found is not None else None


def build_work_repos(
    record: WorkRecord,
    now: Now,
    *,
    scrub: Callable[[str], str] | None = None,
    not_landed_ids: Sequence[str] = (),
) -> list[WorkRepo]:
    """Build per-repository `WorkRepo` entries for a multi-repository session."""
    not_landed_set = set(not_landed_ids)
    items: list[WorkRepo] = []
    for repo in record.repos:
        rnow = _repo_now_for(repo, now)
        if repo.read_only:
            items.append(
                WorkRepo(
                    id=repo.id,
                    name=repo.name,
                    rel_path=repo.rel_path,
                    kind=repo.kind,
                    read_only=True,
                    remote=repo.remote,
                    parent_repo_id=repo.parent_repo_id,
                )
            )
            continue
        if repo.kind == "plain":
            files = _plain_files(repo, rnow)
            items.append(
                WorkRepo(
                    id=repo.id,
                    name=repo.name,
                    rel_path=repo.rel_path,
                    kind="plain",
                    read_only=False,
                    remote=None,
                    changes=WorkChanges(files=files) if files > 0 else None,
                    parent_repo_id=None,
                )
            )
            continue
        remote = repo.remote if repo.remote is not None else (repo.facts.remote if repo.facts else None)
        push_error = scrub(repo.push_error) if scrub is not None and repo.push_error else repo.push_error
        if not now.has_engine:
            touched = len(repo.touched) + rnow.unseen
            items.append(
                WorkRepo(
                    id=repo.id,
                    name=repo.name,
                    rel_path=repo.rel_path,
                    kind=repo.kind,
                    read_only=False,
                    remote=remote,
                    changes=WorkChanges(files=touched, open_files=touched) if touched > 0 else None,
                    push_state=repo.push_state,
                    push_error=push_error,
                    parent_repo_id=repo.parent_repo_id,
                )
            )
            continue
        facts = _effective_facts(repo, rnow)
        if facts is None or (repo.touched and not facts.files and rnow.is_looking):
            touched = len(repo.touched) + rnow.unseen
            if not touched and repo.request is None and repo.push_state is None:
                items.append(
                    WorkRepo(
                        id=repo.id,
                        name=repo.name,
                        rel_path=repo.rel_path,
                        kind=repo.kind,
                        read_only=False,
                        remote=remote,
                        push_state=repo.push_state,
                        push_error=push_error,
                        parent_repo_id=repo.parent_repo_id,
                    )
                )
                continue
            items.append(
                WorkRepo(
                    id=repo.id,
                    name=repo.name,
                    rel_path=repo.rel_path,
                    kind=repo.kind,
                    read_only=False,
                    remote=remote,
                    changes=WorkChanges(files=touched, open_files=touched) if touched > 0 else None,
                    checks=WorkChecks(state="looking", fix_rounds=rnow.rounds or now.rounds),
                    clash=WorkClash(state="looking"),
                    main=WorkMain(
                        state="open" if repo.id in not_landed_set else "looking",
                        branch=repo.target,
                    ),
                    request=repo.request,
                    push_state=repo.push_state,
                    push_error=push_error,
                    parent_repo_id=repo.parent_repo_id,
                )
            )
            continue
        if not facts.is_repo:
            items.append(
                WorkRepo(
                    id=repo.id,
                    name=repo.name,
                    rel_path=repo.rel_path,
                    kind="plain",
                    read_only=False,
                    remote=None,
                    changes=WorkChanges(files=facts.files) if facts.files > 0 else None,
                    parent_repo_id=None,
                )
            )
            continue
        has_activity = bool(
            facts.files
            or facts.open_files
            or facts.commits
            or facts.landed.state != "nothing"
            or repo.request is not None
            or repo.push_state is not None
        )
        if not has_activity:
            items.append(
                WorkRepo(
                    id=repo.id,
                    name=repo.name,
                    rel_path=repo.rel_path,
                    kind=repo.kind,
                    read_only=False,
                    remote=remote,
                    parent_repo_id=repo.parent_repo_id,
                )
            )
            continue
        items.append(
            WorkRepo(
                id=repo.id,
                name=repo.name,
                rel_path=repo.rel_path,
                kind=repo.kind,
                read_only=False,
                remote=remote,
                changes=WorkChanges(
                    files=facts.files,
                    added=facts.added,
                    removed=facts.removed,
                    open_files=facts.open_files,
                    commits=facts.commits,
                    left_out=facts.left_out,
                ),
                checks=_repo_checks(repo, rnow, now.rounds),
                clash=_repo_clash(repo, rnow),
                main=_repo_main(repo, rnow, not_landed=repo.id in not_landed_set),
                request=repo.request,
                push_state=repo.push_state,
                push_error=push_error,
                parent_repo_id=repo.parent_repo_id,
            )
        )
    return items


def _checking_work(
    git_repos: Sequence[RepoRecord],
    now: Now,
    given: dict[str, Any],
) -> Work | None:
    running_repo: RepoRecord | None = None
    waiting_repo: RepoRecord | None = None
    for repo in git_repos:
        rnow = _repo_now_for(repo, now)
        if rnow.checking is None:
            continue
        if rnow.checking.is_waiting:
            if waiting_repo is None:
                waiting_repo = repo
        elif running_repo is None:
            running_repo = repo
    if running_repo is not None:
        return Work(
            state="working",
            why="checking",
            line=words.multi_running_checks(running_repo.name),
            next=_stop_step(),
            **given,
        )
    if waiting_repo is not None:
        return Work(
            state="working",
            why="waiting",
            line=words.WAITS_FOR_CHECKS,
            next=_stop_step(),
            **given,
        )
    return None


def _clash_work(
    clashing_names: list[str],
    waiting_names: list[str],
    given: dict[str, Any],
    *,
    repo_count: int | None = None,
) -> Work:
    total = repo_count if repo_count is not None else len(clashing_names) + len(waiting_names)
    return Work(
        state="needs_you",
        why="clash",
        line=words.multi_clash(clashing_names, waiting_names),
        next=WorkStep(
            do="fix_clash",
            title=words.FIX_CLASH,
            note=words.multi_clash_note(clashing_names, repo_count=total),
        ),
        also=[OtherStep(do="show_clash", title=words.SHOW_CLASH)],
        **given,
    )


def _landing_outcome(
    record: WorkRecord,
    git_repos: Sequence[RepoRecord],
    by_id: Mapping[str, RepoRecord],
    branch: str | None,
    agg_main: WorkMain | None,
    now: Now,
    given: dict[str, Any],
) -> Work | None:
    landing = now.multi_landing
    is_pushing = landing is not None and landing.phase == "pushing"
    if (agg_main is not None and agg_main.state == "in_main" and not is_pushing
            and (not landing or landing.phase != "partial")):
        if not any(repo.push_state in _REFUSED_PUSH_STATES for repo in git_repos):
            return None
        landing = None
    if landing is not None:
        target = branch or landing.target
        if landing.phase == "pushing":
            refused_now = [repo for repo in git_repos if repo.push_state in _REFUSED_PUSH_STATES]
            if not landing.interrupted and refused_now:
                pass
            else:
                pushed = [repo for repo in git_repos if repo.push_state == "pushed"]
                remaining = [repo for repo in git_repos if repo.push_state != "pushed"]
                if not remaining:
                    return None
                pushed_names = [repo.name for repo in pushed]
                remaining_names = [repo.name for repo in remaining]
                note = words.multi_push_refused_note(pushed_names) if pushed_names else None
                retry_title = (
                    words.retry_repo(remaining[0].name) if len(remaining) == 1 else words.PUSH_ALL
                )
                also = (
                    [OtherStep(do="pull_request", title=words.PULL_REQUEST)]
                    if len(remaining) == 1
                    and remaining[0].facts is not None
                    and remaining[0].facts.takes_requests
                    else []
                )
                return Work(
                    state="needs_you",
                    why="not_landed",
                    line=words.multi_push_interrupted(pushed_names, remaining_names),
                    next=WorkStep(do="push_all", title=retry_title, note=note),
                    also=also,
                    **given,
                )
        elif landing.phase in _ACTIVE_LANDING_PHASES:
            merged_ids = list(landing.applied_repos) or [
                repo.id
                for repo in git_repos
                if repo.facts is not None and repo.facts.landed.state in ("arrived", "unclear", "lost")
            ]
            if not merged_ids:
                return Work(
                    state="needs_you",
                    why="not_landed",
                    line=words.MULTI_INTERRUPTED_LINE,
                    next=WorkStep(do="land", title=words.TRY_AGAIN),
                    **given,
                )
            unmerged_ids = [repo.id for repo in git_repos if repo.id not in set(merged_ids)]
            return _partial_work(
                merged_ids, unmerged_ids, landing, by_id, target, interrupted=True, given=given
            )
        elif landing.phase == "aborted":
            if landing.interrupted:
                return Work(
                    state="needs_you",
                    why="not_landed",
                    line=words.MULTI_INTERRUPTED_LINE,
                    next=WorkStep(do="land", title=words.TRY_AGAIN),
                    **given,
                )
            if landing.clash_repos:
                clash_set = set(landing.clash_repos)
                waiting_ids = [repo.id for repo in git_repos if repo.id not in clash_set]
                return _clash_work(
                    _names_of(landing.clash_repos, by_id),
                    _names_of(waiting_ids, by_id),
                    given,
                    repo_count=len(git_repos),
                )
            if landing.failed_check_repos:
                return Work(
                    state="needs_you",
                    why="checks_failed",
                    line=words.multi_checks_failed(_names_of(landing.failed_check_repos, by_id)),
                    next=_fix_checks_step(),
                    also=[_show_checks_step()],
                    **given,
                )
            if landing.errors:
                first_id, first_reason = next(iter(landing.errors.items()))
                failed_repo = by_id.get(first_id)
                first_name = failed_repo.name if failed_repo is not None else first_id
                return Work(
                    state="needs_you",
                    why="not_landed",
                    line=words.multi_not_landed(target, first_name, first_reason),
                    next=WorkStep(do="land", title=words.TRY_AGAIN),
                    **given,
                )
        elif landing.phase == "rolled_back":
            reverted_set = set(landing.reverted_repos)
            failed_ids = list(landing.errors.keys()) or [
                repo.id for repo in git_repos if repo.id not in reverted_set
            ]
            return Work(
                state="needs_you",
                why="not_landed",
                line=words.multi_rolled_back(
                    target,
                    _names_of(failed_ids, by_id),
                    _names_of(landing.reverted_repos, by_id),
                ),
                next=WorkStep(do="land", title=words.TRY_AGAIN),
                **given,
            )
        elif landing.phase == "partial":
            merged_ids = list(landing.applied_repos) or [
                repo.id
                for repo in git_repos
                if repo.facts is not None and repo.facts.landed.state in ("arrived", "unclear", "lost")
            ]
            merged_set = set(merged_ids)
            unmerged_ids = [repo.id for repo in git_repos if repo.id not in merged_set]
            return _partial_work(
                merged_ids,
                unmerged_ids,
                landing,
                by_id,
                target,
                interrupted=landing.interrupted,
                given=given,
            )

    refused = [repo for repo in git_repos if repo.push_state in _REFUSED_PUSH_STATES]
    if refused:
        pushed = [repo for repo in git_repos if repo.push_state == "pushed"]
        pushed_names = [repo.name for repo in pushed]
        refused_names = [repo.name for repo in refused]
        first_refused = refused[0]
        note = words.multi_push_refused_note(pushed_names) if pushed_names else None
        also = (
            [OtherStep(do="pull_request", title=words.PULL_REQUEST)]
            if first_refused.facts is not None and first_refused.facts.takes_requests
            else []
        )
        return Work(
            state="needs_you",
            why="not_landed",
            line=words.multi_push_refused(pushed_names, refused_names),
            next=WorkStep(do="push_all", title=words.retry_repo(first_refused.name), note=note),
            also=also,
            **given,
        )

    if record.landing_pending:
        merged_ids = [
            repo.id
            for repo in git_repos
            if repo.facts is not None and repo.facts.landed.state in ("arrived", "unclear", "lost")
        ]
        if merged_ids:
            merged_set = set(merged_ids)
            unmerged_ids = [repo.id for repo in git_repos if repo.id not in merged_set]
            has_revertible = any(
                by_id[repo_id].push_state != "pushed" for repo_id in merged_ids if repo_id in by_id
            )
            return Work(
                state="needs_you",
                why="not_landed",
                line=words.multi_interrupted_partial(
                    _names_of(merged_ids, by_id),
                    _names_of(unmerged_ids, by_id),
                ),
                next=WorkStep(do="land", title=words.RETRY_REMAINING, note=words.MULTI_PARTIAL_NOTE),
                also=[OtherStep(do="undo_merge", title=words.REVERT_MERGED)] if has_revertible else [],
                **given,
            )
        return Work(
            state="needs_you",
            why="not_landed",
            line=words.MULTI_INTERRUPTED_LINE,
            next=WorkStep(do="land", title=words.TRY_AGAIN),
            **given,
        )

    if record.not_landed is not None and not any(
        repo.facts is not None and repo.facts.clash for repo in git_repos
    ):
        also = (
            [OtherStep(do="pull_request", title=words.OPEN_PULL_REQUESTS)]
            if any(repo.facts is not None and repo.facts.takes_requests for repo in git_repos)
            else []
        )
        return Work(
            state="needs_you",
            why="not_landed",
            line=words.not_landed(branch, record.not_landed),
            next=WorkStep(do="land", title=words.TRY_AGAIN),
            also=also,
            **given,
        )
    return None


def _partial_work(
    merged_ids: list[str],
    unmerged_ids: list[str],
    landing: MultiLandingState,
    by_id: Mapping[str, RepoRecord],
    branch: str | None,
    *,
    interrupted: bool,
    given: dict[str, Any],
) -> Work:
    merged_names = _names_of(merged_ids, by_id)
    unmerged_names = _names_of(unmerged_ids, by_id)
    line = (
        words.multi_interrupted_partial(merged_names, unmerged_names)
        if interrupted
        else words.multi_partial(merged_names, unmerged_names)
    )
    if landing.unsafe_repos:
        note = words.multi_unsafe_note(_names_of(landing.unsafe_repos, by_id), branch)
    else:
        note = words.MULTI_PARTIAL_NOTE
    unsafe_set = set(landing.unsafe_repos)
    has_revertible = any(
        repo_id not in unsafe_set
        and (by_id.get(repo_id) is None or by_id[repo_id].push_state != "pushed")
        for repo_id in merged_ids
    )
    also = [OtherStep(do="undo_merge", title=words.REVERT_MERGED)] if has_revertible else []
    return Work(
        state="needs_you",
        why="not_landed",
        line=line,
        next=WorkStep(do="land", title=words.RETRY_REMAINING, note=note),
        also=also,
        **given,
    )


def multi_work_of(
    session: SessionSummary,
    record: WorkRecord,
    now: Now,
    *,
    scrub: Callable[[str], str] | None = None,
) -> Work:
    """Compute the aggregate `Work` for a session spanning two or more repositories."""
    by_id = {repo.id: repo for repo in record.repos}
    repo_now_map = {repo.id: _repo_now_for(repo, now) for repo in record.repos}
    git_repos = [
        repo for repo in record.repos if _repo_participates(repo, repo_now_map[repo.id], now.multi_landing)
    ]
    plain_changed = [
        (repo, _plain_files(repo, repo_now_map[repo.id]))
        for repo in record.repos
        if repo.kind == "plain" and not repo.read_only and _plain_files(repo, repo_now_map[repo.id]) > 0
    ]

    agg_changes = aggregate_changes(record.repos, repo_now=repo_now_map)
    not_landed_ids: list[str] = []
    if now.multi_landing is not None:
        landing = now.multi_landing
        if landing.phase in ("partial", "rolled_back") or landing.phase in _ACTIVE_LANDING_PHASES:
            applied_set = set(landing.applied_repos)
            for repo in git_repos:
                if repo.id in landing.errors or repo.id not in applied_set:
                    not_landed_ids.append(repo.id)
            for repo_id in landing.errors:
                if repo_id not in not_landed_ids:
                    not_landed_ids.append(repo_id)
        elif landing.phase == "aborted" and landing.errors:
            not_landed_ids = list(landing.errors.keys())
    work_repos = build_work_repos(record, now, scrub=scrub, not_landed_ids=not_landed_ids)
    agg_checks: WorkChecks | None = None
    agg_clash: WorkClash | None = None
    agg_main: WorkMain | None = None
    weakest_main_repo: RepoRecord | None = None
    agg_request: WorkRequest | None = None
    weakest_req_pair: tuple[RepoRecord, WorkRequest] | None = None

    if now.has_engine and git_repos:
        agg_checks, _ = aggregate_checks(
            git_repos,
            repo_now=repo_now_map,
            default_rounds=now.rounds,
        )
        agg_clash, _ = aggregate_clash(git_repos, repo_now=repo_now_map)
        agg_main, weakest_main_repo = aggregate_proof(
            git_repos,
            repo_now=repo_now_map,
            not_landed_ids=not_landed_ids,
        )
        weakest_req_pair = weakest_request(git_repos)
        agg_request = weakest_req_pair[1] if weakest_req_pair is not None else None

    given: dict[str, Any] = {"repos": work_repos}
    if agg_changes is not None:
        given["changes"] = agg_changes
    if agg_checks is not None:
        given["checks"] = agg_checks
    if agg_clash is not None:
        given["clash"] = agg_clash
    if agg_main is not None:
        given["main"] = agg_main
    if agg_request is not None:
        given["request"] = agg_request

    if now.asks is not None:
        if now.asks.kind in ("question", "secret"):
            return Work(
                state="needs_you",
                why=now.asks.kind,
                line=now.asks_line,
                asks=now.asks,
                next=WorkStep(do="answer", title=words.ANSWER),
                **given,
            )
        also = [OtherStep(do="refuse", title=words.REFUSE)]
        if now.may_always and not record.tainted_by:
            also.append(OtherStep(do="always_allow", title=words.ALWAYS_ALLOW))
        asks = now.asks if now.same_count is None else now.asks.model_copy(update={"same_count": now.same_count})
        return Work(
            state="needs_you",
            why="approval",
            line=now.asks_line,
            asks=asks,
            next=WorkStep(do="allow", title=words.ALLOW),
            also=also,
            **given,
        )
    if now.landing is not None:
        return _landing(now.landing, now, given)
    if session.is_active:
        plan = step_of_plan(session.plan_steps)
        return Work(
            state="working",
            why="writing",
            line=doing(session.active_state, now.detail, now.step, plan, scrub=scrub),
            next=_stop_step(),
            **given,
        )
    if checking_work := _checking_work(git_repos, now, given):
        return checking_work
    edited = agg_changes and (agg_changes.files or agg_changes.commits)
    if session.last_run is None and session.message_count and not now.multi_landing and not edited:
        return Work(state="done", why="answered", line=words.ANSWERED, repos=work_repos)
    if session.last_run is None and not now.multi_landing and not edited:
        return Work(state="done", why="new", line=words.NOTHING_ASKED, repos=work_repos)

    outcome = session.last_run.outcome if session.last_run else "completed"
    branch = agg_main.branch if agg_main is not None else _shared_branch(git_repos)

    if record.limit is not None and record.limit.goes_on:
        return _waiting_for_limit(record.limit, given)

    if agg_main is not None and agg_main.state == "lost" and weakest_main_repo is not None:
        lost_facts = _effective_facts(weakest_main_repo, repo_now_map[weakest_main_repo.id])
        missing = lost_facts.landed.missing if lost_facts is not None else agg_main.missing
        lost_branch = (lost_facts.target if lost_facts is not None else None) or branch
        step = WorkStep(do="show_lost", title=words.SHOW_LOST)
        also: list[OtherStep] = []
        if lost_facts is not None and lost_facts.landed.is_replaced:
            step, also = WorkStep(do="land", title=words.merge_into(lost_branch)), [_beside(step)]
        return Work(
            state="needs_you",
            why="lost",
            line=words.multi_lines_lost(missing, lost_branch, weakest_main_repo.name),
            next=step,
            also=also,
            **given,
        )

    if landed_work := _landing_outcome(record, git_repos, by_id, branch, agg_main, now, given):
        return landed_work

    if record.limit is not None:
        return _limit(record.limit, now, given)
    if record.guard is not None:
        return _guard(record.guard, record, given)

    if now.has_engine and git_repos and (agg_main is None or agg_main.state != "in_main"):
        unarrived = [
            repo
            for repo in git_repos
            if not _has_repo_arrived(repo, _effective_facts(repo, repo_now_map[repo.id]))
        ]
        clashing = [
            repo.name
            for repo in unarrived
            if (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None and facts.clash
        ]
        if clashing:
            clash_set = set(clashing)
            waiting = [repo.name for repo in unarrived if repo.name not in clash_set]
            return _clash_work(clashing, waiting, given, repo_count=len(unarrived))
        failed_names = [
            repo.name
            for repo in unarrived
            if _repo_checks(repo, repo_now_map[repo.id], now.rounds).state == "failed"
        ]
        if failed_names:
            return Work(
                state="needs_you",
                why="checks_failed",
                line=words.multi_checks_failed(failed_names),
                next=_fix_checks_step(),
                also=[_show_checks_step()],
                **given,
            )

    if session.last_run and outcome in ("error", "cut_off", "turn_limit", "interrupted", "empty"):
        line, is_retry = failure(session.last_run)
        step = _retry_step() if is_retry else _go_on_step()
        return Work(state="needs_you", why="failed", line=line, next=step, **given)

    if outcome == "stopped":
        if record.run_files:
            line = words.you_stopped_it(record.run_files, step_of_plan(session.plan_steps))
            also = [_go_back_step()] if record.can_go_back else []
            return Work(state="needs_you", why="stopped", line=line, next=_go_on_step(), also=also, **given)
        if own := _own_multi_work(
            session, record, git_repos, plain_changed, repo_now_map, agg_checks, agg_main,
            weakest_main_repo, weakest_req_pair, branch, now, given,
        ):
            return own
        return Work(
            state="done",
            why="stopped",
            line=words.YOU_STOPPED_IT_EARLY,
            next=_quiet(_go_on_step()),
            **given,
        )

    if own := _own_multi_work(
        session, record, git_repos, plain_changed, repo_now_map, agg_checks, agg_main,
        weakest_main_repo, weakest_req_pair, branch, now, given,
    ):
        return own

    if record.seen:
        return Work(state="done", why="answered", line=words.ANSWERED, repos=work_repos)
    return Work(state="ready", why="answered", line=words.ANSWERED_UNREAD, repos=work_repos)


def _own_multi_work(
    session: SessionSummary,
    record: WorkRecord,
    git_repos: Sequence[RepoRecord],
    plain_changed: Sequence[tuple[RepoRecord, int]],
    repo_now_map: Mapping[str, RepoNow],
    agg_checks: WorkChecks | None,
    agg_main: WorkMain | None,
    weakest_main_repo: RepoRecord | None,
    weakest_req_pair: tuple[RepoRecord, WorkRequest] | None,
    branch: str | None,
    now: Now,
    given: dict[str, Any],
) -> Work | None:
    if not git_repos or not now.has_engine:
        if plain_changed:
            total = sum(files for _, files in plain_changed)
            label = plain_changed[0][0].name if len(plain_changed) == 1 else folder_name(session)
            return Work(
                state="done" if record.seen else "ready",
                why="changed",
                line=words.changed_in_folder(total, label),
                next=_quiet(_show_changes_step()) if record.seen else _show_changes_step(),
                also=[_go_back_step()] if record.can_go_back else [],
                **given,
            )
        if not now.has_engine and (agg_changes := given.get("changes")) is not None:
            return Work(
                state="done" if record.seen else "ready",
                why="changed",
                line=words.changed_in_folder(agg_changes.files, folder_name(session)),
                next=_quiet(_show_changes_step()) if record.seen else _show_changes_step(),
                also=[_go_back_step()] if record.can_go_back else [],
                **given,
            )
        return None

    assert agg_main is not None
    assert agg_checks is not None

    all_merged_looking = agg_main.state == "looking" and all(
        _has_repo_arrived(repo, _effective_facts(repo, repo_now_map[repo.id]))
        for repo in git_repos
    )
    if all_merged_looking:
        line = words.merged_and_looks(branch)
        landing = now.multi_landing
        if landing and landing.phase == "landed" and any(repo_now_map[r.id].is_looking for r in git_repos):
            return _landing(WorkLanding(step="prove", line=line, landing_id=landing.landing_id), now, given)
        return Work(state="done", why="in_main", line=line, **given)

    if agg_main.state == "unclear" and weakest_main_repo is not None:
        return Work(
            state="done",
            why="in_main",
            line=words.multi_unclear(weakest_main_repo.name),
            **given,
        )

    if agg_main.state == "in_main":
        unpushed_any = sum(
            facts.unpushed
            for repo in git_repos
            if (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None
            and _effective_remote(repo, facts)
            and facts.unpushed
        )
        if agg_main.changed and agg_main.lines:
            line = words.multi_in_main_changed(
                agg_main.lines, min(agg_main.changed, agg_main.lines), branch, len(git_repos)
            )
        else:
            line = words.multi_all_in_main(agg_main.lines, branch, len(git_repos))
        if record.in_trash and len(both := words.and_in_trash(line)) <= LONGEST:
            line = both
        return Work(
            state="done",
            why="in_main",
            line=line,
            next=WorkStep(do="clean_up", title=words.REMOVE_COPY, quiet=True) if record.is_copy else None,
            also=[OtherStep(do="push_all", title=words.PUSH_ALL)] if unpushed_any else [],
            **given,
        )

    all_landed_clean = all(
        (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None
        and facts.landed.state in ("arrived", "unclear")
        and not facts.open_files
        for repo in git_repos
    )
    if all_landed_clean:
        unpushed_direct = sum(
            facts.unpushed
            for repo in git_repos
            if (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None
            and _is_unpushed_on_target(repo, facts)
        )
        if unpushed_direct:
            is_open = agg_checks.state in ("old", "stopped")
            return Work(
                state="ready",
                why="committed",
                line=words.only_on_this_mac(unpushed_direct),
                next=WorkStep(do="push_all", title=words.PUSH_ALL),
                also=[_beside(_run_checks_step())] if is_open else [],
                **given,
            )

    all_on_pr_or_in_main = weakest_req_pair is not None and all(
        (
            (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None
            and (
                _has_repo_arrived(repo, facts)
                or (
                    repo.request is not None
                    and repo.request.state != "closed"
                    and facts.is_pushed
                )
            )
        )
        for repo in git_repos
    )
    if all_on_pr_or_in_main and weakest_req_pair is not None:
        is_open = agg_checks.state in ("old", "stopped")
        return _requested(
            weakest_req_pair[1],
            branch,
            [_beside(_run_checks_step())] if is_open else [],
            given,
        )

    all_have_facts = all(
        (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None
        and (facts.files or facts.open_files or facts.commits or facts.landed.state != "nothing")
        for repo in git_repos
    )
    if not all_have_facts:
        return Work(
            state="ready",
            why="no_checks",
            line=words.multi_changed_repos(len(git_repos)),
            next=_show_changes_step(),
            **given,
        )

    open_repos = [
        repo
        for repo in git_repos
        if not _has_repo_arrived(repo, _effective_facts(repo, repo_now_map[repo.id]))
    ] or list(git_repos)
    open_checks, _ = aggregate_checks(open_repos, repo_now=repo_now_map, default_rounds=now.rounds)
    open_clash, _ = aggregate_clash(open_repos, repo_now=repo_now_map)
    assert open_checks is not None

    all_on_target = all(
        (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None
        and (facts.is_on_target or facts.target is None)
        for repo in open_repos
    )
    others: list[OtherStep] = []
    if all_on_target:
        land = WorkStep(do="commit", title=words.COMMIT_ALL)
    else:
        max_behind = max(
            (
                facts.behind
                for repo in open_repos
                if (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None
            ),
            default=0,
        )
        clash = next(
            (other for other in (open_clash.others if open_clash is not None else []) if other.kind == "lines"),
            None,
        )
        note = words.OTHER_TAKES_IT_IN if clash else None
        if note is None and max_behind:
            note = words.takes_in_first(max_behind, branch)
        land = WorkStep(do="land", title=words.merge_into(branch), note=note)
        takes_requests = any(
            (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None and facts.takes_requests
            for repo in open_repos
        )
        if takes_requests:
            pr_step = OtherStep(do="pull_request", title=words.OPEN_PULL_REQUESTS)
            others = [pr_step]
            if now.lands_by_request:
                others, land = [_beside(land)], WorkStep(do=pr_step.do, title=pr_step.title)

    if open_checks.state == "passed":
        line = words.multi_checks_passed(open_checks.passed, len(open_repos))
        clash = next(
            (other for other in (open_clash.others if open_clash is not None else []) if other.kind == "lines"),
            None,
        )
        all_clash_known = all(
            (facts := _effective_facts(repo, repo_now_map[repo.id])) is not None
            and facts.clash is not None
            for repo in open_repos
        )
        if clash is not None:
            candidate = words.but_clashes(line, clash.title)
            if len(candidate) <= LONGEST:
                line = candidate
        elif (
            land.do != "commit"
            and all_clash_known
            and not any(repo_now_map[repo.id].is_looking for repo in open_repos)
        ):
            candidate = words.and_no_clash(line)
            if len(candidate) <= LONGEST:
                line = candidate
        return Work(state="ready", why="checked", line=line, next=land, also=others, **given)

    if open_checks.state in ("old", "stopped"):
        line = (
            words.multi_checks_stopped(len(open_repos))
            if open_checks.state == "stopped"
            else words.multi_not_checked(len(open_repos))
        )
        return Work(
            state="ready",
            why="unchecked",
            line=line,
            next=_run_checks_step(),
            also=[_beside(land), *others],
            **given,
        )

    if open_checks.state == "none":
        return Work(
            state="ready",
            why="no_checks",
            line=words.multi_without_checks(len(open_repos)),
            next=land,
            also=[_choose_checks_step(), *others],
            **given,
        )

    return Work(
        state="ready",
        why="no_checks",
        line=words.multi_changed_repos(len(open_repos)),
        next=land,
        also=[_beside(_run_checks_step()), *others],
        **given,
    )


def multi_event_id(session: SessionSummary, record: WorkRecord, work: Work) -> str | None:
    """Stable event identifier for multi-repository session notifications."""
    if work.asks is not None:
        return f"{work.asks.kind}:{work.asks.id}"
    if work.state not in ("needs_you", "ready"):
        return None
    run = session.last_run
    run_part = (
        f"{run.ended_at or ''}:{run.started_at or ''}:{run.outcome}"
        if run is not None
        else f"msg:{session.message_count}"
    )
    limit_part = (
        f"{record.limit.agent}:{record.limit.until or ''}"
        if record.limit is not None
        else ""
    )
    guard_part = (
        f"{record.guard.kind}:{record.guard.at}:{record.guard.count}:{record.guard.file or ''}:"
        f"{record.guard.before}:{record.guard.free_gb}:{record.guard.drop_gb}:{record.guard.seconds}"
        if record.guard is not None
        else ""
    )
    checks_part = (
        f"{work.checks.at or ''}:{work.checks.failed}:{work.checks.state}"
        if work.checks is not None
        else ""
    )
    landing_part = (
        f"{record.landing_id or ''}:{record.not_landed or ''}:{'pending' if record.landing_pending else ''}"
    )
    parts = [
        work.line,
        run_part,
        limit_part,
        guard_part,
        checks_part,
        landing_part,
        ",".join(
            f"{repo.id}:{repo.facts.target if repo.facts else ''}:"
            f"{repo.facts.target_tip if repo.facts else ''}:"
            f"{repo.facts.tip if repo.facts else ''}:"
            f"{repo.facts.tree if repo.facts else ''}:"
            f"{','.join(sorted(repo.facts.clash or [])) if repo.facts else ''}:"
            f"{repo.facts.landed.state if repo.facts else ''}:"
            f"{repo.facts.landed.tip if repo.facts else ''}:"
            f"{repo.facts.landed.missing if repo.facts else 0}:"
            f"{repo.facts.unpushed if repo.facts else 0}:"
            f"{repo.push_state or ''}:"
            f"{repo.request.number if repo.request else ''}:"
            f"{repo.request.waits_for if repo.request else ''}"
            for repo in record.repos
        ),
    ]
    key = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]
    return f"work:{session.id}:{work.why}:{key}"
