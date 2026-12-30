"""Multi-repository session copies, commits, snapshots, rollback, and safe cleanup.

Creates side-by-side worktrees under `<copy_root>/<rel_path>` (attaching branch-tracked submodules
from `.git/modules`), runs `copy_setup.run_after_make` per copy, verifies blobs and modes before
reverting merged target branches, and keeps `git_merge._undo` reserved for `now == before`.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import os
import re
import stat
import tempfile
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import copy_setup, git_merge, git_work, platform
from .files.net import Nets
from .git_run import GitProblem, ask, do, in_words, run, start
from .git_run import end as _end_process
from .git_work import RestoredFile, _BRANCHES, _SNAPSHOTS, copies_folder, tip_of
from .models import RepoKind
from .multi_repos import _valid_branch_name, leads_away, parse_gitmodules, resolve_repo_path
from .projects import is_git_name, normalize_rel_path
from .starting import remove_folder

_NO_HOOKS: tuple[str, ...] = ("-c", "core.hooksPath=/dev/null")
_HEX_OID_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_VALID_MODES = frozenset({"100644", "100755", "120000", "160000"})
_UNREADABLE = object()


class RevertError(GitProblem):
    """Post-merge revert was refused or failed without overwriting user edits."""


class MultiCopy(BaseModel):
    copy_root: str
    folders: dict[str, str] = Field(default_factory=dict)
    setup_runs: dict[str, copy_setup.SetupRun] = Field(default_factory=dict)


class ManifestEntry(BaseModel):
    path: str
    before_mode: str | None = None
    before_oid: str | None = None
    after_mode: str | None = None
    after_oid: str | None = None


class CommitMultiResult(BaseModel):
    commits: dict[str, str] = Field(default_factory=dict)
    failed: dict[str, str] = Field(default_factory=dict)


class RepoRestore(BaseModel):
    repo_id: str
    name: str
    rel_path: str
    kind: RepoKind = "git"
    files: list[RestoredFile] = Field(default_factory=list)
    error: str | None = None


class MultiRestore(BaseModel):
    files: list[RestoredFile] = Field(default_factory=list)
    repos: list[RepoRestore] = Field(default_factory=list)


class MultiRemoved(BaseModel):
    only_there: str | None = None
    in_trash: bool = False
    removed: list[str] = Field(default_factory=list)
    kept: dict[str, str] = Field(default_factory=dict)


def _repo_id(repo: Any) -> str:
    return str(getattr(repo, "id"))


def _repo_name(repo: Any) -> str:
    return str(getattr(repo, "name", None) or getattr(repo, "rel_path", None) or _repo_id(repo))


def _repo_rel(repo: Any) -> str:
    return str(getattr(repo, "rel_path", "."))


def _repo_path(repo: Any) -> str:
    return str(getattr(repo, "path", "") or "")


def _repo_folder(repo: Any) -> str:
    return str(getattr(repo, "folder", None) or _repo_path(repo))


def _repo_kind(repo: Any) -> RepoKind:
    raw = str(getattr(repo, "kind", "git"))
    if raw in ("git", "submodule", "plain"):
        return raw  # type: ignore[return-value]
    return "git"


def _repo_read_only(repo: Any) -> bool:
    return bool(getattr(repo, "read_only", False))


def _repo_target(repo: Any) -> str | None:
    raw = getattr(repo, "target", None)
    return str(raw).strip() if raw and str(raw).strip() else None


def _repo_parent_id(repo: Any) -> str | None:
    raw = getattr(repo, "parent_repo_id", None)
    return str(raw) if raw else None


def _depths_by_id(repos: Sequence[Any]) -> dict[str, int]:
    by_id = {_repo_id(repo): repo for repo in repos}
    cache: dict[str, int] = {}

    def depth(repo: Any) -> int:
        rid = _repo_id(repo)
        if rid in cache:
            return cache[rid]
        seen = {rid}
        steps = 0
        parent_id = _repo_parent_id(repo)
        while parent_id and parent_id in by_id and parent_id not in seen:
            seen.add(parent_id)
            steps += 1
            parent_id = _repo_parent_id(by_id[parent_id])
        cache[rid] = steps
        return steps

    for repo in repos:
        depth(repo)
    return cache


def _sort_parents_first(repos: Sequence[Any]) -> list[Any]:
    depths = _depths_by_id(repos)
    return sorted(repos, key=lambda repo: (depths[_repo_id(repo)], _repo_rel(repo)))


def _sort_submodules_first(repos: Sequence[Any]) -> list[Any]:
    depths = _depths_by_id(repos)
    return sorted(repos, key=lambda repo: (-depths[_repo_id(repo)], _repo_rel(repo)))


def _child_sub_rels(parent: Any, repos: Sequence[Any]) -> set[str]:
    """Paths of direct child opted-in submodules relative to `parent`."""
    parent_id = _repo_id(parent)
    parent_rel = _repo_rel(parent)
    found: set[str] = set()
    for repo in repos:
        if _repo_kind(repo) != "submodule" or _repo_parent_id(repo) != parent_id:
            continue
        sub_rel = _repo_rel(repo)
        if parent_rel == ".":
            found.add(sub_rel)
        elif sub_rel.startswith(parent_rel + "/"):
            found.add(sub_rel[len(parent_rel) + 1 :])
    return found


def copy_root_of(project_root: str, session_id: str) -> Path:
    short = session_id.replace("-", "")[:6]
    return copies_folder() / f"{Path(os.path.realpath(project_root)).name}-{short}"


def _dest_inside(copy_root: Path, rel_path: str) -> Path:
    normalized = normalize_rel_path(rel_path)
    real_root = Path(os.path.realpath(copy_root))
    if normalized == ".":
        return real_root
    current = real_root
    for part in normalized.split("/"):
        current = current / part
        if leads_away(current):
            raise GitProblem(f"Copy path cannot traverse a symlink: {normalized}")
    resolved = Path(os.path.realpath(current))
    if not resolved.is_relative_to(real_root):
        raise GitProblem(f"Copy path escapes session folder: {normalized}")
    return resolved


async def _pick_branch(cwd: str, git_dir: str | None, short: str) -> str:
    prefix = ("--git-dir=" + git_dir,) if git_dir else ()
    branch, number = f"{_BRANCHES}/{short}", 2
    while await ask(cwd, *prefix, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}") is not None:
        branch, number = f"{_BRANCHES}/{short}-{number}", number + 1
    return branch


_config_locks: dict[str, asyncio.Lock] = {}


def _config_lock(path: str) -> asyncio.Lock:
    key = os.path.realpath(path)
    lock = _config_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _config_locks[key] = lock
    return lock


async def _submodule_module_info(
    real_project: str,
    parent: Any,
    sub: Any,
) -> tuple[str, str]:
    parent_rel, parent_abs = resolve_repo_path(real_project, _repo_rel(parent))
    sub_rel, _ = resolve_repo_path(real_project, _repo_rel(sub))
    parent_git_dir = await ask(parent_abs, "rev-parse", "--path-format=absolute", "--git-dir")
    if not parent_git_dir:
        raise GitProblem(f"Couldn’t find Git data for {_repo_name(parent)}.")  # words: draft
    modules_root = os.path.realpath(os.path.join(parent_git_dir, "modules"))
    infos = await parse_gitmodules(real_project, parent_rel, parent_abs)
    info = next((item for item in infos if item.sub_rel == sub_rel), None)
    if info is None:
        raise GitProblem(f"Submodule {_repo_name(sub)} isn’t declared in .gitmodules.")  # words: draft
    if not info.name or "\0" in info.name or info.name.startswith("/") or ".." in info.name.split("/"):
        raise GitProblem(f"Submodule {_repo_name(sub)} has an invalid module name.")  # words: draft
    module_dir = os.path.realpath(os.path.join(modules_root, *info.name.split("/")))
    if not Path(module_dir).is_relative_to(Path(modules_root)) or not os.path.isdir(module_dir):
        raise GitProblem(f"Couldn’t find Git data for submodule {_repo_name(sub)}.")  # words: draft
    return module_dir, info.name


async def _submodule_module_dir(
    real_project: str,
    parent: Any,
    sub: Any,
) -> str:
    module_dir, _ = await _submodule_module_info(real_project, parent, sub)
    return module_dir


async def _read_module_worktree(cwd: str, module_dir: str) -> str | None | object:
    cfg = os.path.join(module_dir, "config")
    code, out, _ = await run(["git", "config", "--file", cfg, "--get", "core.worktree"], cwd)
    if code == 0:
        return out.rstrip("\r\n")
    if code == 1:
        return None
    return _UNREADABLE


async def _restore_module_worktree(cwd: str, module_dir: str, saved: str | None | object) -> None:
    if saved is _UNREADABLE:
        return
    current = await _read_module_worktree(cwd, module_dir)
    if current is _UNREADABLE or current == saved:
        return
    cfg = os.path.join(module_dir, "config")
    if saved is None:
        await ask(cwd, "config", "--file", cfg, "--unset-all", "core.worktree")
    else:
        await ask(cwd, "config", "--file", cfg, "core.worktree", str(saved))


async def _rollback_created(created: Sequence[tuple[str, str, str, str]]) -> None:
    """Removes worktrees created during a failed `make_multi_copy` call, submodules first."""
    for git_dir, cwd, dest, branch in reversed(created):
        prefix = (f"--git-dir={git_dir}",) if git_dir else ()
        await ask(cwd, *prefix, "worktree", "remove", "--force", dest)
        await ask(cwd, *prefix, "branch", "--delete", "--force", branch)
        dest_path = Path(dest)
        if dest_path.is_dir():
            await asyncio.to_thread(remove_folder, dest_path)


async def make_multi_copy(
    project_root: str,
    session_id: str,
    repos: Sequence[Any],
    *,
    nets: Nets | None = None,
    fetch_first: bool = False,
    approved_actions: Mapping[str, Mapping[str, str]] | None = None,
    approved_layout: Mapping[str, Mapping[str, str]] | None = None,
    copy_folders: Mapping[str, Sequence[str]] | None = None,
    on_setup_update: Callable[[str, copy_setup.SetupRun], Awaitable[None] | None] | None = None,
) -> MultiCopy:
    """Creates `<copy_root>/<rel_path>` worktrees for writable Git repos and branch-tracked submodules."""
    real_project = os.path.realpath(project_root)
    if not os.path.isdir(real_project):
        raise GitProblem("Project folder doesn’t exist.")  # words: draft
    base_copies = copies_folder()
    await asyncio.to_thread(base_copies.mkdir, mode=0o700, parents=True, exist_ok=True)
    copy_root = copy_root_of(real_project, session_id)
    existed_before = copy_root.exists()
    await asyncio.to_thread(copy_root.mkdir, mode=0o700, parents=True, exist_ok=True)
    await asyncio.to_thread(os.chmod, copy_root, 0o700)
    short = session_id.replace("-", "")[:6]

    ordered = _sort_parents_first(repos)
    writable = [repo for repo in ordered if _repo_kind(repo) in ("git", "submodule") and not _repo_read_only(repo)]
    writable_by_id = {_repo_id(repo): repo for repo in writable}
    created: list[tuple[str, str, str, str]] = []
    folders: dict[str, str] = {}
    branches: dict[str, str] = {}
    saved_worktrees: dict[str, tuple[str, str | None | object, str, str]] = {}
    setup_runs: dict[str, copy_setup.SetupRun] = {}
    pending_branch_errors: dict[str, str] = {}

    try:
        for repo in writable:
            rid = _repo_id(repo)
            rel, repo_abs = resolve_repo_path(real_project, _repo_rel(repo))
            dest = _dest_inside(copy_root, rel)
            if _repo_kind(repo) == "submodule":
                target = _repo_target(repo)
                if not target or not await _valid_branch_name(real_project, target):
                    raise GitProblem(
                        f"Submodule {_repo_name(repo)} needs a valid branch to track before creating a copy."  # words: draft
                    )
                parent_id = _repo_parent_id(repo)
                parent = writable_by_id.get(parent_id) if parent_id else None
                if parent is None:
                    raise GitProblem(
                        f"Submodule {_repo_name(repo)} requires its parent repository to be selected."  # words: draft
                    )
                module_dir, sub_name = await _submodule_module_info(real_project, parent, repo)
                commit_ref = await ask(
                    real_project, f"--git-dir={module_dir}", "rev-parse", "--verify", "--quiet",
                    f"refs/heads/{target}^{{commit}}",
                )
                if commit_ref is None:
                    raise GitProblem(
                        f"Branch {target} wasn’t found in submodule {_repo_name(repo)}."  # words: draft
                    )
                branch = await _pick_branch(real_project, module_dir, short)
                await asyncio.to_thread(dest.parent.mkdir, parents=True, exist_ok=True)
                async with _config_lock(module_dir):
                    saved_worktree = await _read_module_worktree(real_project, module_dir)
                    saved_worktrees[rid] = (module_dir, saved_worktree, sub_name, parent_id)
                    try:
                        await do(
                            real_project, *_NO_HOOKS, f"--git-dir={module_dir}", "worktree", "add", "--quiet", "-b",
                            branch, str(dest), commit_ref, limit=300,
                        )
                    finally:
                        await _restore_module_worktree(real_project, module_dir, saved_worktree)
                created.append((module_dir, real_project, str(dest), branch))
            else:
                commit_ref = await git_work.newest_known(repo_abs, _repo_target(repo)) if fetch_first else None
                commit_ref = commit_ref or await tip_of(repo_abs, "HEAD")
                if commit_ref is None:
                    raise GitProblem(f"Creating a copy of {_repo_name(repo)} requires at least 1 commit.")  # words: draft
                branch = await _pick_branch(repo_abs, None, short)
                await asyncio.to_thread(dest.parent.mkdir, parents=True, exist_ok=True)
                await do(repo_abs, *_NO_HOOKS, "worktree", "add", "--quiet", "-b", branch, str(dest), commit_ref, limit=300)
                created.append(("", repo_abs, str(dest), branch))
            folders[rid] = str(dest)
            branches[rid] = branch

        for repo in writable:
            rid = _repo_id(repo)
            _, repo_abs = resolve_repo_path(real_project, _repo_rel(repo))
            dest_str = folders[rid]
            callback = None
            if on_setup_update is not None:
                def _make_cb(target_id: str) -> Callable[[copy_setup.SetupRun], Awaitable[None] | None]:
                    return lambda run_state: on_setup_update(target_id, run_state)
                callback = _make_cb(rid)
            direct_children = [
                (child_id, info)
                for child_id, info in saved_worktrees.items()
                if info[3] == rid
            ]
            if direct_children:
                common_dir = await ask(dest_str, "rev-parse", "--path-format=absolute", "--git-common-dir")
                lock_keys = sorted(
                    {
                        os.path.realpath(path)
                        for path in [*(item[0] for _, item in direct_children), *([common_dir] if common_dir else [])]
                    }
                )
                async with AsyncExitStack() as stack:
                    for key in lock_keys:
                        await stack.enter_async_context(_config_lock(key))
                    suppressed_names: list[str] = []
                    if copy_setup.read_t3_config(repo_abs).worktree_submodules != "none":
                        fmt = await ask(dest_str, "config", "--get", "core.repositoryformatversion", limit=10)
                        try:
                            fmt_num = int(fmt or "0")
                        except ValueError:
                            fmt_num = 0
                        if fmt_num < 1:
                            await do(dest_str, "config", "core.repositoryformatversion", "1", limit=10)
                        if await ask(dest_str, "config", "--get", "extensions.worktreeConfig", limit=10) != "true":
                            await do(dest_str, "config", "extensions.worktreeConfig", "true", limit=10)
                        for _, (_, _, sub_name, _) in direct_children:
                            suppressed_names.append(sub_name)
                            await do(dest_str, "config", "--worktree", f"submodule.{sub_name}.active", "false", limit=10)
                            await do(dest_str, "config", "--worktree", f"submodule.{sub_name}.update", "none", limit=10)
                    try:
                        setup_runs[rid] = await copy_setup.run_after_make(
                            repo_abs,
                            dest_str,
                            session_id=session_id,
                            approved_actions=(approved_actions or {}).get(rid),
                            approved_layout=(approved_layout or {}).get(rid),
                            copy_folders=(copy_folders or {}).get(rid, ()),
                            on_update=callback,
                        )
                    finally:
                        for sub_name in suppressed_names:
                            await ask(dest_str, "config", "--worktree", "--unset-all", f"submodule.{sub_name}.active", limit=10)
                            await ask(dest_str, "config", "--worktree", "--unset-all", f"submodule.{sub_name}.update", limit=10)
                        # Restore shared .git/modules/<name>/config if any setup script ran submodule commands.
                        for _, (module_dir, saved_worktree, _, _) in direct_children:
                            await _restore_module_worktree(real_project, module_dir, saved_worktree)
                    for child_id, _ in direct_children:
                        if child_id not in folders:
                            continue
                        child_dest = folders[child_id]
                        expected_branch = branches[child_id]
                        if await git_work.current_branch(child_dest) != expected_branch:
                            code, out, err = await run(["git", "switch", "--quiet", expected_branch], child_dest)
                            if code != 0:
                                detail = in_words(err or out) or (
                                    f"Couldn’t switch {_repo_name(writable_by_id[child_id])} back to {expected_branch}."  # words: draft
                                )
                                pending_branch_errors[child_id] = detail
            else:
                setup_runs[rid] = await copy_setup.run_after_make(
                    repo_abs,
                    dest_str,
                    session_id=session_id,
                    approved_actions=(approved_actions or {}).get(rid),
                    approved_layout=(approved_layout or {}).get(rid),
                    copy_folders=(copy_folders or {}).get(rid, ()),
                    on_update=callback,
                )
            if branch_err := pending_branch_errors.pop(rid, None):
                current_run = setup_runs[rid]
                missing = list(current_run.missing)
                if branch_err not in missing:
                    missing.append(branch_err)
                updated_run = current_run.model_copy(
                    update={
                        "state": "failed",
                        "step": current_run.step or "branch",
                        "line": current_run.line or branch_err,
                        "missing": missing,
                    }
                )
                setup_runs[rid] = updated_run
                if on_setup_update is not None:
                    emitted = on_setup_update(rid, updated_run)
                    if inspect.isawaitable(emitted):
                        await emitted

        if nets is not None:
            net_folders: list[str] = [str(copy_root), real_project]
            ro_folders: list[str] = []
            for repo in ordered:
                if _repo_read_only(repo):
                    if orig := _repo_path(repo):
                        ro_folders.append(orig)
                    folder_val = _repo_folder(repo)
                    if folder_val and folder_val != orig:
                        ro_folders.append(folder_val)
                    continue
                rid = _repo_id(repo)
                if rid in folders:
                    net_folders.append(folders[rid])
                if orig := _repo_path(repo):
                    net_folders.append(orig)
            await nets.begin(
                session_id,
                *dict.fromkeys(net_folders),
                read_only_folders=tuple(dict.fromkeys(ro_folders)),
            )
    except BaseException:
        await _rollback_created(created)
        if not existed_before:
            await asyncio.to_thread(remove_folder, copy_root)
        raise

    return MultiCopy(copy_root=str(copy_root), folders=folders, setup_runs=setup_runs)


# ------------------------------------------------------------------ manifests & post-merge revert


def _valid_oid(value: str) -> bool:
    return bool(_HEX_OID_RE.fullmatch(value))


def _zero_oid(length: int) -> str:
    return "0" * length


def _git_blob_oid(data: bytes, oid_len: int) -> str:
    algo = "sha256" if oid_len == 64 else "sha1"
    return hashlib.new(algo, f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def _has_symlink_parent(root: Path, rel_path: str) -> bool:
    parts = rel_path.split("/")
    current = root
    for part in parts[:-1]:
        current = current / part
        if leads_away(current):
            return True
    return False


def _exact_entry_exists(place: Path, rel_path: str) -> bool:
    """Checks exact filename casing so delete+add case renames pass on APFS."""
    target = place / rel_path
    if not os.path.lexists(target):
        return False
    parent = target.parent
    try:
        names = os.listdir(parent)
    except OSError:
        return True
    wanted = unicodedata.normalize("NFC", target.name)
    return any(unicodedata.normalize("NFC", name) == wanted for name in names)


async def _read_blob_bytes(repo_root: str, oid: str) -> bytes:
    proc = await start(["git", "cat-file", "blob", oid], repo_root)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 30)
    except BaseException as exc:
        await _end_process(proc)
        if isinstance(exc, TimeoutError):
            raise RevertError("Timed out reading original Git object.") from exc
        raise
    if proc.returncode != 0:
        raise RevertError(in_words(err.decode("utf-8", "replace")) or "Couldn’t read Git object.")
    return out


async def build_manifest(repo_root: str, before_tip: str, after_tip: str) -> list[ManifestEntry]:
    """Builds a pre/post blob and mode manifest between two commits with renames disabled."""
    if not _valid_oid(before_tip) or not _valid_oid(after_tip):
        raise RevertError("Invalid commit identifier for manifest.")
    out = await do(
        repo_root, "diff-tree", "-r", "--no-renames", "--no-abbrev", "--raw", "-z", before_tip, after_tip
    )
    if not out:
        return []
    parts = out.split("\0")
    entries: list[ManifestEntry] = []
    idx = 0
    while idx + 1 < len(parts):
        meta = parts[idx]
        raw_path = parts[idx + 1]
        idx += 2
        if not meta or not raw_path:
            continue
        meta_parts = meta.lstrip(":").split()
        if len(meta_parts) < 5:
            continue
        old_mode, new_mode, old_oid, new_oid, status = meta_parts[:5]
        rel = normalize_rel_path(raw_path)
        if rel == "." or any(is_git_name(part) for part in rel.split("/")):
            raise RevertError(f"Unsafe manifest path: {raw_path}")
        if status.startswith("A") or old_mode == "000000":
            before_mode, before_oid = None, None
        else:
            before_mode, before_oid = old_mode, old_oid
        if status.startswith("D") or new_mode == "000000":
            after_mode, after_oid = None, None
        else:
            after_mode, after_oid = new_mode, new_oid
        entries.append(
            ManifestEntry(
                path=rel,
                before_mode=before_mode,
                before_oid=before_oid,
                after_mode=after_mode,
                after_oid=after_oid,
            )
        )
    return entries


async def _index_entries(place: str, paths: Sequence[str]) -> dict[str, tuple[str, str]]:
    if not paths:
        return {}
    found: dict[str, tuple[str, str]] = {}
    for at in range(0, len(paths), 500):
        chunk = paths[at : at + 500]
        code, out, err = await run(
            ["git", "--literal-pathspecs", "ls-files", "--stage", "-z", "--", *chunk],
            place,
            limit=30,
        )
        if code != 0:
            raise RevertError(in_words(err or out) or "Couldn’t inspect the index.")
        for record in filter(None, out.split("\0")):
            meta, path = record.split("\t", 1)
            mode, oid, stage = meta.split(" ", 2)
            if stage != "0":
                found[path] = ("CONFLICT", oid)
            else:
                found[path] = (mode, oid)
    return found


def _side_ancestor_children(
    manifest: Sequence[ManifestEntry],
    side: Literal["after", "before"],
) -> dict[str, set[str]]:
    """Maps ancestor directories of present manifest entries to their immediate child names."""
    ancestors: dict[str, set[str]] = {}
    for entry in manifest:
        mode = entry.after_mode if side == "after" else entry.before_mode
        if mode is None:
            continue
        parts = entry.path.split("/")
        for depth in range(1, len(parts)):
            parent = "/".join(parts[:depth])
            ancestors.setdefault(parent, set()).add(parts[depth])
    return ancestors


def _verify_file_sync(
    place: Path,
    entry: ManifestEntry,
    expected_mode: str | None,
    expected_oid: str | None,
    allowed_children: set[str] | None = None,
) -> bool:
    if _has_symlink_parent(place, entry.path):
        return False
    target = place / entry.path
    if expected_mode is None:
        if allowed_children is None:
            return not _exact_entry_exists(place, entry.path)
        try:
            st = os.lstat(target)
            if not stat.S_ISDIR(st.st_mode):
                return False
            return set(os.listdir(target)).issubset(allowed_children)
        except OSError:
            return False
    if expected_oid is None or expected_mode not in _VALID_MODES:
        return False
    if expected_mode == "160000":
        return True
    try:
        st = os.lstat(target)
    except OSError:
        return False
    if expected_mode == "120000":
        if not stat.S_ISLNK(st.st_mode):
            return False
        try:
            raw_link = os.fsencode(os.readlink(target))
        except OSError:
            return False
        return _git_blob_oid(raw_link, len(expected_oid)) == expected_oid
    if not stat.S_ISREG(st.st_mode):
        return False
    if not platform.IS_WINDOWS and bool(st.st_mode & 0o100) != (expected_mode == "100755"):
        return False
    try:
        data = target.read_bytes()
    except OSError:
        return False
    if platform.IS_WINDOWS and b"\r\n" in data and _git_blob_oid(data.replace(b"\r\n", b"\n"), len(expected_oid)) == expected_oid:
        return True  # Git for Windows writes every line end like this, and keeps the short one.
    return _git_blob_oid(data, len(expected_oid)) == expected_oid


async def verify_manifest(
    place: str | Path,
    manifest: Sequence[ManifestEntry],
    *,
    side: Literal["after", "before"] = "after",
    check_index: bool = True,
) -> list[str]:
    """Returns manifest paths whose disk or index state does not match `side`."""
    if not manifest:
        return []
    place_root = Path(await do(place, "rev-parse", "--show-toplevel"))
    index_map = await _index_entries(str(place_root), [entry.path for entry in manifest]) if check_index else {}
    side_dirs = _side_ancestor_children(manifest, side)
    mismatched: list[str] = []
    for entry in manifest:
        expected_mode = entry.after_mode if side == "after" else entry.before_mode
        expected_oid = entry.after_oid if side == "after" else entry.before_oid
        if check_index:
            actual_index = index_map.get(entry.path)
            if expected_mode is None:
                if actual_index is not None:
                    mismatched.append(entry.path)
                    continue
            elif actual_index != (expected_mode, expected_oid):
                mismatched.append(entry.path)
                continue
        if expected_mode == "160000":
            sub_dir = place_root / entry.path
            if _has_symlink_parent(place_root, entry.path) or leads_away(sub_dir):
                mismatched.append(entry.path)
                continue
            if os.path.lexists(sub_dir / ".git"):
                sub_head = await ask(sub_dir, "rev-parse", "--verify", "--quiet", "HEAD")
                sub_status = await ask(sub_dir, "status", "--porcelain")
                if sub_head != expected_oid or sub_status != "":
                    mismatched.append(entry.path)
            elif sub_dir.is_dir() and any(sub_dir.iterdir()):
                mismatched.append(entry.path)
            continue
        ok = await asyncio.to_thread(
            _verify_file_sync, place_root, entry, expected_mode, expected_oid, side_dirs.get(entry.path)
        )
        if not ok:
            mismatched.append(entry.path)
    return mismatched


def _prune_empty_parents(place_root: Path, target: Path) -> None:
    for parent in target.parents:
        if parent == place_root:
            break
        try:
            parent.rmdir()
        except OSError:
            break


def _remove_added_sync(place_root: Path, entries: Sequence[ManifestEntry]) -> None:
    for entry in entries:
        if entry.before_mode is not None or entry.after_mode is None:
            continue
        if entry.after_mode == "160000":
            continue
        if _has_symlink_parent(place_root, entry.path):
            raise RevertError(f"Symlink parent blocked reverting {entry.path}.")
        target = place_root / entry.path
        if os.path.lexists(target):
            if target.is_dir() and not target.is_symlink():
                raise RevertError(f"Directory blocks reverting {entry.path}.")
            target.unlink()
            _prune_empty_parents(place_root, target)


def _rollback_before_only_sync(place_root: Path, entries: Sequence[ManifestEntry]) -> None:
    for entry in entries:
        if entry.before_mode is None or entry.after_mode is not None or entry.before_mode == "160000":
            continue
        if _has_symlink_parent(place_root, entry.path):
            continue
        target = place_root / entry.path
        if os.path.lexists(target) and not (target.is_dir() and not target.is_symlink()):
            target.unlink()
            _prune_empty_parents(place_root, target)


def _write_restored_sync(
    place_root: Path,
    entry: ManifestEntry,
    mode: str,
    blob: bytes,
) -> None:
    if _has_symlink_parent(place_root, entry.path):
        raise RevertError(f"Symlink parent blocked reverting {entry.path}.")
    target = place_root / entry.path
    if os.path.lexists(target):
        if target.is_dir() and not target.is_symlink():
            raise RevertError(f"Directory blocks reverting {entry.path}.")
        if stat.S_ISLNK(os.lstat(target).st_mode) or mode == "120000":
            target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode == "120000":
        os.symlink(blob, target)
        return
    fd, tmp_name = tempfile.mkstemp(prefix=".hg-revert-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
        os.chmod(tmp_name, 0o755 if mode == "100755" else 0o644)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


async def _apply_index_info(
    place_root: str,
    entries: Sequence[ManifestEntry],
    *,
    side: Literal["before", "after"],
    zero_oid: str,
) -> None:
    lines: list[str] = []
    for entry in entries:
        mode = entry.before_mode if side == "before" else entry.after_mode
        oid = entry.before_oid if side == "before" else entry.after_oid
        if mode is None or oid is None:
            lines.append(f"0 {zero_oid}\t{entry.path}\0")
        else:
            lines.append(f"{mode} {oid}\t{entry.path}\0")
    if not lines:
        return
    code, out, err = await run(
        ["git", "update-index", "-z", "--index-info"],
        place_root,
        given="".join(lines),
        limit=120,
    )
    if code != 0:
        raise RevertError(in_words(err or out) or "Couldn’t update the index.")


async def revert_moved(
    repo_root: str,
    target_branch: str,
    before_tip: str,
    expected_after_tip: str,
    manifest: Sequence[ManifestEntry],
    *,
    is_detached: bool = False,
) -> None:
    """Reverts a completed merge commit after verifying live tip, blobs, modes, and index entries.

    Preserves unrelated staged, unstaged, and untracked changes. Leaves `git_merge._undo` strictly
    for `now == before` failures during `_move_to`.
    """
    if not _valid_oid(before_tip) or not _valid_oid(expected_after_tip):
        raise RevertError("Invalid commit identifier for revert.")
    if len(before_tip) != len(expected_after_tip):
        raise RevertError("Mismatched commit identifier lengths for revert.")
    if not is_detached and (not target_branch or not await _valid_branch_name(repo_root, target_branch)):
        raise RevertError("Invalid target branch for revert.")

    target_ref = "HEAD" if is_detached else f"refs/heads/{target_branch}"
    if is_detached:
        if await ask(repo_root, "symbolic-ref", "--quiet", "HEAD") is not None:
            raise RevertError("Submodule is no longer detached. Nothing was overwritten.")
        live_tip = await tip_of(repo_root, "HEAD")
    else:
        live_tip = await tip_of(repo_root, target_ref)
    if live_tip != expected_after_tip:
        raise RevertError(f"Couldn’t revert because {target_branch or 'HEAD'} moved. Nothing was overwritten.")

    place = repo_root if is_detached else await git_merge._folder_on(repo_root, target_branch)
    if place is None:
        cas = await ask(
            repo_root, *_NO_HOOKS, "update-ref", "-m", "revert merge: Hypergravity",
            target_ref, before_tip, expected_after_tip,
        )
        if cas is None:
            raise RevertError(f"Couldn’t revert because {target_branch} moved. Nothing was overwritten.")
        return

    if await git_merge._is_busy(place):
        raise RevertError("A merge or rebase is in progress. Nothing was overwritten.")
    if is_detached:
        if await ask(place, "symbolic-ref", "--quiet", "HEAD") is not None or await tip_of(place, "HEAD") != expected_after_tip:
            raise RevertError("Submodule moved or changed branch. Nothing was overwritten.")
    else:
        if await ask(place, "symbolic-ref", "HEAD") != target_ref or await tip_of(place, "HEAD") != expected_after_tip:
            raise RevertError(f"Couldn’t revert because {target_branch} moved. Nothing was overwritten.")

    for entry in manifest:
        clean_rel = normalize_rel_path(entry.path)
        if clean_rel != entry.path or clean_rel == "." or any(is_git_name(part) for part in clean_rel.split("/")):
            raise RevertError(f"Unsafe manifest path: {entry.path}")

    bad = await verify_manifest(place, manifest, side="after", check_index=True)
    if bad:
        first = bad[0]
        extra = f" and {len(bad) - 1} more" if len(bad) > 1 else ""
        raise RevertError(f"Couldn’t revert because {first}{extra} changed since merge. Nothing was overwritten.")

    # Load all pre-merge blobs before touching disk or index so missing objects fail cleanly.
    before_blobs: dict[str, bytes] = {}
    after_blobs: dict[str, bytes] = {}
    for entry in manifest:
        if entry.before_mode in ("100644", "100755", "120000"):
            if not entry.before_oid or not _valid_oid(entry.before_oid):
                raise RevertError(f"Missing original blob for {entry.path}.")
            before_blobs[entry.path] = await _read_blob_bytes(repo_root, entry.before_oid)
        if entry.after_mode in ("100644", "100755", "120000") and entry.after_oid and _valid_oid(entry.after_oid):
            after_blobs[entry.path] = await _read_blob_bytes(repo_root, entry.after_oid)

    place_root = Path(await do(place, "rev-parse", "--show-toplevel"))
    zero_oid = _zero_oid(len(before_tip))

    # Re-check tip right before mutating disk and index.
    if await tip_of(place, target_ref) != expected_after_tip:
        raise RevertError(f"Couldn’t revert because {target_branch or 'HEAD'} moved. Nothing was overwritten.")

    await asyncio.to_thread(_remove_added_sync, place_root, manifest)
    for entry in manifest:
        if entry.before_mode in ("100644", "100755", "120000"):
            await asyncio.to_thread(_write_restored_sync, place_root, entry, entry.before_mode, before_blobs[entry.path])
    await _apply_index_info(str(place_root), manifest, side="before", zero_oid=zero_oid)

    cas_args = (
        (*_NO_HOOKS, "update-ref", "--no-deref", "-m", "revert merge: Hypergravity", target_ref, before_tip, expected_after_tip)
        if is_detached
        else (*_NO_HOOKS, "update-ref", "-m", "revert merge: Hypergravity", target_ref, before_tip, expected_after_tip)
    )
    if await ask(place, *cas_args) is None:
        # Verify disk and index still match the pre-merge state we wrote before rolling back.
        mismatched = await verify_manifest(place, manifest, side="before", check_index=True)
        if mismatched:
            first = mismatched[0]
            extra = f" and {len(mismatched) - 1} more" if len(mismatched) > 1 else ""
            raise RevertError(
                f"Couldn’t finish reverting because {target_branch or 'HEAD'} moved and "
                f"{first}{extra} changed on disk or in the index. Left current files intact."
            )
        await asyncio.to_thread(_rollback_before_only_sync, place_root, manifest)
        for entry in manifest:
            if entry.after_mode in ("100644", "100755", "120000") and entry.path in after_blobs:
                await asyncio.to_thread(_write_restored_sync, place_root, entry, entry.after_mode, after_blobs[entry.path])
        await _apply_index_info(str(place_root), manifest, side="after", zero_oid=zero_oid)
        raise RevertError(f"Couldn’t revert because {target_branch or 'HEAD'} moved. Restored post-merge state.")


# ------------------------------------------------------------------ commits, snapshots, restore


async def commit_multi(
    repos: Sequence[Any],
    messages: Mapping[str, str],
    *,
    strip_agent_names: bool = False,
    approved_hooks_by_repo: Mapping[str, Mapping[str, str]] | None = None,
    skip_hooks: bool = False,
) -> CommitMultiResult:
    """Commits requested repositories sequentially, submodules before their parent repositories."""
    result = CommitMultiResult()
    ordered = _sort_submodules_first(repos)
    by_id = {_repo_id(repo): repo for repo in ordered}
    failed_descendants: dict[str, list[str]] = {}

    def mark_failed(repo: Any, reason: str) -> None:
        rid = _repo_id(repo)
        result.failed[rid] = reason
        parent_id = _repo_parent_id(repo)
        seen = {rid}
        while parent_id and parent_id in by_id and parent_id not in seen:
            seen.add(parent_id)
            failed_descendants.setdefault(parent_id, []).append(_repo_name(repo))
            parent_id = _repo_parent_id(by_id[parent_id])

    for repo in ordered:
        rid = _repo_id(repo)
        if rid not in messages:
            continue
        if _repo_read_only(repo):
            mark_failed(repo, f"{_repo_name(repo)} is read-only.")  # words: draft
            continue
        if _repo_kind(repo) == "plain":
            mark_failed(repo, f"{_repo_name(repo)} isn’t a Git repository.")  # words: draft
            continue
        if child_names := failed_descendants.get(rid):
            mark_failed(repo, f"Commit changes in {child_names[0]} first.")  # words: draft
            continue
        folder = _repo_folder(repo)
        hooks = (approved_hooks_by_repo or {}).get(rid)
        try:
            sha = await git_work.commit(
                folder,
                messages[rid],
                strip_agent_names=strip_agent_names,
                approved_hooks=hooks,
                skip_hooks=skip_hooks,
            )
            result.commits[rid] = sha
        except git_work.NothingToCommit:
            continue
        except GitProblem as exc:
            mark_failed(repo, str(exc))
    return result


async def take_multi_snapshot(
    repos: Sequence[Any],
    session_id: str,
    name: str,
) -> dict[str, str | None]:
    """Takes a snapshot in every writable repository (and plain folder via `_store_of`)."""
    writable = [repo for repo in _sort_submodules_first(repos) if not _repo_read_only(repo)]
    sem = asyncio.Semaphore(3)
    results: dict[str, str | None] = {}

    async def _one(repo: Any) -> tuple[str, str | None]:
        rid = _repo_id(repo)
        folder = _repo_folder(repo)
        async with sem:
            try:
                return rid, await git_work.take_snapshot(folder, session_id, name)
            except (GitProblem, OSError):
                return rid, None

    for rid, sha in await asyncio.gather(*(_one(repo) for repo in writable)):
        results[rid] = sha
    return results


def _prefixed_files(rel_path: str, files: Sequence[RestoredFile]) -> list[RestoredFile]:
    if not rel_path or rel_path == ".":
        return list(files)
    return [RestoredFile(path=f"{rel_path}/{item.path}", change=item.change) for item in files]


async def _unfinished_undo(repos: Sequence[Any], session_id: str) -> tuple[dict[str, str], dict[str, str]]:
    ref = f"{_SNAPSHOTS}/{session_id}/undo"
    staged: dict[str, str] = {}
    started: dict[str, str] = {}
    for repo in repos:
        folder = _repo_folder(repo)
        try:
            async with git_work._going_back(folder):
                lines = await do(
                    folder, "for-each-ref", "--format=%(refname) %(objectname)", f"{ref}.staged", f"{ref}.started"
                )
        except (GitProblem, OSError) as exc:
            raise GitProblem(f"Couldn’t restore {_repo_name(repo)}: {exc}") from exc
        for line in lines.splitlines():
            name, commit = line.split()
            (staged if name == f"{ref}.staged" else started)[folder] = commit
    return staged, started


async def _finish_undo(repos: Sequence[Any], session_id: str) -> None:
    """Finish switching to a new Undo, including after an interruption.

    When no checkout started, the old Undo is still the right one. Once any member started,
    untouched members must have an empty Undo. Keep the evidence until all of them agree.
    """
    ref = f"{_SNAPSHOTS}/{session_id}/undo"
    staged, started = await _unfinished_undo(repos, session_id)
    for folder, before in staged.items():
        record = f"delete {ref}.staged {before}\n"
        if started:
            record += (
                f"update {ref} {before}\nupdate {ref}.base {before}\n"
                f"update {ref}.written {before}\ndelete {ref}.pending\n"
            )
        async with git_work._going_back(folder):
            await do(folder, *_NO_HOOKS, "update-ref", "--stdin", given=record)
    for folder, before in started.items():
        async with git_work._going_back(folder):
            await do(folder, *_NO_HOOKS, "update-ref", "-d", f"{ref}.started", before)


async def look_back_multi(
    repos: Sequence[Any],
    session_id: str,
    name: str,
) -> MultiRestore:
    """Previews what restoring snapshot `name` would change in every writable repository."""
    untouched: set[str] = set()
    if name == "undo":
        staged, started = await _unfinished_undo([repo for repo in repos if not _repo_read_only(repo)], session_id)
        if started:
            untouched.update(staged)
    grouped: list[RepoRestore] = []
    combined: list[RestoredFile] = []
    for repo in _sort_parents_first(repos):
        if _repo_read_only(repo):
            continue
        rid = _repo_id(repo)
        rel = _repo_rel(repo)
        folder = _repo_folder(repo)
        try:
            found = git_work.Restore() if folder in untouched else await git_work.look_back(folder, session_id, name)
            grouped.append(RepoRestore(repo_id=rid, name=_repo_name(repo), rel_path=rel, kind=_repo_kind(repo), files=found.files))
            combined.extend(_prefixed_files(rel, found.files))
        except (GitProblem, OSError) as exc:
            grouped.append(RepoRestore(repo_id=rid, name=_repo_name(repo), rel_path=rel, kind=_repo_kind(repo), error=str(exc)))
    return MultiRestore(files=combined, repos=grouped)


async def go_back_multi(
    repos: Sequence[Any],
    session_id: str,
    name: str,
    *,
    reviewed: dict[str, git_work.ReviewedFiles] | None = None,
) -> MultiRestore:
    """Stages Undo in every writable repository first, then restores all of them.

    On a partial restore failure, keeps all `undo` refs for manual retry and names failing repos.
    """
    writable = [repo for repo in _sort_submodules_first(repos) if not _repo_read_only(repo)]
    await _finish_undo(writable, session_id)
    prepared: list[tuple[Any, git_work.Restore, str, str]] = []
    for repo in writable:
        folder = _repo_folder(repo)
        try:
            async with git_work._going_back(folder):
                found, then, now = await git_work._look_back(folder, session_id, name)
                if reviewed is not None:
                    found.reviewed(reviewed[folder])
        except (GitProblem, OSError) as exc:
            raise GitProblem(f"Couldn’t restore {_repo_name(repo)}: {exc}") from exc
        prepared.append((repo, found, then, now))

    # Stage all members before changing any files.
    if any(found.files for _, found, _, _ in prepared):
        for repo, found, _, now in prepared:
            if name == "undo" and not found.files:
                continue
            folder = _repo_folder(repo)
            try:
                async with git_work._going_back(folder):
                    await git_work._save_undo(folder, session_id, name, found, now, grouped=True)
            except (GitProblem, OSError) as exc:
                raise GitProblem(f"Couldn’t save undo state for {_repo_name(repo)}: {exc}") from exc

    grouped: list[RepoRestore] = []
    combined: list[RestoredFile] = []
    for repo, found, then, _ in prepared:
        rid = _repo_id(repo)
        rel = _repo_rel(repo)
        folder = _repo_folder(repo)
        try:
            async with git_work._going_back(folder):
                await git_work._apply_restore(folder, found, then)
            grouped.append(RepoRestore(repo_id=rid, name=_repo_name(repo), rel_path=rel, kind=_repo_kind(repo), files=found.files))
            combined.extend(_prefixed_files(rel, found.files))
        except (GitProblem, OSError) as exc:
            grouped.append(RepoRestore(repo_id=rid, name=_repo_name(repo), rel_path=rel, kind=_repo_kind(repo), error=str(exc)))
    failed = any(row.error for row in grouped)
    if any(found._staged_against for _, found, _, _ in prepared):
        try:
            await _finish_undo(writable, session_id)
        except (GitProblem, OSError) as exc:
            # A drive may still be missing. Return the partial result and finish on the next try.
            if not failed:
                raise GitProblem(str(exc)) from exc
    if name != "undo" and not failed:
        # Only a failed or interrupted group should reuse its Undo on a later restore.
        for (repo, found, then, _), row in zip(prepared, grouped, strict=True):
            if not found.files and not found._resume:
                continue
            folder = _repo_folder(repo)
            try:
                async with git_work._going_back(folder):
                    await do(folder, *_NO_HOOKS, "update-ref", "-d", f"{_SNAPSHOTS}/{session_id}/undo.pending", then)
            except (GitProblem, OSError) as exc:
                row.error = str(exc)
    return MultiRestore(files=combined, repos=grouped)


async def forget_multi_snapshots(repos: Sequence[Any], session_id: str) -> None:
    seen: set[str] = set()
    for repo in repos:
        if _repo_read_only(repo):
            continue
        for folder in (_repo_folder(repo), _repo_path(repo)):
            if not folder or folder in seen:
                continue
            seen.add(folder)
            await git_work.forget_snapshots(folder, session_id)


# ------------------------------------------------------------------ safe cleanup


def _child_sub_targets(parent: Any, repos: Sequence[Any]) -> dict[str, str | None]:
    parent_id = _repo_id(parent)
    parent_rel = _repo_rel(parent)
    found: dict[str, str | None] = {}
    for repo in repos:
        if _repo_kind(repo) != "submodule" or _repo_parent_id(repo) != parent_id:
            continue
        sub_rel = _repo_rel(repo)
        if parent_rel == ".":
            found[sub_rel] = _repo_target(repo)
        elif sub_rel.startswith(parent_rel + "/"):
            found[sub_rel[len(parent_rel) + 1 :]] = _repo_target(repo)
    return found


async def _status_without_ignored(
    root: str,
    ignore: set[str],
    child_targets: Mapping[str, str | None] | None = None,
) -> list[str]:
    code, out, err = await run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--ignore-submodules=none"],
        root,
        limit=30,
    )
    if code != 0:
        raise GitProblem(in_words(err or out))
    kept: list[str] = []
    for entry in filter(None, out.split("\0")):
        xy = entry[:2]
        path = entry[3:].rstrip("/")
        if path in ignore:
            if xy[0] != " " or xy[1] in ("D", "T"):
                kept.append(entry)
                continue
            if xy == " m":
                continue
            if xy == " M":
                diff_code, diff_out, _ = await run(
                    ["git", "--literal-pathspecs", "diff-files", "--raw", "-z", "--ignore-submodules=dirty", "--", path],
                    root,
                    limit=30,
                )
                if diff_code == 0 and not diff_out:
                    continue
                target = (child_targets or {}).get(path)
                if target:
                    sub_dir = os.path.join(root, path)
                    head = await tip_of(sub_dir, "HEAD")
                    target_tip = await tip_of(sub_dir, f"refs/heads/{target}")
                    if head is not None and head == target_tip:
                        continue
            kept.append(entry)
            continue
        kept.append(entry)
    return kept


def _has_stray_git_in_wrapper(copy_root: Path, known_dirs: set[Path]) -> str | None:
    """Finds any `.git` entry inside `copy_root` that does not belong to a selected repository."""
    if not copy_root.is_dir():
        return None
    root_real = copy_root.resolve()
    for dirpath, dirnames, filenames in os.walk(copy_root, followlinks=False):
        current = Path(dirpath).resolve()
        if current != root_real and current not in known_dirs and (".git" in dirnames or ".git" in filenames):
            return current.relative_to(root_real).as_posix()
        dirnames[:] = [
            name
            for name in sorted(dirnames)
            if name != ".git" and not leads_away(os.path.join(dirpath, name))
        ]
    return None


async def why_keep_multi_copy(
    copy_root: str,
    repos: Sequence[Any],
    *,
    has_landed: bool = False,
) -> str | None:
    """Explains why a multi-repo copy must stay, or returns `None` if it can be removed."""
    root_path = Path(copy_root)
    if not root_path.is_dir():
        return None
    ordered = _sort_submodules_first(repos)
    writable = [repo for repo in ordered if _repo_kind(repo) in ("git", "submodule") and not _repo_read_only(repo)]
    known_dirs = {Path(os.path.realpath(_repo_folder(repo))) for repo in writable if Path(_repo_folder(repo)).is_dir()}
    if stray := await asyncio.to_thread(_has_stray_git_in_wrapper, root_path, known_dirs):
        return f"it contains another Git repository ({stray})"  # words: draft
    for repo in writable:
        folder = _repo_folder(repo)
        if not Path(folder).is_dir():
            continue
        child_targets = _child_sub_targets(repo, writable)
        ignore = set(child_targets)
        if await _status_without_ignored(folder, ignore, child_targets):
            return f"{_repo_name(repo)} has uncommitted changes"  # words: draft
        top = await do(folder, "rev-parse", "--show-toplevel")
        if reason := await git_work.why_keep_index(top):
            return f"{_repo_name(repo)} stays because {reason}"  # words: draft
        if await git_work.holds_repositories(top, ignore=ignore):
            return f"{_repo_name(repo)} contains another Git repository"  # words: draft
        if not has_landed:
            branch = await ask(folder, "symbolic-ref", "--short", "HEAD")
            others = [f"--exclude={branch}"] if branch else []
            alone = await ask(folder, "rev-list", "--count", "HEAD", "--not", *others, "--branches", "--remotes", "--tags")
            if alone != "0":
                return f"{_repo_name(repo)} has commits that aren’t anywhere else"  # words: draft
    return None


def _restore_empty_submodule_dir(top_path: Path, root_path: Path) -> None:
    if top_path == root_path or os.path.lexists(top_path) or not top_path.is_relative_to(root_path):
        return
    current = root_path
    for part in top_path.relative_to(root_path).parts:
        current = current / part
        if leads_away(current):
            return
        current.mkdir(exist_ok=True)


async def remove_multi_copy(
    copy_root: str,
    repos: Sequence[Any],
    *,
    has_landed: bool = False,
    always_trash: bool = False,
) -> MultiRemoved | None:
    """Removes submodule worktrees first, then superproject/standalone, then the wrapper folder.

    Moves the wrapper folder to the Trash if any repository has unique ignored files (avoiding
    basename collisions between sibling repositories like `apps/web` and `marketing/web`).
    """
    raw_root = Path(copy_root)
    copies_real = Path(copies_folder().resolve())
    if leads_away(raw_root) or not raw_root.is_dir():
        return None
    root_path = raw_root.resolve()
    if root_path == copies_real or not root_path.is_relative_to(copies_real):
        return None

    ordered = _sort_submodules_first(repos)
    writable = [repo for repo in ordered if _repo_kind(repo) in ("git", "submodule") and not _repo_read_only(repo)]
    for repo in writable:
        folder_raw = Path(_repo_folder(repo))
        if leads_away(folder_raw):
            return None
        if folder_raw.exists():
            resolved = folder_raw.resolve()
            if not resolved.is_relative_to(root_path):
                return None

    if await why_keep_multi_copy(str(root_path), writable, has_landed=has_landed):
        return None

    meta: list[tuple[Any, str, str | None, str, str | None, list[Path]]] = []
    first_only_there: str | None = None
    for repo in writable:
        folder = _repo_folder(repo)
        if not Path(folder).is_dir():
            continue
        top = await do(folder, "rev-parse", "--show-toplevel")
        branch = await ask(top, "symbolic-ref", "--short", "HEAD")
        common = await do(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
        ignore = _child_sub_rels(repo, writable)
        only_there, made = await git_work._ignored_only_here(
            top, common, original=_repo_path(repo) or None, ignore=ignore
        )
        if first_only_there is None and only_there is not None:
            rel = _repo_rel(repo)
            first_only_there = only_there if rel == "." else f"{rel}/{only_there}"
        meta.append((repo, top, branch, common, only_there, made))

    # Re-verify after scanning ignored files so edits or nested repos added mid-scan block removal.
    if await why_keep_multi_copy(str(root_path), writable, has_landed=has_landed):
        return None

    move_to_trash = always_trash or first_only_there is not None
    if move_to_trash:
        for _, _, _, _, _, made in meta:
            for place in made:
                await asyncio.to_thread(remove_folder, place)
        if not await git_work.to_trash(str(root_path)):
            return None
        removed_ids: list[str] = []
        for repo, top, branch, common, _, _ in meta:
            await ask(common, f"--git-dir={common}", "worktree", "remove", top)
            if branch and branch.startswith(f"{_BRANCHES}/"):
                await ask(common, f"--git-dir={common}", "branch", "--delete", branch)
            removed_ids.append(_repo_id(repo))
        return MultiRemoved(only_there=first_only_there, in_trash=True, removed=removed_ids)

    meta_ids = {_repo_id(repo) for repo, *_ in meta}
    removed_ids = []
    kept: dict[str, str] = {}
    for repo, top, _, _, _, _ in meta:
        rid = _repo_id(repo)
        ignore = _child_sub_rels(repo, writable)
        removed = await git_work.remove_copy(
            top, has_landed=has_landed, original=_repo_path(repo) or None, ignore=ignore
        )
        if removed is None:
            kept[rid] = f"Couldn’t remove {_repo_name(repo)}."  # words: draft
            return MultiRemoved(removed=removed_ids, kept=kept) if removed_ids else None
        if _repo_kind(repo) == "submodule" and _repo_parent_id(repo) in meta_ids:
            # Removing a submodule worktree deletes its directory, which makes the parent
            # report ` D <sub_rel>` and blocks `git worktree remove` without `--force`.
            await asyncio.to_thread(_restore_empty_submodule_dir, Path(top), root_path)
        if removed.only_there is not None and first_only_there is None:
            rel = _repo_rel(repo)
            first_only_there = removed.only_there if rel == "." else f"{rel}/{removed.only_there}"
        removed_ids.append(rid)

    in_trash = False
    if root_path.exists():
        # Clean empty intermediate parent directories, or move unexpected leftovers to the Trash.
        for dirpath, dirnames, filenames in os.walk(root_path, topdown=False):
            current = Path(dirpath)
            if current == root_path:
                continue
            try:
                current.rmdir()
            except OSError:
                continue
        try:
            root_path.rmdir()
        except OSError:
            if await git_work.to_trash(str(root_path)):
                in_trash = True
    return MultiRemoved(only_there=first_only_there, in_trash=in_trash, removed=removed_ids)
