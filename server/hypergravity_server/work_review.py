"""Review data for `GET /changes`, single-part actions, and file `fine` marks.

`WorkRecord.fine_marks` is the single store for `fine` marks so reading changes never
blocks on the engine when offline.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import unicodedata
import uuid
import weakref
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from contextlib import aclosing, asynccontextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import git_run, git_work, platform, words
from .agents.bridge import redact_secrets
from .agents.catalog import LOCAL_AGENT
from .agents.process import AgentProblem
from .engine import EngineProblem
from .files.hiding import Values, looks_secret
from .git_run import GitProblem
from .guards import GuardSettings
from .lmstudio import LMStudioError
from .localmodels.process import EngineError
from .models import SessionSummary
from .platform import at
from .reading import Reading, read_first
from .reading.revisions import with_env
from .starting import remove_folder
from .tools import get_workspace_git_changes
from .work import Agreed, ChangeReview, GuardFinding, ReadFirst, ReviewNote, WorkRecord, active_guard_findings
from .work_agreed import _fresh_values, _merge_net_values
from .work_checks import _clear_hiding_flags, _git_bytes, _heap_paths, _remove_secret_index_entries

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .db import Database
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)


class ReviewProblem(RuntimeError):
    """Base error for change review, part, and fine actions."""


class ReviewConflict(ReviewProblem):
    """The action cannot proceed against the current file or engine state."""


class ReviewForbidden(ReviewProblem):
    """The target path is invalid or holds secrets."""


class ReviewMissing(ReviewProblem):
    """The session no longer exists."""


_REVIEW_TIMEOUT_SECONDS = 180.0
# Exceeds driver cancel/shutdown windows (Claude Code ~6s, Codex/ACP ~7.5s).
_REVIEW_CANCEL_WAIT_SECONDS = 10.0
_MAX_PROMPT_DIFF_CHARS = 60_000
_MAX_FILE_DIFF_CHARS = 12_000
_MAX_FILES_IN_PROMPT = 40
_MAX_TASK_CHARS = 2_000
_MAX_REVIEW_OUTPUT_CHARS = 200_000
_MAX_REVIEW_SUMMARY_CHARS = 400
_MAX_REVIEW_NOTE_TEXT_CHARS = 400
_MAX_REVIEW_NOTE_PATH_CHARS = 512
_MAX_REVIEW_NOTE_KIND_CHARS = 32
_MAX_REVIEW_NOTES = 50
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
# Masks URL userinfo passwords even when short lowercase words skip `_is_worth_it`.
_URL_USERINFO_PASSWORD_RE = re.compile(r"(://[^/\s:@]*:)([^/\s@]+)(@)")


def _redact_review_secrets(text: str) -> str:
    cleaned = redact_secrets(text)

    def _mask(match: re.Match[str]) -> str:
        value = match.group(2)
        if value == "..." or value.startswith("(hidden:"):
            return match.group(0)
        return f"{match.group(1)}...{match.group(3)}"

    return _URL_USERINFO_PASSWORD_RE.sub(_mask, cleaned)
_REVIEW_SYSTEM_PROMPT = (
    "You perform read-only code reviews against the agreed task. "
    "Do not edit files, run commands, or ask questions. "
    "Reply with JSON only."
)


def _is_valid_ref(ref: str) -> bool:
    return bool(ref) and not ref.startswith("-") and "\n" not in ref and "\0" not in ref


# Windows leaves out dots and spaces at the end of a name, and knows long names by a short one too.
_GIT_ON_WINDOWS = re.compile(r"(?:\.git|git~\d+)[ .]*", re.IGNORECASE)


def clean_rel_path(workspace_path: str | Path, raw: str) -> str:
    """Validate and normalize a relative path strictly inside `workspace_path`."""
    if platform.IS_WINDOWS:
        raw = raw.replace("\\", "/")
        # A colon names a drive, or another stream of a file.
        if ":" in raw or any(
            _GIT_ON_WINDOWS.fullmatch(one) or (one not in ("", ".") and not one.strip(" .")) for one in raw.split("/")
        ):
            raise ReviewForbidden(words.BAD_FILE_PATH)
    if not raw or raw.startswith("/") or "\0" in raw:
        raise ReviewForbidden(words.BAD_FILE_PATH)
    parts: list[str] = []
    for segment in raw.split("/"):
        if not segment or segment == ".":
            continue
        if segment == ".." or segment.lower() == ".git":
            raise ReviewForbidden(words.BAD_FILE_PATH)
        parts.append(segment)
    if not parts:
        raise ReviewForbidden(words.BAD_FILE_PATH)
    root_real = os.path.realpath(str(workspace_path))
    rel = "/".join(parts)
    parent_real = os.path.realpath(os.path.join(root_real, os.path.dirname(rel)))
    if parent_real != root_real and not parent_real.startswith(root_real.rstrip(os.sep) + os.sep):
        raise ReviewForbidden(words.BAD_FILE_PATH)
    return rel


def file_content_hash(workspace_path: str | Path, rel_path: str) -> str | None:
    """Hash a file in the same format as the engine's `Parts.fileContentHash`."""
    clean = clean_rel_path(workspace_path, rel_path)
    root_real = os.path.realpath(str(workspace_path))
    full = os.path.join(root_real, clean)
    try:
        info = os.lstat(full)
    except OSError as exc:
        if exc.errno in (2, 20):  # ENOENT, ENOTDIR
            return None
        raise ReviewConflict(f"Could not read {clean}.") from exc
    parent_real = os.path.realpath(os.path.dirname(full))
    if parent_real != root_real and not parent_real.startswith(root_real.rstrip(os.sep) + os.sep):
        raise ReviewForbidden(words.BAD_FILE_PATH)
    if stat.S_ISLNK(info.st_mode):
        try:
            target = os.readlink(full).encode("utf-8", "surrogateescape")
        except OSError as exc:
            raise ReviewConflict(f"Could not read {clean}.") from exc
        return "symlink:" + hashlib.sha256(target).hexdigest()
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    if not stat.S_ISREG(info.st_mode):
        return f"special:{stat.S_IFMT(info.st_mode)}"
    flags = os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW
    try:
        fd = at.open(full, flags)
    except OSError as exc:
        if exc.errno in (2, 20):
            return None
        raise ReviewConflict(words.PART_CHANGED) from exc
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ReviewConflict(words.PART_CHANGED)
        digest = hashlib.sha256()
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            while chunk := fh.read(65536):
                digest.update(chunk)
        return digest.hexdigest()
    finally:
        if fd >= 0:
            os.close(fd)


def _safe_content_hash(workspace_path: str | Path, rel_path: str) -> str | None:
    try:
        return file_content_hash(workspace_path, rel_path)
    except ReviewProblem:
        return None


async def _workspace_prefix(workspace_path: str) -> tuple[str | None, str]:
    """Return `(worktree_root, prefix)` where `prefix` ends with `/` for subdirectories."""
    top = await git_run.ask(workspace_path, "rev-parse", "--show-toplevel")
    if not top:
        return None, ""
    root_real = os.path.realpath(top)
    ws_real = os.path.realpath(workspace_path)
    if ws_real == root_real:
        return root_real, ""
    prefix = root_real.rstrip(os.sep) + os.sep
    if ws_real.startswith(prefix):
        return root_real, ws_real[len(prefix) :].replace(os.sep, "/") + "/"
    return root_real, ""


def _join_prefix(prefix: str, rel_path: str) -> str:
    return prefix + rel_path if prefix else rel_path


def _read_first_in_env(
    project: Path,
    base: str,
    head: str,
    env: dict[str, str],
    only: Collection[str] | None,
    ignore: Callable[[str], bool] | None,
    scratch: str | None = None,
) -> Reading:
    try:
        with with_env(env):
            return read_first(project, base, head, only=only, ignore=ignore)
    finally:
        if scratch is not None:
            remove_folder(scratch)


