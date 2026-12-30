"""Discovery, classification, path guards, and config selection for projects with several repos.

Reuses `files/where.py: projects_of` for nested Git repositories and reads `.gitmodules` via
`git config --no-includes` for submodules.
"""

from __future__ import annotations

import asyncio
import os
import re
import stat
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import platform
from .files.where import projects_of
from .git_run import GitProblem, ask, run
from .git_work import TOOL_FOLDERS, _main_branch, _plain_remote, _remote_of, current_branch
from .models import RepoKind
from .platform import at
from .projects import ProjectRepo, ProjectRepoChoice, is_git_name, normalize_rel_path

_DISCOVER_CONCURRENCY = 6
_MOST_WALKED_DIRS = 5_000
_WALK_SECONDS = 5.0
_MAX_SUBMODULE_DEPTH = 8
_MAX_GIT_FILE_BYTES = 4096


class RepoError(ValueError):
    """Base error for multi-repository discovery and config."""


class RepoPathError(RepoError):
    """A repository path escapes the project root or is invalid."""


class RepoConfigError(RepoError):
    """A repository selection or configuration is invalid."""


@dataclass(frozen=True)
class SubmoduleInfo:
    parent_rel: str
    sub_rel: str
    name: str
    branch: str | None = None
    url: str | None = None


def is_multi_repo(repos: Sequence[object] | None) -> bool:
    """Whether a project or session holds two or more repositories."""
    return repos is not None and len(repos) >= 2


def _is_within(root: str, target: str) -> bool:
    try:
        return Path(target).is_relative_to(Path(root))
    except ValueError:
        return False


def _canonical_root(project_root: str) -> str:
    if "\0" in project_root or not project_root.strip():
        raise RepoPathError("Project root path is invalid.")
    real_root = os.path.realpath(project_root)
    if not os.path.isdir(real_root):
        raise RepoPathError("Project root folder does not exist.")
    return real_root


def resolve_repo_path(project_root: str, rel_path: str) -> tuple[str, str]:
    """Validate `rel_path` stays strictly inside `project_root` without following symlinks.

    Returns `(normalized_rel_path, resolved_abs_path)`.
    """
    real_root = _canonical_root(project_root)
    try:
        normalized = normalize_rel_path(rel_path)
    except ValueError as exc:
        raise RepoPathError(str(exc)) from exc
    clean_parts = [] if normalized == "." else normalized.split("/")
    current = real_root
    for part in clean_parts:
        current = os.path.join(current, part)
        if leads_away(current):
            raise RepoPathError("Repository path cannot traverse a symlink.")
    resolved = os.path.realpath(current)
    if not _is_within(real_root, resolved):
        raise RepoPathError("Repository path escapes the project root.")
    return normalized, resolved


def leads_away(path: str | Path) -> bool:
    """A link, or a junction, which is what most links to folders are on Windows."""
    return os.path.islink(path) or os.path.isjunction(path)


def _is_dir_writable(path: str) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        return False
    # Treat 0555/0444 as read-only even when running as root.
    if (info.st_mode & 0o222) == 0:
        return False
    return at.may_write(path) if platform.IS_WINDOWS else os.access(path, os.W_OK | os.X_OK)


