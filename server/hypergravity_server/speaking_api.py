"""Dictionary and single decision queue routes for speaking and quick review."""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import stat
import unicodedata
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, model_serializer

from . import words
from .clients import is_this_mac
from .db import Database, utc_now
from .engine import EngineProblem
from .files import text as texts
from .files.hiding import EXAMPLE_WORDS, Values, looks_secret, without_secrets
from .files.net import get_global_values
from .files.where import listed, made_from, walk
from .git_run import GitProblem, ask
from .git_work import current_branch
from .hyg.words import given
from .models import ApprovalRequest, SessionSummary, UserQuestion, Work
from .rights import allow
from .work import active_guard_findings, order_of
from .work_agreed import _fresh_values, _merge_net_values, _merge_values
from .work_api import _checked_project
from .work_details import failure, fits_banner, is_at_stake, line_of, moment, project_name, question_of, stake_of
from .work_keeper import WorkKeeper

_MAX_TERMS = 500
_MAX_FILES = 200
_MAX_READ_FILES = 40
_MAX_FILE_BYTES = 128 * 1024
_MAX_REPO_PATHS = 2000
_MAX_PROOF_CHARS = 4000
_IS_ELSEWHERE = 0x40000000
_SAFE_ESTIMATE_SECONDS = 15
_REVIEW_ESTIMATE_SECONDS = 25

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_IRREVERSIBLE_DOS = frozenset({"land", "always_allow", "clean_up", "go_back", "push", "merge", "delete", "commit"})
_REVIEW_RULE_EFFECTS = frozenset({"external_once", "change_rule"})
_REVIEW_RULE_WHYS = frozenset({"external_once", "change_rule", "uncertain", "secret", "lost", "tests_bent"})
_REVIEW_RULE_PROOF_KINDS = frozenset({"diff", "secret", "lost"})
_SAFE_REVIEW_RULE_DOS = frozenset({"review", "deny", "refuse"})


class DictionaryResponse(BaseModel):
    branch: str | None = None
    files: list[str] = Field(default_factory=list)
    terms: list[str] = Field(default_factory=list)
    updated_at: str


class DecisionAction(BaseModel):
    do: str
    title: str
    irreversible: bool = False
    quiet: bool = False


class DecisionAsks(BaseModel):
    kind: str
    id: str
    at_stake: bool = False
    fits_banner: bool = False


class DecisionProof(BaseModel):
    kind: str
    text: str | None = None
    note: str | None = None
    images: list[str] = Field(default_factory=list)


class DecisionItem(BaseModel):
    session_id: str | None = None
    title: str
    project: str
    why: str
    line: str
    asks: DecisionAsks | None = None
    question_id: str | None = None
    options: list[str] = Field(default_factory=list)
    allow_custom: bool | None = None
    can_decide: bool = True
    must_read_reason: str | None = None
    proof: DecisionProof
    actions: list[DecisionAction] = Field(default_factory=list)
    rule_id: str | None = None
    step_run_id: str | None = None
    payload_sha256: str | None = None
    effect: str | None = None
    is_uncertain: bool = False

    @model_serializer(mode="wrap")
    def _dump(self, handler: Any, info: Any) -> dict[str, Any]:
        out: dict[str, Any] = handler(self)
        if self.session_id is None:
            out.pop("session_id", None)
        if self.asks is None:
            out.pop("asks", None)
        if self.why != "question" and self.question_id is None:
            out.pop("question_id", None)
            out.pop("options", None)
            out.pop("allow_custom", None)
        if self.rule_id is None and self.step_run_id is None:
            out.pop("rule_id", None)
            out.pop("step_run_id", None)
            out.pop("payload_sha256", None)
            out.pop("effect", None)
            out.pop("is_uncertain", None)
        return out


class DecisionsResponse(BaseModel):
    count: int
    estimated_seconds: int
    items: list[DecisionItem] = Field(default_factory=list)


def _is_env_example(path: str) -> bool:
    if made_from(path) is not None:
        return True
    name = os.path.basename(path).lower()
    is_env_name = name.startswith((".env", "env.")) or ".env" in name or name.endswith(".env")
    if not is_env_name:
        return False
    parts = re.split(r"[._-]+", name)
    return any(word in parts for word in EXAMPLE_WORDS)


def _is_excluded_from_dictionary(path: str) -> bool:
    return looks_secret(path) or _is_env_example(path)


def _session_folders(session: SessionSummary, keeper: WorkKeeper) -> tuple[str, ...]:
    record = keeper.record_of(session.id)
    candidates = (session.workspace_path, session.copy_of, record.project if record else None)
    return tuple(dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder)))


def _copy_values(source: Values) -> Values:
    copied = Values()
    copied._names = dict(source._names)
    copied._longest_first = list(source._longest_first)
    return copied