async def run_read_first(
    project: Path,
    base: str,
    head: str,
    *,
    only: Collection[str] | None = None,
    ignore: Callable[[str], bool] | None = None,
) -> Reading | None:
    """Run `reading.read_first` against `head`, rebuilding an ephemeral engine tree when needed."""
    if not _is_valid_ref(base) or not _is_valid_ref(head):
        return None
    root = str(project)
    info = await _git_bytes(root, ["cat-file", "--batch-check"], given=head.encode("utf-8") + b"\n")
    first = info.splitlines()[0].split() if info else []
    if len(first) >= 3 and first[1] in (b"tree", b"commit"):
        return await asyncio.to_thread(read_first, project, base, head, only=only, ignore=ignore)
    if len(first) != 2 or first[1] != b"missing":
        return None
    base_info = await _git_bytes(root, ["cat-file", "--batch-check"], given=base.encode("utf-8") + b"\n")
    base_first = base_info.splitlines()[0].split() if base_info else []
    if len(base_first) < 3 or base_first[1] not in (b"tree", b"commit"):
        return None
    dirs = (await _git_bytes(root, ["rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"])).splitlines()
    if len(dirs) < 2:
        return None
    git_dir, common_dir = os.fsdecode(dirs[0]), os.fsdecode(dirs[1])
    scratch = tempfile.mkdtemp(prefix="hg-read-")
    handed_off = False
    try:
        objects = os.path.join(scratch, "objects")
        info_dir = os.path.join(objects, "info")
        os.makedirs(info_dir, exist_ok=True)
        with open(os.path.join(info_dir, "alternates"), "w", encoding="utf-8", newline="\n") as alternates:
            alternates.write(f"{common_dir}/objects\n")
        index_path = os.path.join(scratch, "index")
        live_index = os.path.join(git_dir, "index")
        has_live_index = os.path.isfile(live_index)
        if has_live_index:
            await asyncio.to_thread(shutil.copy2, live_index, index_path)
        env = {"GIT_OBJECT_DIRECTORY": objects, "GIT_INDEX_FILE": index_path}
        if has_live_index:
            await _clear_hiding_flags(root, env)
            await _remove_secret_index_entries(root, env)
        untracked_raw = await _git_bytes(root, ["ls-files", "-o", "--exclude-standard", "-z"], env=env)
        visible = [
            raw for raw in untracked_raw.split(b"\0")
            if raw and not raw.endswith(b"/") and not looks_secret(unicodedata.normalize("NFC", os.fsdecode(raw)))
        ]
        if visible:
            heaps = await asyncio.to_thread(_heap_paths, [os.fsdecode(raw) for raw in visible], root)
            if heaps:
                visible = [raw for raw in visible if os.fsdecode(raw) not in heaps]
        if has_live_index:
            await _git_bytes(root, ["add", "-u", "--sparse"], env=env)
        if visible:
            await _git_bytes(
                root,
                ["add", "--sparse", "--pathspec-from-file=-", "--pathspec-file-nul"],
                given=b"\0".join(visible) + b"\0",
                env=env,
            )
        observed_tree = (await _git_bytes(root, ["write-tree"], env=env)).decode("ascii", "replace").strip()
        if observed_tree != head:
            return None
        # Transfer scratch cleanup to the worker thread so cancellation cannot delete it mid-diff.
        handed_off = True
        return await asyncio.to_thread(
            _read_first_in_env, project, base, head, {"GIT_OBJECT_DIRECTORY": objects}, only, ignore, scratch
        )
    finally:
        if not handed_off:
            remove_folder(scratch)


async def changes_for(
    session: SessionSummary,
    *,
    db: Database,
    keeper: WorkKeeper,
    ignore_space: bool = False,
) -> dict[str, Any]:
    """Return `GET /api/sessions/{id}/changes` enriched with review metadata and canonical parts."""
    changes = await get_workspace_git_changes(session.workspace_path, ignore_space=ignore_space)
    record = keeper.record_of(session.id)
    refreshed = None
    if changes["is_git_repo"] and record is not None:
        refreshed = await keeper.look(session.id)
        record = keeper.record_of(session.id)
    tree = refreshed.tree if refreshed is not None and refreshed.is_repo else None
    comments = [item.model_dump() for item in await db.list_line_comments(session.id, pending_only=True)]
    review_payload: dict[str, Any] | None = None
    if record is not None and record.review is not None:
        # With no engine, Git can supply the tree. A failed refresh leaves it unknown.
        if changes["is_git_repo"] and record.review.tree:
            if tree is None:
                if not keeper._engine.is_there:
                    tree = await _ephemeral_tree(session.workspace_path)
            elif keeper.live(session.id).is_stale or record.review.tree != tree:
                tree = await _ephemeral_tree(session.workspace_path)
        stale = bool(record.review.is_stale or tree is None or record.review.tree != tree)
        review_payload = record.review.model_copy(update={"is_stale": stale}).model_dump()

    guard_findings = (
        [item.model_dump() for item in record.guard_findings]
        if tree is not None and record is not None and record.guard_tree == tree
        else []
    )

    read_first_payload: dict[str, Any] | None = None
    if tree is not None and record is not None:
        rf = await keeper.ensure_read_first(session)
        if rf is not None and rf.tree == tree:
            read_first_payload = rf.model_dump()

    parts_by_path: dict[str, dict[str, Any]] = {}
    ws_prefix = ""
    if changes["is_git_repo"]:
        _, ws_prefix = await _workspace_prefix(session.workspace_path)
        if keeper._engine.is_there:
            try:
                answer = await keeper._engine.ask("parts", path=session.workspace_path)
                if answer.get("is_repo"):
                    parts_by_path = {entry["path"]: entry for entry in answer.get("files") or ()}
            except EngineProblem as exc:
                logger.info("Parts unavailable for %s: %s", session.id, exc)

    fine_marks = record.fine_marks if record is not None else {}
    excluded_map = {
        path: set(ids)
        for path, ids in (record.excluded_parts if record is not None else {}).items()
        if ids
    }

    for file in changes["files"]:
        rel_path = file["path"]
        # `None` when nobody took notes, as in a session from before there were any.
        file["is_own"] = keeper.is_own(session, rel_path)
        if not changes["is_git_repo"] or looks_secret(rel_path):
            file["content_hash"] = None
            file["is_fine"] = False
            file["parts"] = []
            continue
        repo_path = _join_prefix(ws_prefix, rel_path)
        part_entry = parts_by_path.get(repo_path)
        if part_entry is not None:
            content_hash = part_entry.get("content_hash")
            raw_parts = part_entry.get("parts") or []
        else:
            content_hash = await asyncio.to_thread(_safe_content_hash, session.workspace_path, rel_path)
            raw_parts = []
        excluded_ids = excluded_map.get(repo_path, set())
        file["content_hash"] = content_hash
        file["is_fine"] = bool(content_hash is not None and fine_marks.get(repo_path) == content_hash)
        file["parts"] = [
            {
                "id": part["id"],
                "header": part["header"],
                "old_start": part["old_start"],
                "old_count": part["old_count"],
                "new_start": part["new_start"],
                "new_count": part["new_count"],
                "excluded": part["id"] in excluded_ids,
            }
            for part in raw_parts
        ]

    changes["tree"] = tree
    changes["guard_findings"] = guard_findings
    changes["read_first"] = read_first_payload
    changes["review"] = review_payload
    changes["comments"] = comments
    return changes


