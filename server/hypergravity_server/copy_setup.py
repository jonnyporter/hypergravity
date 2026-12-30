"""Sets up new session copies from `t3.json` and `.worktreeinclude`, and scans or clears copy caches."""

from __future__ import annotations

import asyncio
import errno
import hmac
import logging
import os
import re
import stat
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import copy_packages, git_run, project_text, words
from .agents.programs import search_path, surroundings
from .config import is_config_file
from .db import utc_now
from .engine import EngineProblem
from .files import disk
from .files import text as texts
from .files.hiding import Values, looks_like_env, looks_secret, without_secrets
from .files.net import get_global_values
from .files.spots import Refused, _is_git, find, parts_of, plain, relative, true_folder
from .files.where import LARGEST, bring_keys, files_with_keys
from .git_run import GitProblem
from .git_work import _BUILT_FROM, TOOL_FOLDERS, copies_folder
from . import platform
from .platform import at, is_elsewhere
from .platform.desktop import shell_for_scripts
from .project_config import (
    SubmoduleMode,
    action_trust_hash,
    layout_trust_hash,
    parse_worktreeinclude,
    read_t3_config,
)
from .starting import own_group
from .tools import without_secrets as without_secret_env

logger = logging.getLogger(__name__)

SetupState = Literal["idle", "running", "ready", "failed"]

_MIN_SPARSE_GIT = (2, 35)
_MAX_SPARSE_BYTES = 512 * 1024
_MAX_INCLUDE_FILE_BYTES = 16 * 1024 * 1024
_MAX_SCRIPT_OUTPUT_BYTES = 64 * 1024
_SCRIPT_TIMEOUT = 300.0
_GIT_VERSION_RE = re.compile(r"\bgit version\s+(\d+)\.(\d+)", re.IGNORECASE)
_MISSING_CMD_RES = (
    re.compile(r"\bcommand not found:\s*([^\s'\"`]+)", re.IGNORECASE),
    re.compile(r":\s*([^\s'\"`:]+):\s*command not found\b", re.IGNORECASE),
    re.compile(
        r"(?:^|\n)\s*(?:/[^\s/:]+/)*(?:sh|bash|zsh|dash|ash|ksh|fish):(?:\s*\d+:)?\s*([^\s'\"`:]+):\s*not found\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|\n)\s*(?:/usr/bin/)?env:\s*([^\s'\"`:]+):\s*No such file or directory\b",
        re.IGNORECASE,
    ),
)

_background_tasks: dict[asyncio.Task[Any], str] = {}


async def cancel_background_tasks(session_id: str | None = None) -> None:
    """Cancels default background setup tasks, optionally scoped to one session."""
    tasks = [
        task
        for task, owner in list(_background_tasks.items())
        if session_id is None or owner == session_id
    ]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


class SetupRun(BaseModel):
    copy_path: str
    session_id: str = ""
    state: SetupState = "ready"
    step: str | None = None
    line: str = ""
    missing: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    settled_tip: str | None = None
    terminal_id: str | None = None
    failure_output: str = Field(default="", exclude=True, repr=False)
    updated_at: str = ""


class RunningActionRow(BaseModel):
    id: str = ""
    session_id: str | None = None
    folder: str
    action_id: str = ""
    name: str = ""
    pid: int
    started_at: str


class SettleResult(BaseModel):
    ran: bool = True
    already_settled: bool = False
    settled_tip: str | None = None
    stopped_pids: list[int] = Field(default_factory=list)
    ran_scripts: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class LayoutRemoveResult:
    ran: bool
    warning: str | None = None
    error: str | None = None