def _make_scrubber(
    values: Values,
    *,
    nets: Any = None,
    session_id: str | None = None,
) -> Callable[[str], str]:
    def scrub(text: str) -> str:
        if not text:
            return text
        cleaned = values.out_of(text)
        if nets is not None and session_id is not None:
            cleaned = str(nets.out_of(session_id, cleaned))
        return without_secrets(cleaned)

    return scrub


async def _root_values(folder: str, cache: dict[str, Values]) -> Values:
    real = os.path.realpath(folder)
    if real in cache:
        return cache[real]
    top = await ask(real, "rev-parse", "--show-toplevel") or real
    root = os.path.realpath(top)
    if root in cache:
        cache[real] = cache[root]
        return cache[root]
    values = await _fresh_values((root,))
    shared = get_global_values()
    if isinstance(shared, Values):
        _merge_values(values, shared)
    cache[root] = values
    cache[real] = values
    return values


async def _session_scrubber(
    session: SessionSummary,
    keeper: WorkKeeper,
    agent: Any,
    database: Database,
    cache: dict[str, Values],
    *,
    extra_folders: tuple[str, ...] = (),
    include_live_net: bool = True,
) -> Callable[[str], str] | None:
    folders = _session_folders(session, keeper)
    if folders and not agent.nets.knows(session.id):
        try:
            await agent.nets.begin(session.id, *folders)
        except Exception:
            if await database.get_session(session.id) is None:
                agent.nets.forget(session.id)
                return None
            raise
        if await database.get_session(session.id) is None:
            agent.nets.forget(session.id)
            return None
    merged = Values()
    all_folders = tuple(dict.fromkeys(folder for folder in (*folders, *extra_folders) if folder and os.path.isdir(folder)))
    for folder in all_folders:
        _merge_values(merged, await _root_values(folder, cache))
    shared = get_global_values()
    if isinstance(shared, Values):
        _merge_values(merged, shared)
    _merge_net_values(merged, agent.nets, session.id)
    if await database.get_session(session.id) is None:
        agent.nets.forget(session.id)
        return None
    # Worker-thread callers pass include_live_net=False so they only read the thread-local snapshot.
    return _make_scrubber(merged, nets=agent.nets if include_live_net else None, session_id=session.id if include_live_net else None)


def _read_text_safe(real_root: str, rel_path: str) -> str | None:
    if _is_excluded_from_dictionary(rel_path):
        return None
    candidate = os.path.join(real_root, rel_path)
    if os.path.islink(candidate):
        return None
    try:
        real_file = os.path.realpath(candidate)
        if not Path(real_file).is_relative_to(Path(real_root)):
            return None
        info = os.stat(real_file)
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_FILE_BYTES:
            return None
        if getattr(info, "st_flags", 0) & _IS_ELSEWHERE:
            return None
        with open(real_file, "rb") as handle:
            data = handle.read(_MAX_FILE_BYTES)
        if b"\x00" in data:
            return None
        text, _ = texts.read(data)
        return text
    except (OSError, texts.NotText):
        return None


def _tokens_from_text(text: str, scrub: Callable[[str], str]) -> list[str]:
    cleaned = scrub(text)
    if cleaned == text:
        return _IDENT_RE.findall(text)
    # Filter to tokens surviving the file-level scrub; per-token checks run once per unique candidate.
    remaining = set(_IDENT_RE.findall(cleaned))
    return [tok for tok in _IDENT_RE.findall(text) if tok in remaining]


def _extract_identifiers(
    real_root: str,
    rel_paths: list[str],
    scrub: Callable[[str], str],
    *,
    limit: int = _MAX_TERMS,
    exclude: set[str] | None = None,
    scrub_cache: dict[str, bool] | None = None,
) -> list[str]:
    counts: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    order = 0
    for rel in rel_paths:
        text = _read_text_safe(real_root, rel)
        if not text:
            continue
        for token in _tokens_from_text(text, scrub):
            counts[token] += 1
            if token not in first_seen:
                first_seen[token] = order
                order += 1
    cache = scrub_cache if scrub_cache is not None else {}
    skipped = exclude if exclude is not None else set()
    kept: list[str] = []
    for token in sorted(counts, key=lambda tok: (-counts[tok], first_seen[tok])):
        if len(kept) >= limit:
            break
        if len(token) < 3 or token in skipped:
            continue
        ok = cache.get(token)
        if ok is None:
            ok = scrub(token) == token
            cache[token] = ok
        if ok:
            kept.append(token)
    return kept