async def undo_part(
    session: SessionSummary,
    *,
    path: str,
    part_id: str,
    expected_hash: str | None,
    agent: AgentRunner,
    keeper: WorkKeeper,
) -> dict[str, Any]:
    """Save a `part-{undo_id}` snapshot and reverse one canonical hunk."""
    clean_path = clean_rel_path(session.workspace_path, path)
    if looks_secret(clean_path):
        raise ReviewForbidden(words.SECRET_FILE_PARTS)
    if agent.is_running(session.id):
        raise ReviewConflict(words.AGENT_RUNNING_UNDO)
    ws_real = os.path.realpath(session.workspace_path)
    for other in await agent.db.list_sessions():
        if (
            other.id != session.id
            and os.path.realpath(other.workspace_path) == ws_real
            and agent.is_running(other.id)
        ):
            raise ReviewConflict(f"“{other.title}” is working in this folder. Stop it first.")
    actual_hash = await asyncio.to_thread(file_content_hash, session.workspace_path, clean_path)
    if actual_hash != expected_hash:
        raise ReviewConflict(words.PART_CHANGED)
    if expected_hash is None:
        raise ReviewConflict(words.PART_DELETED_WHOLE)
    if not keeper._engine.is_there:
        raise ReviewConflict(words.NO_ENGINE)
    if keeper.record_of(session.id) is None:
        await keeper.created(session)
    worktree_root, ws_prefix = await _workspace_prefix(session.workspace_path)
    repo_path = _join_prefix(ws_prefix, clean_path)

    before_parts: list[tuple[bytes, int, str]] = []
    record = keeper.record_of(session.id)
    if worktree_root is not None and record is not None and record.excluded_parts.get(repo_path):
        before_parts = await git_work.canonical_part_keys(worktree_root, repo_path)

    undo_id = uuid.uuid4().hex[:12]
    undo_ref = f"part-{undo_id}"
    snapshot = await git_work.take_snapshot(session.workspace_path, session.id, undo_ref)
    if snapshot is None:
        raise ReviewConflict(words.COULD_NOT_SAVE_UNDO)
    try:
        answer = await keeper._engine.ask(
            "undo_part",
            path=session.workspace_path,
            file=repo_path,
            part_id=part_id,
            expected_hash=expected_hash,
        )
    except EngineProblem as exc:
        # The engine may have applied the change before its reply was lost.
        raise ReviewConflict(f"{exc} The undo copy is {undo_ref}.") from exc  # words: draft

    record = keeper.record_of(session.id)
    if record is not None:
        if repo_path in record.excluded_parts:
            remaining_ids = {part["id"] for part in (answer.get("parts") or ())}
            remaining = _shift_excluded_after_undo(
                record.excluded_parts[repo_path], part_id, before_parts, remaining_ids
            )
            if remaining:
                record.excluded_parts[repo_path] = remaining
            else:
                del record.excluded_parts[repo_path]
            if not record.excluded_parts and record.left_out():
                record.not_landed = None
                record.landing_reason = None
        new_hash = answer.get("content_hash")
        if repo_path in record.fine_marks and record.fine_marks[repo_path] != new_hash:
            del record.fine_marks[repo_path]
        await keeper.save(session.id)

    updated_changes = await changes_for(session, db=agent.db, keeper=keeper)
    fresh = await agent.db.get_session(session.id) or session
    work = keeper.work_for(agent.with_status(fresh))
    return {
        "work": work.model_dump(),
        "files": updated_changes["files"],
        "undo_ref": undo_ref,
    }


def _shift_excluded_after_undo(
    excluded_ids: list[str],
    undone_id: str,
    before_parts: list[tuple[bytes, int, str]],
    remaining_ids: set[str],
) -> list[str]:
    """Shift excluded occurrence indexes down after undoing an earlier duplicate hunk."""
    by_id = {pid: (key, occ) for key, occ, pid in before_parts}
    undone = by_id.get(undone_id)
    updated: list[str] = []
    for old_id in excluded_ids:
        if old_id == undone_id:
            continue
        new_id = old_id
        if undone is not None and old_id in by_id:
            old_key, old_occ = by_id[old_id]
            if old_key == undone[0] and old_occ > undone[1]:
                new_id = git_work._part_id(old_key, old_occ - 1)
        if new_id in remaining_ids and new_id not in updated:
            updated.append(new_id)
    return updated


def _shift_excluded_after_commit(
    current_ids: list[str],
    committed_excluded: set[str],
    before_parts: list[tuple[bytes, int, str]],
    remaining_ids: set[str],
) -> list[str]:
    """Shift excluded occurrence indexes down after committing earlier duplicate hunks."""
    by_id = {pid: (key, occ) for key, occ, pid in before_parts}
    updated: list[str] = []
    for old_id in current_ids:
        new_id = old_id
        if old_id in by_id:
            old_key, old_occ = by_id[old_id]
            committed_before = sum(
                1 for key, occ, pid in before_parts
                if key == old_key and occ < old_occ and pid not in committed_excluded
            )
            if committed_before:
                new_id = git_work._part_id(old_key, old_occ - committed_before)
        if new_id in remaining_ids and new_id not in updated:
            updated.append(new_id)
    return updated


async def part_keys_for_excluded(
    workspace_path: str,
    excluded_parts: Mapping[str, Sequence[str]] | None,
    *,
    only: Collection[str] | None = None,
) -> dict[str, list[tuple[bytes, int, str]]]:
    """Snapshot canonical part keys for excluded paths that participate in the upcoming commit."""
    if not excluded_parts:
        return {}
    only_set = set(only) if only is not None else None
    paths = [
        path for path, ids in excluded_parts.items()
        if ids and (only_set is None or path in only_set)
    ]
    if not paths:
        return {}
    worktree_root, _ = await _workspace_prefix(workspace_path)
    if worktree_root is None:
        return {}
    return {
        path: await git_work.canonical_part_keys(worktree_root, path)
        for path in paths
    }


async def shift_excluded_after_commit(
    session_id: str,
    *,
    workspace_path: str,
    before_keys: Mapping[str, list[tuple[bytes, int, str]]],
    committed_excluded: Mapping[str, Sequence[str]],
    keeper: WorkKeeper,
) -> None:
    """Re-index remaining `excluded_parts` IDs after committing earlier identical hunks."""
    if not before_keys:
        return
    record = keeper.record_of(session_id)
    if record is None:
        return
    worktree_root, _ = await _workspace_prefix(workspace_path)
    if worktree_root is None:
        return
    changed = False
    for repo_path, before_parts in before_keys.items():
        current = record.excluded_parts.get(repo_path)
        if not current:
            continue
        remaining_ids = await git_work.canonical_part_ids(worktree_root, repo_path)
        updated = _shift_excluded_after_commit(
            current,
            set(committed_excluded.get(repo_path, ())),
            before_parts,
            remaining_ids,
        )
        if updated != current:
            changed = True
            if updated:
                record.excluded_parts[repo_path] = updated
            else:
                del record.excluded_parts[repo_path]
    if changed:
        if not record.excluded_parts and record.left_out():
            record.not_landed = None
            record.landing_reason = None
        await keeper.save(session_id)
        keeper.tell(session_id)


async def set_part_included(
    session: SessionSummary,
    *,
    path: str,
    part_id: str,
    included: bool,
    keeper: WorkKeeper,
) -> dict[str, Any]:
    """Include or leave out one canonical part from commits and merges."""
    clean_path = clean_rel_path(session.workspace_path, path)
    if looks_secret(clean_path):
        raise ReviewForbidden(words.SECRET_FILE_PARTS)
    if not included and keeper.live(session.id).landing is not None:
        raise ReviewConflict(words.PART_LANDING_IN_PROGRESS)
    if keeper.record_of(session.id) is None:
        await keeper.created(session)
    record = keeper.record_of(session.id)
    if record is None:
        raise ReviewConflict(words.NOT_OFFERED)
    worktree_root, ws_prefix = await _workspace_prefix(session.workspace_path)
    if worktree_root is None:
        raise ReviewConflict(words.NO_ENGINE)
    repo_path = _join_prefix(ws_prefix, clean_path)

    if not included:
        known_ids: set[str] | None = None
        if keeper._engine.is_there:
            try:
                answer = await keeper._engine.ask("parts", path=session.workspace_path, file=repo_path)
                found = next(
                    (entry for entry in (answer.get("files") or ()) if entry.get("path") == repo_path),
                    None,
                )
                known_ids = {part["id"] for part in (found.get("parts") or ())} if found else set()
            except EngineProblem:
                known_ids = None
        if known_ids is None:
            known_ids = await git_work.canonical_part_ids(worktree_root, repo_path)
        if keeper.live(session.id).landing is not None:
            raise ReviewConflict(words.PART_LANDING_IN_PROGRESS)
        if part_id not in known_ids:
            raise ReviewConflict(words.PART_NOT_FOUND)
        current = record.excluded_parts.setdefault(repo_path, [])
        if part_id not in current:
            current.append(part_id)
    elif repo_path in record.excluded_parts:
        remaining = [pid for pid in record.excluded_parts[repo_path] if pid != part_id]
        if remaining:
            record.excluded_parts[repo_path] = remaining
        else:
            del record.excluded_parts[repo_path]
        if not record.excluded_parts and record.left_out():
            record.not_landed = None
            record.landing_reason = None

    await keeper.save(session.id)
    keeper.tell(session.id)
    return {"excluded_parts": {key: list(value) for key, value in record.excluded_parts.items()}}