def _read_regular_text(path: str) -> str | None:
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    try:
        fd = at.open(path, os.O_RDONLY | at.O_NOFOLLOW | at.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            raw = fh.read(_MAX_GIT_FILE_BYTES + 1)
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > _MAX_GIT_FILE_BYTES or b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read_commondir(git_dir: str) -> tuple[str | None, bool]:
    """Read `<git_dir>/commondir` if present.

    Returns `(resolved_common_dir, is_valid)`. Missing file yields `(None, True)`.
    """
    commondir = os.path.join(git_dir, "commondir")
    if not os.path.lexists(commondir):
        return None, True
    text = _read_regular_text(commondir)
    if text is None:
        return None, False
    lines = text.splitlines()
    if len(lines) != 1:
        return None, False
    raw_common = lines[0].strip()
    if not raw_common:
        return None, False
    common_path = raw_common if os.path.isabs(raw_common) else os.path.join(git_dir, raw_common)
    try:
        return os.path.realpath(common_path), True
    except ValueError:
        return None, False


def _is_git_tree_writable(path: str) -> bool:
    if not _is_dir_writable(path):
        return False
    for sub in ("objects", "refs", os.path.join("refs", "heads"), "info"):
        candidate = os.path.join(path, sub)
        if os.path.exists(candidate) and not _is_dir_writable(candidate):
            return False
    return True


def _is_git_writable(git_dir: str) -> bool:
    if not _is_git_tree_writable(git_dir):
        return False
    common_dir, common_ok = _read_commondir(git_dir)
    if not common_ok:
        return False
    if common_dir is not None and not _is_git_tree_writable(common_dir):
        return False
    return True


def _resolve_git_pointer(base_dir: str, pointer_file: str) -> str | None:
    text = _read_regular_text(pointer_file)
    if text is None:
        return None
    first = text.splitlines()[:1]
    if not first or not first[0].startswith("gitdir:"):
        return None
    target = first[0][len("gitdir:") :].strip()
    if not target:
        return None
    joined = target if os.path.isabs(target) else os.path.join(base_dir, target)
    try:
        return os.path.realpath(joined)
    except ValueError:
        return None


def _child_git_dir_is_safe(git_dir: str, real_root: str) -> bool:
    if not _is_within(real_root, git_dir):
        return False
    common_dir, common_ok = _read_commondir(git_dir)
    if not common_ok:
        return False
    if common_dir is not None and not _is_within(real_root, common_dir):
        return False
    return True


def _inspect_dot_git(repo_abs: str, real_root: str, *, is_child: bool) -> tuple[str | None, bool, bool]:
    """Inspect `<repo_abs>/.git`.

    Returns `(git_dir, has_dot_git, is_foreign_or_unsafe)`.
    When `is_foreign_or_unsafe` is True, callers must not invoke `git` against `repo_abs`.
    """
    dot_git = os.path.join(repo_abs, ".git")
    if not os.path.lexists(dot_git):
        return None, False, False
    try:
        info = os.lstat(dot_git)
    except OSError:
        return None, True, True
    if stat.S_ISLNK(info.st_mode) or os.path.isjunction(dot_git):
        target = os.path.realpath(dot_git)
        if not os.path.isdir(target):
            return None, True, True
    elif stat.S_ISDIR(info.st_mode):
        target = os.path.realpath(dot_git)
    elif stat.S_ISREG(info.st_mode):
        target = _resolve_git_pointer(repo_abs, dot_git)
        if target is None or not os.path.isdir(target):
            return None, True, True
    else:
        return None, True, True
    if is_child and not _child_git_dir_is_safe(target, real_root):
        return None, True, True
    return target, True, False


async def parse_gitmodules(
    real_root: str,
    parent_rel: str,
    parent_abs: str,
) -> list[SubmoduleInfo]:
    """Read `.gitmodules` in `parent_abs`, dropping entries that escape `real_root`."""
    gitmodules = os.path.join(parent_abs, ".gitmodules")
    if os.path.islink(gitmodules) or not os.path.isfile(gitmodules):
        return []
    resolved_gm = os.path.realpath(gitmodules)
    if not _is_within(real_root, resolved_gm):
        return []
    try:
        code, out, _ = await run(
            ["git", "config", "--no-includes", "--file", resolved_gm, "--list", "-z"],
            real_root,
            limit=10,
        )
    except (GitProblem, OSError):
        return []
    if code != 0 or not out:
        return []
    entries: dict[str, dict[str, str]] = {}
    for item in out.split("\0"):
        if not item or "\n" not in item:
            continue
        key, value = item.split("\n", 1)
        if not key.lower().startswith("submodule."):
            continue
        rest = key[len("submodule.") :]
        name, dot, field = rest.rpartition(".")
        field = field.lower()
        if not dot or not name or field not in ("path", "branch", "url"):
            continue
        entries.setdefault(name, {})[field] = value
    found: list[SubmoduleInfo] = []
    for name, fields in entries.items():
        raw_path = fields.get("path", "")
        if not raw_path or "\0" in raw_path or raw_path.startswith("/"):
            continue
        joined = raw_path if parent_rel == "." else f"{parent_rel}/{raw_path}"
        try:
            sub_rel, _ = resolve_repo_path(real_root, joined)
        except RepoPathError:
            continue
        if sub_rel == parent_rel:
            continue
        branch = fields.get("branch")
        branch = branch.strip() if branch and branch.strip() else None
        if branch is not None and branch != "." and not await _valid_branch_name(real_root, branch):
            branch = None
        url = fields.get("url")
        url = url.strip() if url and url.strip() else None
        found.append(SubmoduleInfo(parent_rel=parent_rel, sub_rel=sub_rel, name=name, branch=branch, url=url))
    return found


async def _collect_submodules(
    real_root: str,
    root_rels: Sequence[str],
) -> dict[str, SubmoduleInfo]:
    found: dict[str, SubmoduleInfo] = {}
    queue: list[tuple[str, int]] = [(rel, 0) for rel in root_rels]
    visited: set[str] = set()
    while queue:
        parent_rel, depth = queue.pop(0)
        if parent_rel in visited or depth >= _MAX_SUBMODULE_DEPTH:
            continue
        visited.add(parent_rel)
        try:
            _, parent_abs = resolve_repo_path(real_root, parent_rel)
        except RepoPathError:
            continue
        git_dir, has_git, is_unsafe = _inspect_dot_git(parent_abs, real_root, is_child=(parent_rel != "."))
        if not has_git or is_unsafe or git_dir is None:
            continue
        for info in await parse_gitmodules(real_root, parent_rel, parent_abs):
            try:
                _, sub_abs = resolve_repo_path(real_root, info.sub_rel)
            except RepoPathError:
                continue
            if not os.path.isdir(sub_abs) or not os.path.lexists(os.path.join(sub_abs, ".git")):
                continue
            if info.sub_rel not in found:
                found[info.sub_rel] = info
                queue.append((info.sub_rel, depth + 1))
    return found


def _walk_git_markers(real_root: str) -> list[str]:
    """Walk non-Git wrapper directories for direct child `.git` entries."""
    markers: list[str] = []
    dirs_seen = 0
    deadline = time.monotonic() + _WALK_SECONDS
    for folder, dirnames, _ in os.walk(real_root, followlinks=False):
        dirs_seen += 1
        if dirs_seen > _MOST_WALKED_DIRS or time.monotonic() > deadline:
            break
        if folder != real_root:
            if os.path.lexists(os.path.join(folder, ".git")):
                rel = unicodedata.normalize("NFC", os.path.relpath(folder, real_root).replace(os.sep, "/"))
                markers.append(f"{rel}/.git")
                dirnames[:] = []
                continue
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in TOOL_FOLDERS
            and not is_git_name(name)
            and not name.startswith(".")
            and not leads_away(os.path.join(folder, name))
        )
    return markers