class SpaceFolder(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    copy_name: str = Field(alias="copy")
    path: str
    bytes: int
    safe: bool = True


class SpaceReport(BaseModel):
    copy_count: int = 0
    total_bytes: int = 0
    clearable_bytes: int = 0
    folders: list[SpaceFolder] = Field(default_factory=list)


class SpaceClearResult(BaseModel):
    freed_bytes: int = 0
    cleared: list[str] = Field(default_factory=list)
    refused: list[dict[str, str]] = Field(default_factory=list)


class SpaceConflict(RuntimeError):
    """Clearing caches was refused because it cannot be done safely."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class _CommandOutcome:
    code: int
    stdout: str
    stderr: str
    error: str | None = None


def parse_git_version(raw: str) -> tuple[int, int] | None:
    match = _GIT_VERSION_RE.search(raw or "")
    if match is None:
        return None
    return int(match[1]), int(match[2])


async def git_version(folder: str | Path) -> tuple[int, int] | None:
    try:
        raw = await git_run.ask(folder, "--version", limit=10)
    except (GitProblem, OSError):
        return None
    return parse_git_version(raw) if raw else None


async def apply_sparse_patterns(project_root: str, copy_path: str, patterns_rel: str) -> str | None:
    """Applies a repo-relative non-cone sparse-checkout file to `copy_path` only.

    Returns an error sentence on failure, or `None` on success.
    """
    version = await git_version(copy_path)
    if version is None or version < _MIN_SPARSE_GIT:
        return words.SPARSE_NEEDS_NEWER_GIT
    patterns, err = await asyncio.to_thread(_read_sparse_patterns, project_root, patterns_rel)
    if err is not None:
        return err
    if patterns is None:
        return None
    touched_sparse = False
    try:
        fmt = await git_run.ask(copy_path, "config", "--get", "core.repositoryformatversion", limit=10)
        try:
            fmt_num = int(fmt or "0")
        except ValueError:
            fmt_num = 0
        if fmt_num < 1:
            await git_run.do(copy_path, "config", "core.repositoryformatversion", "1", limit=10)
        await git_run.do(copy_path, "config", "extensions.worktreeConfig", "true", limit=10)
        touched_sparse = True
        await git_run.do(copy_path, "config", "--worktree", "core.sparseCheckout", "true", limit=10)
        await git_run.do(copy_path, "config", "--worktree", "core.sparseCheckoutCone", "false", limit=10)
        code, out, stderr = await git_run.run(
            ["git", "sparse-checkout", "set", "--no-cone", "--stdin"],
            copy_path,
            given=patterns,
            limit=120,
        )
    except (GitProblem, OSError) as exc:
        if touched_sparse:
            await _rollback_sparse_checkout(copy_path)
        return _clean_text(str(exc))
    if code != 0:
        # Restore a full checkout so the copy stays usable when the patterns fail.
        await _rollback_sparse_checkout(copy_path)
        return _clean_text(git_run.in_words(stderr or out))
    return None


async def _rollback_sparse_checkout(copy_path: str) -> None:
    try:
        code, _, _ = await git_run.run(["git", "sparse-checkout", "disable"], copy_path, limit=60)
        if code == 0:
            return
    except (GitProblem, OSError):
        pass
    for key in ("core.sparseCheckout", "core.sparseCheckoutCone"):
        try:
            await git_run.ask(copy_path, "config", "--worktree", "--unset-all", key, limit=10)
        except (GitProblem, OSError):
            continue


def _read_sparse_patterns(project_root: str, patterns_rel: str) -> tuple[str | None, str | None]:
    try:
        real_root = true_folder(project_root)
        parts = parts_of(real_root, patterns_rel)
    except Refused as exc:
        return None, exc.detail
    if not parts or patterns_rel.strip().startswith("/"):
        return None, f"Invalid sparse patterns path: {patterns_rel}"  # words: draft
    current = real_root
    for part in parts:
        current = os.path.join(current, part)
        try:
            st = os.lstat(current)
        except OSError:
            return None, f"Sparse patterns file not found: {patterns_rel}"  # words: draft
        if stat.S_ISLNK(st.st_mode):
            return None, f"Sparse patterns path can’t be a symlink: {patterns_rel}"  # words: draft
    try:
        spot = find(real_root, "/".join(parts), follows=False)
        found = disk.read(spot, _MAX_SPARSE_BYTES)
    except Refused as exc:
        return None, exc.detail
    if found.data is None:
        return None, f"Sparse patterns file is too large: {patterns_rel}"  # words: draft
    if b"\0" in found.data:
        return None, f"Sparse patterns file isn’t text: {patterns_rel}"  # words: draft
    try:
        content = found.data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        return None, f"Sparse patterns file isn’t UTF-8 text: {patterns_rel}"  # words: draft
    active = [line for line in content.split("\n") if line.strip() and not line.startswith("#")]
    if not active:
        return None, None
    return content.rstrip("\n") + "\n", None


async def apply_submodules(copy_path: str, mode: SubmoduleMode) -> str | None:
    """Initializes submodules in `copy_path` according to `worktreeSubmodules`."""
    if mode == "none":
        return None
    gm_error = await asyncio.to_thread(_check_gitmodules, copy_path)
    if gm_error == "missing":
        return None
    if gm_error is not None:
        return gm_error
    argv = ["git", "submodule", "update", "--init"]
    if mode == "recursive":
        argv.append("--recursive")
    try:
        code, out, err = await git_run.run(argv, copy_path, limit=300)
    except (GitProblem, OSError) as exc:
        return _clean_text(str(exc))
    if code != 0:
        return _clean_text(git_run.in_words(err or out))
    return None


def _check_gitmodules(copy_path: str) -> str | None:
    gm_path = os.path.join(copy_path, ".gitmodules")
    try:
        st = os.lstat(gm_path)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "Couldn’t read .gitmodules"  # words: draft
    if not stat.S_ISREG(st.st_mode):
        return ".gitmodules isn’t a regular file"  # words: draft
    return None


async def copy_worktreeinclude(project_root: str, copy_path: str) -> list[str]:
    """Copies non-env Git-ignored files listed in `.worktreeinclude` into `copy_path`."""
    copied, _ = await _copy_worktreeinclude(project_root, copy_path)
    return copied


async def _copy_worktreeinclude(project_root: str, copy_path: str) -> tuple[list[str], list[str]]:
    include_paths = await parse_worktreeinclude(project_root)
    if not include_paths:
        return [], []
    return await asyncio.to_thread(_copy_include_sync, project_root, copy_path, include_paths)


def _copy_include_sync(
    project_root: str,
    copy_path: str,
    include_paths: Sequence[str],
) -> tuple[list[str], list[str]]:
    try:
        real_project = true_folder(project_root)
        real_copy = true_folder(copy_path)
        copies_root = true_folder(str(copies_folder()))
    except Refused as exc:
        return [], [exc.detail]
    if os.path.islink(copies_folder()) or real_copy == copies_root or not Path(real_copy).is_relative_to(copies_root):
        return [], ["Copy folder isn’t inside the copies folder."]  # words: draft

    prefix = real_project.rstrip(os.sep) + os.sep
    copied: list[str] = []
    warnings: list[str] = []
    for rel in include_paths:
        if not rel or rel.startswith("/"):
            continue
        nfc_rel = unicodedata.normalize("NFC", rel)
        if looks_like_env(nfc_rel) or project_text._is_secret(nfc_rel):
            continue
        try:
            parts = parts_of(real_project, rel)
        except Refused:
            continue
        if not parts:
            continue
        joined = os.path.join(real_project, *parts)
        try:
            link_st = os.lstat(joined)
        except OSError:
            continue
        if not (stat.S_ISREG(link_st.st_mode) or stat.S_ISLNK(link_st.st_mode)):
            continue
        target_real = os.path.realpath(joined)
        if not target_real.startswith(prefix):
            continue
        target_rel = relative(target_real, real_project)
        try:
            target_parts = parts_of(real_project, target_rel)
        except Refused:
            continue
        if not target_parts:
            continue
        # Reject any target matching _is_secret (including .env*) so a non-env alias never copies secrets.
        target_nfc = unicodedata.normalize("NFC", target_rel)
        if project_text._is_secret(target_nfc):
            continue
        try:
            src_st = os.lstat(target_real)
        except OSError:
            continue
        if not stat.S_ISREG(src_st.st_mode) or is_elsewhere(src_st):
            continue
        try:
            src_spot = find(real_project, "/".join(target_parts), follows=False)
            found = disk.read(src_spot, _MAX_INCLUDE_FILE_BYTES)
        except (Refused, OSError):
            continue
        if found.data is None:
            warnings.append(f"Skipped large file listed in .worktreeinclude: {rel}.")  # words: draft
            continue
        if not _ensure_copy_parents(real_copy, copies_root, parts[:-1]):
            continue
        try:
            dest_spot = find(real_copy, "/".join(parts), follows=False)
        except Refused:
            continue
        if os.path.lexists(dest_spot.full) or not Path(dest_spot.full).is_relative_to(copies_root):
            continue
        try:
            disk.make(dest_spot, found.data, is_private=True)
            at.chmod(dest_spot.full, stat.S_IMODE(src_st.st_mode) & 0o755)
            copied.append(rel)
        except (Refused, OSError):
            continue
    return copied, warnings


def _ensure_copy_parents(real_copy: str, copies_root: str, parents: Sequence[str]) -> bool:
    current = real_copy
    for part in parents:
        next_path = os.path.join(current, part)
        if not Path(next_path).is_relative_to(copies_root):
            return False
        try:
            st = os.lstat(next_path)
        except FileNotFoundError:
            try:
                spot = find(real_copy, os.path.relpath(next_path, real_copy), follows=False)
                disk.make_folder(spot)
            except (Refused, OSError):
                return False
            current = next_path
            continue
        except OSError:
            return False
        if not stat.S_ISDIR(st.st_mode):
            return False
        current = next_path
    return True


async def run_after_make(
    project_root: str,
    copy_path: str,
    *,
    session_id: str = "",
    approved_actions: Mapping[str, str] | None = None,
    approved_layout: Mapping[str, str] | None = None,
    on_update: Callable[[SetupRun], Awaitable[None] | None] | None = None,
    on_background: Callable[[asyncio.Task[None]], None] | None = None,
    script_timeout: float = _SCRIPT_TIMEOUT,
    copy_folders: Sequence[str] = (),
) -> SetupRun:
    """Runs copy provisioning after `make_copy` while keeping the copy usable on any failure."""
    real_project = os.path.realpath(project_root)
    real_copy = os.path.realpath(copy_path)
    config = read_t3_config(real_project)
    values = await _load_project_values(real_project)
    if os.path.isdir(real_copy):
        values.merge(await _load_project_values(real_copy))

    brought_line = ""
    missing: list[str] = []
    warnings: list[str] = list(config.warnings)
    first_step: str | None = None
    failure_output = ""

    def record_failure(step: str, reason: str) -> None:
        nonlocal first_step
        cleaned = _scrub(reason, values)
        if first_step is None:
            first_step = step
        if cleaned and cleaned not in missing:
            missing.append(cleaned)

    def failed_command(step: str, outcome: _CommandOutcome) -> None:
        nonlocal failure_output
        record_failure(step, outcome.error or step)
        text = "\n".join(part for part in (outcome.stdout, outcome.stderr) if part)
        failure_output = (failure_output + "\n" + _scrub(text, values))[-_MAX_SCRIPT_OUTPUT_BYTES:]

    def snapshot(state: SetupState, step: str | None, line: str) -> SetupRun:
        if brought_line and state in ("ready", "failed"):
            line = f"{line} {brought_line}".strip()
        return SetupRun(
            copy_path=real_copy,
            session_id=session_id,
            state=state,
            step=_scrub(step, values) if step else None,
            line=_scrub(line, values) if line else "",
            missing=list(missing),
            failure_output=failure_output,
            warnings=list(warnings),
            updated_at=utc_now(),
        )

    if config.malformed:
        record_failure("t3.json", words.BAD_T3_JSON)

    # Step 1: trusted layout create command, or sparse patterns + submodules.
    ran_layout_create = False
    layout = config.worktree_layout
    if layout is not None and layout.create:
        expected = layout_trust_hash("create", layout.create, real_project)
        approved = (approved_layout or {}).get("create", "")
        if _hash_matches(approved, expected):
            ran_layout_create = True
            await _emit_update(on_update, snapshot("running", "worktreeLayout.create", "Setting up copy, running layout command"))  # words: draft
            outcome = await _run_shell_command(
                layout.create,
                cwd=real_copy,
                project_root=real_project,
                copy_path=real_copy,
                label="worktreeLayout.create",
                values=values,
                timeout=script_timeout,
            )
            if outcome.error:
                failed_command("worktreeLayout.create", outcome)
        else:
            warnings.append("Skipped unapproved worktreeLayout.create command.")  # words: draft

    if not ran_layout_create and not config.malformed:
        if config.worktree_sparse_patterns_path:
            await _emit_update(on_update, snapshot("running", "sparse_patterns", "Setting up copy, applying sparse patterns"))  # words: draft
            sparse_err = await apply_sparse_patterns(real_project, real_copy, config.worktree_sparse_patterns_path)
            if sparse_err:
                record_failure("sparse_patterns", sparse_err)
        if config.worktree_submodules != "none":
            if os.path.lexists(os.path.join(real_copy, ".gitmodules")):
                await _emit_update(on_update, snapshot("running", "submodules", "Setting up copy, updating submodules"))  # words: draft
            sub_err = await apply_submodules(real_copy, config.worktree_submodules)
            if sub_err:
                record_failure("submodules", sub_err)

    # Step 2: `.env*` files via files/where.py:bring_keys.
    try:
        await bring_keys(real_project, real_copy)
    except (OSError, Refused, GitProblem) as exc:
        record_failure(".env", str(exc))

    # Step 3: remaining ignored `.worktreeinclude` files.
    _, inc_warnings = await _copy_worktreeinclude(real_project, real_copy)
    warnings.extend(inc_warnings)

    brought = await copy_packages.prepare(real_project, real_copy, copy_folders)
    if brought:
        brought_line = words.cloned_folders(brought)

    # Step 4: trusted `runOnWorktreeCreate` scripts.
    async_scripts = []
    can_skip = not ran_layout_create and "node_modules" in brought
    for script in config.scripts:
        if not script.run_on_create:
            continue
        expected = action_trust_hash(
            script.command,
            real_project,
            layout=config.worktree_layout,
            preview_url=script.preview_url,
        )
        approved = (approved_actions or {}).get(script.id, "")
        if not _hash_matches(approved, expected):
            warnings.append(f"Skipped unapproved setup script {script.name}.")  # words: draft
            continue
        if not os.path.isdir(real_copy):
            record_failure(script.name, "Copy folder not found")  # words: draft
            continue
        if can_skip:
            can_skip = False
            if script.command.strip() in ("npm install", "npm i") and await asyncio.to_thread(
                copy_packages.installed, real_project, real_copy
            ):
                continue
        if script.is_async:
            async_scripts.append(script)
            continue
        await _emit_update(on_update, snapshot("running", script.name, f"Setting up copy, running {script.name}"))  # words: draft
        outcome = await _run_shell_command(
            script.command,
            cwd=real_copy,
            project_root=real_project,
            copy_path=real_copy,
            label=script.name,
            values=values,
            timeout=script_timeout,
        )
        if outcome.error:
            failed_command(script.name, outcome)

    if missing:
        result = snapshot("failed", first_step, _failed_line(missing[0]))
    else:
        result = snapshot("ready", None, "")
    # Emit the initial outcome before starting background scripts so an immediate failure is not overwritten.
    await _emit_update(on_update, result)

    for script in async_scripts:
        async def _run_async(target_script: Any = script) -> None:
            if not os.path.isdir(real_copy):
                record_failure(target_script.name, "Copy folder not found")  # words: draft
                if missing:
                    try:
                        await _emit_update(on_update, snapshot("failed", first_step, _failed_line(missing[0])))
                    except Exception as exc:
                        logger.warning(
                            "Failed to report async setup update for %s: %s",
                            _scrub(target_script.name, values),
                            _scrub(str(exc), values),
                        )
                return
            outcome = await _run_shell_command(
                target_script.command,
                cwd=real_copy,
                project_root=real_project,
                copy_path=real_copy,
                label=target_script.name,
                values=values,
                timeout=script_timeout,
            )
            if outcome.error:
                failed_command(target_script.name, outcome)
                logger.warning("Async copy setup script failed.")
                if missing:
                    try:
                        await _emit_update(on_update, snapshot("failed", first_step, _failed_line(missing[0])))
                    except Exception as exc:
                        logger.warning(
                            "Failed to report async setup update for %s: %s",
                            _scrub(target_script.name, values),
                            _scrub(str(exc), values),
                        )

        task = asyncio.create_task(_run_async())
        if on_background is not None:
            on_background(task)
        else:
            _background_tasks[task] = session_id
            task.add_done_callback(lambda t: _background_tasks.pop(t, None))

    return result


async def run_layout_remove(
    project_root: str,
    copy_path: str,
    *,
    approved_layout: Mapping[str, str] | None = None,
    script_timeout: float = _SCRIPT_TIMEOUT,
) -> LayoutRemoveResult:
    """Runs `worktreeLayout.remove` only when its SHA-256 matches `approved_layout['remove']`."""
    real_project = os.path.realpath(project_root)
    real_copy = os.path.realpath(copy_path)
    config = read_t3_config(real_project)
    layout = config.worktree_layout
    if layout is None or not layout.remove:
        return LayoutRemoveResult(ran=False)
    expected = layout_trust_hash("remove", layout.remove, real_project)
    approved = (approved_layout or {}).get("remove", "")
    if not _hash_matches(approved, expected):
        warning = "Skipped unapproved worktreeLayout.remove command."  # words: draft
        logger.warning(warning)
        return LayoutRemoveResult(ran=False, warning=warning)
    values = await _load_project_values(real_project)
    if os.path.isdir(real_copy):
        values.merge(await _load_project_values(real_copy))
    outcome = await _run_shell_command(
        layout.remove,
        cwd=real_project,
        project_root=real_project,
        copy_path=real_copy,
        label="worktreeLayout.remove",
        values=values,
        timeout=script_timeout,
    )
    return LayoutRemoveResult(ran=True, error=outcome.error)


async def on_settled(
    project_root: str,
    copy_path: str,
    *,
    session_id: str,
    landed_tip: str | None = None,
    previous_settled_tip: str | None = None,
    approved_actions: Mapping[str, str] | None = None,
    running_actions: Sequence[RunningActionRow | Mapping[str, Any]] = (),
    stop_action: Callable[[RunningActionRow], Awaitable[bool]] | None = None,
    script_timeout: float = _SCRIPT_TIMEOUT,
) -> SettleResult:
    """Runs `stopOnSettle` and trusted `runOnSettle` hooks once per landed commit tip."""
    if landed_tip and previous_settled_tip == landed_tip:
        return SettleResult(ran=False, already_settled=True, settled_tip=landed_tip)

    real_project = os.path.realpath(project_root)
    real_copy = os.path.realpath(copy_path)
    config = read_t3_config(real_project)
    if config.malformed:
        return SettleResult(ran=True, settled_tip=landed_tip or previous_settled_tip, warnings=[words.BAD_T3_JSON])

    values = await _load_project_values(real_project)
    if os.path.isdir(real_copy):
        values.merge(await _load_project_values(real_copy))
    result = SettleResult(settled_tip=landed_tip or previous_settled_tip)

    stop_ids = {script.id for script in config.scripts if script.stop_on_settle}
    if stop_ids and stop_action is not None:
        for raw_row in running_actions:
            row = raw_row if isinstance(raw_row, RunningActionRow) else RunningActionRow.model_validate(raw_row)
            # Only stop rows belonging to both this session and this exact copy folder.
            if row.session_id != session_id or os.path.realpath(row.folder) != real_copy:
                continue
            if row.action_id not in stop_ids:
                continue
            try:
                if await stop_action(row):
                    result.stopped_pids.append(row.pid)
            except Exception as exc:
                result.errors.append(_scrub(str(exc), values))

    for script in config.scripts:
        if not script.run_on_settle:
            continue
        expected = action_trust_hash(
            script.command,
            real_project,
            layout=config.worktree_layout,
            preview_url=script.preview_url,
        )
        approved = (approved_actions or {}).get(script.id, "")
        if not _hash_matches(approved, expected):
            result.skipped.append(script.id)
            result.warnings.append(f"Skipped unapproved settle script {script.name}.")  # words: draft
            continue
        if not os.path.isdir(real_copy):
            result.errors.append(f"Skipped settle script {script.name}: copy folder not found.")  # words: draft
            continue
        outcome = await _run_shell_command(
            script.command,
            cwd=real_copy,
            project_root=real_project,
            copy_path=real_copy,
            label=script.name,
            values=values,
            timeout=script_timeout,
        )
        result.ran_scripts.append(script.id)
        if outcome.error:
            result.errors.append(_scrub(outcome.error, values))

    return result


async def scan_space(project_root: str) -> SpaceReport:
    """Measures disk usage across a project's copies and lists strictly safe cache folders."""
    real_root = os.path.realpath(project_root)
    raw_copies = await _project_copies(real_root)
    if not raw_copies:
        return SpaceReport()
    copies_root, copy_map = raw_copies
    total_bytes = 0
    safe_folders: list[SpaceFolder] = []
    for copy_name, copy_real in copy_map.items():
        occupied = await _occupied_dirs(copy_real)
        copy_total, folders = await asyncio.to_thread(_scan_copy_sync, copies_root, copy_name, copy_real, occupied)
        total_bytes += copy_total
        safe_folders.extend(folders)
    safe_folders.sort(key=lambda item: (-item.bytes, item.copy_name, item.path))
    clearable = sum(item.bytes for item in safe_folders)
    return SpaceReport(
        copy_count=len(copy_map),
        total_bytes=total_bytes,
        clearable_bytes=clearable,
        folders=safe_folders,
    )


async def clear_space(
    project_root: str,
    folders: Sequence[str],
    *,
    confirm: bool,
    running_strict: Callable[[list[str]], Awaitable[Sequence[Any]]],
) -> SpaceClearResult:
    """Clears explicitly confirmed, symlink-free, secret-free cache folders strictly inside `copies_folder()`."""
    if not confirm:
        raise SpaceConflict(400, "Confirm before clearing package and build folders.")  # words: draft
    real_root = os.path.realpath(project_root)
    try:
        programs = await running_strict([real_root])
    except EngineProblem as exc:
        raise SpaceConflict(409, words.ENGINE_UNAVAILABLE) from exc
    if programs:
        first = programs[0]
        name = getattr(first, "name", None) or (first.get("name") if isinstance(first, dict) else None) or "A program"
        ports = getattr(first, "ports", None)
        if ports is None and isinstance(first, dict):
            ports = first.get("ports")
        port = ports[0] if ports else None
        raise SpaceConflict(409, words.still_runs_there(str(name), port))

    raw_copies = await _project_copies(real_root)
    if not raw_copies:
        return SpaceClearResult(refused=[{"folder": item, "reason": "No project copies found."} for item in folders])  # words: draft
    copies_root, copy_map = raw_copies
    raw_copies_str = str(copies_folder())

    occupied_cache: dict[str, set[tuple[str, ...]] | None] = {}
    targets: list[tuple[str, str, str, list[str]]] = []
    refused: list[dict[str, str]] = []
    for raw_item in dict.fromkeys(folders):
        resolved = _parse_clear_target(raw_item, raw_copies_str, copies_root, copy_map)
        if isinstance(resolved, str):
            refused.append({"folder": raw_item, "reason": resolved})
            continue
        targets.append((raw_item, *resolved))

    # Avoid double-counting or deleting a child path after its parent was already cleared.
    targets.sort(key=lambda item: (item[1], len(item[3])))
    selected: list[tuple[str, str, str, list[str]]] = []
    selected_prefixes: dict[str, list[tuple[str, ...]]] = {}
    for entry in targets:
        _, copy_name, _, rel_parts = entry
        key = tuple(plain(part) for part in rel_parts)
        prior = selected_prefixes.setdefault(copy_name, [])
        if any(key[: len(prefix)] == prefix for prefix in prior):
            continue
        prior.append(key)
        selected.append(entry)

    freed_bytes = 0
    cleared: list[str] = []
    for raw_item, copy_name, copy_real, rel_parts in selected:
        if copy_real not in occupied_cache:
            occupied_cache[copy_real] = await _occupied_dirs(copy_real)
        freed, err = await asyncio.to_thread(
            _clear_folder_sync, copies_root, copy_real, rel_parts, occupied_cache[copy_real]
        )
        freed_bytes += freed
        if err is not None:
            refused.append({"folder": raw_item, "reason": err})
        else:
            cleared.append(f"{copy_name}/{'/'.join(rel_parts)}")
    return SpaceClearResult(freed_bytes=freed_bytes, cleared=cleared, refused=refused)


async def _project_copies(real_root: str) -> tuple[str, dict[str, str]] | None:
    folder = copies_folder()
    if os.path.islink(folder) or not os.path.isdir(folder):
        return None
    try:
        copies_root = true_folder(str(folder))
    except Refused:
        return None
    code, out, _ = await git_run.run(["git", "worktree", "list", "--porcelain", "-z"], real_root, limit=30)
    if code != 0 or not out:
        return None
    copies_path = Path(copies_root)
    result: dict[str, str] = {}
    for block in out.split("\0\0"):
        lines = [line for line in block.split("\0") if line]
        if not lines or not lines[0].startswith("worktree "):
            continue
        wt_raw = lines[0].removeprefix("worktree ")
        if not wt_raw or os.path.islink(wt_raw) or not os.path.isdir(wt_raw):
            continue
        try:
            wt_real = true_folder(wt_raw)
        except Refused:
            continue
        wt_path = Path(wt_real)
        if wt_real == real_root or wt_real == copies_root or not wt_path.is_relative_to(copies_path):
            continue
        rel_parts = wt_path.relative_to(copies_path).parts
        if not _chain_is_symlink_free(copies_root, rel_parts):
            continue
        result["/".join(rel_parts)] = wt_real
    return copies_root, result


def _chain_is_symlink_free(root: str, parts: Sequence[str]) -> bool:
    current = root
    for part in parts:
        current = os.path.join(current, part)
        try:
            if not stat.S_ISDIR(os.lstat(current).st_mode):
                return False
        except OSError:
            return False
    return True


async def _occupied_dirs(copy_real: str) -> set[tuple[str, ...]] | None:
    """Normalized directory prefixes containing any tracked, staged, HEAD, or unignored file."""
    try:
        ls_code, ls_out, _ = await git_run.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            copy_real,
            limit=60,
        )
    except (GitProblem, OSError):
        return None
    if ls_code != 0:
        return None
    try:
        h_ref_code, _, _ = await git_run.run(
            ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
            copy_real,
            limit=10,
        )
    except (GitProblem, OSError):
        return None
    # Only exit code 1 means an unborn branch; any other failure must fail closed.
    if h_ref_code not in (0, 1):
        return None
    head_out = ""
    if h_ref_code == 0:
        try:
            h_code, h_out, _ = await git_run.run(
                ["git", "ls-tree", "-r", "-z", "--name-only", "HEAD"],
                copy_real,
                limit=60,
            )
        except (GitProblem, OSError):
            return None
        if h_code != 0:
            return None
        head_out = h_out
    occupied: set[tuple[str, ...]] = set()
    for path in (*(ls_out.split("\0")), *(head_out.split("\0"))):
        if not path:
            continue
        parts = [plain(part) for part in path.split("/") if part and part != "."]
        for depth in range(1, len(parts)):
            occupied.add(tuple(parts[:depth]))
    return occupied