async def _collect_dictionary_paths(
    folder: str,
    *,
    session_touched: list[str],
    opened: dict[str, float],
) -> tuple[str, str | None, list[str], list[str]]:
    real_folder = os.path.realpath(folder)
    top = await ask(real_folder, "rev-parse", "--show-toplevel")
    scan_root = os.path.realpath(top) if top and os.path.isdir(top) else real_folder
    raw_branch, tracked, untracked, unstaged, staged = await asyncio.gather(
        current_branch(scan_root),
        listed(scan_root, "--cached"),
        listed(scan_root, "--others", "--exclude-standard"),
        ask(scan_root, "diff", "--name-only", "-z"),
        ask(scan_root, "diff", "--cached", "--name-only", "-z"),
    )
    has_git = tracked is not None and untracked is not None
    if has_git:
        repo_paths = list(dict.fromkeys([*(tracked or ()), *(untracked or ())]))
        git_changed = [
            path
            for path in (*(unstaged or "").split("\0"), *(staged or "").split("\0"), *(untracked or ()))
            if path
        ]
    else:
        repo_paths = await asyncio.to_thread(walk, scan_root)
        git_changed = []

    def norm(path: str) -> str:
        return unicodedata.normalize("NFC", path)

    opened_sorted = [norm(path) for path in sorted(opened, key=lambda item: -opened[item])]
    changed = list(
        dict.fromkeys(
            norm(path)
            for path in (*opened_sorted, *session_touched, *git_changed)
            if path and not _is_excluded_from_dictionary(path)
        )
    )
    changed_set = set(changed)
    others = sorted(
        {
            norm(path)
            for path in repo_paths
            if path and norm(path) not in changed_set and not _is_excluded_from_dictionary(path)
        },
        key=lambda path: (path.count("/"), path),
    )[:_MAX_REPO_PATHS]
    return scan_root, raw_branch, changed, others


def _build_dictionary(
    scan_root: str,
    raw_branch: str | None,
    changed_paths: list[str],
    other_paths: list[str],
    scrub: Callable[[str], str],
) -> DictionaryResponse:
    branch: str | None = None
    if raw_branch:
        candidate = raw_branch.strip()
        if candidate and scrub(candidate) == candidate:
            branch = candidate

    def keep_path(rel: str) -> bool:
        if not rel or _is_excluded_from_dictionary(rel) or scrub(rel) != rel:
            return False
        base = os.path.basename(rel)
        return bool(base) and scrub(base) == base

    kept_changed = [path for path in changed_paths if keep_path(path)]
    kept_other = [path for path in other_paths if keep_path(path)]

    files: list[str] = []
    seen_files: set[str] = set()
    for rel in (*kept_changed, *kept_other):
        if len(files) >= _MAX_FILES:
            break
        base = os.path.basename(rel)
        if base and base not in seen_files:
            seen_files.add(base)
            files.append(base)

    terms: list[str] = []
    seen_terms: set[str] = set()
    scrub_cache: dict[str, bool] = {}

    def add_term(term: str) -> None:
        if len(terms) >= _MAX_TERMS or len(term) < 3 or term in seen_terms:
            return
        ok = scrub_cache.get(term)
        if ok is None:
            ok = scrub(term) == term
            scrub_cache[term] = ok
        if not ok:
            return
        seen_terms.add(term)
        terms.append(term)

    for rel in kept_changed:
        base = os.path.basename(rel)
        add_term(Path(base).stem)
        add_term(base)

    changed_reads = kept_changed[:_MAX_READ_FILES]
    for token in _extract_identifiers(
        scan_root,
        changed_reads,
        scrub,
        limit=_MAX_TERMS - len(terms),
        exclude=seen_terms,
        scrub_cache=scrub_cache,
    ):
        add_term(token)

    if branch is not None:
        for token in _IDENT_RE.findall(branch):
            add_term(token)
        add_term(branch)

    for rel in (*kept_changed, *kept_other):
        for part in Path(rel).parts[:-1]:
            add_term(part)

    for rel in kept_other:
        base = os.path.basename(rel)
        add_term(Path(base).stem)
        add_term(base)

    remaining = max(0, _MAX_READ_FILES - len(changed_reads))
    if remaining and len(terms) < _MAX_TERMS:
        for token in _extract_identifiers(
            scan_root,
            kept_other[:remaining],
            scrub,
            limit=_MAX_TERMS - len(terms),
            exclude=seen_terms,
            scrub_cache=scrub_cache,
        ):
            add_term(token)

    return DictionaryResponse(branch=branch, files=files, terms=terms, updated_at=utc_now())


def _trim_proof(text: str | None) -> str | None:
    if text is None:
        return None
    if len(text) <= _MAX_PROOF_CHARS:
        return text
    return text[: _MAX_PROOF_CHARS - 1].rstrip() + "…"


def _is_snoozed(later_until: str | None, now: datetime) -> bool:
    if not later_until or later_until == "needs_you":
        return False
    at = moment(later_until)
    return at is not None and at > now


def _action_from_step(do: str, title: str, *, quiet: bool) -> DecisionAction:
    return DecisionAction(do=do, title=title, irreversible=do in _IRREVERSIBLE_DOS, quiet=quiet)


def _work_actions(work: Work) -> list[DecisionAction]:
    actions: list[DecisionAction] = []
    if work.next is not None:
        actions.append(_action_from_step(work.next.do, work.next.title, quiet=work.next.quiet))
    for other in work.also:
        actions.append(_action_from_step(other.do, other.title, quiet=True))
    return actions