async def set_fine(
    session: SessionSummary,
    *,
    path: str,
    content_hash: str,
    fine: bool,
    keeper: WorkKeeper,
) -> dict[str, Any]:
    """Mark or unmark a file as fine in `WorkRecord.fine_marks` for this exact content hash."""
    clean_path = clean_rel_path(session.workspace_path, path)
    if looks_secret(clean_path):
        raise ReviewForbidden(words.SECRET_FILE_PARTS)
    if keeper.record_of(session.id) is None:
        await keeper.created(session)
    record = keeper.record_of(session.id)
    if record is None:
        raise ReviewConflict(words.NOT_OFFERED)
    actual_hash = await asyncio.to_thread(file_content_hash, session.workspace_path, clean_path)
    if actual_hash != content_hash:
        raise ReviewConflict(words.NOT_FINE_CHANGED)
    _, ws_prefix = await _workspace_prefix(session.workspace_path)
    repo_path = _join_prefix(ws_prefix, clean_path)
    if fine:
        record.fine_marks[repo_path] = actual_hash
    else:
        record.fine_marks.pop(repo_path, None)
    await keeper.save(session.id)
    return {"path": clean_path, "is_fine": fine, "content_hash": actual_hash}


# ------------------------------------------------------------ second-agent review


async def _ephemeral_tree(workspace_path: str) -> str | None:
    """Compute a non-secret working tree OID without touching `.git/index` or `.git/objects`."""
    scratch: str | None = None
    try:
        top = await git_run.ask(workspace_path, "rev-parse", "--show-toplevel")
        if not top:
            return None
        dirs = (
            await _git_bytes(top, ["rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"])
        ).splitlines()
        if len(dirs) < 2:
            return None
        git_dir, common_dir = os.fsdecode(dirs[0]), os.fsdecode(dirs[1])
        scratch = tempfile.mkdtemp(prefix="hg-tree-")
        objects = os.path.join(scratch, "objects")
        info_dir = os.path.join(objects, "info")
        os.makedirs(info_dir, exist_ok=True)
        with open(os.path.join(info_dir, "alternates"), "w", encoding="utf-8", newline="\n") as alternates:
            alternates.write(f"{common_dir}/objects\n")
        index_path = os.path.join(scratch, "index")
        live_index = os.path.join(git_dir, "index")
        has_live_index = os.path.isfile(live_index)
        if has_live_index:
            await asyncio.to_thread(shutil.copy2, live_index, index_path)
        env = {"GIT_OBJECT_DIRECTORY": objects, "GIT_INDEX_FILE": index_path}
        if has_live_index:
            await _clear_hiding_flags(top, env)
            await _remove_secret_index_entries(top, env)
        untracked_raw = await _git_bytes(top, ["ls-files", "-o", "--exclude-standard", "-z"], env=env)
        visible = [
            raw for raw in untracked_raw.split(b"\0")
            if raw and not raw.endswith(b"/") and not looks_secret(unicodedata.normalize("NFC", os.fsdecode(raw)))
        ]
        if visible:
            heaps = await asyncio.to_thread(_heap_paths, [os.fsdecode(raw) for raw in visible], top)
            if heaps:
                visible = [raw for raw in visible if os.fsdecode(raw) not in heaps]
        if has_live_index:
            await _git_bytes(top, ["add", "-u", "--sparse"], env=env)
        if visible:
            await _git_bytes(
                top,
                ["add", "--sparse", "--pathspec-from-file=-", "--pathspec-file-nul"],
                given=b"\0".join(visible) + b"\0",
                env=env,
            )
        tree = (await _git_bytes(top, ["write-tree"], env=env)).decode("ascii", "replace").strip()
        return tree or None
    except (OSError, GitProblem):
        return None
    finally:
        if scratch is not None:
            remove_folder(scratch)