def _scan_copy_sync(
    copies_root: str,
    copy_name: str,
    copy_real: str,
    occupied: set[tuple[str, ...]] | None,
) -> tuple[int, list[SpaceFolder]]:
    try:
        copy_fd = _open_copy_fd(copies_root, copy_real)
    except OSError:
        return 0, []
    try:
        total, folders = _scan_dir_fd(copy_fd, (), occupied)
        return total, [SpaceFolder(copy=copy_name, path=rel, bytes=size, safe=True) for rel, size in folders]
    finally:
        os.close(copy_fd)


def _open_copy_fd(copies_root: str, copy_real: str) -> int:
    rel_parts = Path(copy_real).relative_to(copies_root).parts
    if not rel_parts:
        raise OSError(errno.EINVAL, "copy path equals copies root")
    root_fd = at.open(copies_root, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW)
    try:
        return _open_dir_chain(root_fd, rel_parts)
    finally:
        os.close(root_fd)


def _open_dir_chain(base_fd: int, parts: Sequence[str]) -> int:
    cur = os.dup(base_fd)
    try:
        for part in parts:
            nxt = at.open(part, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW, dir_fd=cur)
            os.close(cur)
            cur = nxt
        return cur
    except BaseException:
        os.close(cur)
        raise


def _scan_dir_fd(
    dir_fd: int,
    rel_parts: tuple[str, ...],
    occupied: set[tuple[str, ...]] | None,
) -> tuple[int, list[tuple[str, int]]]:
    total = 0
    found: list[tuple[str, int]] = []
    try:
        names = sorted(at.listdir(dir_fd))
    except OSError:
        return 0, []
    for name in names:
        if _is_git(name):
            continue
        try:
            st = at.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            total += st.st_size
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        child_parts = (*rel_parts, name)
        try:
            child_fd = at.open(name, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW, dir_fd=dir_fd)
        except OSError:
            continue
        try:
            if _is_cache_candidate(dir_fd, child_fd, name):
                size, is_safe = _measure_candidate_fd(child_fd, child_parts, occupied)
                total += size
                if is_safe:
                    found.append(("/".join(child_parts), size))
            else:
                sub_total, sub_found = _scan_dir_fd(child_fd, child_parts, occupied)
                total += sub_total
                found.extend(sub_found)
        finally:
            os.close(child_fd)
    return total, found