def _unique_id(base: str, taken: set[str]) -> str:
    candidate = base
    number = 2
    while candidate in taken:
        candidate = f"{base}-{number}"
        number += 1
    taken.add(candidate)
    return candidate


def _assign_ids(
    rels: Sequence[str],
    root_name: str,
    *,
    existing_ids: dict[str, str] | None = None,
    reserved: Sequence[str] = (),
) -> dict[str, str]:
    existing_ids = existing_ids or {}
    taken: set[str] = set(reserved)
    assigned: set[str] = set()
    ids: dict[str, str] = {}
    for rel in rels:
        if rel in existing_ids and existing_ids[rel] not in assigned:
            ids[rel] = existing_ids[rel]
            assigned.add(ids[rel])
            taken.add(ids[rel])
    for rel in rels:
        if rel in ids or rel == ".":
            continue
        ids[rel] = _unique_id(rel, taken)
    if "." in rels and "." not in ids:
        preferred = root_name if root_name and root_name not in taken else "."
        ids["."] = _unique_id(preferred, taken)
    return ids


def _assign_names(rels: Sequence[str], root_name: str) -> dict[str, str]:
    """Use basenames when unique, and add parent components for duplicates."""
    parts_by_rel: dict[str, tuple[str, ...]] = {
        rel: (root_name,) if rel == "." else tuple(rel.split("/")) for rel in rels
    }
    depths = {rel: 1 for rel in rels}
    while True:
        labels = {
            rel: "/".join(parts_by_rel[rel][-depths[rel] :]) for rel in rels
        }
        counts: dict[str, int] = {}
        for label in labels.values():
            counts[label] = counts.get(label, 0) + 1
        collisions = [rel for rel, label in labels.items() if counts[label] > 1]
        if not collisions:
            return labels
        progressed = False
        for rel in collisions:
            if depths[rel] < len(parts_by_rel[rel]):
                depths[rel] += 1
                progressed = True
        if not progressed:
            for rel in collisions:
                if rel == ".":
                    labels[rel] = "."
            return labels