def _review_action(*, irreversible: bool = False) -> DecisionAction:
    return DecisionAction(do="review", title=words.DECISION_REVIEW, irreversible=irreversible, quiet=False)


async def _clash_decision(
    session: SessionSummary,
    keeper: WorkKeeper,
    work: Work,
    scrub: Callable[[str], str],
    clean_line: str,
) -> tuple[bool, str | None, DecisionProof, list[DecisionAction]]:
    record = keeper.record_of(session.id)
    if record is None or record.facts is None or not (record.facts.clash or record.facts.same_files):
        return (
            False,
            words.DECISION_MUST_READ_DIFF,
            DecisionProof(kind="clash", text=_trim_proof(clean_line), note=None, images=[]),
            [_review_action()],
        )
    try:
        clash = await keeper.clashes.places(session, None)
    except (GitProblem, EngineProblem):
        return (
            False,
            words.DECISION_MUST_READ_DIFF,
            DecisionProof(kind="clash", text=_trim_proof(clean_line), note=None, images=[]),
            [_review_action()],
        )
    if clash.whole_files or len(clash.places) != 1:
        names = list(dict.fromkeys([*clash.whole_files, *(place.path for place in clash.places)]))
        raw_text = ", ".join(names) if names else work.line
        return (
            False,
            words.DECISION_MUST_READ_DIFF,
            DecisionProof(kind="clash", text=_trim_proof(scrub(raw_text)), note=None, images=[]),
            [_review_action()],
        )
    place = clash.places[0]
    if looks_secret(place.path):
        return (
            False,
            words.DECISION_MUST_READ_SECRET,
            DecisionProof(kind="secret", text=_trim_proof(clean_line), note=None, images=[]),
            [_review_action()],
        )
    raw_excerpt = "\n".join([place.path, *place.first[:6], "---", *place.second[:6]])
    clean_excerpt = scrub(raw_excerpt)
    truncated = len(place.first) > 6 or len(place.second) > 6 or len(clean_excerpt) > _MAX_PROOF_CHARS
    if truncated or clean_excerpt != raw_excerpt:
        return (
            False,
            words.DECISION_MUST_READ_DIFF,
            DecisionProof(kind="clash", text=_trim_proof(clean_excerpt), note=None, images=[]),
            [_review_action()],
        )
    return (
        True,
        None,
        DecisionProof(kind="clash", text=_trim_proof(clean_excerpt), note=None, images=[]),
        _work_actions(work),
    )


def _untruncated_session_line(
    session: SessionSummary,
    work: Work,
    keeper: WorkKeeper,
    scrub: Callable[[str], str],
) -> tuple[str, str]:
    """Return `(scrubbed_full, line_of_scrubbed)` so `line_of` never cuts a secret before scrubbing."""
    why = work.why
    record = keeper.record_of(session.id)
    facts = record.facts if record is not None else None
    raw_scrubbed: str | None = None
    if why == "failed" and session.last_run is not None:
        raw_scrubbed = scrub(failure(session.last_run)[0])
    elif why == "guard" and record is not None and record.guard is not None and record.guard.kind == "file_emptied":
        raw_scrubbed = words.guard_file_emptied(scrub(record.guard.file or ""), record.guard.before)
    elif why == "lost" and facts is not None:
        raw_scrubbed = words.lines_lost(facts.landed.missing, scrub(facts.target) if facts.target else None)
    elif why == "clash" and facts is not None and facts.clash:
        raw_scrubbed = words.main_changed_same_lines(
            scrub(facts.target) if facts.target else None,
            [scrub(path) for path in facts.clash],
        )
    elif why == "not_landed" and facts is not None and record is not None and record.not_landed is not None:
        raw_scrubbed = words.not_landed(
            scrub(facts.target) if facts.target else None,
            scrub(record.not_landed),
        )
    elif why == "tests_bent":
        blocked = [finding for finding in active_guard_findings(record) if finding.clear]
        if blocked:
            raw_scrubbed = words.tests_bent(len(blocked), list(dict.fromkeys(scrub(f.path) for f in blocked)), {f.kind for f in blocked})
    elif why == "request_open" and record is not None and record.request is not None and record.request.waits_for == "clash":
        raw_scrubbed = words.request_clashes(
            record.request.number,
            scrub(facts.target) if facts is not None and facts.target else None,
        )
    if raw_scrubbed is None:
        raw_scrubbed = scrub(work.line)
    return raw_scrubbed, line_of(raw_scrubbed)