def _is_cache_candidate(parent_fd: int, child_fd: int, name: str) -> bool:
    if name in TOOL_FOLDERS:
        return True
    try:
        tag_st = at.stat("CACHEDIR.TAG", dir_fd=child_fd, follow_symlinks=False)
        if stat.S_ISREG(tag_st.st_mode):
            return True
    except OSError:
        pass
    for marker in _BUILT_FROM.get(name, ()):
        try:
            marker_st = at.stat(marker, dir_fd=parent_fd, follow_symlinks=False)
            if stat.S_ISREG(marker_st.st_mode):
                return True
        except OSError:
            continue
    return False


def _measure_candidate_fd(
    folder_fd: int,
    rel_parts: tuple[str, ...],
    occupied: set[tuple[str, ...]] | None,
) -> tuple[int, bool]:
    """Walks the entire candidate subtree to compute bytes and reject symlinks, secrets, `.local`, or tracked files."""
    is_safe = occupied is not None and tuple(plain(part) for part in rel_parts) not in occupied
    rel_str = "/".join(rel_parts)
    if _is_unsafe_name(rel_parts[-1], rel_str, rel_parts[-1]):
        is_safe = False
    size, walk_safe = _walk_check_fd(folder_fd, rel_parts, ())
    return size, is_safe and walk_safe