def _sort_topologically(repos: Sequence[ProjectRepo]) -> list[ProjectRepo]:
    by_id = {repo.id: repo for repo in repos}
    depth_cache: dict[str, int] = {}

    def depth(repo: ProjectRepo) -> int:
        if repo.id in depth_cache:
            return depth_cache[repo.id]
        seen = {repo.id}
        steps = 0
        current = repo.parent_repo_id
        while current and current in by_id and current not in seen:
            seen.add(current)
            steps += 1
            current = by_id[current].parent_repo_id
        depth_cache[repo.id] = steps
        return steps

    return sorted(repos, key=lambda repo: (depth(repo), repo.rel_path))


def _clean_remote_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    if found := re.match(
        r"[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^/?#]*@)?([^/:?#]+)(?::\d+)?/?([^?#]*)", cleaned
    ):
        cleaned = f"{found[1]}/{found[2]}" if found[2] else found[1]
    else:
        cleaned = re.split(r"[?#]", cleaned, maxsplit=1)[0]
    return _plain_remote(cleaned)


async def _remote_url(repo_abs: str, branch: str | None) -> str | None:
    try:
        server = await _remote_of(repo_abs, branch)
        if not server:
            return None
        return _clean_remote_url(await ask(repo_abs, "remote", "get-url", server))
    except (GitProblem, OSError):
        return None


async def _branch_and_target(repo_abs: str, kind: RepoKind, submodule_branch: str | None) -> tuple[str | None, str | None]:
    try:
        branch = await current_branch(repo_abs)
    except (GitProblem, OSError):
        branch = None
    if kind == "submodule":
        return branch, submodule_branch or branch
    try:
        target = await _main_branch(repo_abs)
    except (GitProblem, OSError):
        target = None
    return branch, target or branch


async def classify_repo(
    project_root: str,
    rel_path: str,
    *,
    repo_id: str | None = None,
    name: str | None = None,
    submodule: SubmoduleInfo | None = None,
    parent_repo_id: str | None = None,
    forced_read_only: bool = False,
    target_override: str | None = None,
) -> ProjectRepo:
    """Classify one repository or plain folder inside `project_root`."""
    real_root = _canonical_root(project_root)
    rel, repo_abs = resolve_repo_path(real_root, rel_path)
    if not os.path.isdir(repo_abs):
        raise RepoConfigError(f"Folder does not exist: {rel}")
    root_name = Path(real_root).name or "root"
    resolved_id = repo_id or (root_name if rel == "." else rel)
    resolved_name = name or (root_name if rel == "." else os.path.basename(rel))

    git_dir, has_git, is_unsafe = _inspect_dot_git(repo_abs, real_root, is_child=(rel != "."))
    if not has_git:
        read_only = forced_read_only or not _is_dir_writable(repo_abs)
        return ProjectRepo(
            id=resolved_id,
            name=resolved_name,
            rel_path=rel,
            path=repo_abs,
            kind="plain",
            target=None,
            remote=None,
            read_only=read_only,
            parent_repo_id=None,
        )

    kind: RepoKind = "submodule" if submodule is not None else "git"
    if is_unsafe or git_dir is None:
        return ProjectRepo(
            id=resolved_id,
            name=resolved_name,
            rel_path=rel,
            path=repo_abs,
            kind=kind,
            target=None,
            remote=None,
            read_only=True,
            parent_repo_id=parent_repo_id,
        )

    read_only = forced_read_only or not _is_git_writable(git_dir)
    submodule_branch = submodule.branch if submodule is not None else None
    if submodule_branch == "." and submodule is not None:
        _, parent_abs = resolve_repo_path(real_root, submodule.parent_rel)
        _, parent_has_git, parent_unsafe = _inspect_dot_git(
            parent_abs, real_root, is_child=(submodule.parent_rel != ".")
        )
        if parent_has_git and not parent_unsafe:
            try:
                submodule_branch = await current_branch(parent_abs)
            except (GitProblem, OSError):
                submodule_branch = None
        else:
            submodule_branch = None
    branch, discovered_target = await _branch_and_target(repo_abs, kind, submodule_branch)
    target = target_override if target_override is not None else discovered_target
    remote = await _remote_url(repo_abs, branch or target)
    return ProjectRepo(
        id=resolved_id,
        name=resolved_name,
        rel_path=rel,
        path=repo_abs,
        kind=kind,
        target=target,
        remote=remote,
        read_only=read_only,
        parent_repo_id=parent_repo_id,
    )