async def _build_session_decision(
    session: SessionSummary,
    work: Work,
    keeper: WorkKeeper,
    database: Database,
    scrub: Callable[[str], str],
) -> DecisionItem:
    title = scrub(session.title)
    project = scrub(project_name(session))
    raw_line = work.line
    scrubbed_full, clean_line = _untruncated_session_line(session, work, keeper, scrub)
    why = work.why
    asks_out: DecisionAsks | None = None
    question_id: str | None = None
    options: list[str] = []
    allow_custom: bool | None = None
    can_decide = True
    must_read_reason: str | None = None
    proof = DecisionProof(kind=why, text=_trim_proof(scrubbed_full), note=None, images=[])
    actions = _work_actions(work)

    if why == "approval":
        approvals = await database.list_pending_approvals(session.id)
        target_id = work.asks.id if work.asks is not None else ""
        approval: ApprovalRequest | None = next((item for item in approvals if item.id == target_id), None)
        args = given(approval.arguments_json) if approval is not None else {}
        raw_command = (
            approval.command
            if approval is not None and approval.command is not None
            else str(args.get("command") or "")
        )
        clean_command = scrub(raw_command) if raw_command else ""
        has_diff = bool(approval is not None and (approval.diff_preview or "").strip())
        tainted_sources = keeper.tainted_by(session.id) or list(work.outside_read)
        is_tainted = bool(tainted_sources) or keeper.is_tainted(session.id)
        if approval is not None:
            raw_line = stake_of(approval, session.workspace_path, truncate=False, tainted_by=tainted_sources)
        scrubbed_line = scrub(raw_line)
        clean_line = line_of(scrubbed_line)
        at_stake = (
            bool(work.asks.at_stake if work.asks is not None else True)
            or is_tainted
            or approval is None
            or is_at_stake(approval, session.workspace_path)
        )
        fits = (
            bool(work.asks.fits_banner if work.asks is not None else False)
            and approval is not None
            and fits_banner(approval, raw_line)
            and scrubbed_line == raw_line
            and clean_command == raw_command
        )
        can_decide = (
            not at_stake
            and fits
            and approval is not None
            and approval.tool_name == "run_command"
            and approval.sandboxed is True
            and not has_diff
        )
        asks_out = DecisionAsks(
            kind="approval",
            id=target_id or (approval.id if approval is not None else ""),
            at_stake=at_stake,
            fits_banner=fits,
        )
        if not can_decide:
            is_diff_review = has_diff or (
                approval is not None and approval.tool_name in ("write_file", "edit_file")
            )
            must_read_reason = words.DECISION_MUST_READ_DIFF if is_diff_review else words.DECISION_MUST_READ_AT_STAKE
        if has_diff and approval is not None:
            raw_path = str(args.get("path") or "")
            if looks_secret(raw_path):
                proof = DecisionProof(kind="secret", text=clean_line, note=None, images=[])
                must_read_reason = words.DECISION_MUST_READ_SECRET
            else:
                note = (
                    (words.DECISION_SANDBOX_NOTE if approval.sandboxed is True else words.DECISION_UNSANDBOXED_NOTE)
                    if approval.tool_name == "run_command"
                    else None
                )
                proof = DecisionProof(kind="diff", text=_trim_proof(scrub(approval.diff_preview)), note=note, images=[])
        elif approval is not None and approval.tool_name == "run_command":
            note = words.DECISION_SANDBOX_NOTE if approval.sandboxed is True else words.DECISION_UNSANDBOXED_NOTE
            proof = DecisionProof(kind="command", text=_trim_proof(clean_command or None), note=note, images=[])
        else:
            raw_detail = (
                (approval.summary or raw_command or str(args.get("path") or "") or raw_line)
                if approval is not None
                else raw_line
            )
            proof = DecisionProof(
                kind=approval.tool_name if approval is not None else "approval",
                text=_trim_proof(scrub(raw_detail) or None),
                note=None,
                images=[],
            )
        if can_decide:
            actions = [
                DecisionAction(do="allow", title=words.ALLOW, irreversible=False, quiet=False),
                DecisionAction(do="refuse", title=words.REFUSE, irreversible=False, quiet=True),
            ]
            if any(step.do == "always_allow" for step in work.also):
                actions.append(DecisionAction(do="always_allow", title=words.ALWAYS_ALLOW, irreversible=True, quiet=True))
        else:
            actions = [
                _review_action(irreversible=True),
                DecisionAction(do="refuse", title=words.REFUSE, irreversible=False, quiet=True),
            ]
    elif why == "question":
        questions = await database.list_pending_questions(session.id)
        target_id = work.asks.id if work.asks is not None else ""
        question: UserQuestion | None = (
            next((item for item in questions if item.id == target_id), None)
            if target_id
            else None
        )
        question_id = question.id if question is not None else (target_id or None)
        raw_options = list(question.options) if question is not None else []
        options = [scrub(opt) for opt in raw_options]
        option_scrubbed = any(clean != raw for clean, raw in zip(options, raw_options, strict=True))
        allow_custom = bool(question.allow_custom) if question is not None else False
        if question is None:
            can_decide = False
            must_read_reason = words.DECISION_MUST_READ_QUESTION_MISSING
        elif option_scrubbed:
            can_decide = False
            must_read_reason = words.DECISION_MUST_READ_SECRET
        else:
            can_decide = True
        raw_q = question.question if question is not None else raw_line
        clean_q = scrub(raw_q)
        if question is not None:
            clean_line = line_of(question_of(clean_q, truncate=False))
        proof = DecisionProof(kind="question", text=_trim_proof(clean_q), note=None, images=[])
        actions = []
    elif why == "secret":
        can_decide = False
        must_read_reason = words.DECISION_MUST_READ_SECRET
        if work.asks is not None:
            asks_out = DecisionAsks(kind="secret", id=work.asks.id, at_stake=True, fits_banner=False)
        proof = DecisionProof(kind="secret", text=_trim_proof(scrubbed_full), note=None, images=[])
        actions = [_review_action()]
    elif why == "lost":
        can_decide = False
        must_read_reason = words.DECISION_MUST_READ_LOST
        proof = DecisionProof(kind="lost", text=_trim_proof(scrubbed_full), note=None, images=[])
        actions = [_review_action()]
    elif why == "tests_bent":
        can_decide = False
        must_read_reason = words.DECISION_MUST_READ_DIFF
        proof = DecisionProof(kind="diff", text=_trim_proof(scrubbed_full), note=None, images=[])
        actions = [_review_action()]
    elif why == "clash":
        can_decide, must_read_reason, proof, actions = await _clash_decision(session, keeper, work, scrub, clean_line)
    elif why == "checks_failed":
        raw_text = (work.checks.first_failure if work.checks and work.checks.first_failure else raw_line)
        proof = DecisionProof(kind="check", text=_trim_proof(scrub(raw_text)), note=None, images=[])

    if must_read_reason is not None:
        must_read_reason = scrub(must_read_reason)

    return DecisionItem(
        session_id=session.id,
        title=title,
        project=project,
        why=why,
        line=clean_line,
        asks=asks_out,
        question_id=question_id,
        options=options,
        allow_custom=allow_custom,
        can_decide=can_decide,
        must_read_reason=must_read_reason,
        proof=proof,
        actions=actions,
    )