def _walk_check_fd(dir_fd: int, copy_prefix: tuple[str, ...], inside_parts: tuple[str, ...]) -> tuple[int, bool]:
    size = 0
    safe = True
    try:
        names = at.listdir(dir_fd)
    except OSError:
        return 0, False
    for name in names:
        try:
            st = at.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except OSError:
            safe = False
            continue
        rel_copy = "/".join((*copy_prefix, *inside_parts, name))
        rel_inside = "/".join((*inside_parts, name))
        if _is_unsafe_name(name, rel_copy, rel_inside):
            safe = False
        if stat.S_ISLNK(st.st_mode):
            safe = False
            continue
        if stat.S_ISREG(st.st_mode):
            size += st.st_size
            continue
        if stat.S_ISDIR(st.st_mode):
            if name.lower() in project_text._SECRET_FOLDERS or looks_secret(name):
                safe = False
            try:
                child_fd = at.open(name, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW, dir_fd=dir_fd)
            except OSError:
                safe = False
                continue
            try:
                child_size, child_safe = _walk_check_fd(child_fd, copy_prefix, (*inside_parts, name))
                size += child_size
                safe = safe and child_safe
            finally:
                os.close(child_fd)
            continue
        safe = False
    return size, safe


def _is_unsafe_name(name: str, rel_from_copy: str, rel_inside: str) -> bool:
    if any(_is_git(part) for part in (*rel_from_copy.split("/"), *rel_inside.split("/"), name)):
        return True
    nfc_copy = unicodedata.normalize("NFC", rel_from_copy)
    nfc_inside = unicodedata.normalize("NFC", rel_inside)
    plain_copy = "".join(ch for ch in unicodedata.normalize("NFKC", nfc_copy) if unicodedata.category(ch) != "Cf")
    if ".local" in nfc_copy.lower() or ".local" in plain_copy.lower():
        return True
    return project_text._is_secret(nfc_copy) or project_text._is_secret(nfc_inside)