async def discover_repos(
    project_root: str,
    *,
    existing: Sequence[ProjectRepo] = (),
) -> list[ProjectRepo]:
    """Discover Git repositories and `.gitmodules` submodules inside `project_root`.

    Reuses `files/where.py: projects_of` to identify child Git repositories, skips symlinks and
    path escapes, and orders parent repositories before their submodules.
    """
    real_root = _canonical_root(project_root)
    if os.path.lexists(os.path.join(real_root, ".git")):
        top_rels = ["."]
    else:
        markers = await asyncio.to_thread(_walk_git_markers, real_root)
        top_rels = sorted(set(projects_of(real_root, markers).values()))
    if not top_rels:
        return []
    submodules = await _collect_submodules(real_root, top_rels)
    all_rels = sorted(set(top_rels) | set(submodules.keys()))

    existing_by_rel = {repo.rel_path: repo for repo in existing}
    root_name = Path(real_root).name or "root"
    ids = _assign_ids(
        all_rels,
        root_name,
        existing_ids={rel: repo.id for rel, repo in existing_by_rel.items()},
        reserved=[repo.id for repo in existing],
    )
    names = _assign_names(all_rels, root_name)

    gate = asyncio.Semaphore(_DISCOVER_CONCURRENCY)

    async def build(rel: str) -> ProjectRepo:
        async with gate:
            sub = submodules.get(rel)
            prior = existing_by_rel.get(rel)
            parent_id = ids.get(sub.parent_rel) if sub is not None else None
            return await classify_repo(
                real_root,
                rel,
                repo_id=ids[rel],
                name=names[rel],
                submodule=sub,
                parent_repo_id=parent_id,
                forced_read_only=prior.read_only if prior is not None else False,
            )

    repos = await asyncio.gather(*(build(rel) for rel in all_rels))
    return _sort_topologically(repos)


async def _find_ancestor_submodule(real_root: str, target_rel: str) -> SubmoduleInfo | None:
    if target_rel == ".":
        return None
    parts = target_rel.split("/")
    for cut in range(len(parts) - 1, -1, -1):
        parent_rel = "/".join(parts[:cut]) if cut else "."
        try:
            _, parent_abs = resolve_repo_path(real_root, parent_rel)
        except RepoPathError:
            continue
        git_dir, has_git, is_unsafe = _inspect_dot_git(parent_abs, real_root, is_child=(parent_rel != "."))
        if not has_git or is_unsafe or git_dir is None:
            continue
        for info in await parse_gitmodules(real_root, parent_rel, parent_abs):
            if info.sub_rel == target_rel:
                return info
    return None


async def _valid_branch_name(folder: str, branch: str) -> bool:
    if not branch or branch.startswith("-") or any(ch.isspace() or ch == "\0" for ch in branch):
        return False
    try:
        code, _, _ = await run(["git", "check-ref-format", f"refs/heads/{branch}"], folder, limit=5)
    except (GitProblem, OSError):
        return False
    return code == 0