def _parse_rule_actions(
    raw_actions: Any,
    scrub: Callable[[str], str],
) -> tuple[list[DecisionAction] | None, bool]:
    if not (isinstance(raw_actions, list) and raw_actions):
        return None, False
    parsed: list[DecisionAction] = []
    title_scrubbed = False
    for entry in raw_actions:
        item = entry if isinstance(entry, DecisionAction) else DecisionAction.model_validate(entry)
        clean_title = scrub(item.title)
        if clean_title != item.title:
            title_scrubbed = True
        parsed.append(item.model_copy(update={"title": clean_title}))
    return parsed, title_scrubbed


def _rule_actions(
    parsed: list[DecisionAction] | None,
    *,
    why: str,
    can_decide: bool,
) -> list[DecisionAction]:
    if parsed is not None:
        if can_decide:
            return parsed
        safe = [item for item in parsed if item.do in _SAFE_REVIEW_RULE_DOS]
        if not any(item.do == "review" for item in safe):
            safe.insert(0, _review_action(irreversible=True))
        return safe
    if why == "question":
        return []
    if can_decide:
        return [
            DecisionAction(do="allow", title=words.ALLOW, irreversible=False, quiet=False),
            DecisionAction(do="deny", title=words.REFUSE, irreversible=False, quiet=True),
        ]
    return [
        _review_action(irreversible=True),
        DecisionAction(do="deny", title=words.REFUSE, irreversible=False, quiet=True),
    ]


def _default_rule_reason(why: str, proof_kind: str) -> str:
    if why == "secret" or proof_kind == "secret":
        return words.DECISION_MUST_READ_SECRET
    if why == "lost" or proof_kind == "lost":
        return words.DECISION_MUST_READ_LOST
    if why == "tests_bent" or proof_kind == "diff":
        return words.DECISION_MUST_READ_DIFF
    return words.DECISION_MUST_READ_AT_STAKE