def _parse_clear_target(
    raw_item: str,
    raw_copies_str: str,
    copies_root: str,
    copy_map: Mapping[str, str],
) -> tuple[str, str, list[str]] | str:
    if not raw_item or "\0" in raw_item:
        return "Invalid folder path."  # words: draft
    if platform.IS_WINDOWS:
        raw_item, raw_copies_str, copies_root = (one.replace("\\", "/") for one in (raw_item, raw_copies_str, copies_root))
    rel = raw_item
    if raw_item.startswith("/") or (platform.IS_WINDOWS and ":" in raw_item):
        bases = [base.rstrip("/") + "/" for base in (copies_root, raw_copies_str)]
        matched = next((base for base in bases if raw_item.startswith(base)), None)
        if matched is None:
            return "Folder is outside the copies folder."  # words: draft
        rel = raw_item[len(matched) :]
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    if ".." in parts or any(_is_git(part) for part in parts):
        return "Invalid folder path."  # words: draft
    # Find the matching copy prefix (supports nested copy groupings).
    copy_name = ""
    rel_parts: list[str] = []
    for depth in range(len(parts) - 1, 0, -1):
        candidate = "/".join(parts[:depth])
        if candidate in copy_map:
            copy_name = candidate
            rel_parts = parts[depth:]
            break
    if not copy_name:
        return "Folder doesn’t belong to a copy of this project."  # words: draft
    if not rel_parts:
        return "Can’t clear an entire copy folder."  # words: draft
    return copy_name, copy_map[copy_name], rel_parts


