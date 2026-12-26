"""Review data for `GET /changes`, single-part actions, and file `fine` marks.

`WorkRecord.fine_marks` is the single store for `fine` marks so reading changes never
blocks on the engine when offline.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import stat
import tempfile
import unicodedata
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import git_run, git_work, words
from .engine import EngineProblem
from .files.hiding import looks_secret
from .git_run import GitProblem
from .models import SessionSummary
from .reading import Reading, read_first
from .reading.revisions import with_env
from .tools import get_workspace_git_changes
from .work import active_guard_findings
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


def _is_valid_ref(ref: str) -> bool:
    return bool(ref) and not ref.startswith("-") and "\n" not in ref and "\0" not in ref


def clean_rel_path(workspace_path: str | Path, raw: str) -> str:
    """Validate and normalize a relative path strictly inside `workspace_path`."""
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
    if parent_real != root_real and not parent_real.startswith(root_real + "/"):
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
    if parent_real != root_real and not parent_real.startswith(root_real + "/"):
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
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(full, flags)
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
    if ws_real.startswith(root_real + "/"):
        return root_real, ws_real[len(root_real) + 1 :] + "/"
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
            shutil.rmtree(scratch, ignore_errors=True)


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
        with open(os.path.join(info_dir, "alternates"), "w", encoding="utf-8") as alternates:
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
            shutil.rmtree(scratch, ignore_errors=True)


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
    guard_findings = [item.model_dump() for item in active_guard_findings(record)] if tree is not None else []
    review_payload: dict[str, Any] | None = None
    if record is not None and record.review is not None:
        stale = bool(record.review.is_stale or tree is None or record.review.tree != tree)
        review_payload = record.review.model_copy(update={"is_stale": stale}).model_dump()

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
        await git_run.ask(session.workspace_path, "update-ref", "-d", f"refs/hypergravity/{session.id}/{undo_ref}")
        raise ReviewConflict(str(exc)) from exc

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
            if not record.excluded_parts and record.not_landed and "left out in " in record.not_landed:
                record.not_landed = None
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
        if not record.excluded_parts and record.not_landed and "left out in " in record.not_landed:
            record.not_landed = None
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
        if not record.excluded_parts and record.not_landed and "left out in " in record.not_landed:
            record.not_landed = None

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