async def _build_rule_decision(
    raw: Any,
    keeper: WorkKeeper,
    agent: Any,
    database: Database,
    cache: dict[str, Values],
) -> tuple[int, DecisionItem]:
    data = raw.model_dump() if isinstance(raw, DecisionItem) else dict(raw)
    project_folder = data.get("project_path") or data.get("folder")
    extra_folders = (project_folder,) if isinstance(project_folder, str) and os.path.isdir(project_folder) else ()
    scrub: Callable[[str], str] | None = None
    session_id = data.get("session_id")
    if isinstance(session_id, str) and session_id:
        session = await database.get_session(session_id)
        if session is not None:
            scrub = await _session_scrubber(
                session, keeper, agent, database, cache, extra_folders=extra_folders
            )
    if scrub is None:
        values = Values()
        for folder in extra_folders:
            _merge_values(values, await _root_values(folder, cache))
        shared = get_global_values()
        if isinstance(shared, Values):
            _merge_values(values, shared)
        scrub = _make_scrubber(values)

    effect = str(data["effect"]) if data.get("effect") is not None else None
    is_uncertain = bool(data.get("is_uncertain", False))
    why = str(data.get("why") or ("uncertain" if is_uncertain else "rule_step"))
    raw_title = str(data.get("title") or "")
    clean_title = scrub(raw_title)
    raw_project = str(data.get("project") or "")
    clean_project = scrub(raw_project)
    raw_line = str(data.get("line") or "")
    clean_line = scrub(raw_line)
    raw_proof = data.get("proof") if isinstance(data.get("proof"), dict) else {}
    proof_kind = str(raw_proof.get("kind") or data.get("proof_kind") or "rule_step")
    raw_proof_text = raw_proof.get("text") if "text" in raw_proof else data.get("proof_text")
    raw_proof_note = raw_proof.get("note") if "note" in raw_proof else data.get("proof_note")
    clean_proof_text = scrub(str(raw_proof_text)) if raw_proof_text is not None else None
    clean_proof_note = scrub(str(raw_proof_note)) if raw_proof_note is not None else None
    raw_images = raw_proof.get("images") if "images" in raw_proof else data.get("images")
    images = [str(img) for img in raw_images] if isinstance(raw_images, list) else []
    raw_reason = data.get("must_read_reason")
    clean_reason = scrub(str(raw_reason)) if raw_reason is not None else None
    raw_options = data.get("options")
    raw_option_strs = [str(opt) for opt in raw_options] if isinstance(raw_options, list) else []
    options = [scrub(opt) for opt in raw_option_strs]
    parsed_actions, action_title_scrubbed = _parse_rule_actions(data.get("actions"), scrub)

    scrub_changed = (
        clean_title != raw_title
        or clean_project != raw_project
        or clean_line != raw_line
        or (raw_proof_text is not None and clean_proof_text != str(raw_proof_text))
        or (raw_proof_note is not None and clean_proof_note != str(raw_proof_note))
        or (raw_reason is not None and clean_reason != str(raw_reason))
        or any(clean != orig for clean, orig in zip(options, raw_option_strs, strict=True))
        or action_title_scrubbed
    )
    must_review = (
        is_uncertain
        or effect in _REVIEW_RULE_EFFECTS
        or why in _REVIEW_RULE_WHYS
        or proof_kind in _REVIEW_RULE_PROOF_KINDS
        or data.get("can_decide") is False
        or scrub_changed
    )
    can_decide = not must_review
    must_read_reason = (
        clean_reason
        if clean_reason is not None
        else (_default_rule_reason(why, proof_kind) if not can_decide else None)
    )
    question_id = str(data["question_id"]) if data.get("question_id") is not None else None
    allow_custom = data.get("allow_custom") if (why == "question" or question_id is not None) else None
    if allow_custom is not None:
        allow_custom = bool(allow_custom)

    raw_order = data.get("order")
    sort_key = raw_order if isinstance(raw_order, int) and not isinstance(raw_order, bool) else order_of("needs_you", "approval", str(data.get("updated_at") or ""))
    item = DecisionItem(
        session_id=str(session_id) if isinstance(session_id, str) and session_id else None,
        title=clean_title,
        project=clean_project,
        why=why,
        line=clean_line,
        question_id=question_id,
        options=options,
        allow_custom=allow_custom,
        can_decide=can_decide,
        must_read_reason=must_read_reason,
        proof=DecisionProof(kind=proof_kind, text=_trim_proof(clean_proof_text), note=_trim_proof(clean_proof_note), images=images),
        actions=_rule_actions(parsed_actions, why=why, can_decide=can_decide),
        rule_id=str(data["rule_id"]) if data.get("rule_id") is not None else None,
        step_run_id=str(data["step_run_id"]) if data.get("step_run_id") is not None else None,
        payload_sha256=str(data["payload_sha256"]) if data.get("payload_sha256") is not None else None,
        effect=effect,
        is_uncertain=is_uncertain,
    )
    return sort_key, item


def _estimated_seconds(items: list[DecisionItem]) -> int:
    return sum(_SAFE_ESTIMATE_SECONDS if item.can_decide else _REVIEW_ESTIMATE_SECONDS for item in items)