def _clear_folder_sync(
    copies_root: str,
    copy_real: str,
    rel_parts: Sequence[str],
    occupied: set[tuple[str, ...]] | None,
) -> tuple[int, str | None]:
    if occupied is None:
        return 0, "Couldn’t verify tracked files in this copy."  # words: draft
    if tuple(plain(part) for part in rel_parts) in occupied:
        return 0, "Folder contains tracked or uncommitted files."  # words: draft
    try:
        copy_fd = _open_copy_fd(copies_root, copy_real)
    except OSError:
        return 0, "Copy folder couldn’t be opened safely."  # words: draft
    parent_fd = -1
    child_fd = -1
    freed = 0
    try:
        if len(rel_parts) > 1:
            parent_fd = _open_dir_chain(copy_fd, rel_parts[:-1])
        else:
            parent_fd = os.dup(copy_fd)
        name = rel_parts[-1]
        child_fd = at.open(name, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW, dir_fd=parent_fd)
        if not _is_cache_candidate(parent_fd, child_fd, name):
            return 0, "Folder isn’t a recognized package or build folder."  # words: draft
        _, is_safe = _measure_candidate_fd(child_fd, tuple(rel_parts), occupied)
        if not is_safe:
            return 0, "Folder contains symlinks, secret files, or local files."  # words: draft
        freed, rm_ok = _rmtree_dir_fd(child_fd, tuple(rel_parts), ())
        if not rm_ok:
            return freed, "Folder couldn’t be completely cleared."  # words: draft
        at.rmdir(name, dir_fd=parent_fd)
        return freed, None
    except OSError:
        return freed, "Folder couldn’t be cleared safely."  # words: draft
    finally:
        if child_fd >= 0:
            os.close(child_fd)
        if parent_fd >= 0:
            os.close(parent_fd)
        os.close(copy_fd)