async def apply_repo_choices(
    project_root: str,
    choices: Sequence[ProjectRepoChoice],
    *,
    existing: Sequence[ProjectRepo] = (),
) -> list[ProjectRepo]:
    """Validate and apply `PATCH /api/project` repository choices.

    Rejects path escapes with `RepoPathError` and invalid configs (including writable detached
    submodule opt-in without a branch) with `RepoConfigError`.
    """
    real_root = _canonical_root(project_root)
    existing_by_rel = {repo.rel_path: repo for repo in existing}
    resolved_choices: list[tuple[str, str, ProjectRepoChoice]] = []
    seen_rels: set[str] = set()
    for choice in choices:
        rel, repo_abs = resolve_repo_path(real_root, choice.rel_path)
        if rel in seen_rels:
            raise RepoConfigError(f"Duplicate repository path: {rel}")
        seen_rels.add(rel)
        if not os.path.isdir(repo_abs):
            raise RepoConfigError(f"Folder does not exist: {rel}")
        if choice.included:
            resolved_choices.append((rel, repo_abs, choice))

    if not resolved_choices:
        return []

    included_rels = [rel for rel, _, _ in resolved_choices]
    submodules = await _collect_submodules(real_root, included_rels)
    for rel, _, _ in resolved_choices:
        if rel not in submodules:
            if ancestor_sub := await _find_ancestor_submodule(real_root, rel):
                submodules[rel] = ancestor_sub

    root_name = Path(real_root).name or "root"
    explicit_ids = [choice.id.strip() for _, _, choice in resolved_choices if choice.id and choice.id.strip()]
    default_ids = _assign_ids(
        included_rels,
        root_name,
        existing_ids={rel: repo.id for rel, repo in existing_by_rel.items()},
        reserved=[*(repo.id for repo in existing), *explicit_ids],
    )
    ids: dict[str, str] = {}
    seen_ids: set[str] = set()
    for rel, _, choice in resolved_choices:
        raw_id = choice.id.strip() if choice.id else ""
        if choice.id is not None and not raw_id:
            raise RepoConfigError(f"Repository id must not be empty for {rel}.")
        repo_id = raw_id or default_ids[rel]
        if repo_id in seen_ids:
            raise RepoConfigError(f"Duplicate repository id: {repo_id}")
        seen_ids.add(repo_id)
        ids[rel] = repo_id
    names = _assign_names(included_rels, root_name)

    results: list[ProjectRepo] = []
    for rel, repo_abs, choice in resolved_choices:
        sub = submodules.get(rel)
        prior = existing_by_rel.get(rel)
        parent_id = ids.get(sub.parent_rel) if sub is not None else None
        requested_target: str | None = None
        if choice.target is not None:
            stripped = choice.target.strip()
            requested_target = stripped or None
            if requested_target is not None and os.path.lexists(os.path.join(repo_abs, ".git")):
                if not await _valid_branch_name(real_root, requested_target):
                    raise RepoConfigError(f"Invalid target branch for {rel}: {requested_target}")
        target_override = (
            requested_target
            if choice.target is not None
            else (prior.target if prior is not None and prior.kind == "submodule" else None)
        )
        repo = await classify_repo(
            real_root,
            rel,
            repo_id=ids[rel],
            name=names[rel],
            submodule=sub,
            parent_repo_id=parent_id,
            forced_read_only=choice.read_only,
            target_override=target_override,
        )
        if repo.kind == "plain" and choice.target is not None and choice.target.strip():
            repo = repo.model_copy(update={"target": None})
        if repo.kind == "submodule" and not repo.read_only:
            if not repo.target or not await _valid_branch_name(real_root, repo.target):
                raise RepoConfigError(
                    f"Submodule {rel} needs a valid branch to track before it can be included."
                )
            if parent_id is None:
                raise RepoConfigError(
                    f"Submodule {rel} requires its parent repository to be included."
                )
        results.append(repo)
    return _sort_topologically(results)


def select_session_repos(
    project_repos: Sequence[ProjectRepo],
    requested_ids: Sequence[str] | None = None,
) -> list[ProjectRepo]:
    """Resolve `CreateSessionRequest.repos` against `Project.repos`.

    Omitting `requested_ids` selects all writable Git repositories (and submodules).
    """
    if requested_ids is None:
        writable = [repo for repo in project_repos if repo.kind != "plain" and not repo.read_only]
        while True:
            writable_ids = {repo.id for repo in writable}
            kept = [
                repo
                for repo in writable
                if repo.kind != "submodule"
                or not repo.parent_repo_id
                or repo.parent_repo_id in writable_ids
            ]
            if len(kept) == len(writable):
                return _sort_topologically(kept)
            writable = kept
    by_id = {repo.id: repo for repo in project_repos}
    selected: list[ProjectRepo] = []
    seen: set[str] = set()
    for repo_id in requested_ids:
        if repo_id not in by_id:
            raise RepoConfigError(f"Unknown repository id: {repo_id}")
        if repo_id in seen:
            continue
        repo = by_id[repo_id]
        if repo.read_only:
            raise RepoConfigError(f"Repository {repo.name} is read only.")
        seen.add(repo_id)
        selected.append(repo)
    selected_ids = {repo.id for repo in selected}
    for repo in selected:
        if repo.kind == "submodule" and repo.parent_repo_id and repo.parent_repo_id not in selected_ids:
            raise RepoConfigError(
                f"Submodule {repo.name} requires its parent repository to be selected."
            )
    return _sort_topologically(selected)