def register_speaking_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    look_guards = [Depends(require_auth), allow("look")]

    @app.get("/api/sessions/{session_id}/dictionary", dependencies=look_guards, response_model=DictionaryResponse)
    async def get_session_dictionary(
        session_id: str,
        request: Request,
        response: Response,
    ) -> DictionaryResponse:
        response.headers["Cache-Control"] = "no-store"
        database: Database = request.app.state.db
        agent = request.app.state.agent
        keeper: WorkKeeper = request.app.state.work
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        cache: dict[str, Values] = {}
        scrub = await _session_scrubber(session, keeper, agent, database, cache, include_live_net=False)
        if scrub is None:
            raise HTTPException(status_code=404, detail="Session not found")
        folder = (
            session.workspace_path
            if os.path.isdir(session.workspace_path)
            else session.copy_of
            if session.copy_of and os.path.isdir(session.copy_of)
            else None
        )
        if folder is None:
            return DictionaryResponse(updated_at=utc_now())
        record = keeper.record_of(session.id)
        app_files = getattr(request.app.state, "files", None)
        opened = dict(app_files.opened.get(os.path.realpath(folder), {})) if app_files is not None else {}
        touched = list(record.touched) if record is not None else []
        if record is not None and record.facts is not None:
            touched.extend(record.facts.paths)
        scan_root, raw_branch, changed, others = await _collect_dictionary_paths(
            folder, session_touched=touched, opened=opened
        )
        if raw_branch is None and record is not None and record.facts is not None:
            raw_branch = record.facts.branch
        return await asyncio.to_thread(_build_dictionary, scan_root, raw_branch, changed, others, scrub)

    @app.get("/api/projects/dictionary", dependencies=look_guards, response_model=DictionaryResponse)
    async def get_project_dictionary(
        request: Request,
        response: Response,
        path: Annotated[str, Query(min_length=1, max_length=4096)],
    ) -> DictionaryResponse:
        response.headers["Cache-Control"] = "no-store"
        root = await _checked_project(path, request)
        cache: dict[str, Values] = {}
        values = _copy_values(await _root_values(root, cache))
        scrub = _make_scrubber(values)
        app_files = getattr(request.app.state, "files", None)
        opened = dict(app_files.opened.get(os.path.realpath(root), {})) if app_files is not None else {}
        scan_root, raw_branch, changed, others = await _collect_dictionary_paths(
            root, session_touched=[], opened=opened
        )
        return await asyncio.to_thread(_build_dictionary, scan_root, raw_branch, changed, others, scrub)

    @app.get("/api/decisions", dependencies=look_guards, response_model=DecisionsResponse)
    async def get_decisions(request: Request, response: Response) -> DecisionsResponse:
        response.headers["Cache-Control"] = "no-store"
        database: Database = request.app.state.db
        agent = request.app.state.agent
        keeper: WorkKeeper = request.app.state.work
        races = getattr(request.app.state, "races", None)
        now = datetime.now().astimezone()
        cache: dict[str, Values] = {}
        ranked: list[tuple[int, str, DecisionItem]] = []

        for session in await database.list_sessions(include_archived=False):
            shown = keeper.with_work(agent.with_status(session))
            if races is not None:
                shown = races.attach_work(shown)
            work = shown.work
            if work is None or work.state != "needs_you" or _is_snoozed(shown.later_until, now):
                continue
            scrub = await _session_scrubber(shown, keeper, agent, database, cache)
            if scrub is None:
                continue
            fresh = await database.get_session(session.id)
            if fresh is None:
                agent.nets.forget(session.id)
                continue
            shown = keeper.with_work(agent.with_status(fresh))
            if races is not None:
                shown = races.attach_work(shown)
            work = shown.work
            if work is None or work.state != "needs_you" or _is_snoozed(shown.later_until, now):
                continue
            # Held steps have their own decision payload below.
            if work.why == "rule_step":
                continue
            item = await _build_session_decision(shown, work, keeper, database, scrub)
            ranked.append((work.order, shown.id, item))

        provider = getattr(request.app.state, "decision_rule_steps", None)
        if provider is not None:
            is_remote = "phone" in request.scope or not is_this_mac(
                request.client.host if request.client else None
            )
            try:
                accepts_request = bool(inspect.signature(provider).parameters)
            except (TypeError, ValueError):
                accepts_request = False
            raw_steps = provider(request) if accepts_request else provider()
            if inspect.isawaitable(raw_steps):
                raw_steps = await raw_steps
            known_remote: set[str] | None = None
            if is_remote:
                known_remote = {
                    os.path.realpath(keeper.project_of(s))
                    for s in await database.list_sessions()
                }
            for raw_step in raw_steps or ():
                if known_remote is not None:
                    raw_data = raw_step.model_dump() if isinstance(raw_step, DecisionItem) else dict(raw_step)
                    step_project = raw_data.get("project_path") or raw_data.get("folder")
                    if not isinstance(step_project, str) or os.path.realpath(step_project) not in known_remote:
                        continue
                sort_key, item = await _build_rule_decision(raw_step, keeper, agent, database, cache)
                ranked.append((sort_key, item.step_run_id or item.rule_id or "", item))

        ranked.sort(key=lambda entry: (entry[0], entry[1]))
        items = [entry[2] for entry in ranked]
        return DecisionsResponse(
            count=len(items),
            estimated_seconds=_estimated_seconds(items),
            items=items,
        )