def _trim_chars(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _clean_single_line(text: str, limit: int) -> str:
    cleaned = words.strip_escapes(text)
    return _trim_chars(cleaned, limit)


def _scrub_clean_single_line(text: str, scrub: Callable[[str], str], limit: int) -> str:
    # Scrub before and after stripping escapes so ANSI codes inside a secret cannot bypass masking.
    cleaned = words.strip_escapes(scrub(text))
    return _trim_chars(scrub(cleaned), limit)


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    stripped = raw.strip()
    if not stripped:
        return None
    candidates = [stripped]
    for match in _CODE_FENCE_RE.finditer(stripped):
        candidates.append(match.group(1).strip())
    for candidate in candidates:
        try:
            loaded = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(loaded, dict) and ("summary" in loaded or "notes" in loaded):
            return loaded
    decoder = json.JSONDecoder()
    for index, ch in enumerate(stripped):
        if ch != "{":
            continue
        try:
            loaded, _ = decoder.raw_decode(stripped[index:])
        except ValueError:
            continue
        if isinstance(loaded, dict) and ("summary" in loaded or "notes" in loaded):
            return loaded
    return None


def parse_review_response(
    raw: str,
    *,
    scrub: Callable[[str], str],
) -> tuple[str, list[ReviewNote]]:
    """Parse reviewer output into a scrubbed summary and bounded inline notes."""
    parsed = _extract_json_object(raw)
    if parsed is not None:
        raw_summary = parsed.get("summary")
        if isinstance(raw_summary, str) and raw_summary.strip():
            # Scrub before truncating so a cut cannot leave a partial secret prefix.
            summary = _scrub_clean_single_line(raw_summary, scrub, _MAX_REVIEW_SUMMARY_CHARS)
        else:
            summary = ""
        notes: list[ReviewNote] = []
        raw_notes = parsed.get("notes")
        if isinstance(raw_notes, list):
            for item in raw_notes:
                if not isinstance(item, dict):
                    continue
                raw_path = item.get("path")
                raw_text = item.get("text")
                if not isinstance(raw_path, str) or not isinstance(raw_text, str):
                    continue
                path = _scrub_clean_single_line(raw_path, scrub, _MAX_REVIEW_NOTE_PATH_CHARS)
                text = _scrub_clean_single_line(raw_text, scrub, _MAX_REVIEW_NOTE_TEXT_CHARS)
                if not path or not text:
                    continue
                raw_line = item.get("line")
                line = raw_line if isinstance(raw_line, int) and not isinstance(raw_line, bool) and raw_line >= 1 else None
                raw_kind = item.get("kind")
                kind = (
                    _scrub_clean_single_line(raw_kind, scrub, _MAX_REVIEW_NOTE_KIND_CHARS).lower()
                    if isinstance(raw_kind, str) and raw_kind.strip()
                    else "note"
                )
                notes.append(ReviewNote(path=path, line=line, kind=kind or "note", text=text))
                if len(notes) >= _MAX_REVIEW_NOTES:
                    break
        if not summary:
            summary = words.REVIEW_EMPTY_REPLY if not notes else f"Found {len(notes)} review note{'s' if len(notes) != 1 else ''}."
        return summary, notes

    plain = _scrub_clean_single_line(raw, scrub, _MAX_REVIEW_SUMMARY_CHARS)
    return (plain or words.REVIEW_EMPTY_REPLY), []


def build_review_prompt(
    *,
    agreed: Agreed | None,
    fallback_task: str,
    files: list[dict[str, Any]],
    read_first_data: ReadFirst | None,
    guard_findings: list[GuardFinding],
    scrub: Callable[[str], str],
) -> str:
    """Build a bounded, scrubbed, read-only review prompt comparing changes against the task."""
    sections = [
        "You are doing a read-only code review of the changes against the agreed task.",
        "Do not edit files, run commands, or ask questions. Reply with JSON only, no markdown fences:",
        (
            '{"summary": "One plain sentence saying whether the changes match the task and any main gap.", '
            '"notes": [{"path": "relative/path", "line": 42, "kind": "gap|bug|risk|test|note", '
            '"text": "One short plain sentence."}]}'
        ),
        "If there are no issues, return an empty notes list.",
    ]
    goal = (agreed.goal if agreed is not None else "").strip()
    if goal:
        sections.append("Task goal:\n" + _trim_chars(scrub(goal), _MAX_TASK_CHARS))
    elif fallback_task.strip():
        sections.append("Task goal:\n" + _trim_chars(scrub(fallback_task.strip()), _MAX_TASK_CHARS))
    else:
        sections.append("Task goal:\nNo agreed goal was recorded.")

    if agreed is not None and agreed.decisions:
        decisions = "\n".join(f"- {scrub(item)}" for item in agreed.decisions if item.strip())
        if decisions:
            sections.append("Decisions:\n" + decisions)
    if agreed is not None and agreed.boundaries:
        boundaries = "\n".join(f"- {scrub(item)}" for item in agreed.boundaries if item.strip())
        if boundaries:
            sections.append("Boundaries:\n" + boundaries)
    if agreed is not None and agreed.checks:
        checks = ", ".join(scrub(name) for name in agreed.checks if name.strip())
        if checks:
            sections.append("Chosen checks:\n" + checks)

    if read_first_data is not None and (read_first_data.places or read_first_data.touches):
        highlights: list[str] = []
        for touch in read_first_data.touches[:12]:
            highlights.append(f"- [{touch.kind}] {scrub(touch.path)}:{touch.line} {scrub(touch.detail)}".rstrip())
        for place in read_first_data.places[:12]:
            highlights.append(f"- {scrub(place.path)}:{place.first}-{place.last} {scrub(place.reason)}".rstrip())
        if highlights:
            sections.append("Read-first highlights:\n" + "\n".join(highlights))

    if guard_findings:
        items = [
            f"- {scrub(f.path)}:{f.after_line or f.before_line or 0} ({scrub(f.kind)}, {'blocked' if f.clear else 'warning'}): {scrub(f.fact)}"
            for f in guard_findings[:20]
        ]
        sections.append("Test-guard findings:\n" + "\n".join(items))

    diff_blocks: list[str] = []
    used = 0
    for entry in files[:_MAX_FILES_IN_PROMPT]:
        path = scrub(str(entry["path"]))
        status = str(entry.get("status") or "M")
        raw_diff = str(entry.get("diff") or "")
        safe_diff = _trim_chars(scrub(raw_diff), _MAX_FILE_DIFF_CHARS)
        block = f"--- {path} ({status}) ---\n{safe_diff}"
        if diff_blocks and used + len(block) > _MAX_PROMPT_DIFF_CHARS:
            remaining = len(files) - len(diff_blocks)
            diff_blocks.append(f"[Omitted {remaining} more file(s) to keep review prompt bounded.]")
            break
        diff_blocks.append(block)
        used += len(block)
    else:
        if len(files) > _MAX_FILES_IN_PROMPT:
            diff_blocks.append(f"[Omitted {len(files) - _MAX_FILES_IN_PROMPT} more file(s) to keep review prompt bounded.]")

    sections.append("Changes:\n" + "\n\n".join(diff_blocks))
    return scrub("\n\n".join(sections))


class _ReadOnlyRunner:
    """Minimal runner stub satisfying driver taint checks without recording outcomes."""

    outcomes = None

    def tainted_by(self, session_id: str) -> list[str]:
        return []

    async def _wait_pending_taint(self, session_id: str) -> None:
        return


class _ReviewTurn:
    """Isolated read-only turn sink for second-agent reviews.

    Never writes messages or tool steps into the session database or WebSocket stream,
    and unconditionally denies tool approvals, questions, and key requests.
    """

    def __init__(
        self,
        session: SessionSummary,
        scrub: Callable[[str], str] | None = None,
    ) -> None:
        self.session = session
        self._runner = _ReadOnlyRunner()
        self._steps: dict[str, Any] = {}
        self._scrub = scrub
        self._chunks: list[str] = []
        self._length = 0
        # Nobody waits for a pointer here, so no times are kept.
        self.timeline = None

    @property
    def folder(self) -> str:
        return self.session.workspace_path

    @property
    def has_spoken(self) -> bool:
        return bool(self.text.strip())

    @property
    def text(self) -> str:
        return "".join(self._chunks)

    def begins(self, session: SessionSummary) -> None:
        return

    def close_prompt(self) -> None:
        return

    async def status(self, state: str, detail: str) -> None:
        return

    async def think(self, detail: str) -> None:
        return

    async def say(self, detail: str) -> None:
        if not detail or self._length >= _MAX_REVIEW_OUTPUT_CHARS:
            return
        piece = detail[: _MAX_REVIEW_OUTPUT_CHARS - self._length]
        self._chunks.append(piece)
        self._length += len(piece)

    async def new_paragraph(self) -> None:
        if self._chunks and not self._chunks[-1].endswith("\n\n") and self._length < _MAX_REVIEW_OUTPUT_CHARS:
            self._chunks.append("\n\n")
            self._length += 2

    def suggest(self, text: str) -> None:
        return

    def given_folder(self) -> None:
        return None

    def is_given(self, name: str, paths: Sequence[Any]) -> bool:
        return False

    def guard_settings(self) -> GuardSettings:
        return GuardSettings()

    def is_guard_saved(self) -> bool:
        return False

    async def keep_emptied(self, guard: Any) -> bool:
        return False

    def has_step(self, id: str) -> bool:
        return False

    def parent_of(self, id: str) -> str | None:
        return None

    async def attach_parent(
        self, id: str, parent_call_id: str | None, helper_name: str | None = None
    ) -> bool:
        return False

    async def step(self, *args: Any, **kwargs: Any) -> None:
        return

    async def step_output(self, id: str, detail: str) -> None:
        return

    async def end_step(self, *args: Any, **kwargs: Any) -> None:
        return

    async def refuse_step(self, id: str, why: str, *, reason: str = "Blocked") -> None:
        return

    async def plan(self, steps: list[Any]) -> None:
        return

    async def session_now(self) -> SessionSummary:
        return self.session

    async def may(
        self,
        id: str,
        *,
        command: str | None = None,
        why: str = "",
        always_ask: bool = False,
        folder: str = "",
        review: str = "helper",
    ) -> bool:
        return False

    async def answer_to(self, *args: Any, **kwargs: Any) -> str:
        return ""

    async def ask_for_key(self, name: str, why: str, who: str | None = None) -> str:
        return "Read-only review cannot request keys."

    def scrub_text(self, text: str) -> str:
        if not text:
            return text
        cleaned = self._scrub(text) if self._scrub is not None else text
        return _redact_review_secrets(cleaned)

    async def approve_outer_proxy_call(self, *args: Any, **kwargs: Any) -> bool:
        return False

    async def call_proxy_tool(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        return "Read-only review cannot use external tools or skills.", True

    def has_change(self, id: str) -> bool:
        # Skip disk reads when drivers attempt diff previews for rejected tool calls.
        return True

    async def settle(self, *args: Any, **kwargs: Any) -> None:
        return


class _ActiveReview:
    def __init__(self, session_id: str, agent_id: str, tree: str, folders: tuple[str, ...]) -> None:
        self.session_id = session_id
        self.agent_id = agent_id
        self.tree = tree
        self.folders = folders
        self.task: asyncio.Task[None] | None = None


class WorkReviewer:
    """Runs bounded read-only second-agent reviews and broadcasts `review_updated`."""

    def __init__(self, agent: AgentRunner, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._keeper = keeper
        self._runs: dict[str, _ActiveReview] = {}
        self._locks: dict[str, list[Any]] = {}
        self._generations: dict[str, int] = {}
        self._next_gen = 0
        self._closing: set[asyncio.Task[Any]] = set()
        self._needs_cancel_save: set[str] = set()
        self._attach_keeper()

    def _attach_keeper(self) -> None:
        """Hook keeper lifecycle methods without modifying `work_keeper.py` or `main.py`."""
        keeper = self._keeper
        reviewers: weakref.WeakSet[WorkReviewer] | None = getattr(keeper, "_hg_reviewers", None)
        if reviewers is not None:
            reviewers.add(self)
            return
        reviewers = weakref.WeakSet([self])
        keeper._hg_reviewers = reviewers  # type: ignore[attr-defined]

        base_forget = getattr(keeper.forget, "__hg_base__", keeper.forget)
        base_pause = getattr(keeper.pause, "__hg_base__", keeper.pause)
        base_resume = getattr(keeper.resume, "__hg_base__", keeper.resume)
        base_close = getattr(keeper.close, "__hg_base__", keeper.close)

        def forget(session_id: str) -> None:
            for rev in list(reviewers):
                rev._cancel_detached(session_id, clear_record_state=False)
            base_forget(session_id)

        def pause(session_id: str) -> None:
            for rev in list(reviewers):
                rev._cancel_detached(session_id, clear_record_state=True)
            base_pause(session_id)

        def resume(session_id: str) -> None:
            base_resume(session_id)
            for rev in list(reviewers):
                rev._schedule_orphan_clear(session_id)

        async def close() -> None:
            for rev in list(reviewers):
                await rev.close()
            await base_close()

        forget.__hg_base__ = base_forget  # type: ignore[attr-defined]
        pause.__hg_base__ = base_pause  # type: ignore[attr-defined]
        resume.__hg_base__ = base_resume  # type: ignore[attr-defined]
        close.__hg_base__ = base_close  # type: ignore[attr-defined]
        keeper.forget = forget  # type: ignore[method-assign]
        keeper.pause = pause  # type: ignore[method-assign]
        keeper.resume = resume  # type: ignore[method-assign]
        keeper.close = close  # type: ignore[method-assign]

    def _bump_generation(self, session_id: str) -> int:
        self._next_gen += 1
        self._generations[session_id] = self._next_gen
        return self._next_gen

    def _track_closing(self, task: asyncio.Task[Any]) -> None:
        self._closing.add(task)

        def _done(finished: asyncio.Task[Any]) -> None:
            self._closing.discard(finished)
            if not finished.cancelled():
                with suppress(Exception):
                    finished.exception()

        task.add_done_callback(_done)

    def _cancel_detached(self, session_id: str, *, clear_record_state: bool) -> None:
        self._bump_generation(session_id)
        self._generations.pop(session_id, None)
        active = self._runs.pop(session_id, None)
        if active is not None and active.task is not None and not active.task.done():
            active.task.cancel()
            self._track_closing(active.task)
        if clear_record_state:
            record = self._keeper.record_of(session_id)
            if record is not None and record.review is not None and record.review.state == "running":
                record.review = record.review.model_copy(
                    update={"state": "cancelled", "summary": "", "notes": []}
                )
                self._needs_cancel_save.add(session_id)
        else:
            self._needs_cancel_save.discard(session_id)

    def _schedule_orphan_clear(self, session_id: str) -> None:
        record = self._keeper.record_of(session_id)
        needs_clear = session_id in self._needs_cancel_save or (
            record is not None
            and record.review is not None
            and record.review.state == "running"
            and session_id not in self._runs
        )
        if not needs_clear:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._persist_orphan_cancelled(session_id))
        self._track_closing(task)

    async def _persist_orphan_cancelled(self, session_id: str) -> None:
        async with self._session_lock(session_id):
            if session_id in self._runs:
                self._needs_cancel_save.discard(session_id)
                return
            record = self._keeper.record_of(session_id)
            if record is None or record.review is None:
                self._needs_cancel_save.discard(session_id)
                return
            if session_id not in self._needs_cancel_save and record.review.state != "running":
                return
            self._needs_cancel_save.discard(session_id)
            session = await self._agent.db.get_session(session_id)
            if session is None:
                return
            stale = bool(
                record.review.is_stale
                or await self._safe_is_stale(session, record, record.review.tree, fallback=False)
            )
            cancelled = ChangeReview(
                state="cancelled",
                agent_id=record.review.agent_id,
                tree=record.review.tree,
                is_stale=stale,
                summary="",
                notes=[],
            )
            await self._save_and_broadcast(session_id, record, cancelled)

    async def reconcile_startup(self) -> None:
        """Mark any persisted `running` reviews with no active task as cancelled on startup."""
        for session_id, record in list(self._keeper.records.items()):
            if (
                record.review is None
                or record.review.state != "running"
                or session_id in self._runs
            ):
                continue
            try:
                await self._persist_orphan_cancelled(session_id)
            except Exception as exc:
                logger.warning(
                    "Could not reconcile interrupted review for %s (%s)",
                    session_id,
                    type(exc).__name__,
                )

    async def cancel_session(self, session_id: str) -> None:
        """Cancel and await any active review for `session_id`."""
        self._bump_generation(session_id)
        self._generations.pop(session_id, None)
        async with self._session_lock(session_id):
            self._needs_cancel_save.discard(session_id)
            await self._cancel_active(session_id)

    async def close(self) -> None:
        """Cancel all active reviews and wait for driver cleanup before shutdown."""
        for session_id in list(self._runs):
            self._cancel_detached(session_id, clear_record_state=False)
        pending = {task for task in self._closing if not task.done()}
        if pending:
            await asyncio.wait(pending, timeout=_REVIEW_CANCEL_WAIT_SECONDS)

    @asynccontextmanager
    async def _session_lock(self, session_id: str) -> AsyncIterator[None]:
        entry = self._locks.get(session_id)
        if entry is None:
            entry = [asyncio.Lock(), 0]
            self._locks[session_id] = entry
        entry[1] += 1
        try:
            async with entry[0]:
                yield
        finally:
            entry[1] -= 1
            if entry[1] == 0 and self._locks.get(session_id) is entry:
                del self._locks[session_id]

    def _secret_folders(self, session: SessionSummary, record: WorkRecord | None) -> tuple[str, ...]:
        candidates = (session.workspace_path, session.copy_of, record.project if record else None)
        return tuple(dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder)))

    async def _scrubber(self, session: SessionSummary, folders: tuple[str, ...]) -> Callable[[str], str]:
        if not self._agent.nets.knows(session.id) and folders:
            await self._agent.nets.begin(session.id, *folders)
        merged = await _fresh_values(folders) if folders else Values()
        _merge_net_values(merged, self._agent.nets, session.id)
        if await self._agent.db.get_session(session.id) is None:
            self._agent.nets.forget(session.id)
            raise ReviewMissing()

        def scrub(text: str) -> str:
            cleaned = str(self._agent.nets.out_of(session.id, merged.out_of(text)))
            return _redact_review_secrets(cleaned)

        return scrub

    async def _resolve_agent(self, session: SessionSummary, requested_agent_id: str | None) -> str:
        # Local sessions stay local unless the person explicitly supplies another agent_id.
        if requested_agent_id is None:
            if session.agent_id == LOCAL_AGENT:
                return LOCAL_AGENT
            infos = self._agent.agents.infos()
            if any(info.state == "checking" and info.kind != "api" for info in infos) and hasattr(
                self._agent.agents, "settled"
            ):
                infos = await self._agent.agents.settled()
            ready = [info for info in infos if info.state == "ready" and info.kind != "api"]
            other = next((info.id for info in ready if info.id != session.agent_id), None)
            if other is not None:
                return other
            same = next((info.id for info in ready if info.id == session.agent_id), None)
            if same is not None:
                return same
            raise ReviewConflict(words.NO_REVIEW_AGENT)

        if requested_agent_id == LOCAL_AGENT:
            return LOCAL_AGENT
        infos = self._agent.agents.infos()
        info = next((item for item in infos if item.id == requested_agent_id), None)
        if (info is None or info.state == "checking") and hasattr(self._agent.agents, "_checked"):
            try:
                known = await self._agent.agents._checked(requested_agent_id)
                info = known.info
            except AgentProblem as exc:
                raise ReviewConflict(str(exc)) from exc
        if info is None:
            raise ReviewConflict(words.AGENT_NOT_AVAILABLE)
        if info.kind == "api":
            raise ReviewConflict(info.detail or words.ENDPOINT_NOT_READY)
        if info.state != "ready":
            raise ReviewConflict(info.detail or words.NO_REVIEW_AGENT)
        return info.id

    async def _pick_local_model(self, session: SessionSummary) -> str:
        if session.agent_id == LOCAL_AGENT and session.model_id not in ("", "default"):
            return session.model_id
        loaded = await self._agent.lmstudio.get_loaded_models()
        if loaded:
            return loaded[0]
        model_id = await self._agent.lmstudio.default_model("")
        if not model_id:
            raise ReviewConflict(words.NO_LOCAL_MODEL)
        return model_id

    async def _current_tree(self, session: SessionSummary, record: WorkRecord | None, is_git_repo: bool) -> str | None:
        if is_git_repo:
            ephemeral = await _ephemeral_tree(session.workspace_path)
            if ephemeral is not None:
                return ephemeral
        if record is not None and record.facts is not None and record.facts.tree:
            return record.facts.tree
        return None

    async def _is_stale(self, session: SessionSummary, record: WorkRecord | None, review_tree: str) -> bool:
        if not review_tree:
            return False
        current = await _ephemeral_tree(session.workspace_path)
        if current is not None:
            return current != review_tree
        if record is not None and record.facts is not None and record.facts.tree:
            return record.facts.tree != review_tree
        return False

    async def _safe_is_stale(
        self,
        session: SessionSummary,
        record: WorkRecord | None,
        review_tree: str,
        *,
        fallback: bool = False,
    ) -> bool:
        try:
            return await self._is_stale(session, record, review_tree)
        except Exception as exc:
            logger.warning("Could not compute review staleness for %s (%s)", session.id, type(exc).__name__)
            return fallback

    async def _save_and_broadcast(self, session_id: str, record: WorkRecord, review: ChangeReview) -> bool:
        if self._keeper.is_paused(session_id) or self._keeper.record_of(session_id) is not record:
            return False
        if await self._agent.db.get_session(session_id) is None:
            return False
        async with self._keeper.live(session_id).saving:
            if self._keeper.is_paused(session_id) or self._keeper.record_of(session_id) is not record:
                return False
            # Copy inside `saving` so concurrent WorkAgreed writes are not overwritten.
            candidate = record.model_copy(update={"review": review})
            try:
                await self._agent.db.save_work(
                    session_id, candidate.model_dump_json(exclude_defaults=True)
                )
            except sqlite3.IntegrityError:
                return False
            record.review = review
        await self._agent.broadcaster.broadcast(
            session_id,
            {"type": "review_updated", "review": review.model_dump()},
        )
        return True

    async def _cancel_active(self, session_id: str) -> _ActiveReview | None:
        active = self._runs.pop(session_id, None)
        if active is None:
            return None
        task = active.task
        if task is not None and not task.done():
            task.cancel()
            self._track_closing(task)
            # `asyncio.wait` avoids cancelling `task` again on timeout or caller cancellation.
            await asyncio.wait({task}, timeout=_REVIEW_CANCEL_WAIT_SECONDS)
        return active

    async def start(self, session: SessionSummary, *, agent_id: str | None = None) -> ChangeReview:
        start_gen = self._generations.get(session.id, 0)
        target_agent_id = await self._resolve_agent(session, agent_id)
        local_model_id = await self._pick_local_model(session) if target_agent_id == LOCAL_AGENT else ""

        # Measure the tree before reading diffs so concurrent edits err on marking stale.
        ephemeral_tree = await _ephemeral_tree(session.workspace_path)
        changes = await get_workspace_git_changes(session.workspace_path)
        raw_files = list(changes.get("files") or ())
        if not raw_files:
            raise ReviewConflict(words.NO_CHANGES_TO_REVIEW)

        record = self._keeper.record_of(session.id)
        if record is None:
            await self._keeper.created(session)
            record = self._keeper.record_of(session.id)
        if record is None:
            raise ReviewMissing()

        if not record.is_copy:
            if record.root is None:
                scoped_files = []
            else:
                scoped_files = [f for f in raw_files if self._keeper.is_own(session, str(f["path"])) is True]
        else:
            scoped_files = raw_files
        if not scoped_files:
            raise ReviewConflict(words.NO_CHANGES_TO_REVIEW)
        review_files = [f for f in scoped_files if not looks_secret(str(f["path"]))]
        if not review_files:
            raise ReviewConflict(words.REVIEW_SECRET_ONLY)

        if self._generations.get(session.id, 0) != start_gen:
            raise ReviewConflict(words.REVIEW_SUPERSEDED)
        if self._keeper._engine.is_there and (
            record.facts is None or not record.facts.tree or self._keeper.live(session.id).is_stale
        ):
            await self._keeper.look(session.id)
        tree = (
            ephemeral_tree
            if ephemeral_tree is not None
            else (await self._current_tree(session, record, bool(changes.get("is_git_repo"))) or "")
        )

        folders = self._secret_folders(session, record)
        scrub = await self._scrubber(session, folders)

        fallback_task = ""
        if record.agreed is None or not record.agreed.goal.strip():
            messages = await self._agent.db.list_messages(session.id)
            first_user = next((m for m in messages if m.role == "user" and m.content.strip()), None)
            if first_user is not None:
                fallback_task = first_user.content

        read_first_data = (
            record.read_first
            if record.read_first is not None and (not tree or record.read_first.tree == tree)
            else None
        )
        prompt_text = build_review_prompt(
            agreed=record.agreed,
            fallback_task=fallback_task,
            files=review_files,
            read_first_data=read_first_data,
            guard_findings=active_guard_findings(record),
            scrub=scrub,
        )

        async with self._session_lock(session.id):
            if self._generations.get(session.id, 0) != start_gen:
                raise ReviewConflict(words.REVIEW_SUPERSEDED)
            if await self._agent.db.get_session(session.id) is None:
                raise ReviewMissing()
            live_record = self._keeper.record_of(session.id)
            if live_record is None or self._keeper.is_paused(session.id):
                raise ReviewMissing()
            gen = self._bump_generation(session.id)
            self._needs_cancel_save.discard(session.id)
            await self._cancel_active(session.id)
            if self._generations.get(session.id) != gen:
                raise ReviewConflict(words.REVIEW_SUPERSEDED)
            running = ChangeReview(
                state="running",
                agent_id=scrub(target_agent_id),
                tree=tree,
                is_stale=False,
                summary="",
                notes=[],
            )
            run = _ActiveReview(session.id, running.agent_id, tree, folders)
            self._runs[session.id] = run
            if not await self._save_and_broadcast(session.id, live_record, running):
                if self._runs.get(session.id) is run:
                    self._runs.pop(session.id, None)
                raise ReviewMissing()
            run.task = asyncio.create_task(
                self._run_review(
                    run,
                    session=session,
                    record=live_record,
                    target_agent_id=target_agent_id,
                    local_model_id=local_model_id,
                    prompt_text=prompt_text,
                ),
                name=f"hg-review-{session.id}",
            )
            return running

    async def cancel(self, session: SessionSummary) -> ChangeReview:
        self._bump_generation(session.id)
        async with self._session_lock(session.id):
            cancelled_run = await self._cancel_active(session.id)
            record = self._keeper.record_of(session.id)
            if cancelled_run is not None and record is not None:
                self._needs_cancel_save.discard(session.id)
                stale = await self._safe_is_stale(session, record, cancelled_run.tree, fallback=False)
                cancelled = ChangeReview(
                    state="cancelled",
                    agent_id=cancelled_run.agent_id,
                    tree=cancelled_run.tree,
                    is_stale=stale,
                    summary="",
                    notes=[],
                )
                await self._save_and_broadcast(session.id, record, cancelled)
                return cancelled
            if record is not None and record.review is not None:
                stale = bool(
                    record.review.is_stale
                    or await self._safe_is_stale(session, record, record.review.tree, fallback=False)
                )
                if record.review.state == "running":
                    self._needs_cancel_save.discard(session.id)
                    cancelled = ChangeReview(
                        state="cancelled",
                        agent_id=record.review.agent_id,
                        tree=record.review.tree,
                        is_stale=stale,
                        summary="",
                        notes=[],
                    )
                    await self._save_and_broadcast(session.id, record, cancelled)
                    return cancelled
                return record.review.model_copy(update={"is_stale": stale})
            return ChangeReview(state="idle")

    async def _run_review(
        self,
        run: _ActiveReview,
        *,
        session: SessionSummary,
        record: WorkRecord,
        target_agent_id: str,
        local_model_id: str,
        prompt_text: str,
    ) -> None:
        try:
            async with asyncio.timeout(_REVIEW_TIMEOUT_SECONDS):
                if target_agent_id == LOCAL_AGENT:
                    raw_text = await self._call_local_model(session, local_model_id, prompt_text)
                else:
                    turn_scrub = await self._scrubber(session, run.folders)
                    raw_text = await self._call_external_agent(
                        session, target_agent_id, prompt_text, scrub=turn_scrub
                    )
        except asyncio.CancelledError:
            raise
        except ReviewMissing:
            async with self._session_lock(run.session_id):
                if self._runs.get(run.session_id) is run:
                    self._runs.pop(run.session_id, None)
            return
        except TimeoutError:
            await self._finish_failed(run, session, record, words.REVIEW_TIMED_OUT)
            return
        except (AgentProblem, EngineError, LMStudioError, ReviewProblem) as exc:
            await self._finish_failed(run, session, record, str(exc) or words.REVIEW_FAILED)
            return
        except Exception as exc:
            logger.warning("Review failed for %s (%s)", session.id, type(exc).__name__)
            await self._finish_failed(run, session, record, words.REVIEW_FAILED)
            return

        if self._runs.get(run.session_id) is not run:
            return
        try:
            scrub = await self._scrubber(session, run.folders)
        except ReviewMissing:
            async with self._session_lock(run.session_id):
                if self._runs.get(run.session_id) is run:
                    self._runs.pop(run.session_id, None)
            return
        except Exception as exc:
            logger.warning("Review secret scan failed for %s (%s)", session.id, type(exc).__name__)
            await self._finish_failed(run, session, record, words.REVIEW_FAILED)
            return
        summary, notes = parse_review_response(raw_text, scrub=scrub)
        stale = await self._safe_is_stale(session, record, run.tree, fallback=False)
        done = ChangeReview(
            state="done",
            agent_id=scrub(run.agent_id),
            tree=run.tree,
            is_stale=stale,
            summary=summary,
            notes=notes,
        )
        async with self._session_lock(run.session_id):
            if self._runs.get(run.session_id) is not run:
                return
            self._runs.pop(run.session_id, None)
            try:
                await self._save_and_broadcast(run.session_id, record, done)
            except Exception as exc:
                logger.warning("Could not save review result for %s (%s)", run.session_id, type(exc).__name__)

    async def _finish_failed(
        self,
        run: _ActiveReview,
        session: SessionSummary,
        record: WorkRecord,
        message: str,
    ) -> None:
        if self._runs.get(run.session_id) is not run:
            return
        try:
            scrub = await self._scrubber(session, run.folders)
            safe_message = words.clean_error(scrub(message)) or words.REVIEW_FAILED
            safe_agent = scrub(run.agent_id)
        except ReviewMissing:
            async with self._session_lock(run.session_id):
                if self._runs.get(run.session_id) is run:
                    self._runs.pop(run.session_id, None)
            return
        except Exception:
            safe_message = words.REVIEW_FAILED
            safe_agent = str(self._agent.nets.out_of(run.session_id, run.agent_id))
        stale = await self._safe_is_stale(session, record, run.tree, fallback=False)
        failed = ChangeReview(
            state="failed",
            agent_id=safe_agent,
            tree=run.tree,
            is_stale=stale,
            summary=safe_message,
            notes=[],
        )
        async with self._session_lock(run.session_id):
            if self._runs.get(run.session_id) is not run:
                return
            self._runs.pop(run.session_id, None)
            try:
                await self._save_and_broadcast(run.session_id, record, failed)
            except Exception as exc:
                logger.warning("Could not save failed review for %s (%s)", run.session_id, type(exc).__name__)

    async def _call_local_model(
        self, session: SessionSummary, model_id: str, prompt_text: str, *, system: str | None = None
    ) -> str:
        await self._agent.lmstudio.look_for(model_id)
        messages = [
            {"role": "system", "content": system or _REVIEW_SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text},
        ]
        conv_id = f"review-{session.id}-{uuid.uuid4().hex[:8]}"
        if self._agent.lmstudio.is_ours(model_id):
            stream = self._agent.lmstudio.stream_chat_completion(
                model_id=model_id,
                messages=messages,
                tools=None,
                temperature=0.0,
                conversation=conv_id,
                effort=session.reasoning_effort,
                context_length=session.context_length,
            )
        else:
            stream = self._agent.lmstudio.stream_chat_completion(
                model_id=model_id,
                messages=messages,
                tools=None,
                temperature=0.0,
            )
        chunks: list[str] = []
        total = 0
        try:
            async with aclosing(stream) as events:  # type: ignore[type-var]
                async for event in events:
                    if event.kind == "content_delta" and event.text and total < _MAX_REVIEW_OUTPUT_CHARS:
                        piece = event.text[: _MAX_REVIEW_OUTPUT_CHARS - total]
                        chunks.append(piece)
                        total += len(piece)
                        if total >= _MAX_REVIEW_OUTPUT_CHARS:
                            break
        finally:
            if self._agent.lmstudio.is_ours(model_id):
                await asyncio.shield(self._agent.lmstudio.forget(conv_id))
        return "".join(chunks)

    async def _call_external_agent(
        self,
        session: SessionSummary,
        target_agent_id: str,
        prompt_text: str,
        *,
        scrub: Callable[[str], str] | None = None,
        model_id: str = "default",
        effort: str | None = None,
    ) -> str:
        review_session = session.model_copy(
            update={
                **({"reasoning_effort": effort} if effort else {}),
                "agent_id": target_agent_id,
                "model_id": model_id,
                "agent_mode": "ask",
                "bypass": False,
                "sandbox_policy": "read_only",
                "auto_approve": False,
            }
        )
        turn = _ReviewTurn(review_session, scrub=scrub)
        driver = await self._agent.agents.driver(target_agent_id, turn, None)  # type: ignore[arg-type]
        try:
            await driver.open()
            ending = await driver.prompt(prompt_text, [])
        finally:
            await asyncio.shield(driver.close())
        if ending.outcome == "error":
            raise AgentProblem(ending.detail or words.REVIEW_FAILED)
        if ending.outcome == "stopped":
            # Only explicit cancel() should yield CancelledError and write state="cancelled".
            raise AgentProblem(words.REVIEW_FAILED)
        return turn.text