def _rmtree_dir_fd(dir_fd: int, copy_prefix: tuple[str, ...], inside_parts: tuple[str, ...]) -> tuple[int, bool]:
    freed = 0
    ok = True
    try:
        names = at.listdir(dir_fd)
    except OSError:
        return 0, False
    for name in names:
        rel_copy = "/".join((*copy_prefix, *inside_parts, name))
        rel_inside = "/".join((*inside_parts, name))
        if _is_unsafe_name(name, rel_copy, rel_inside):
            ok = False
            continue
        try:
            st = at.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except OSError:
            ok = False
            continue
        if stat.S_ISREG(st.st_mode):
            try:
                at.unlink(name, dir_fd=dir_fd)
                freed += st.st_size
            except OSError:
                ok = False
        elif stat.S_ISDIR(st.st_mode):
            if name.lower() in project_text._SECRET_FOLDERS or looks_secret(name):
                ok = False
                continue
            try:
                child_fd = at.open(name, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW, dir_fd=dir_fd)
            except OSError:
                ok = False
                continue
            try:
                child_freed, child_ok = _rmtree_dir_fd(child_fd, copy_prefix, (*inside_parts, name))
                freed += child_freed
                if child_ok:
                    at.rmdir(name, dir_fd=dir_fd)
                else:
                    ok = False
            except OSError:
                ok = False
            finally:
                os.close(child_fd)
        else:
            ok = False
    return freed, ok


def _hash_matches(actual: str, expected: str) -> bool:
    return bool(actual) and hmac.compare_digest(actual, expected)


def _failed_line(reason: str) -> str:
    bare = reason.strip().rstrip(".")
    return f"Setup failed: {bare}. Copy is ready."  # words: draft


def _clean_text(text: str) -> str:
    return without_secrets(words.strip_escapes(text))


def _scrub(text: str, values: Values) -> str:
    return without_secrets(values.out_of(words.strip_escapes(text)))


async def _emit_update(cb: Callable[[SetupRun], Awaitable[None] | None] | None, run: SetupRun) -> None:
    if cb is None:
        return
    res = cb(run)
    if res is not None:
        await res


async def _load_project_values(project_root: str) -> Values:
    values = Values()
    _merge_values(values, get_global_values())
    try:
        kept = await files_with_keys(project_root)
    except (OSError, GitProblem):
        return values
    await asyncio.to_thread(_learn_key_files, values, project_root, kept.paths)
    return values


def _merge_values(target: Values, source: Values | None) -> None:
    if source is None:
        return
    if hasattr(target, "merge"):
        target.merge(source)  # type: ignore[attr-defined]
        return
    before = len(target._names)
    for piece, name in source._names.items():
        target._names.setdefault(piece, name)
    if len(target._names) > before:
        target._longest_first = sorted(target._names, key=len, reverse=True)


def _learn_key_files(values: Values, project_root: str, paths: Sequence[str]) -> None:
    for rel in paths:
        full = os.path.join(project_root, rel)
        try:
            real = os.path.realpath(full)
            fd = at.open(real, os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW)
        except OSError:
            continue
        try:
            st = os.fstat(fd)
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_size > LARGEST
                or is_elsewhere(st)
                or is_config_file(fd)
            ):
                continue
            pieces: list[bytes] = []
            left = LARGEST + 1
            while left > 0 and (chunk := os.read(fd, min(left, 65536))):
                pieces.append(chunk)
                left -= len(chunk)
            data = b"".join(pieces)
            if len(data) > LARGEST:
                continue
            values.learn(rel, texts.read(data)[0])
        except (OSError, texts.NotText):
            continue
        finally:
            os.close(fd)


async def _run_shell_command(
    command: str,
    *,
    cwd: str,
    project_root: str,
    copy_path: str,
    label: str,
    values: Values,
    timeout: float,
) -> _CommandOutcome:
    env = without_secret_env(surroundings(await search_path()))
    env["T3CODE_PROJECT_ROOT"] = project_root
    env["T3CODE_WORKTREE_PATH"] = copy_path
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = await asyncio.create_subprocess_exec(
            *shell_for_scripts(command, environ=env),
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **own_group(),
        )
    except OSError:
        return _CommandOutcome(-1, "", "", f"{label} couldn’t start")  # words: draft

    async def read_capped(stream: asyncio.StreamReader | None) -> str:
        if stream is None:
            return ""
        buf = bytearray()
        while chunk := await stream.read(4096):
            if len(buf) < _MAX_SCRIPT_OUTPUT_BYTES:
                buf.extend(chunk[: _MAX_SCRIPT_OUTPUT_BYTES - len(buf)])
        return bytes(buf).decode("utf-8", errors="replace")

    try:
        stdout, stderr, code = await asyncio.wait_for(
            asyncio.gather(read_capped(proc.stdout), read_capped(proc.stderr), proc.wait()),
            timeout=timeout,
        )
    except TimeoutError:
        await git_run.end(proc)
        return _CommandOutcome(-1, "", "", f"{label} timed out")  # words: draft
    except BaseException:
        await git_run.end(proc)
        raise

    if code == 0:
        return _CommandOutcome(0, stdout, stderr, None)
    for folder in {project_root, copy_path}:
        if os.path.isdir(folder):
            values.merge(await _load_project_values(folder))
    return _CommandOutcome(code, stdout, stderr, _failure_reason(label, code, stdout, stderr, values))


def _failure_reason(label: str, code: int, stdout: str, stderr: str, values: Values) -> str:
    combined = "\n".join(part for part in (stderr, stdout) if part)
    for pattern in _MISSING_CMD_RES:
        if match := pattern.search(combined):
            name = _scrub(match[1], values)
            if name:
                return f"missing {name}"  # words: draft
    return f"{label} exited with code {code}"  # words: draft
