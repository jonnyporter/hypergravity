"""Writes what another agent says and does into a session.

The apps see the same messages, steps, approvals and questions as from a local model, so they
need to know nothing about the agent behind them.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
import sqlite3
import subprocess
import time
import uuid
import weakref
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .. import tools_web, update_paths, words
from ..computer.local import do_in_apps
from ..computer.tools import COMPUTER_TOOLS
from ..db import utc_now
from ..docs.extract import with_ocr_status
from ..docs.tools import document_taint_source, read_document, validate_doc_tool_arguments
from ..files import env
from ..git_run import GitProblem
from ..guards import GuardSettings, check_file_emptied, emptied_message
from ..hyg.words import plain, web_place
from ..mcp_client import McpError, sanitize_error
from ..mcp_secrets import SecretStoreError
from ..models import (
    ApprovalRequest,
    ChatMessage,
    PlanStep,
    RunOutcome,
    SessionSummary,
    ToolCallItem,
    UserQuestion,
)
from ..skills import SkillSecurityError, SkillSummary, discover_skills, use_skill
from ..tools import origin_bytes, MAX_OUTPUT_CHARS, is_rule_protected_path, SKIP_DIRS, find_git_binary, starts_programs, truncate_output
from ..work_agreed import AgreedMissing, WorkAgreed
from ..work import clean_taint_source
from ..work_details import Guard
from .owned import other_targets
from .process import AgentProcess
from .bridge import redact_secrets

if TYPE_CHECKING:
    from ..agent import AgentRunner

logger = logging.getLogger(__name__)
_OPEN = ("running", "pending_approval", "waiting_answer")
_CHANGES = ("edit_file", "write_file")
_MAC_TOOLS = COMPUTER_TOOLS | {"computer", "computer_use", "computeruse"}
# Refuse direct requests for other ways into apps before considering Auto or a saved yes.
_MAC_COMMAND = re.compile(
    r"""(?:^|[;&|(\s/'"])(?:osascript|hypergravity-hands|screencapture|cliclick|automator|shortcuts\s+run)(?=$|[;&|)\s'"])""",
    re.IGNORECASE,
)
_ONLY_LOOKS = frozenset({
    "ask_for_key", "ask_user", "describe_tool", "find_files", "git_diff", "git_status", "list_dir",
    "read_document", "suggest_rule", "read_file", "search_files", "update_focus", "update_plan", "use_skill", "web_fetch", "web_search",
})
_SAVE_EVERY_SECONDS = 2.0
_PROXY_APPROVAL_TTL_SECONDS = 60.0
_AGREED_BY_KEEPER: weakref.WeakKeyDictionary[Any, WorkAgreed] = weakref.WeakKeyDictionary()
_MAX_GUARD_FILE_BYTES = 4 * 1024 * 1024
_MAX_BASELINE_FILES = 20_000
_MAX_BASELINE_LINE_BYTES = 16 * 1024 * 1024
_MAX_FINGERPRINT_BYTES = 2_000_000
_BASELINE_SKIP_DIRS = SKIP_DIRS | {
    ".cache", ".dart_tool", ".gradle", ".next", ".nox", ".nuxt", ".parcel-cache",
    ".ruff_cache", ".svelte-kit", ".swiftpm", ".tox", ".turbo", "Pods",
}
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class FileEntry:
    """Size, modification time, and line count captured for post-step emptying checks."""

    size: int
    mtime_ns: int
    lines: int


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_emptied_stats(
    path: str,
    old_bytes: int,
    old_lines: int,
    new_data: bytes,
    *,
    settings: GuardSettings | None = None,
    saved: bool = True,
    before: bool = False,
) -> Guard | None:
    """Match `guards.check_file_emptied` using pre-step size and line count."""
    cfg = settings or GuardSettings()
    was_large_lines = old_lines >= cfg.emptied_min_lines
    was_large_bytes = old_bytes >= cfg.emptied_min_bytes
    if not (was_large_lines or was_large_bytes):
        return None
    new_bytes = len(new_data)
    new_lines = len(new_data.splitlines())

    def tripped() -> Guard:
        return Guard(
            kind="file_emptied",
            count=old_lines,
            at=_utc_now(),
            file=path,
            saved=saved,
            before=before,
        )

    if not new_data.strip():
        return tripped()
    if old_bytes > 0 and new_bytes <= max(16, int(old_bytes * 0.05)):
        return tripped()
    if (
        was_large_lines
        and new_lines <= max(1, int(old_lines * 0.05))
        and new_bytes <= int(old_bytes * 0.10)
    ):
        return tripped()
    return None


def resolve_guard_path(folder: str, raw_path: str) -> tuple[Path, str] | None:
    if not folder or not raw_path:
        return None
    try:
        root = Path(os.path.realpath(folder))
        candidate = Path(raw_path).expanduser()
        joined = candidate if candidate.is_absolute() else root / candidate
        if joined.is_symlink():
            return None
        resolved = Path(os.path.realpath(joined))
        if not resolved.is_relative_to(root) or update_paths.private(resolved):
            return None
        rel = resolved.relative_to(root).as_posix()
        return resolved, rel
    except (OSError, ValueError):
        return None


def _count_lines_bounded(path: Path, size: int) -> int:
    if size > 1024 * 1024:
        return 0
    try:
        return len(path.read_bytes().splitlines())
    except OSError:
        return 0


def _apply_text_edit(
    updated: str, old_text: str, new_text: str, replace_all: bool = False
) -> tuple[str, bool] | None:
    if not old_text:
        return updated, False
    if old_text in updated:
        return updated.replace(old_text, new_text, -1 if replace_all else 1), True
    if old_text.rstrip("\r\n") == updated.rstrip("\r\n"):
        return new_text, True
    return None


def extract_added_diff_text(diff: str) -> str:
    """Extract added file content from a unified `add` diff, or return raw text unchanged."""
    lines = diff.splitlines(keepends=True)
    if not lines:
        return diff
    has_hunk = any(_HUNK_RE.match(line) for line in lines)
    has_pair_header = len(lines) >= 2 and lines[0].startswith("--- ") and lines[1].startswith("+++ ")
    starts_like_diff = lines[0].startswith(("diff --git ", "--- ", "@@ ", "new file "))
    if not (starts_like_diff and (has_hunk or has_pair_header)):
        return diff
    added: list[str] = []
    in_hunk = not has_hunk
    for line in lines:
        if line.startswith(("diff ", "index ", "new file", "deleted file", "--- ", "+++ ")):
            continue
        if _HUNK_RE.match(line):
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("\\"):
            if added:
                added[-1] = added[-1].rstrip("\r\n")
        elif line.startswith("+"):
            added.append(line[1:])
        elif line in ("\n", "\r\n"):
            added.append(line)
    return "".join(added)


def _estimate_large_file_size(old_size: int, ops: Sequence[tuple[Any, ...]]) -> int | None:
    """Estimate resulting byte size for edit/diff ops without loading >4 MB files into memory."""
    current_size = old_size
    applied = False
    for op in ops:
        kind = op[0]
        if kind == "bytes":
            current_size = len(bytes(op[1]))
            applied = True
        elif kind == "edit":
            old_text = str(op[1])
            new_text = str(op[2])
            if not old_text:
                continue
            old_len = len(old_text.encode("utf-8"))
            new_len = len(new_text.encode("utf-8"))
            current_size = max(0, current_size - old_len + new_len)
            applied = True
        elif kind == "diff":
            diff_lines = str(op[1]).splitlines(keepends=True)
            has_hunk = any(_HUNK_RE.match(line) for line in diff_lines)
            in_hunk = not has_hunk
            old_left = 0
            new_left = 0
            removed_bytes = 0
            added_bytes = 0
            saw_change = False
            for line in diff_lines:
                if header := _HUNK_RE.match(line):
                    old_left = int(header.group(2)) if header.group(2) is not None else 1
                    new_left = int(header.group(4)) if header.group(4) is not None else 1
                    in_hunk = True
                    continue
                if not in_hunk or (
                    (not has_hunk or (old_left <= 0 and new_left <= 0))
                    and line.startswith(("--- ", "+++ ", "diff ", "index ", "new file", "deleted file"))
                ):
                    continue
                if line.startswith("\\"):
                    continue
                if line.startswith("-"):
                    removed_bytes += len(line[1:].encode("utf-8"))
                    old_left -= 1
                    saw_change = True
                elif line.startswith("+"):
                    added_bytes += len(line[1:].encode("utf-8"))
                    new_left -= 1
                    saw_change = True
                elif line.startswith(" ") or line in ("\n", "\r\n"):
                    old_left -= 1
                    new_left -= 1
            if saw_change:
                current_size = max(0, current_size - removed_bytes + added_bytes)
                applied = True
    return current_size if applied else None


def check_pre_write_sequence(
    folder: str,
    raw_path: str,
    ops: Sequence[tuple[Any, ...]],
    *,
    settings: GuardSettings | None = None,
    saved: bool = True,
) -> tuple[Guard, str] | None:
    """Apply sequential byte, edit, or unified-diff operations in memory before approving."""
    if not ops:
        return None
    cfg = settings or GuardSettings()
    resolved_pair = resolve_guard_path(folder, raw_path)
    if resolved_pair is None:
        return None
    path, rel = resolved_pair
    try:
        st = path.lstat()
        if not path.is_file() or path.is_symlink():
            return None
        if st.st_size > _MAX_GUARD_FILE_BYTES:
            last = ops[-1]
            if last[0] == "bytes":
                new_data = bytes(last[1])
                guard = check_emptied_stats(
                    rel, st.st_size, 0, new_data, settings=cfg, saved=saved, before=True
                )
                if guard is None:
                    return None
                return guard, words.guard_blocked_write_bytes(rel, st.st_size, len(new_data))
            estimated_size = _estimate_large_file_size(st.st_size, ops)
            if estimated_size is None or st.st_size < cfg.emptied_min_bytes:
                return None
            if st.st_size > 0 and estimated_size <= max(16, int(st.st_size * 0.05)):
                guard = Guard(
                    kind="file_emptied",
                    count=0,
                    at=_utc_now(),
                    file=rel,
                    saved=saved,
                    before=True,
                )
                return guard, words.guard_blocked_write_bytes(rel, st.st_size, estimated_size)
            return None
        old_data = path.read_bytes()
    except OSError:
        return None

    current_data = old_data
    applied = False
    for op in ops:
        kind = op[0]
        if kind == "bytes":
            current_data = bytes(op[1])
            applied = True
        elif kind == "edit":
            try:
                current_text = current_data.decode("utf-8")
            except UnicodeDecodeError:
                return None
            result = _apply_text_edit(current_text, str(op[1]), str(op[2]), bool(op[3]))
            if result is None:
                return None
            current_text, changed = result
            if changed:
                current_data = current_text.encode("utf-8")
                applied = True
        elif kind == "diff":
            try:
                current_text = current_data.decode("utf-8")
            except UnicodeDecodeError:
                return None
            updated = _apply_unified_diff(current_text, str(op[1]))
            if updated is None:
                return None
            current_data = updated.encode("utf-8")
            applied = True
    if not applied:
        return None
    guard = check_file_emptied(rel, old_data, current_data, settings=cfg, saved=saved, before=True)
    if guard is None:
        return None
    return guard, emptied_message(rel, old_data, current_data, settings=cfg)


def check_pre_write_bytes(
    folder: str,
    raw_path: str,
    new_data: bytes,
    *,
    settings: GuardSettings | None = None,
    saved: bool = True,
) -> tuple[Guard, str] | None:
    """Check an existing workspace file against proposed `new_data` without modifying it."""
    return check_pre_write_sequence(
        folder, raw_path, [("bytes", new_data)], settings=settings, saved=saved
    )


def check_pre_write_edit(
    folder: str,
    raw_path: str,
    edits: Sequence[tuple[str, str, bool]],
    *,
    settings: GuardSettings | None = None,
    saved: bool = True,
) -> tuple[Guard, str] | None:
    """Simulate text replacements against an existing workspace file before approving."""
    return check_pre_write_sequence(
        folder,
        raw_path,
        [("edit", old_text, new_text, replace_all) for old_text, new_text, replace_all in edits],
        settings=settings,
        saved=saved,
    )


def _match_diff_slice(old_lines: list[str], pattern: list[str]) -> int | None:
    if not pattern or len(pattern) > len(old_lines):
        return None
    wanted = [line.rstrip("\r\n") for line in pattern]
    if len(pattern) == len(old_lines) and all(
        a.rstrip("\r\n") == b for a, b in zip(old_lines, wanted, strict=True)
    ):
        return 0
    for start in range(len(old_lines) - len(pattern) + 1):
        if all(
            old_lines[start + offset].rstrip("\r\n") == target
            for offset, target in enumerate(wanted)
        ):
            return start
    return None


def _apply_unified_diff(old_text: str, diff: str) -> str | None:
    """Apply a unified diff in memory so pre-write guards can check resulting file size."""
    if not diff.strip():
        return None
    old_lines = old_text.splitlines(keepends=True)
    diff_lines = diff.splitlines(keepends=True)
    first_hunk = next((i for i, line in enumerate(diff_lines) if line.startswith("@@")), None)
    if first_hunk is None:
        removed: list[str] = []
        added: list[str] = []
        saw_change = False
        for line in diff_lines:
            if line.startswith(("--- ", "+++ ", "diff ", "index ", "new file", "deleted file")):
                continue
            if line.startswith("\\"):
                if added:
                    added[-1] = added[-1].rstrip("\r\n")
                continue
            if line.startswith("-"):
                removed.append(line[1:])
                saw_change = True
            elif line.startswith("+"):
                added.append(line[1:])
                saw_change = True
            elif line.startswith(" "):
                removed.append(line[1:])
                added.append(line[1:])
            elif line in ("\n", "\r\n"):
                removed.append(line)
                added.append(line)
            elif not line.strip():
                continue
            else:
                return None
        if not saw_change:
            return None
        at = _match_diff_slice(old_lines, removed)
        if at is None:
            return None
        return "".join([*old_lines[:at], *added, *old_lines[at + len(removed) :]])

    out: list[str] = []
    src = 0
    idx = first_hunk
    while idx < len(diff_lines):
        header = _HUNK_RE.match(diff_lines[idx])
        if header is None:
            return None
        old_start = int(header.group(1))
        old_count = int(header.group(2)) if header.group(2) is not None else 1
        new_count = int(header.group(4)) if header.group(4) is not None else 1
        old_left = old_count
        new_left = new_count
        target = 0 if (old_count == 0 and old_start == 0) else max(0, old_start - 1)
        if target < src or target > len(old_lines):
            return None
        out.extend(old_lines[src:target])
        src = target
        idx += 1
        last_target = ""
        while idx < len(diff_lines) and not diff_lines[idx].startswith("@@"):
            line = diff_lines[idx]
            if line.startswith("\\"):
                if last_target == "out" and out:
                    out[-1] = out[-1].rstrip("\r\n")
            elif line.startswith(" "):
                if src >= len(old_lines) or old_lines[src].rstrip("\r\n") != line[1:].rstrip("\r\n"):
                    return None
                out.append(old_lines[src])
                src += 1
                old_left -= 1
                new_left -= 1
                last_target = "out"
            elif line in ("\n", "\r\n"):
                if old_left <= 0 and new_left <= 0:
                    look = idx
                    while look < len(diff_lines) and diff_lines[look] in ("\n", "\r\n"):
                        look += 1
                    if look == len(diff_lines) or diff_lines[look].startswith(
                        ("@@", "diff ", "--- ", "+++ ")
                    ):
                        idx = look
                        continue
                if src >= len(old_lines) or old_lines[src].rstrip("\r\n") != "":
                    return None
                out.append(old_lines[src])
                src += 1
                old_left -= 1
                new_left -= 1
                last_target = "out"
            elif line.startswith("-"):
                if src >= len(old_lines) or old_lines[src].rstrip("\r\n") != line[1:].rstrip("\r\n"):
                    return None
                src += 1
                old_left -= 1
                last_target = "old"
            elif line.startswith("+"):
                out.append(line[1:])
                new_left -= 1
                last_target = "out"
            elif line.startswith(("diff ", "--- ", "+++ ")):
                idx = len(diff_lines)
                break
            else:
                return None
            idx += 1
    out.extend(old_lines[src:])
    return "".join(out)


def check_pre_write_diff(
    folder: str,
    raw_path: str,
    diff: str,
    *,
    settings: GuardSettings | None = None,
    saved: bool = True,
) -> tuple[Guard, str] | None:
    """Apply a unified diff in memory and report if it empties a large workspace file."""
    return check_pre_write_sequence(
        folder, raw_path, [("diff", diff)], settings=settings, saved=saved
    )


def scan_file_baseline(
    folder: str, settings: GuardSettings | None = None
) -> dict[str, FileEntry]:
    """Capture sizes and line counts of large regular files for post-step emptying detection."""
    cfg = settings or GuardSettings()
    root = Path(os.path.realpath(folder)) if folder else None
    if root is None or not root.is_dir():
        return {}
    min_size = min(cfg.emptied_min_bytes, cfg.emptied_min_lines)
    baseline: dict[str, FileEntry] = {}
    large_to_count: list[tuple[str, Path, int, int]] = []
    seen_files = 0
    small_spent = 0
    stack = [root]
    while stack and seen_files < _MAX_BASELINE_FILES:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name in _BASELINE_SKIP_DIRS:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    seen_files += 1
                    if seen_files > _MAX_BASELINE_FILES:
                        break
                    if st.st_size < min_size:
                        continue
                    rel = Path(entry.path).relative_to(root).as_posix()
                    # Count byte-small files first so large files cannot starve multi-line files.
                    if st.st_size >= cfg.emptied_min_bytes:
                        baseline[rel] = FileEntry(size=st.st_size, mtime_ns=st.st_mtime_ns, lines=0)
                        if st.st_size <= 1024 * 1024:
                            large_to_count.append((rel, Path(entry.path), st.st_size, st.st_mtime_ns))
                    elif small_spent + st.st_size <= _MAX_BASELINE_LINE_BYTES:
                        lines = _count_lines_bounded(Path(entry.path), st.st_size)
                        small_spent += st.st_size
                        if lines >= cfg.emptied_min_lines:
                            baseline[rel] = FileEntry(size=st.st_size, mtime_ns=st.st_mtime_ns, lines=lines)
        except OSError:
            continue
    read_budget = max(0, _MAX_BASELINE_LINE_BYTES - small_spent)
    for rel, path, size, mtime_ns in large_to_count:
        if read_budget < size:
            continue
        lines = _count_lines_bounded(path, size)
        read_budget -= size
        baseline[rel] = FileEntry(size=size, mtime_ns=mtime_ns, lines=lines)
    return baseline


def check_post_step_baseline(
    folder: str,
    baseline: dict[str, FileEntry],
    *,
    paths: Sequence[str] | None = None,
    settings: GuardSettings | None = None,
    saved: bool = True,
) -> Guard | None:
    """Compare files against `baseline` after a step and update entries that stayed valid."""
    cfg = settings or GuardSettings()
    root = Path(os.path.realpath(folder)) if folder else None
    if root is None or not root.is_dir():
        return None
    if paths is not None:
        targets: list[str] = []
        for raw in paths:
            resolved_pair = resolve_guard_path(str(root), raw)
            if resolved_pair is not None:
                targets.append(resolved_pair[1])
        targets = list(dict.fromkeys(targets))
    else:
        targets = list(baseline)

    for rel in targets:
        entry = baseline.get(rel)
        target = root / rel
        if entry is None:
            if paths is None:
                continue
            try:
                if target.is_file() and not target.is_symlink():
                    st = target.lstat()
                    lines = _count_lines_bounded(target, st.st_size)
                    if st.st_size >= cfg.emptied_min_bytes or lines >= cfg.emptied_min_lines:
                        baseline[rel] = FileEntry(size=st.st_size, mtime_ns=st.st_mtime_ns, lines=lines)
            except OSError:
                continue
            continue
        try:
            exists = target.exists()
            is_link = target.is_symlink()
            if not exists and not is_link:
                tripped = check_emptied_stats(
                    rel, entry.size, entry.lines, b"", settings=cfg, saved=saved, before=False
                )
                baseline.pop(rel, None)
                if tripped is not None:
                    return tripped
                continue
            if is_link or not target.is_file():
                baseline.pop(rel, None)
                continue
            st = target.lstat()
        except OSError:
            continue
        if st.st_size == entry.size and st.st_mtime_ns == entry.mtime_ns:
            continue
        if st.st_size <= _MAX_GUARD_FILE_BYTES:
            try:
                new_data = target.read_bytes()
            except OSError:
                continue
            tripped = check_emptied_stats(
                rel, entry.size, entry.lines, new_data, settings=cfg, saved=saved, before=False
            )
            if tripped is not None:
                return tripped
            new_lines = len(new_data.splitlines())
            if st.st_size >= cfg.emptied_min_bytes or new_lines >= cfg.emptied_min_lines:
                baseline[rel] = FileEntry(size=st.st_size, mtime_ns=st.st_mtime_ns, lines=new_lines)
            else:
                baseline.pop(rel, None)
        else:
            if (
                entry.size > 0
                and (entry.size >= cfg.emptied_min_bytes or entry.lines >= cfg.emptied_min_lines)
                and st.st_size <= max(16, int(entry.size * 0.05))
            ):
                return Guard(
                    kind="file_emptied",
                    count=entry.lines,
                    at=_utc_now(),
                    file=rel,
                    saved=saved,
                    before=False,
                )
            baseline[rel] = FileEntry(size=st.st_size, mtime_ns=st.st_mtime_ns, lines=0)

    if paths is None:
        # Pick up newly created large files so later redirections in the same run are checked too.
        fresh = scan_file_baseline(str(root), cfg)
        for rel, info in fresh.items():
            if rel not in baseline:
                baseline[rel] = info
    return None


def _hash_untracked(root: Path, rel: str, budget: int) -> tuple[bytes, int]:
    path = root / rel
    try:
        if path.is_symlink() or not path.is_file():
            return b"", budget
        st = path.lstat()
        if st.st_size <= min(budget, 256 * 1024):
            data = path.read_bytes()
            return data, budget - len(data)
        return f"{st.st_size}:{st.st_mtime_ns}".encode("utf-8"), budget
    except OSError:
        return b"", budget


def workspace_fingerprint(folder: str) -> str | None:
    """Return a SHA-256 fingerprint of workspace state without exposing file contents."""
    root = Path(os.path.realpath(folder)) if folder else None
    if root is None or not root.is_dir():
        return None
    digest = hashlib.sha256()
    git_bin = find_git_binary()
    if git_bin:
        git_env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GH_PROMPT_DISABLED": "1",
            "GIT_OPTIONAL_LOCKS": "0",
        }

        def _run_git(*args: str, timeout: float = 5.0) -> subprocess.CompletedProcess[bytes]:
            # Disable optional locks and fsmonitor to avoid index contention and repo-configured commands.
            return subprocess.run(
                [git_bin, "-c", "core.fsmonitor=false", *args],
                cwd=root,
                env=git_env,
                capture_output=True,
                timeout=timeout,
                check=False,
            )

        try:
            check = _run_git("rev-parse", "--is-inside-work-tree", timeout=3.0)
            if check.returncode == 0 and check.stdout.strip() == b"true":
                head = _run_git("rev-parse", "--verify", "HEAD", timeout=3.0)
                status = _run_git("status", "--porcelain=v1", "-z", "-uall")
                if status.returncode == 0:
                    digest.update(b"git\0")
                    digest.update(head.stdout.strip() if head.returncode == 0 else b"no-head")
                    digest.update(b"\0")
                    digest.update(status.stdout)
                    digest.update(b"\0")
                    if head.returncode == 0:
                        diff = _run_git("diff", "--no-ext-diff", "--no-textconv", "HEAD")
                        if diff.returncode != 0 or len(diff.stdout) > _MAX_FINGERPRINT_BYTES:
                            return None
                        digest.update(diff.stdout)
                        budget = _MAX_FINGERPRINT_BYTES - len(diff.stdout)
                    else:
                        staged = _run_git("diff", "--no-ext-diff", "--no-textconv", "--cached")
                        unstaged = _run_git("diff", "--no-ext-diff", "--no-textconv")
                        if (
                            staged.returncode != 0
                            or unstaged.returncode != 0
                            or len(staged.stdout) + len(unstaged.stdout) > _MAX_FINGERPRINT_BYTES
                        ):
                            return None
                        digest.update(b"cached\0")
                        digest.update(staged.stdout)
                        digest.update(b"\0work\0")
                        digest.update(unstaged.stdout)
                        budget = _MAX_FINGERPRINT_BYTES - len(staged.stdout) - len(unstaged.stdout)
                    tokens = status.stdout.split(b"\0")
                    for raw in tokens:
                        if raw.startswith(b"?? "):
                            if budget <= 0:
                                return None
                            rel = raw[3:].decode("utf-8", errors="replace")
                            payload, budget = _hash_untracked(root, rel, budget)
                            digest.update(b"\0u\0")
                            digest.update(raw[3:])
                            digest.update(b"\0")
                            digest.update(payload)
                    return digest.hexdigest()
        except (OSError, subprocess.SubprocessError):
            pass

    digest.update(b"plain\0")
    entries_found: list[tuple[str, int, int]] = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name in _BASELINE_SKIP_DIRS:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        if len(entries_found) >= 2_000:
                            return None
                        st = entry.stat(follow_symlinks=False)
                        rel = Path(entry.path).relative_to(root).as_posix()
                        entries_found.append((rel, st.st_size, st.st_mtime_ns))
                    except OSError:
                        continue
        except OSError:
            continue
    budget = _MAX_FINGERPRINT_BYTES
    for rel, size, mtime_ns in sorted(entries_found):
        digest.update(f"{rel}\0{size}\0".encode("utf-8"))
        if size <= min(budget, 256 * 1024):
            payload, budget = _hash_untracked(root, rel, budget)
            digest.update(payload)
            digest.update(b"\0")
        else:
            digest.update(f"{mtime_ns}\0".encode("utf-8"))
    return digest.hexdigest()


@dataclass
class _ProxyApproval:
    step_id: str
    tool_name: str
    args_digest: str
    schema_hash: str
    tainted: bool
    agent_mode: str
    bypass: bool
    sandbox_policy: str
    workspace_path: str
    policy_revision: int
    session_policy_revision: int
    expires_at: float


def _proxy_args_digest(tool_name: str, arguments: dict[str, Any]) -> str:
    encoded = json.dumps(
        {"tool": tool_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _agreed_for(runner: AgentRunner, keeper: Any) -> WorkAgreed:
    agreed = _AGREED_BY_KEEPER.get(keeper)
    if agreed is None or agreed._agent is not runner:
        agreed = WorkAgreed(runner, keeper._chosen, keeper)
        _AGREED_BY_KEEPER[keeper] = agreed
    return agreed


def _failed_try_details(tool: ToolCallItem) -> tuple[str, str, list[str], str]:
    try:
        loaded = json.loads(tool.arguments_json or "{}")
        given = loaded if isinstance(loaded, dict) else {}
    except ValueError:
        given = {}
    raw_others = given.get("others")
    others = raw_others if isinstance(raw_others, list) else ()
    files = [
        str(path)
        for path in (given.get("path"), *others)
        if isinstance(path, str) and path.strip()
    ]
    if tool.name == "run_command":
        detail = str(given.get("command") or "").strip()
    else:
        detail = files[0] if files else ""
    # Defer length clipping until after `.env` values are scrubbed so no prefix survives.
    summary = words.clean_said(f"{tool.name}: {detail}" if detail else tool.name)
    reason = words.clean_said(tool.output or "")
    return summary, reason, list(dict.fromkeys(files)), tool.name
TAINT_GATED_TOOLS = frozenset({"run_command", "web_search", "web_fetch", "call_tool", "git push"})


def is_taint_gated(tool_name: str, *, command: str | None = None) -> bool:
    """Whether an action needs fresh approval whenever outside text has been read."""
    # Third-party external MCP tools map to other_tool; proxied calls use canonical names.
    return tool_name in TAINT_GATED_TOOLS or tool_name == "other_tool" or command is not None


@dataclass
class Ending:
    """How a prompt to an agent ended."""

    outcome: RunOutcome = "completed"
    detail: str | None = None
    tokens_in: int | None = None
    tokens_cached: int | None = None
    tokens_out: int | None = None
    fast: bool = False


class AgentTurn:
    def __init__(self, runner: AgentRunner, session: SessionSummary, run_id: str) -> None:
        self._runner = runner
        self.session = session
        self._run_id = run_id
        self._message: ChatMessage | None = None
        self._saved_at = 0.0
        self._thought_since: float | None = None
        # Agents tell their thoughts in short once they had them, so the time counts from here.
        self._quiet_since = time.monotonic()
        self._steps: dict[str, tuple[ChatMessage, ToolCallItem]] = {}
        self.process: AgentProcess | None = None
        self._created: dict[str, set[str]] = {}
        self._before: dict[str, dict[str, bytes]] = {}
        self._status = ("", "")
        self._has_spoken = False
        self._prompt_open = True
        self._key_waits: list[tuple[str, str]] = []
        self._proxy_approvals: list[_ProxyApproval] = []
        self._app_call = asyncio.Lock()
        self._app_tasks: set[asyncio.Task[Any]] = set()
        self.counted_step_turn = False

    def guard_settings(self) -> GuardSettings:
        getter = getattr(self._runner, "guard_settings", None)
        return getter() if callable(getter) else GuardSettings()

    def is_guard_saved(self) -> bool:
        checker = getattr(self._runner, "is_guard_saved", None)
        return bool(checker(self.session.id)) if callable(checker) else False

    def _note_activity(self) -> None:
        note = getattr(self._runner, "note_guard_activity", None)
        if callable(note):
            note(self.session.id)

    async def trip_guard(self, guard: Guard) -> bool:
        tripper = getattr(self._runner, "trip_guard", None)
        if not callable(tripper):
            return False
        return await tripper(self.session.id, self._run_id, guard, cancel_run=True)

    @property
    def folder(self) -> str:
        return self.session.workspace_path

    @property
    def has_spoken(self) -> bool:
        """Whether it said anything since the last prompt."""
        return self._has_spoken

    def begins(self, session: SessionSummary) -> None:
        """Before each prompt. What may be done can have changed since the last one."""
        self.session = session.for_turn(self.session.worker)
        self._has_spoken = False
        self._prompt_open = True
        self.counted_step_turn = False

    def close_prompt(self) -> None:
        """Marks the current prompt as ending so late tool calls cannot open new key cards."""
        self._prompt_open = False
        self._proxy_approvals.clear()
        for task in self._app_tasks:
            if not task.cancelling():
                task.cancel()

    def _is_ending(self) -> bool:
        rt = self._runner._rt(self.session.id)
        return (
            not self._prompt_open
            or rt.stopping_run_id == self._run_id
            or rt.pending_interrupt
            or (rt.active_run_id is not None and rt.active_run_id != self._run_id)
        )

    async def _tell(self, event: dict[str, Any]) -> None:
        await self._runner.broadcaster.broadcast(self.session.id, event)

    async def status(self, state: str, words: str) -> None:
        words = self._runner.nets.out_of(self.session.id, words)
        if self._key_waits and state not in ("waiting_answer", "waiting_approval"):
            state, words = "waiting_answer", self._key_waits[0][1]
        if self._status == (state, words):
            return
        if state in ("waiting_approval", "waiting_answer"):
            self._note_activity()
        if state == "thinking" and self._status[0] != "thinking":
            self._quiet_since = time.monotonic()
        self._status = (state, words)
        await self._runner._set_status_and_broadcast(self.session.id, state, words)

    # What it says

    async def think(self, words: str) -> None:
        if not words:
            return
        self._note_activity()
        message = self._message
        if message is None or message.content or message.tool_calls:
            message = await self._begin_message()
        if self._thought_since is None:
            self._thought_since = self._quiet_since
        await self.status("thinking", "Thinking")
        message.reasoning_content = (message.reasoning_content or "") + words
        await self._tell({"type": "reasoning_delta", "message_id": message.id, "delta": words})
        await self._save_now_and_then(message)

    async def say(self, words: str) -> None:
        if not words:
            return
        self._note_activity()
        message = self._message
        if message is None or message.tool_calls:
            message = await self._begin_message()
        self._end_thought(message)
        self._has_spoken = self._has_spoken or bool(words.strip())
        await self.status("streaming", "Writing")
        message.content += words
        await self._tell({"type": "content_delta", "message_id": message.id, "delta": words})
        await self._save_now_and_then(message)

    async def new_paragraph(self) -> None:
        """Before another piece of text that belongs to the same message."""
        if self._message is not None and self._message.content and not self._message.tool_calls:
            await self.say("\n\n")

    async def _ensure_nets(self) -> None:
        if self._runner.nets.knows(self.session.id):
            return
        record = (
            self._runner.keeper.record_of(self.session.id)
            if self._runner.keeper is not None
            else None
        )
        candidates = (
            self.session.workspace_path,
            self.session.copy_of,
            record.project if record is not None else None,
        )
        folders = tuple(
            dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder))
        )
        if folders:
            await self._runner.nets.begin(self.session.id, *folders)

    async def _begin_message(self) -> ChatMessage:
        await self.end_message()
        await self._ensure_nets()
        message = ChatMessage(
            id=str(uuid.uuid4()), session_id=self.session.id, role="assistant", created_at=utc_now(),
            worker=self.session.worker,
        )
        self._message = message
        await self._runner.db.add_message(message)
        await self._tell({"type": "message_created", "message": message.model_dump()})
        return message

    _suggestion: str | None = None

    def suggest(self, text: str) -> None:
        value = text.strip()
        if value and len(value) <= 240 and not value.startswith("/") and self.scrub_text(value) == value:
            self._suggestion = value

    async def end_message(self, outcome: RunOutcome = "completed") -> None:
        message, self._message = self._message, None
        if message is None:
            return
        self._end_thought(message)
        await self._runner.db.update_message(message)
        payload = message.model_dump()
        if outcome == "completed" and self._suggestion:
            payload["prompt_suggestion"] = self._suggestion
        self._suggestion = None
        await self._tell({"type": "turn_completed", "message": payload, "outcome": outcome})

    def _end_thought(self, message: ChatMessage) -> None:
        if self._thought_since is not None:
            message.thinking_seconds = round(max(0.1, time.monotonic() - self._thought_since), 1)
            self._thought_since = None

    async def _save_now_and_then(self, message: ChatMessage) -> None:
        if time.monotonic() - self._saved_at > _SAVE_EVERY_SECONDS:
            self._saved_at = time.monotonic()
            await self._runner.db.update_message(message)

    # What it does

    def has_step(self, id: str) -> bool:
        """Whether a step with this ID is already known in this turn."""
        return id in self._steps

    def parent_of(self, id: str) -> str | None:
        """The spawning helper call ID for a step, if it belongs to one."""
        known = self._steps.get(id)
        return known[1].parent_call_id if known is not None else None

    async def attach_parent(
        self,
        id: str,
        parent_call_id: str | None,
        helper_name: str | None = None,
    ) -> bool:
        """Backfills missing parent metadata without mutating tool arguments or status."""
        known = self._steps.get(id)
        if known is None:
            return False
        message, tool = known
        parent = parent_call_id if parent_call_id and parent_call_id != id else None
        helper = helper_name.strip() or None if isinstance(helper_name, str) else None
        changed = False
        if tool.parent_call_id is None and parent is not None:
            tool.parent_call_id = parent
            changed = True
        if tool.helper_name is None and helper is not None and tool.parent_call_id == parent:
            tool.helper_name = helper
            changed = True
        if changed:
            await self._changed(message, tool)
        return changed

    async def step(
        self,
        id: str,
        name: str,
        arguments: dict[str, Any],
        *,
        diff: str | None = None,
        parent_call_id: str | None = None,
        helper_name: str | None = None,
    ) -> None:
        """A tool it uses. Called again for one that is known, it completes what is known."""
        self._note_activity()
        await self._ensure_nets()
        self._runner.nets.hear(self.session.id, arguments)
        written = json.dumps(arguments, ensure_ascii=False)
        parent = parent_call_id if parent_call_id and parent_call_id != id else None
        helper = helper_name.strip() or None if isinstance(helper_name, str) else None
        if name in _CHANGES and getattr(self._runner, "keeper", None):
            before = self._before.setdefault(id, {})
            others = arguments.get("others")
            paths = [arguments.get("path"), *(others if isinstance(others, list) else [])]
            for path in paths[:32]:
                if isinstance(path, str) and path and path not in before:
                    raw = await asyncio.to_thread(origin_bytes, self.session.workspace_path, path)
                    if raw is not None:
                        before[path] = raw
        if known := self._steps.get(id):
            message, tool = known
            # What someone is being asked about stays what it is.
            if tool.status != "running":
                return
            next_diff = diff or tool.diff_preview
            next_parent = tool.parent_call_id or parent
            next_helper = tool.helper_name or helper
            if (tool.name, tool.arguments_json, next_diff, next_parent, next_helper) == (
                name,
                written,
                tool.diff_preview,
                tool.parent_call_id,
                tool.helper_name,
            ):
                return
            tool.name, tool.arguments_json = name, written
            tool.diff_preview = next_diff
            tool.parent_call_id = next_parent
            tool.helper_name = next_helper
            await self._changed(message, tool)
            return
        message = self._message or await self._begin_message()
        self._end_thought(message)
        tool = ToolCallItem(
            id=id,
            name=name,
            arguments_json=written,
            timed_out=False,
            diff_preview=diff,
            parent_call_id=parent,
            helper_name=helper,
        )
        message.tool_calls.append(tool)
        self._steps[id] = (message, tool)
        await self._runner.db.update_message(message)
        await self._tell(
            {
                "type": "tool_call_started",
                "message_id": message.id,
                "tool_call": tool.model_dump(),
            }
        )
        if self._status[0] not in ("waiting_answer", "waiting_approval"):
            await self.status("running_tool", name)

    async def step_output(self, id: str, words: str) -> None:
        if (known := self._steps.get(id)) and words:
            self._note_activity()
            message, tool = known
            tool.output = truncate_output((tool.output or "") + words)
            event: dict[str, Any] = {
                "type": "tool_output_delta",
                "message_id": message.id,
                "tool_call_id": id,
                "delta": words,
            }
            if tool.parent_call_id is not None:
                event["parent_call_id"] = tool.parent_call_id
            await self._tell(event)

    async def end_step(
        self, id: str, *, output: str | None = None, worked: bool = True, diff: str | None = None
    ) -> None:
        known = self._steps.get(id)
        if known is None or known[1].status not in _OPEN:
            return
        message, tool = known
        tool.status = "completed" if worked else "error"
        if output is not None:
            tool.output = truncate_output(output)
        tool.diff_preview = diff or tool.diff_preview
        self._note_activity()
        await self._changed(message, tool)
        before = self._before.pop(id, {})
        if worked and before and (keeper := getattr(self._runner, "keeper", None)):
            for path, raw in before.items():
                after = await asyncio.to_thread(origin_bytes, self.session.workspace_path, path)
                if after is not None:
                    await keeper.wrote(self.session, id, path, raw, after)
        made = self._created.pop(id, None)
        if worked and made:
            from ..stakes import Effects, note
            own = self._runner._rt(self.session.id).own_temp
            note(Effects(made=made), own)
            while len(own) > 128:
                del own[next(iter(own))]
        await self._after_step(id, tool, worked)

    async def _after_step(self, id: str, tool: ToolCallItem, worked: bool) -> None:
        if not worked:
            await self._record_failed_try(tool)
        if tool.name not in _ONLY_LOOKS:
            post_checker = getattr(self._runner, "check_post_step_files", None)
            if callable(post_checker):
                paths: list[str] | None = None
                if tool.name in _CHANGES:
                    try:
                        parsed = json.loads(tool.arguments_json or "{}")
                    except ValueError:
                        parsed = {}
                    if isinstance(parsed, dict):
                        named = [
                            str(p)
                            for p in (parsed.get("path"), *(parsed.get("others") or []))
                            if isinstance(p, str) and p.strip()
                        ]
                        paths = named or None
                if (post_guard := await post_checker(self.session.id, self._run_id, paths=paths)) is not None:
                    await self.trip_guard(post_guard)
                    return
        if not worked:
            err_checker = getattr(self._runner, "record_guard_error", None)
            if callable(err_checker):
                cleaned = self.scrub_text(tool.output or "")
                if (err_guard := err_checker(self.session.id, self._run_id, tool.name, cleaned)) is not None:
                    await self.trip_guard(err_guard)
                    return
        disk_checker = getattr(self._runner, "check_guard_disk", None)
        if callable(disk_checker):
            if (disk_guard := disk_checker(self.session.id, self._run_id)) is not None:
                await self.trip_guard(disk_guard)
                return
        if tool.name not in ("ask_user", "ask_for_key") and not any(
            other.status in _OPEN for other_id, (_, other) in self._steps.items() if other_id != id
        ):
            self.counted_step_turn = True
            turn_checker = getattr(self._runner, "record_guard_turn", None)
            if callable(turn_checker):
                current_session = await self.session_now()
                if (
                    turn_guard := await turn_checker(
                        self.session.id, self._run_id, session=current_session
                    )
                ) is not None:
                    await self.trip_guard(turn_guard)

    async def _record_failed_try(self, tool: ToolCallItem) -> None:
        keeper = self._runner.keeper
        if keeper is None or keeper.is_paused(self.session.id):
            return
        raw_summary, raw_reason, files, kind = _failed_try_details(tool)
        try:
            # Ensure the record exists in keeper._records because WorkAgreed._ensure_record writes to a copy.
            if keeper.record_of(self.session.id) is None:
                if await self._runner.db.get_session(self.session.id) is None:
                    return
                await keeper.created(self.session)
            agreed = _agreed_for(self._runner, keeper)
            scrub = await agreed._scrubber(self.session)
            summary = words.clean_error(scrub(raw_summary), 200)
            reason = words.clean_error(scrub(raw_reason), 300)
            await agreed.record_failed_try(
                self.session,
                summary=summary,
                reason=reason,
                files=files,
                kind=kind,
                agent_id=self.session.agent_id,
            )
        except (AgreedMissing, GitProblem, OSError, sqlite3.OperationalError) as exc:
            logger.warning("Could not record failed tool call: %s", type(exc).__name__)

    async def refuse_step(
        self, id: str, why: str, *, reason: str = "Blocked", reviewed: bool = False
    ) -> None:
        known = self._steps.get(id)
        # Codex can report the reason after the tool's final event.
        if known is None or (known[1].status not in _OPEN and not reviewed):
            return
        message, tool = known
        tool.status = "rejected"
        tool.stop_reason = reason
        tool.output = why
        await self._changed(message, tool)

    async def _changed(self, message: ChatMessage, tool: ToolCallItem) -> None:
        await self._runner.db.update_message(message)
        await self._tell(
            {
                "type": "tool_call_updated",
                "message_id": message.id,
                "tool_call": tool.model_dump(),
            }
        )

    async def plan(self, steps: list[PlanStep]) -> None:
        await self._runner.db.update_plan(self.session.id, steps)
        await self._tell({"type": "plan_updated", "steps": [s.model_dump() for s in steps]})

    # What it asks

    async def session_now(self) -> SessionSummary:
        """With what was changed in it since the turn began."""
        session = await self._runner.db.get_session(self.session.id)
        return session.for_turn(self.session.worker) if session else self.session

    async def _kept_removal(self, session: SessionSummary, command: str, folder: str) -> bool:
        from ..git_work import keep_ignored
        from ..stakes import Step, judge

        runtime = self._runner._rt(session.id)
        name = runtime.saved_before
        if not name or runtime.extra_files >= 8:
            return False
        match = re.fullmatch(r"rm +(?:-f +)?(?:-- +)?([\w./-]+)", command)
        if not match or match[1].startswith("-") or ".." in Path(match[1]).parts:
            return False
        path = Path(folder) / match[1]
        if not path.is_absolute() or not path.is_relative_to(Path(session.workspace_path)):
            return False
        step = Step(command=command, folder=folder, project=session.workspace_path)
        verdict = await asyncio.to_thread(judge, step, ())
        if [f.kind for f in verdict.why] != ["deletes"]:
            return False
        runtime.extra_files += 1
        saved = await keep_ignored(session.workspace_path, session.id, name, path, self.scrub_text)
        return saved and runtime.saved_before == name

    async def may(
        self,
        id: str,
        *,
        command: str | None = None,
        why: str = "",
        always_ask: bool = False,
        folder: str = "",
        review: Literal["helper", "person", "critical"] | None = None,
    ) -> bool:
        """Whether the person allows a step, which has to be known already.

        folder: where a command runs, when the agent says so."""
        session = await self.session_now()
        known = self._steps.get(id)
        if known is None:
            return False
        message, tool = known
        if session.agent_mode in ("ask", "plan"):
            await self.refuse_step(id, "Blocked: this session may only look.")
            return False
        given = json.loads(tool.arguments_json)
        paths = [given.get("path"), *(given.get("others") or [])]
        if ((command and update_paths.mentions(command, folder or self.folder))
                or any(path and update_paths.protected(str(path), self.folder, parents=tool.name in _CHANGES)
                       for path in paths)):
            await self.refuse_step(id, words.UPDATE_PRIVATE)
            return False
        other = given.get("tool") if tool.name == "other_tool" else None
        if str(other).strip().casefold() in _MAC_TOOLS or (command and _MAC_COMMAND.search(command)):
            await self.refuse_step(id, "Use this session's app tools instead.")  # words: draft
            return False
        is_change = tool.name in _CHANGES
        if session.bypass and review != "critical":
            return True
        if session.sandbox_policy == "read_only" and not session.bypass and (is_change or (
            tool.name == "run_command" and session.agent_mode == "auto"
        )):
            await self.refuse_step(id, "Blocked: this session may not change files.")
            return False
        await self._runner._wait_pending_taint(session.id)
        tainted = self._runner.tainted_by(session.id)
        start_tainted = bool(tainted)
        is_rule = await self._runner.is_rule_session(session.id)
        automatic = session.agent_mode == "auto" and review is not None
        others: list[int] | None = None
        if automatic:
            touches_protected = serious = False
            if review == "helper":
                why = await self._runner.auto_question(session, tool.name, given, command, folder) or ""
                if why and command and command.startswith(("kill ", "pkill ")) and self.process and (root := self.process.live_pid):
                    others = await asyncio.to_thread(other_targets, command, root)
                    if others == [] and self.process.live_pid == root:
                        why = ""
                if not why:
                    if command and command.startswith("rm "):
                        await self._kept_removal(session, command, folder or self.folder)
                    return True
        else:
            taint_gated = start_tainted and is_taint_gated(tool.name, command=command)
            if tainted and is_change and (computer := getattr(self._runner, "computer", None)):
                arguments = json.loads(tool.arguments_json)
                asks, _ = computer.judge(session.id, tool.name, arguments, session.workspace_path, sources=tainted)
                taint_gated |= asks
            full_access = session.agent_mode == "auto" and session.sandbox_policy == "unrestricted"
            touches_protected = is_change and self._is_rule_protected(tool, full_access=full_access)
            # Check taint, always-ask, rule-session, and protected-path gates before bypasses.
            serious = tool.name == "run_command" and await self._runner.serious_command(session, command)
            if (command and folder and tool.name == "run_command" and not always_ask and not start_tainted
                    and not is_rule and not touches_protected and session.agent_mode == "auto" and session.sandbox_policy == "workspace"):
                if serious and command.startswith(("kill ", "pkill ")) and self.process and (root := self.process.live_pid):
                    others = await asyncio.to_thread(other_targets, command, root)
                    if others == [] and self.process.live_pid == root and not self._runner.tainted_by(session.id):
                        return True
                if command.startswith("rm ") and await self._kept_removal(session, command, folder):
                    return not self._runner.tainted_by(session.id)
                if not serious and re.fullmatch(r"(?:touch +|(?:echo|printf) +[\w .-]+> *)/[\w./-]+", command):
                    from ..stakes import of_command
                    effects = await asyncio.to_thread(of_command, command, folder, session.workspace_path)
                    if effects.sure and len(effects.commands) == 1 and effects.made:
                        self._created[id] = {p for p in effects.made if not Path(p).is_relative_to(session.workspace_path)}
            if not serious and not taint_gated and not always_ask and not is_rule and not touches_protected:
                # Alone it may do everything only where nothing holds it back. Otherwise the agent
                # has settled by itself what is safe, and what it still asks about goes to the person.
                if full_access:
                    return True
                if is_change and self._is_harmless_place(tool) and (
                    session.auto_approve or session.agent_mode == "auto"
                ):
                    return True
                # The provider can ask about even a plain listing when its app tools are on.
                if (tool.name == "run_command" and session.agent_mode == "auto" and self.apps_on()
                        and command in ("ls", "ls -l", "ls -la", "pwd")):
                    return True
                if tool.name == "run_command" and self._runner.is_always_allowed(session, command):
                    return True
                # In Agent only project reads qualify. Auto admits other low-risk work.
                if (
                    folder and not start_tainted and tool.name == "run_command"
                    and session.agent_mode in ("agent", "auto") and session.sandbox_policy == "workspace"
                    and await self._runner.calm_command(session, command, folder)
                    and not self._runner.tainted_by(session.id)
                ):
                    return True

        # Escape invisible/bidi chars and collapse newlines before storing or broadcasting.
        raw_summary = why or (self._protected_summary(tool) if touches_protected else _in_short(tool))
        if others:
            raw_summary += " " + words.other_processes(", ".join(map(str, others)))
        summary = " ".join(plain(raw_summary, strict=True).split())
        if tainted and not automatic:
            source = clean_taint_source(self._runner.nets.out_of(session.id, tainted[0]))
            if source:
                summary = words.after_reading(source, summary)
        runner = self._runner
        start_policy_rev = runner._rt(session.id).policy_revision
        start_session_policy_rev = runner._rt(session.id).session_policy_revision
        approval = ApprovalRequest(
            id=str(uuid.uuid4()),
            session_id=session.id,
            tool_call_id=id,
            tool_name=tool.name,
            summary=summary,
            arguments_json=tool.arguments_json,
            diff_preview=tool.diff_preview,
            command=command,
            # Its own rules hold it, not our sandbox. So the whole command has to be looked at.
            sandboxed=False if command is not None else None,
            serious=serious,
            created_at=utc_now(),
        )
        tool.status = "pending_approval"
        tool.approval_id = approval.id
        future = await runner.wait_for_approval(
            approval,
            self._run_id,
            expected_policy_rev=start_policy_rev,
            expected_session_policy_rev=start_session_policy_rev,
            was_tainted=None if automatic else start_tainted,
        )
        created_in_db = False
        shown = False
        try:
            if future.done():
                if future.cancelled():
                    raise asyncio.CancelledError()
                decision = future.result()
            else:
                await runner.db.create_approval(approval)
                created_in_db = True
                if future.done():
                    if future.cancelled():
                        raise asyncio.CancelledError()
                    decision = future.result()
                else:
                    await self._changed(message, tool)
                    await self._tell(
                        {
                            "type": "approval_required",
                            "message_id": message.id,
                            "approval": approval.model_dump(),
                        }
                    )
                    shown = True
                    await self.status("waiting_approval", approval.summary)
                    decision = await future
        except BaseException:
            await runner.db.cancel_approval(approval.id)
            raise
        finally:
            runner.approvals.cleanup(approval.id)
        if decision in ("approve", "approve_session", "approve_always"):
            if is_rule and decision != "approve":
                await self.refuse_step(id, words.NOT_OFFERED)
                return False
            fresh_session = await self.session_now()
            await runner._wait_pending_taint(session.id)
            fresh_tainted = runner.tainted_by(session.id)
            tainted_meanwhile = not automatic and not start_tainted and bool(fresh_tainted)
            became_rule = not is_rule and await runner.is_rule_session(session.id)
            if (
                became_rule
                or fresh_session.agent_mode in ("ask", "plan")
                or (fresh_session.sandbox_policy == "read_only" and is_change and not fresh_session.bypass)
                or fresh_session.workspace_path != session.workspace_path
                or fresh_session.sandbox_policy != session.sandbox_policy
                or runner._rt(session.id).session_policy_revision != start_session_policy_rev
                or runner._rt(session.id).policy_revision != start_policy_rev
                or tainted_meanwhile
            ):
                await self.refuse_step(
                    id,
                    "Blocked: this session read outside content before this step ran."
                    if tainted_meanwhile
                    else "Blocked: what this session may do was changed meanwhile.",
                )
                return False
            tool.status = "running"
            await self._changed(message, tool)
            await self.status("running_tool", tool.name)
            await runner._wait_pending_taint(session.id)
            if not automatic and not start_tainted and runner.tainted_by(session.id):
                await self.refuse_step(
                    id, "Blocked: this session read outside content before this step ran."
                )
                return False
            return True
        if decision == "reject":
            refusal = "Rejected by user."
        else:
            if created_in_db and await runner.db.cancel_approval(approval.id):
                await self._tell({"type": "approval_cancelled", "approval_id": approval.id})
            if not shown:
                tool.approval_id = None
            await runner._wait_pending_taint(session.id)
            refusal = (
                "Blocked: this session read outside content before this step ran."
                if not start_tainted and runner.tainted_by(session.id)
                else "Blocked: what this session may do was changed meanwhile."
            )
        await self.refuse_step(id, refusal, reason="Denied" if decision == "reject" else "Blocked")
        return False

    async def answer_to(
        self,
        id: str,
        question: str,
        options: list[str],
        *,
        parent_call_id: str | None = None,
        helper_name: str | None = None,
        on_step: Callable[[str], None] | None = None,
    ) -> str:
        """Asks the person and gives back what they said."""
        # Each question is a step of its own, also where the agent asked several at once.
        step = f"{id}_{uuid.uuid4().hex[:6]}"
        await self.step(
            step,
            "ask_user",
            {"question": question, "options": options},
            parent_call_id=parent_call_id,
            helper_name=helper_name,
        )
        if on_step is not None:
            on_step(step)
        message, tool = self._steps[step]
        asked = UserQuestion(
            id=str(uuid.uuid4()),
            session_id=self.session.id,
            tool_call_id=step,
            question=question,
            options=options,
            created_at=utc_now(),
        )
        tool.status = "waiting_answer"
        tool.question_id = asked.id
        runner = self._runner
        future = await runner.wait_for_answer(asked, self._run_id)
        try:
            await runner.db.create_question(asked)
            await self._changed(message, tool)
            await self._tell(
                {
                    "type": "question_required",
                    "message_id": message.id,
                    "question": asked.model_dump(),
                }
            )
            await self.status("waiting_answer", question)
            answer = str(await future)
        except BaseException:
            await runner.db.cancel_question(asked.id)
            raise
        finally:
            runner.questions.cleanup(asked.id)
        # The person has seen the options without the values of `.env`.
        shown = {self._runner.nets.out_of(self.session.id, option): option for option in options}
        answer = shown.get(answer, answer)
        await self.end_step(step, output=f"User answered: {answer}")
        await self.status("thinking", "Thinking")
        return answer

    async def ask_for_key(self, name: str, why: str, who: str | None = None) -> str:
        """Asks the person for a key, which goes straight to `.env` without returning here."""
        asked = self._runner.asked
        if asked is None:
            return self._runner.nets.out_of(self.session.id, "Asking for keys is not available.")
        if self._is_ending():
            return self._runner.nets.out_of(self.session.id, "Stopped before the person answered.")
        if who is None:
            from .checks import AGENT_NAMES

            who = AGENT_NAMES.get(self.session.agent_id)
        allowed = env.may_be_new(name) and not env.is_risky(name)
        waiting = self._runner.nets.out_of(self.session.id, words.wants_a_key(name))
        wait_entry: tuple[str, str] | None = None
        try:
            if allowed:
                wait_entry = (uuid.uuid4().hex, waiting)
                self._key_waits.append(wait_entry)
                await self.status("waiting_answer", waiting)
                # Re-check right before asked.ask registers _Pending with no await in between.
                if self._is_ending():
                    return self._runner.nets.out_of(
                        self.session.id, "Stopped before the person answered."
                    )
            answer = await asked.ask(self.session.id, name, why, who)
        finally:
            if wait_entry is not None and wait_entry in self._key_waits:
                self._key_waits.remove(wait_entry)
        if allowed and not self._is_ending():
            if self._key_waits:
                await self.status("waiting_answer", self._key_waits[0][1])
            elif self._status[0] == "waiting_answer":
                await self.status("thinking", "Thinking")
        return self._runner.nets.out_of(self.session.id, answer)

    def _tools_store(self) -> Any | None:
        return getattr(self._runner, "tools", None)

    def scrub_text(self, text: str) -> str:
        """Scrubs session `.env` values, MCP secrets, and targeted secret patterns."""
        if not text:
            return text
        cleaned = self._runner.nets.out_of(self.session.id, text)
        store = self._tools_store()
        if store is not None and hasattr(store, "secrets") and hasattr(store.secrets, "scrubber"):
            cleaned = store.secrets.scrubber.out_of(cleaned)
        return redact_secrets(cleaned)

    def _prune_proxy_approvals(self) -> None:
        now = time.monotonic()
        self._proxy_approvals = [entry for entry in self._proxy_approvals if entry.expires_at > now]

    def _record_proxy_approval(
        self,
        *,
        step_id: str,
        tool_name: str,
        digest_args: dict[str, Any],
        schema_hash: str,
        tainted: bool,
        session: SessionSummary,
        policy_revision: int,
        session_policy_revision: int,
    ) -> None:
        self._prune_proxy_approvals()
        self._proxy_approvals.append(
            _ProxyApproval(
                step_id=step_id,
                tool_name=tool_name,
                args_digest=_proxy_args_digest(tool_name, digest_args),
                schema_hash=schema_hash,
                tainted=tainted,
                agent_mode=session.agent_mode,
                bypass=session.bypass,
                sandbox_policy=session.sandbox_policy,
                workspace_path=session.workspace_path,
                policy_revision=policy_revision,
                session_policy_revision=session_policy_revision,
                expires_at=time.monotonic() + _PROXY_APPROVAL_TTL_SECONDS,
            )
        )

    def _take_proxy_approval(
        self,
        *,
        tool_name: str,
        digest_args: dict[str, Any],
        schema_hash: str,
        tainted: bool,
        session: SessionSummary,
    ) -> str | None:
        self._prune_proxy_approvals()
        digest = _proxy_args_digest(tool_name, digest_args)
        rt = self._runner._rt(session.id)
        for index, entry in enumerate(self._proxy_approvals):
            if (
                entry.tool_name != tool_name
                or entry.args_digest != digest
                or entry.schema_hash != schema_hash
                or entry.agent_mode != session.agent_mode
                or entry.bypass != session.bypass
                or entry.sandbox_policy != session.sandbox_policy
                or entry.workspace_path != session.workspace_path
                or entry.policy_revision != rt.policy_revision
                or entry.session_policy_revision != rt.session_policy_revision
            ):
                continue
            if not entry.tainted and tainted:
                continue
            self._proxy_approvals.pop(index)
            return entry.step_id
        return None

    async def approve_outer_proxy_call(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        parent_call_id: str | None = None,
        helper_name: str | None = None,
        native_reason: str | None = None,
    ) -> bool:
        """Runs one authoritative approval for a proxied call and reuses the step inside PermissionBridge."""
        session = await self.session_now()
        if session.agent_mode in ("ask", "plan"):
            return False
        store = self._tools_store()
        if tool_name == "web_search":
            query = str(arguments.get("query") or "").strip()
            if not query or store is None or not store.config.web.enabled:
                return False
            step_args: dict[str, Any] = {"query": query}
            digest_args: dict[str, Any] = {"query": query}
            schema_hash = ""
            why = words.wants_to_search_web(query)
            always_ask = False
        elif tool_name == "web_fetch":
            url = str(arguments.get("url") or "").strip()
            if not url or store is None or not store.config.web.enabled:
                return False
            place = web_place(url) or url
            step_args = {"url": url}
            digest_args = {"url": url}
            schema_hash = ""
            why = words.wants_to_open(place)
            always_ask = False
        elif tool_name == "call_tool":
            server_ref = str(arguments.get("server") or "").strip()
            tool_ref = str(arguments.get("tool") or "").strip()
            raw_args = arguments.get("arguments")
            if not server_ref or not tool_ref or tool_ref.casefold() in _MAC_TOOLS or store is None:
                return False
            if raw_args is None:
                tool_args: dict[str, Any] = {}
            elif isinstance(raw_args, dict):
                tool_args = raw_args
            else:
                return False
            server = self._find_server(store, server_ref)
            tool = self._find_tool(server, tool_ref) if server is not None else None
            if (
                server is None
                or tool is None
                or not tool.enabled
                or tool.mode == "blocked"
                or store._clients.get(server.id) is None
            ):
                return False
            await self._runner._wait_pending_taint(session.id)
            if self._tool_is_pre_allowed(session, server, tool):
                return True
            step_args = {
                "server_id": server.id,
                "server": server.name,
                "tool": tool.name,
                "schema_hash": tool.schema_hash,
                "arguments": tool_args,
            }
            digest_args = {"server_id": server.id, "tool": tool.name, "arguments": tool_args}
            schema_hash = tool.schema_hash
            why = words.wants_to_run_tool(tool.name, server.name)
            always_ask = True
        else:
            return False

        proxy_id = f"proxy_{uuid.uuid4().hex[:8]}"
        await self.step(
            proxy_id,
            tool_name,
            step_args,
            parent_call_id=parent_call_id,
            helper_name=helper_name,
        )
        try:
            await self._runner._wait_pending_taint(session.id)
            start_tainted = bool(self._runner.tainted_by(session.id))
            if not await self.may(
                proxy_id, why=native_reason or why, always_ask=always_ask,
                review="person" if native_reason is not None else None,
            ):
                return False
            fresh = await self.session_now()
            if fresh.agent_mode in ("ask", "plan"):
                await self.refuse_step(proxy_id, "Blocked: this session may only look.")
                return False
            await self._runner._wait_pending_taint(session.id)
            fresh_tainted = bool(self._runner.tainted_by(session.id))
            if not start_tainted and fresh_tainted:
                await self.refuse_step(
                    proxy_id, "Blocked: this session read outside content before this step ran."
                )
                return False
            if tool_name == "call_tool":
                assert store is not None
                fresh_server = self._find_server(store, digest_args["server_id"])
                fresh_tool = (
                    self._find_tool(fresh_server, digest_args["tool"])
                    if fresh_server is not None
                    else None
                )
                if (
                    fresh_server is None
                    or fresh_tool is None
                    or not fresh_tool.enabled
                    or fresh_tool.mode == "blocked"
                    or fresh_tool.schema_hash != schema_hash
                    or store._clients.get(fresh_server.id) is None
                ):
                    await self.refuse_step(
                        proxy_id, "Tool didn’t run because it changed or became unavailable."
                    )
                    return False
            rt = self._runner._rt(session.id)
            self._record_proxy_approval(
                step_id=proxy_id,
                tool_name=tool_name,
                digest_args=digest_args,
                schema_hash=schema_hash,
                tainted=start_tainted,
                session=fresh,
                policy_revision=rt.policy_revision,
                session_policy_revision=rt.session_policy_revision,
            )
            return True
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, "Stopped before this step finished.", reason="Cancelled")
            raise

    def _project_root(self) -> str:
        if self._runner.keeper is not None:
            return os.path.realpath(self._runner.keeper.project_of(self.session))
        return os.path.realpath(self.session.copy_of or self.session.workspace_path)

    def _servers_in_scope(self, store: Any) -> list[Any]:
        project = self._project_root()
        return [
            server
            for server in store.config.servers
            if server.enabled and (server.scope == "global" or project in server.projects)
        ]

    def _find_server(self, store: Any, ref: str) -> Any | None:
        servers = self._servers_in_scope(store)
        exact = next((server for server in servers if server.id == ref), None)
        if exact is not None:
            return exact
        ref_cf = ref.casefold()
        return next((server for server in servers if server.name.casefold() == ref_cf), None)

    def _find_tool(self, server: Any, tool_name: str) -> Any | None:
        exact = next((tool for tool in server.tools if tool.name == tool_name), None)
        if exact is not None:
            return exact
        name_cf = tool_name.casefold()
        return next((tool for tool in server.tools if tool.name.casefold() == name_cf), None)

    def _skills_in_scope(self, store: Any) -> list[SkillSummary]:
        project = self._project_root()
        result = discover_skills(
            project=project,
            extra_folders=store.config.skill_folders,
            overrides=store._skill_overrides(),
        )
        return [
            skill
            for skill in result.skills
            if skill.scope == "global" or not skill.projects or project in skill.projects
        ]

    async def _record_taint_now(self, session_id: str, source: str) -> None:
        if self._runner.keeper is not None:
            await self._runner.keeper.taint(session_id, source)

    def _tool_is_pre_allowed(self, session: SessionSummary, server: Any, tool: Any) -> bool:
        if self._runner.tainted_by(session.id):
            return False
        if not tool.schema_hash or tool.schema_changed:
            return False
        if tool.mode == "allow" and tool.allowed_schema_hash == tool.schema_hash:
            return True
        return bool(
            self._runner.keeper is not None
            and self._runner.keeper.is_tool_always_allowed(
                session, server.id, tool.name, tool.schema_hash
            )
        )

    async def widget_environment(self) -> dict[str, str]:
        return await self._runner.widget_environment(self.session.id, self._run_id)

    def preview_ready(self) -> bool:
        return self._runner.preview_ready(self.session.id)

    def apps_on(self) -> bool:
        runner = self._runner
        return bool(
            getattr(runner, "computer", None) and runner.computer.is_on(self.session.id)
            and runner._rt(self.session.id).active_run_id == self._run_id and not self._is_ending()
        )

    async def in_apps(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool, str | None]:
        """One step on this run's desk. Only a requested picture goes back over MCP."""
        task = asyncio.current_task()
        assert task is not None
        self._app_tasks.add(task)
        try:
            async with self._app_call:
                return await self._in_apps(name, arguments)
        finally:
            self._app_tasks.discard(task)

    async def _in_apps(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool, str | None]:
        runner, sid = self._runner, self.session.id
        blocked = ("BLOCKED Work in apps is not available for this run.", True, None)
        if name not in COMPUTER_TOOLS or not self.apps_on():
            return blocked
        await self._ensure_nets()
        session = await runner.db.get_session(sid)
        if session:
            session = session.for_turn(self.session.worker)
        computer = runner.computer
        if session is None or session.agent_id != self.session.agent_id or computer is None or not self.apps_on():
            return blocked
        runner.nets.hear(sid, arguments)
        cleaned = runner.nets.out_of(sid, arguments)
        if cleaned != arguments:
            return "BLOCKED Private values cannot be used in apps.", True, None
        step_id = f"app_{uuid.uuid4().hex}"
        await self.step(step_id, name, cleaned)
        message, call = self._steps[step_id]
        try:
            if not self.apps_on():
                await self.refuse_step(step_id, blocked[0])
                return blocked
            await do_in_apps(runner, computer, session, self._run_id, message, call, started=True)
        except asyncio.CancelledError:
            call.status = "rejected"
            call.stop_reason = "Cancelled"
            await self._changed(message, call)
            raise
        await self._after_step(step_id, call, call.status != "error")
        if not self.apps_on():
            return blocked
        picture = None
        if name == "app_picture" and call.status == "completed" and (file := computer.picture_of(sid, step_id)):
            picture = base64.b64encode(file.read_bytes()).decode("ascii")
        return call.output or "", call.status != "completed", picture

    async def call_proxy_tool(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Execute a PermissionBridge tool with taint tracking and secret scrubbing."""
        from ..preview.browser_tools import PREVIEW_TOOL_NAMES
        if name in PREVIEW_TOOL_NAMES:
            from ..preview.dispatch import dispatch
            if not self.preview_ready():
                return words.OPEN_MAC_VIEW, True
            step_id = "preview_" + uuid.uuid4().hex
            await self.step(step_id, name, arguments)
            message, tool = self._steps[step_id]
            output, error = await dispatch(self._runner, await self.session_now(), self._run_id,
                                           message, tool, arguments)
            await self.end_step(step_id, output=output, worked=not error)
            return output, error
        if name == "suggest_rule":
            await self._ensure_nets()
            result = await self._runner.suggest_rule(await self.session_now(), arguments, self.scrub_text)
            return result.output, result.is_error
        if name == "read_document":
            return await self._proxy_read_document(arguments)
        if name == "describe_tool":
            return await self._proxy_describe_tool(arguments)
        if name == "use_skill":
            return await self._proxy_use_skill(arguments)
        if name == "web_search":
            return await self._proxy_web_search(arguments)
        if name == "web_fetch":
            return await self._proxy_web_fetch(arguments)
        if name == "call_tool":
            return await self._proxy_call_tool(arguments)
        return f"Unknown tool: {self.scrub_text(name)}.", True

    async def _proxy_read_document(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        session = await self.session_now()
        args = validate_doc_tool_arguments("read_document", arguments)
        proxy_id = f"proxy_{uuid.uuid4().hex[:8]}"
        await self.step(proxy_id, "read_document", args)
        try:
            try:
                output = await with_ocr_status(
                    asyncio.to_thread(read_document, session.workspace_path, **args),
                    lambda line: self.status("running_tool", line),
                )
            except (ValueError, OSError) as exc:
                message = self.scrub_text(str(exc) if isinstance(exc, ValueError) else words.DOC_UNREADABLE)
                await self.end_step(proxy_id, output=message, worked=False)
                return message, True
            source = document_taint_source(args["path"], session.workspace_path)
            await self._record_taint_now(session.id, self.scrub_text(source))
            cleaned = self.scrub_text(output)
            await self.end_step(proxy_id, output=cleaned)
            return cleaned, False
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, words.YOU_STOPPED_IT)
            raise

    async def _proxy_describe_tool(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        await self._ensure_nets()
        store = self._tools_store()
        if store is None:
            return "No MCP servers are configured.", False
        server_ref = str(arguments.get("server") or "").strip()
        tool_ref = str(arguments.get("tool") or "").strip()
        query = str(arguments.get("query") or "").strip()
        if server_ref:
            match = self._find_server(store, server_ref)
            if match is None:
                return f"MCP server “{self.scrub_text(server_ref)}” wasn’t found.", True
            servers = [match]
        else:
            servers = self._servers_in_scope(store)
        if tool_ref:
            for server in servers:
                tool = self._find_tool(server, tool_ref)
                if tool is not None and tool.enabled:
                    return self.scrub_text(truncate_output(_format_tool_detail(server, tool), MAX_OUTPUT_CHARS)), False
            return f"Tool not found: {self.scrub_text(tool_ref)}.", True
        terms = query.casefold().split()
        matches: list[tuple[tuple[int, str, str], str]] = []
        for server in servers:
            scope_rank = 0 if server.scope == "project" else 1
            for tool in server.tools:
                if not tool.enabled:
                    continue
                haystack = f"{server.name} {tool.name} {tool.description}".casefold()
                if terms and not all(term in haystack for term in terms):
                    continue
                line = f"- {server.name} / {tool.name} (mode: {tool.mode})"
                if tool.description:
                    line += f": {tool.description}"
                if tool.schema_changed:
                    line += " [schema changed, review before allowing]"
                matches.append(((scope_rank, server.name.casefold(), tool.name.casefold()), line))
        if not matches:
            return (
                f"No enabled MCP tools matched {self.scrub_text(query)!r}."
                if query
                else "No enabled MCP tools are available."
            ), False
        matches.sort(key=lambda item: item[0])
        output = "\n".join(line for _, line in matches)
        return self.scrub_text(truncate_output(output, MAX_OUTPUT_CHARS)), False

    async def _proxy_use_skill(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        await self._ensure_nets()
        store = self._tools_store()
        if store is None:
            return "No skills are available.", False
        name = arguments.get("name")
        path = arguments.get("path")
        query = arguments.get("query")
        skills = await asyncio.to_thread(self._skills_in_scope, store)
        try:
            output = await asyncio.to_thread(
                use_skill,
                skills,
                name=name if isinstance(name, str) else None,
                path=path if isinstance(path, str) else None,
                query=query if isinstance(query, str) else None,
                max_chars=MAX_OUTPUT_CHARS,
            )
        except (SkillSecurityError, PermissionError, FileNotFoundError, IsADirectoryError, ValueError, OSError) as exc:
            return self.scrub_text(str(exc)), True
        return self.scrub_text(output), False

    async def _proxy_web_search(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        session = await self.session_now()
        if session.agent_mode in ("ask", "plan"):
            return words.WEB_READ_ONLY, True
        query = str(arguments.get("query") or "").strip()
        if not query:
            return "Enter search words first.", True
        store = self._tools_store()
        if store is None or not store.config.web.enabled:
            return words.WEB_DISABLED, True
        await self._runner._wait_pending_taint(session.id)
        start_tainted = bool(self._runner.tainted_by(session.id))
        reused_id = self._take_proxy_approval(
            tool_name="web_search",
            digest_args={"query": query},
            schema_hash="",
            tainted=start_tainted,
            session=session,
        )
        proxy_id = reused_id or f"proxy_{uuid.uuid4().hex[:8]}"
        if reused_id is None:
            await self.step(proxy_id, "web_search", {"query": query})
        try:
            if reused_id is None and not await self.may(proxy_id, why=words.wants_to_search_web(query)):
                fresh = await self.session_now()
                if fresh.agent_mode in ("ask", "plan"):
                    return words.WEB_READ_ONLY, True
                return self.scrub_text(self._steps[proxy_id][1].output or "Rejected by user."), True
            fresh = await self.session_now()
            if fresh.agent_mode in ("ask", "plan"):
                await self.refuse_step(proxy_id, words.WEB_READ_ONLY)
                return words.WEB_READ_ONLY, True
            web = store.config.web
            if not web.enabled:
                await self.refuse_step(proxy_id, words.WEB_DISABLED)
                return words.WEB_DISABLED, True
            await self._ensure_nets()
            api_key: str | None = None
            if web.provider == "custom" and store.secrets.has_web_key():
                try:
                    api_key = await asyncio.to_thread(store.secrets.get_web_key)
                except SecretStoreError as exc:
                    msg = self.scrub_text(str(exc))
                    await self.refuse_step(proxy_id, msg)
                    return msg, True
            try:
                result = await tools_web.web_search(
                    query,
                    provider=web.provider,
                    custom_url=web.custom_url,
                    api_key=api_key,
                    allowed_domains=web.allowed_domains,
                    blocked_domains=web.blocked_domains,
                    allow_loopback=(web.provider == "custom" and _is_loopback_url(web.custom_url)),
                    transport=store._http_transport,
                    resolver=store._ip_resolver,
                )
            except tools_web.UnsafeURLError as exc:
                msg = self.scrub_text(str(exc))
                # Refuse pre-request blocks so WorkKeeper does not taint on hosts never read.
                await self.refuse_step(proxy_id, msg)
                return msg, True
            except tools_web.WebError as exc:
                msg = self.scrub_text(str(exc))
                await self.end_step(proxy_id, output=msg, worked=False)
                return msg, True
            cleaned = self.scrub_text(truncate_output(result.content, MAX_OUTPUT_CHARS))
            await self._record_taint_now(session.id, "web search")
            await self.end_step(proxy_id, output=cleaned, worked=True)
            return cleaned, False
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, "Stopped before this step finished.", reason="Cancelled")
            raise

    async def _proxy_web_fetch(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        session = await self.session_now()
        if session.agent_mode in ("ask", "plan"):
            return words.WEB_READ_ONLY, True
        url = str(arguments.get("url") or "").strip()
        if not url:
            return "Enter a web address first.", True
        store = self._tools_store()
        if store is None or not store.config.web.enabled:
            return words.WEB_DISABLED, True
        await self._runner._wait_pending_taint(session.id)
        start_tainted = bool(self._runner.tainted_by(session.id))
        reused_id = self._take_proxy_approval(
            tool_name="web_fetch",
            digest_args={"url": url},
            schema_hash="",
            tainted=start_tainted,
            session=session,
        )
        proxy_id = reused_id or f"proxy_{uuid.uuid4().hex[:8]}"
        if reused_id is None:
            await self.step(proxy_id, "web_fetch", {"url": url})
        try:
            place = web_place(url) or url
            if reused_id is None and not await self.may(proxy_id, why=words.wants_to_open(place)):
                fresh = await self.session_now()
                if fresh.agent_mode in ("ask", "plan"):
                    return words.WEB_READ_ONLY, True
                return self.scrub_text(self._steps[proxy_id][1].output or "Rejected by user."), True
            fresh = await self.session_now()
            if fresh.agent_mode in ("ask", "plan"):
                await self.refuse_step(proxy_id, words.WEB_READ_ONLY)
                return words.WEB_READ_ONLY, True
            web = store.config.web
            if not web.enabled:
                await self.refuse_step(proxy_id, words.WEB_DISABLED)
                return words.WEB_DISABLED, True
            await self._ensure_nets()
            try:
                result = await tools_web.web_fetch(
                    url,
                    allowed_domains=web.allowed_domains,
                    blocked_domains=web.blocked_domains,
                    transport=store._http_transport,
                    resolver=store._ip_resolver,
                )
            except tools_web.UnsafeURLError as exc:
                msg = self.scrub_text(str(exc))
                # Refuse pre-request blocks so WorkKeeper does not taint on hosts never read.
                await self.refuse_step(proxy_id, msg)
                return msg, True
            except tools_web.WebError as exc:
                msg = self.scrub_text(str(exc))
                await self.end_step(proxy_id, output=msg, worked=False)
                return msg, True
            cleaned = self.scrub_text(truncate_output(result.content, MAX_OUTPUT_CHARS))
            await self._record_taint_now(session.id, result.source or "web")
            await self.end_step(proxy_id, output=cleaned, worked=True)
            return cleaned, False
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, "Stopped before this step finished.", reason="Cancelled")
            raise

    async def _proxy_call_tool(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        session = await self.session_now()
        if session.agent_mode in ("ask", "plan"):
            return "MCP tool calls aren’t allowed in Ask or Plan mode.", True  # words: draft
        server_ref = str(arguments.get("server") or "").strip()
        tool_ref = str(arguments.get("tool") or "").strip()
        raw_args = arguments.get("arguments")
        if tool_ref.casefold() in _MAC_TOOLS:
            return "Use this session's app tools instead.", True  # words: draft
        if not server_ref or not tool_ref:
            return "Specify both an MCP server and a tool.", True  # words: draft
        if raw_args is None:
            tool_args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            tool_args = raw_args
        else:
            return "Tool arguments must be an object.", True  # words: draft
        store = self._tools_store()
        if store is None:
            return "No MCP servers are configured.", True  # words: draft
        server = self._find_server(store, server_ref)
        if server is None:
            return f"MCP server “{self.scrub_text(server_ref)}” wasn’t found.", True  # words: draft
        tool = self._find_tool(server, tool_ref)
        if tool is None or not tool.enabled:
            return (
                f"Tool “{self.scrub_text(tool_ref)}” isn’t available on MCP server “{self.scrub_text(server.name)}”.",  # words: draft
                True,
            )
        if tool.mode == "blocked":
            return (
                f"Tool “{self.scrub_text(tool.name)}” is blocked on MCP server “{self.scrub_text(server.name)}”.",  # words: draft
                True,
            )
        client = store._clients.get(server.id)
        if client is None:
            return (
                f"MCP server “{self.scrub_text(server.name)}” isn’t ready. Retry it under This Mac, Tools.",  # words: draft
                True,
            )
        orig_schema_hash = tool.schema_hash
        await self._runner._wait_pending_taint(session.id)
        start_tainted = bool(self._runner.tainted_by(session.id))
        reused_id = self._take_proxy_approval(
            tool_name="call_tool",
            digest_args={"server_id": server.id, "tool": tool.name, "arguments": tool_args},
            schema_hash=orig_schema_hash,
            tainted=start_tainted,
            session=session,
        )
        proxy_id = reused_id or f"proxy_{uuid.uuid4().hex[:8]}"
        if reused_id is None:
            await self.step(
                proxy_id,
                "call_tool",
                {
                    "server_id": server.id,
                    "server": server.name,
                    "tool": tool.name,
                    "schema_hash": orig_schema_hash,
                    "arguments": tool_args,
                },
            )
        try:
            pre_allowed = reused_id is None and self._tool_is_pre_allowed(session, server, tool)
            if reused_id is None and not pre_allowed:
                if not await self.may(
                    proxy_id,
                    why=words.wants_to_run_tool(tool.name, server.name),
                    always_ask=True,
                ):
                    return self.scrub_text(self._steps[proxy_id][1].output or "Rejected by user."), True
            fresh_session = await self.session_now()
            if fresh_session.agent_mode in ("ask", "plan"):
                msg = "MCP tool calls aren’t allowed in Ask or Plan mode."  # words: draft
                await self.refuse_step(proxy_id, msg)
                return msg, True
            fresh_server = self._find_server(store, server.id)
            fresh_tool = self._find_tool(fresh_server, tool.name) if fresh_server is not None else None
            fresh_client = store._clients.get(server.id) if fresh_server is not None else None
            if (
                fresh_server is None
                or fresh_tool is None
                or not fresh_tool.enabled
                or fresh_tool.mode == "blocked"
                or fresh_tool.schema_hash != orig_schema_hash
                or fresh_client is None
            ):
                msg = "Tool didn’t run because it changed or became unavailable."  # words: draft
                await self.refuse_step(proxy_id, msg)
                return msg, True
            await self._runner._wait_pending_taint(session.id)
            if not start_tainted and self._runner.tainted_by(session.id):
                msg = "Blocked: this session read outside content before this step ran."
                await self.refuse_step(proxy_id, msg)
                return msg, True
            if pre_allowed and not self._tool_is_pre_allowed(fresh_session, fresh_server, fresh_tool):
                msg = "Tool didn’t run because its permission changed."  # words: draft
                await self.refuse_step(proxy_id, msg)
                return msg, True
            await self._ensure_nets()
            try:
                result = await fresh_client.call_tool(
                    fresh_tool.name, tool_args, timeout=fresh_server.timeout_seconds
                )
            except TimeoutError:
                msg = "Tool call timed out."  # words: draft
                # No remote reply arrived, so refuse instead of triggering taint via status="error".
                await self.refuse_step(proxy_id, msg)
                return msg, True
            except McpError as exc:
                raw_msg = str(exc)
                msg = self.scrub_text(sanitize_error(raw_msg, scrubber=self.scrub_text))
                if raw_msg.startswith("Server error:"):
                    await self._record_taint_now(session.id, fresh_server.name)
                    await self.end_step(proxy_id, output=msg, worked=False)
                else:
                    await self.refuse_step(proxy_id, msg)
                return msg, True
            except Exception:
                await self.end_step(proxy_id, output="Tool call failed.", worked=False)
                raise
            scrubbed = self.scrub_text(result.output)
            safe_source = self.scrub_text(fresh_server.name)
            wrapped = tools_web.wrap_external_content(scrubbed, safe_source, limit=MAX_OUTPUT_CHARS)
            await self._record_taint_now(session.id, fresh_server.name)
            await self.end_step(proxy_id, output=wrapped, worked=not result.is_error)
            return wrapped, bool(result.is_error)
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, "Stopped before this step finished.", reason="Cancelled")
            raise

    def has_change(self, id: str) -> bool:
        """Whether it is known already what a step does to its file."""
        known = self._steps.get(id)
        return known is not None and known[1].diff_preview is not None

    def _is_harmless_place(self, tool: ToolCallItem) -> bool:
        """In the folder of the session, and nothing that could start programs later on."""
        given = json.loads(tool.arguments_json)
        paths = [given.get("path"), *(given.get("others") or [])]
        return all(
            path and not starts_programs(str(path), self.folder) and not is_rule_protected_path(str(path), self.folder)
            for path in paths
        )

    def _is_rule_protected(self, tool: ToolCallItem, *, full_access: bool) -> bool:
        try:
            given = json.loads(tool.arguments_json or "{}")
        except ValueError:
            return True
        if not isinstance(given, dict):
            return True
        paths = [path for path in (given.get("path"), *(given.get("others") or [])) if path is not None]
        if not paths:
            return True
        for raw in paths:
            path = str(raw)
            if not path.strip():
                return True
            if full_access and resolve_guard_path(self.folder, path) is None:
                # Outside the project, still protect hooks, rules and instructions.
                absolute = str(Path(self.folder) / os.path.expanduser(path))
                if starts_programs(absolute, "/") or is_rule_protected_path(absolute, "/"):
                    return True
            elif is_rule_protected_path(path, self.folder):
                return True
        return False

    def _protected_summary(self, tool: ToolCallItem) -> str:
        try:
            given = json.loads(tool.arguments_json or "{}")
        except ValueError:
            return _in_short(tool)
        if not isinstance(given, dict):
            return _in_short(tool)
        for raw in (given.get("path"), *(given.get("others") or [])):
            if raw is not None and is_rule_protected_path(str(raw), self.folder):
                return words.rule_protected_change(str(raw))
        return _in_short(tool)

    # The end

    async def settle(self, outcome: RunOutcome, why: str = "Cancelled by user.") -> None:
        """Nothing may look as if it still ran once the work is over."""
        self.close_prompt()
        if self._app_tasks:
            await asyncio.gather(*self._app_tasks, return_exceptions=True)
        self._key_waits.clear()
        for id, (_, tool) in list(self._steps.items()):
            if tool.status in _OPEN:
                await self.refuse_step(id, why, reason="Cancelled")
        await self.end_message(outcome)
        self._status = ("", "")


def _is_loopback_url(url: str | None) -> bool:
    origin = tools_web.origin_of(url or "")
    if origin is None:
        return False
    _, host, _ = origin
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        addr = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback


def _format_tool_detail(server: Any, tool: Any) -> str:
    lines = [
        f"Server: {server.name} ({server.id})",
        f"Tool: {tool.name}",
        f"Mode: {tool.mode}",
    ]
    if tool.description:
        lines.append(f"Description: {tool.description}")
    if tool.schema_hash:
        lines.append(f"Schema hash: {tool.schema_hash}")
    if tool.schema_changed:
        lines.append("Warning: This tool changed since you allowed it. Review before allowing again.")
    if tool.annotations.read_only_hint:
        lines.append("Note: Server claims read-only (hint only).")
    return "\n".join(lines)


def _in_short(tool: ToolCallItem) -> str:
    given = json.loads(tool.arguments_json)
    match tool.name:
        case "edit_file":
            return f"Change {given.get('path') or 'a file'}"
        case "write_file":
            return f"Write {given.get('path') or 'a file'}"
        case "run_command":
            return "Run a command"
        case "web_fetch":
            return f"Read {given.get('url') or 'a web page'}"
        case "web_search":
            return f"Search the web for {given.get('query') or 'something'}"
        case "call_tool":
            server = given.get("server")
            name = given.get("tool") or "a tool"
            return f"Run {name} on {server}" if server else f"Run {name}"
    return f"Use {given.get('tool') or tool.name.replace('_', ' ')}"


def short_path(path: str, folder: str) -> str:
    """The path as seen from the session's folder, or whole if it lies elsewhere."""
    try:
        return str(Path(path).relative_to(folder))
    except ValueError:
        pass
    try:
        return str(Path(path).resolve().relative_to(Path(folder).resolve()))
    except (OSError, ValueError):
        return path


async def read_text(path: Path, limit: int = 2_000_000) -> str | None:
    """A file for a comparison. `None` if it is missing, too big or not text."""

    def _read() -> str | None:
        try:
            if path.stat().st_size > limit:
                return None
            return path.read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    return await asyncio.to_thread(_read)
