"""Fenced two-phase session moves, secret-free export, and fork-on-reclaim."""

from __future__ import annotations

import asyncio
import base64
import binascii
import gzip
import hashlib
import hmac
import io
import json
import logging
import os
import posixpath
import re
import shutil
import tarfile
import tempfile
import uuid
import zlib
from collections.abc import Callable, Sequence
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import aiosqlite
from pydantic import AliasChoices, BaseModel, Field, ValidationError

from .. import git_run, words
from ..config import ServerConfig
from ..conversation import is_secret_path
from ..db import Database, _encode_attachments, _scrub_attachment_node, utc_now
from ..files import env as env_rules
from ..files import text as texts
from ..files.hiding import COULD_HOLD_KEYS, Values, has_secret, looks_like_env, looks_secret, without_secrets
from ..files.net import scrub_image_data_url
from ..files.where import files_with_keys
from ..git_work import TOOL_FOLDERS, copies_folder
from ..preview.store import _is_valid_image_data_url
from ..models import (
    Asked,
    ChatMessage,
    LastRun,
    LineComment,
    MoveState,
    PlanStep,
    SessionMove,
    SessionSummary,
)
from ..projects import ChosenCheck, Projects
from ..work import Agreed, CheckResult, Facts, FailedTry, WorkRecord
from ..work_agreed import _fresh_values, _merge_net_values, _scrub_agreed, _scrub_try
from .bundle import BundleError, check_archive_members, sha256_bytes
from .client import MacChannelError
from .registry import THIS_MAC_ID, PlaceRegistry, canonical_remote, match_projects_by_remote
from .ssh import SshError

if TYPE_CHECKING:
    from ..agent import AgentRunner
    from ..work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

# States that lock writes even when `held_by` is still this computer.
MOVE_LOCKED_STATES: frozenset[str] = frozenset(
    {"transferring", "verifying", "awaiting_finalize", "moved"}
)
_RECLAIMABLE_STATES: frozenset[str] = frozenset(
    {"transferring", "verifying", "awaiting_finalize", "committed"}
)

MAX_BUNDLE_BYTES = 8 * 1024 * 1024
_ARCHIVE_CHUNK_BYTES = 64 * 1024
_ARCHIVE_HEADER_SLACK_BYTES = 4 * 1024 * 1024
_MAX_ARCHIVE_MEMBERS = 20_000
MIN_FREE_DISK_GB = 0.05
MOVE_TIMEOUT_SECONDS = 60.0
ABORT_RETRY_DELAYS: tuple[float, ...] = (0.05, 0.1)
_HIDDEN_SECRET_FILE = "(hidden: secret file)"
_SAFE_MOVE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")

_UNSCRUBBED_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "session_id",
        "tool_call_id",
        "approval_id",
        "question_id",
        "role",
        "type",
        "status",
        "created_at",
        "updated_at",
        "side",
        "kind",
        "agent_mode",
        "reasoning_effort",
        "sandbox_policy",
        "do",
        "sha256",
        "rect",
    }
)
_SECRET_FILE_TOOLS: frozenset[str] = frozenset(
    {"read_file", "write_file", "edit_file", "git_diff"}
)
_REDACTED_ARG_KEYS: frozenset[str] = frozenset(
    {"content", "text", "new_text", "old_text", "replacement", "target"}
)

_SESSION_MOVES_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_moves (
    session_id TEXT PRIMARY KEY,
    held_by TEXT NOT NULL,
    epoch INTEGER NOT NULL DEFAULT 0,
    move_id TEXT,
    move_state TEXT NOT NULL DEFAULT 'idle',
    target_id TEXT,
    source_id TEXT,
    finalize_sent INTEGER NOT NULL DEFAULT 0,
    pending_abort_move_id TEXT,
    pending_abort_target_id TEXT,
    pending_abort_epoch INTEGER,
    source_device_id TEXT,
    missing_env_keys_json TEXT NOT NULL DEFAULT '[]',
    forked_from TEXT,
    forked_to TEXT,
    updated_at TEXT NOT NULL
);
"""


class MoveError(RuntimeError):
    """A fenced move error carrying an HTTP status code and optional structured fields."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        secret_paths: list[str] | None = None,
        status: str | None = None,
        can_fork: bool = False,
        move: SessionMove | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.secret_paths = secret_paths
        self.status = status
        self.can_fork = can_fork
        self.move = move

    def to_content(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"detail": str(self)}
        if self.status is not None:
            payload["status"] = self.status
        if self.secret_paths is not None:
            payload["secret_paths"] = list(self.secret_paths)
        if self.can_fork:
            payload["can_fork"] = True
        if self.move is not None:
            payload["move"] = self.move.model_dump()
        return payload


class MoveTransportError(RuntimeError):
    """Remote transport failure during receive, finalize, or abort."""


class MoveTransport(Protocol):
    async def receive(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]: ...

    async def finalize(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]: ...

    async def abort(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]: ...


class MoveSessionRequest(BaseModel):
    place_id: str = Field(
        min_length=1, max_length=260, validation_alias=AliasChoices("place_id", "target_place_id")
    )
    confirm: bool = True
    target_path: str | None = Field(default=None, max_length=4096)


class ReclaimSessionRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    fork: bool = True


class ReceiveMoveRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    move_id: str = Field(min_length=1, max_length=80)
    epoch: int = Field(ge=0)
    source_id: str = Field(min_length=1, max_length=260)
    target_id: str = Field(min_length=1, max_length=260)
    target_path: str = Field(min_length=1, max_length=4096)
    canonical_remote: str | None = Field(default=None, max_length=1024)
    session: dict[str, Any]
    messages: list[dict[str, Any]] = Field(default_factory=list)
    comments: list[dict[str, Any]] = Field(default_factory=list)
    agreed: dict[str, Any] | None = None
    failed_tries: list[dict[str, Any]] = Field(default_factory=list)
    checks: list[dict[str, Any]] = Field(default_factory=list)
    check_results: list[dict[str, Any]] = Field(default_factory=list)
    env_key_names: list[str] = Field(default_factory=list)
    snapshot: bool = False
    deleted: list[str] = Field(default_factory=list, max_length=_MAX_ARCHIVE_MEMBERS)
    archive_b64: str = ""
    archive_sha256: str = Field(min_length=64, max_length=64)


class FinalizeMoveRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    move_id: str = Field(min_length=1, max_length=80)
    epoch: int = Field(ge=0)
    target_id: str | None = Field(default=None, max_length=260)


class AbortMoveRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    move_id: str = Field(min_length=1, max_length=80)
    epoch: int = Field(ge=0)
    source_id: str | None = Field(default=None, max_length=260)


@dataclass
class MoveRecord:
    session_id: str
    held_by: str
    epoch: int = 0
    move_id: str | None = None
    move_state: MoveState = "idle"
    target_id: str | None = None
    source_id: str | None = None
    finalize_sent: bool = False
    pending_abort_move_id: str | None = None
    pending_abort_target_id: str | None = None
    pending_abort_epoch: int | None = None
    source_device_id: str | None = None
    missing_env_keys: list[str] = field(default_factory=list)
    forked_from: str | None = None
    forked_to: str | None = None
    updated_at: str = field(default_factory=utc_now)

    def is_locked(self, this_place: str) -> bool:
        return self.move_state in MOVE_LOCKED_STATES or self.held_by != this_place

    def to_model(self) -> SessionMove:
        return SessionMove(
            held_by=self.held_by,
            epoch=self.epoch,
            move_id=self.move_id,
            move_state=self.move_state,
            target_id=self.target_id,
            missing_env_keys=list(self.missing_env_keys),
            forked_from=self.forked_from,
            forked_to=self.forked_to,
            finalize_sent=self.finalize_sent,
        )


def _row_to_move(row: aiosqlite.Row) -> MoveRecord:
    try:
        raw_keys = json.loads(row["missing_env_keys_json"] or "[]")
    except ValueError:
        raw_keys = []
    keys = [str(item) for item in raw_keys] if isinstance(raw_keys, list) else []
    row_keys = set(row.keys())
    raw_abort_epoch = row["pending_abort_epoch"] if "pending_abort_epoch" in row_keys else None
    raw_source_device = row["source_device_id"] if "source_device_id" in row_keys else None
    return MoveRecord(
        session_id=str(row["session_id"]),
        held_by=str(row["held_by"]),
        epoch=int(row["epoch"]),
        move_id=str(row["move_id"]) if row["move_id"] is not None else None,
        move_state=row["move_state"],
        target_id=str(row["target_id"]) if row["target_id"] is not None else None,
        source_id=str(row["source_id"]) if row["source_id"] is not None else None,
        finalize_sent=bool(row["finalize_sent"]),
        pending_abort_move_id=(
            str(row["pending_abort_move_id"])
            if row["pending_abort_move_id"] is not None
            else None
        ),
        pending_abort_target_id=(
            str(row["pending_abort_target_id"])
            if row["pending_abort_target_id"] is not None
            else None
        ),
        pending_abort_epoch=int(raw_abort_epoch) if raw_abort_epoch is not None else None,
        source_device_id=str(raw_source_device) if raw_source_device is not None else None,
        missing_env_keys=keys,
        forked_from=str(row["forked_from"]) if row["forked_from"] is not None else None,
        forked_to=str(row["forked_to"]) if row["forked_to"] is not None else None,
        updated_at=str(row["updated_at"]),
    )


def _has_excluded_part(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    return any(part.casefold() in TOOL_FOLDERS or part.casefold() == ".git" for part in parts)


def _is_safe_rel_path(rel_path: str) -> bool:
    if not rel_path or rel_path.startswith("/") or "\x00" in rel_path or not git_run.is_plain(rel_path):
        return False
    norm = posixpath.normpath(rel_path)
    if norm in ("", ".") or norm == ".." or norm.startswith("../"):
        return False
    if ".." in rel_path.split("/"):
        return False
    return True


def _scrub_json_obj(
    obj: Any,
    scrub: Callable[[str], str],
    *,
    key: str = "",
    image_scrub: Callable[[str], str] | None = None,
) -> Any:
    if isinstance(obj, str):
        if key in _UNSCRUBBED_KEYS:
            return obj
        if key in ("image_data_url", "image_data_urls") and image_scrub is not None:
            return image_scrub(obj)
        return scrub(obj)
    if isinstance(obj, dict):
        return {
            str(k): _scrub_json_obj(v, scrub, key=str(k), image_scrub=image_scrub)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [
            _scrub_json_obj(item, scrub, key=key, image_scrub=image_scrub)
            for item in obj
        ]
    return obj


def _paths_overlap(a: str, b: str) -> bool:
    if a == b:
        return True
    pa, pb = Path(a), Path(b)
    return pa.is_relative_to(pb) or pb.is_relative_to(pa)


def _arg_touches_secret_file(args: dict[str, Any]) -> bool:
    for field_name in ("path", "file", "to"):
        value = args.get(field_name)
        if isinstance(value, str) and value and is_secret_path(value):
            return True
    others = args.get("others")
    if isinstance(others, list):
        for item in others:
            if isinstance(item, str) and item and is_secret_path(item):
                return True
    return False


def _scrub_tool_call(
    tc_dict: dict[str, Any],
    scrub: Callable[[str], str],
    *,
    image_scrub: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    cleaned = dict(tc_dict)
    raw_args = cleaned.get("arguments_json")
    touches_secret = False
    if isinstance(raw_args, str) and raw_args:
        try:
            parsed = json.loads(raw_args)
        except ValueError:
            cleaned["arguments_json"] = scrub(raw_args)
        else:
            if isinstance(parsed, dict) and cleaned.get("name") in _SECRET_FILE_TOOLS:
                touches_secret = _arg_touches_secret_file(parsed)
                if touches_secret:
                    parsed = {
                        k: (_HIDDEN_SECRET_FILE if k in _REDACTED_ARG_KEYS else v)
                        for k, v in parsed.items()
                    }
            cleaned["arguments_json"] = json.dumps(
                _scrub_json_obj(parsed, scrub, image_scrub=image_scrub), ensure_ascii=False
            )
    if touches_secret:
        cleaned["diff_preview"] = None
        if cleaned.get("output"):
            cleaned["output"] = _HIDDEN_SECRET_FILE
    else:
        if isinstance(cleaned.get("diff_preview"), str):
            cleaned["diff_preview"] = scrub(cleaned["diff_preview"])
        if isinstance(cleaned.get("output"), str):
            cleaned["output"] = scrub(cleaned["output"])
    if isinstance(cleaned.get("helper_name"), str):
        cleaned["helper_name"] = scrub(cleaned["helper_name"])
    return cleaned


def _scrub_message(
    msg: ChatMessage,
    scrub: Callable[[str], str],
    *,
    image_scrub: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Scrub every message field regardless of role, explicitly including `role == "user"`."""
    url_scrub = image_scrub or scrub
    data = msg.model_dump(mode="json")
    data["audio_clips"] = [
        {**clip, "id": scrub(clip["id"]), "mime": scrub(clip["mime"])}
        for clip in data.get("audio_clips", [])
    ]
    data["content"] = scrub(str(data.get("content") or ""))
    if isinstance(data.get("reasoning_content"), str):
        data["reasoning_content"] = scrub(data["reasoning_content"])
    if isinstance(data.get("image_data_urls"), list):
        data["image_data_urls"] = [
            url_scrub(item) if isinstance(item, str) else item
            for item in data["image_data_urls"]
        ]
    if isinstance(data.get("tool_calls"), list):
        data["tool_calls"] = [
            _scrub_tool_call(tc, scrub, image_scrub=url_scrub)
            for tc in data["tool_calls"]
            if isinstance(tc, dict)
        ]
    if isinstance(data.get("by_hand"), list):
        data["by_hand"] = [scrub(str(path)) for path in data["by_hand"]]
    if isinstance(data.get("comments"), list):
        scrubbed_comments: list[dict[str, Any]] = []
        for comment in data["comments"]:
            if not isinstance(comment, dict):
                continue
            raw_path = str(comment.get("path") or "")
            secret_file = is_secret_path(raw_path)
            scrubbed_comments.append(
                {
                    **comment,
                    "path": scrub(raw_path),
                    "excerpt": "" if secret_file else scrub(str(comment.get("excerpt") or "")),
                    "body": scrub(str(comment.get("body") or "")),
                }
            )
        data["comments"] = scrubbed_comments
    if isinstance(data.get("pins"), list):
        data["pins"] = [
            _scrub_json_obj(pin, scrub, image_scrub=url_scrub)
            for pin in data["pins"]
        ]
    if isinstance(data.get("attachments"), list):
        data["attachments"] = _scrub_attachment_node(data["attachments"], scrub)
    if isinstance(data.get("instructions"), dict):
        files = data["instructions"].get("files")
        data["instructions"] = {
            "files": [scrub(str(item)) for item in files] if isinstance(files, list) else []
        }
    if isinstance(data.get("asked"), dict) and isinstance(data["asked"].get("branch"), str):
        data["asked"] = {**data["asked"], "branch": scrub(data["asked"]["branch"])}
    if isinstance(data.get("catalog"), dict):
        data["catalog"] = {
            "sha256": str(data["catalog"].get("sha256") or ""),
            "tool_count": int(data["catalog"].get("tool_count") or 0),
            "skill_count": int(data["catalog"].get("skill_count") or 0),
        }
    return data


async def scan_git_secret_history(repo_root: str) -> list[str]:
    """Return tracked paths across all commits and the index matching `COULD_HOLD_KEYS` and `looks_secret`."""
    found: set[str] = set()
    code_ls, out_ls, err_ls = await git_run.run(
        ["git", "ls-files", "-z", "--cached", "--", *COULD_HOLD_KEYS],
        repo_root,
        limit=60,
    )
    if code_ls != 0:
        raise MoveError(409, git_run.in_words(err_ls or out_ls))
    for raw in out_ls.split("\0"):
        path = raw.strip("\r\n")
        if path and looks_secret(path):
            found.add(path)

    code, revisions, _ = await git_run.run(["git", "rev-list", "--all", "--max-count=1"], repo_root)
    if code:
        raise MoveError(409, words.MOVE_CONFLICT)
    if revisions.strip():
        code_log, out_log, err_log = await git_run.run(
            [
                "git",
                "log",
                "--all",
                "--full-history",
                "-m",
                "--no-renames",
                "--name-only",
                "--pretty=format:",
                "-z",
                "--",
                *COULD_HOLD_KEYS,
            ],
            repo_root,
            limit=60,
        )
        if code_log != 0:
            raise MoveError(409, git_run.in_words(err_log or out_log))
        for raw in out_log.split("\0"):
            path = raw.strip("\r\n")
            if path and looks_secret(path):
                found.add(path)
    return sorted(found)


async def collect_env_key_names(folders: tuple[str, ...]) -> list[str]:
    """Collect `.env` variable names only, never values, across `folders`."""
    names: set[str] = set()
    seen_roots: set[str] = set()
    for folder in folders:
        if not folder or not os.path.isdir(folder):
            continue
        root = await git_run.ask(folder, "rev-parse", "--show-toplevel") or folder
        real_root = os.path.realpath(root)
        if real_root in seen_roots:
            continue
        seen_roots.add(real_root)
        kept = await files_with_keys(real_root)
        for rel in kept.paths:
            if not looks_like_env(rel):
                continue
            full = os.path.join(real_root, rel)
            try:
                data = await asyncio.to_thread(Path(full).read_bytes)
                parsed = env_rules.read(texts.read(data)[0], in_shell=env_rules.is_shell(rel))
                for entry in parsed.entries:
                    if entry.name:
                        names.add(entry.name)
            except (OSError, texts.NotText):
                continue
    return sorted(names)


async def _git_remote_origin(folder: str) -> str | None:
    if not folder or not os.path.isdir(folder):
        return None
    raw = await git_run.ask(folder, "remote", "get-url", "origin")
    return canonical_remote(raw) if raw else None


async def _list_workspace_overlay(workspace: str, deleted: list[str], *, is_git: bool) -> list[str]:
    if not os.path.isdir(workspace):
        raise MoveError(409, words.NO_SUCH_FOLDER)
    if is_git:
        code, out, _ = await git_run.run(
            ["git", "status", "--porcelain", "--no-renames", "-z", "--untracked-files=all"],
            workspace,
            limit=30,
        )
        if code != 0:
            raise MoveError(409, words.MOVE_CONFLICT)
        entries = out.split("\0")
        paths: list[str] = []
        idx = 0
        while idx < len(entries):
            entry = entries[idx]
            idx += 1
            if len(entry) < 4:
                continue
            status = entry[:2]
            rel = entry[3:]
            if not _is_safe_rel_path(rel) or _has_excluded_part(rel) or looks_secret(rel):
                continue
            if "U" in status:
                raise MoveError(409, words.MOVE_CONFLICT)
            if "D" in status and not os.path.lexists(os.path.join(workspace, rel)):
                deleted.append(rel)
            else:
                paths.append(rel)
        return sorted(set(paths))

    def walk_plain() -> list[str]:
        found: list[str] = []
        for dirpath, dirnames, filenames in os.walk(workspace, followlinks=False):
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in TOOL_FOLDERS and name != ".git"
            )
            rel_dir = os.path.relpath(dirpath, workspace)
            prefix = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            for filename in sorted(filenames):
                if filename == ".DS_Store":
                    continue
                rel = f"{prefix}/{filename}" if prefix else filename
                if not _is_safe_rel_path(rel) or _has_excluded_part(rel) or looks_secret(rel):
                    continue
                found.append(rel)
        return found

    return await asyncio.to_thread(walk_plain)


async def _check_bundle_values(repo: str, bundle: Path, values: Values) -> None:
    # Read exactly the history in the snapshot, even if HEAD changed during packing.
    head = await git_run.ask(repo, "bundle", "list-heads", str(bundle), "HEAD")
    if not head or not re.fullmatch(r"[0-9a-f]{40,64} HEAD", head):
        raise MoveError(409, words.MOVE_CONFLICT)
    ids = await git_run.ask(repo, "rev-list", "--objects", "--no-object-names", head.split()[0])
    if not ids:
        raise MoveError(409, words.MOVE_CONFLICT)
    code, sizes, _ = await git_run.run(
        ["git", "cat-file", "--batch-check=%(objectsize)"], repo, given=ids + "\n"
    )
    if code or not all(size.isdigit() for size in sizes.splitlines()):
        raise MoveError(409, words.MOVE_CONFLICT)
    if sum(map(int, sizes.splitlines())) > MAX_BUNDLE_BYTES * 4:
        raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
    code, content, _ = await git_run.run(["git", "cat-file", "--batch=%(objecttype)"], repo, given=ids + "\n")
    # Git object IDs look like random tokens. Only ignore real IDs from this graph.
    objects = set(ids.splitlines())
    plain = re.sub(
        r"(?m)^(?:tree|parent) ([0-9a-f]{40,64})$",
        lambda match: "" if match[1] in objects else match[0],
        content,
    )
    if code or values.out_of(content) != content or await asyncio.to_thread(has_secret, plain):
        raise MoveError(409, words.MOVE_HISTORY_SECRET)


async def _build_archive_bytes(workspace: str, repo_root: str | None, scrub: Callable[[str], str], deleted: list[str], values: Values) -> tuple[bytes, str]:
    """Pack a secret-free tar.gz containing an optional Git bundle and non-secret overlay files."""
    base_dir = repo_root if repo_root is not None else workspace
    overlay = await _list_workspace_overlay(base_dir, deleted, is_git=repo_root is not None)
    bundle_bytes: bytes | None = None
    if repo_root is not None:
        head_tip = await git_run.ask(repo_root, "rev-parse", "--verify", "HEAD")
        if head_tip:
            with tempfile.TemporaryDirectory(prefix="hg-move-") as tmp_dir:
                bundle_path = Path(tmp_dir) / "repo.bundle"
                code, out, err = await git_run.run(
                    ["git", "bundle", "create", str(bundle_path), "HEAD"],
                    repo_root,
                    limit=60,
                )
                if code != 0:
                    raise MoveError(409, git_run.in_words(err or out))
                if bundle_path.stat().st_size > MAX_BUNDLE_BYTES:
                    raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
                await _check_bundle_values(repo_root, bundle_path, values)
                bundle_bytes = await asyncio.to_thread(bundle_path.read_bytes)

    def pack() -> bytes:
        buf = io.BytesIO()
        total_raw = 0
        with tarfile.open(fileobj=buf, mode="w:gz") as archive:
            if bundle_bytes is not None:
                total_raw += len(bundle_bytes)
                if total_raw > MAX_BUNDLE_BYTES:
                    raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
                info = tarfile.TarInfo("repo.bundle")
                info.size = len(bundle_bytes)
                info.mode = 0o600
                archive.addfile(info, io.BytesIO(bundle_bytes))
            for rel in overlay:
                if _has_excluded_part(rel) or looks_secret(rel) or not _is_safe_rel_path(rel):
                    continue
                full = os.path.join(base_dir, rel)
                try:
                    st = os.lstat(full)
                except OSError as exc:
                    raise MoveError(409, words.MOVE_CONFLICT) from exc
                if not os.path.isfile(full) or os.path.realpath(full) != os.path.abspath(full):
                    raise MoveError(409, words.MOVE_CONFLICT)
                total_raw += st.st_size
                if total_raw > MAX_BUNDLE_BYTES:
                    raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
                with open(full, "rb") as handle:
                    data = handle.read()
                text = data.decode("utf-8", errors="replace")
                if values.out_of(text) != text or has_secret(text) or scrub(rel) != rel:
                    raise MoveError(409, words.move_blocked_by_secrets([scrub(rel)]))
                info = tarfile.TarInfo(f"files/{rel}")
                info.size = len(data)
                info.mode = st.st_mode & 0o755
                archive.addfile(info, io.BytesIO(data))
        compressed = buf.getvalue()
        if len(compressed) > MAX_BUNDLE_BYTES:
            raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
        return compressed

    raw = await asyncio.to_thread(pack)
    return raw, sha256_bytes(raw)


class _BoundedReader:
    """Wraps a decompressed stream and stops reading once total bytes pass `limit`."""

    def __init__(self, stream: Any, limit: int) -> None:
        self._stream = stream
        self._limit = limit
        self.total = 0

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            remaining = self._limit - self.total + 1
            data = self._stream.read(max(1, remaining))
        else:
            data = self._stream.read(size)
        if data:
            self.total += len(data)
            if self.total > self._limit:
                raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
        return data

    def close(self) -> None:
        self._stream.close()


def _check_archive_size_and_members(
    archive_path: Path, *, max_bytes: int = MAX_BUNDLE_BYTES
) -> None:
    """Stream-check tar member sizes and total uncompressed bytes before full validation."""
    total_declared = 0
    names: set[str] = set()
    member_count = 0
    stream_limit = max_bytes + _ARCHIVE_HEADER_SLACK_BYTES
    try:
        with gzip.open(archive_path, "rb") as raw_gz:
            bounded = _BoundedReader(raw_gz, stream_limit)
            with tarfile.open(fileobj=bounded, mode="r|") as archive:
                for member in archive:
                    member_count += 1
                    if member_count > _MAX_ARCHIVE_MEMBERS:
                        raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
                    name = member.name
                    rel = name.removeprefix("files/")
                    if (
                        not member.isfile() or name.casefold() in names
                        or name != posixpath.normpath(name)
                        or (name != "repo.bundle" and (
                            not name.startswith("files/") or not _is_safe_rel_path(rel)
                            or _has_excluded_part(rel) or looks_secret(rel) or is_secret_path(rel)
                        ))
                    ):
                        raise MoveError(409, words.MOVE_CONFLICT)
                    names.add(name.casefold())
                    if member.size < 0:
                        raise MoveError(409, words.MOVE_CONFLICT)
                    if member.isfile():
                        total_declared += member.size
                        if total_declared > max_bytes:
                            raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
    except MoveError:
        raise
    except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
        raise MoveError(409, f"Couldn’t read bundle archive: {exc}") from exc

    try:
        check_archive_members(archive_path)
    except BundleError as exc:
        raise MoveError(409, str(exc)) from exc


def _copy_member_limited(
    extracted: Any,
    dest: Path,
    total_written: int,
    max_bytes: int,
) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(dest, "wb") as handle:
            while True:
                chunk = extracted.read(_ARCHIVE_CHUNK_BYTES)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > max_bytes:
                    raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
                handle.write(chunk)
    except BaseException:
        with suppress(OSError):
            dest.unlink(missing_ok=True)
        raise
    return total_written


def _stage_archive_contents(
    archive_path: Path,
    stage_dir: Path,
    *,
    max_bytes: int = MAX_BUNDLE_BYTES,
) -> Path | None:
    """Stream archive contents into `stage_dir` with a strict uncompressed byte cap."""
    files_root = (stage_dir / "files").resolve()
    bundle_path: Path | None = None
    total_written = 0
    stream_limit = max_bytes + _ARCHIVE_HEADER_SLACK_BYTES
    try:
        with gzip.open(archive_path, "rb") as raw_gz:
            bounded = _BoundedReader(raw_gz, stream_limit)
            with tarfile.open(fileobj=bounded, mode="r|") as archive:
                for member in archive:
                    if not member.isfile() or member.issym() or member.islnk():
                        continue
                    norm = posixpath.normpath(member.name)
                    if norm == "repo.bundle":
                        extracted = archive.extractfile(member)
                        if extracted is None:
                            continue
                        dest = stage_dir / "repo.bundle"
                        total_written = _copy_member_limited(
                            extracted, dest, total_written, max_bytes
                        )
                        with suppress(OSError):
                            os.chmod(dest, 0o600)
                        bundle_path = dest
                        continue
                    if not norm.startswith("files/"):
                        continue
                    rel = norm[len("files/") :]
                    if (
                        not _is_safe_rel_path(rel)
                        or _has_excluded_part(rel)
                        or is_secret_path(rel)
                    ):
                        continue
                    dest = (files_root / rel).resolve()
                    if not dest.is_relative_to(files_root):
                        continue
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        continue
                    total_written = _copy_member_limited(
                        extracted, dest, total_written, max_bytes
                    )
                    with suppress(OSError):
                        os.chmod(dest, member.mode & 0o755)
    except MoveError:
        raise
    except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
        raise MoveError(409, f"Couldn’t read bundle archive: {exc}") from exc
    return bundle_path


type _OverlayBackup = tuple[Path, Path | None, int, os.stat_result]


def _restore_overlay_backups(backups: list[_OverlayBackup]) -> None:
    for dest, backup_path, mode, installed in reversed(backups):
        with suppress(OSError):
            current = dest.lstat()
            if (not os.path.samestat(current, installed)
                    or current.st_mtime_ns != installed.st_mtime_ns or current.st_size != installed.st_size):
                continue
            if backup_path is None:
                dest.unlink(missing_ok=True)
            else:
                fd, tmp_name = tempfile.mkstemp(prefix=".hg-move-rb-", dir=str(dest.parent))
                try:
                    with os.fdopen(fd, "wb") as out_handle, open(backup_path, "rb") as in_handle:
                        shutil.copyfileobj(in_handle, out_handle, _ARCHIVE_CHUNK_BYTES)
                    with suppress(OSError):
                        os.chmod(tmp_name, mode)
                    os.replace(tmp_name, dest)
                except BaseException:
                    with suppress(OSError):
                        os.unlink(tmp_name)
                    raise


def _check_new_files(files: Path, target: Path) -> None:
    for path in files.rglob("*"):
        dest = target / path.relative_to(files)
        if dest.resolve() != dest or (path.is_file() and os.path.lexists(dest)):
            raise MoveError(409, words.MOVE_CONFLICT)


def _apply_staged_overlay(
    stage_files: Path,
    target_path: str,
    backup_dir: Path | None = None,
) -> list[_OverlayBackup]:
    """Copy staged non-secret overlay files into `target_path` atomically, backing up overwritten files."""
    backups: list[_OverlayBackup] = []
    if not stage_files.is_dir():
        return backups
    root = Path(target_path).resolve()
    try:
        for dirpath, dirnames, filenames in os.walk(stage_files, followlinks=False):
            dirnames[:] = sorted(dirnames)
            rel_dir = os.path.relpath(dirpath, stage_files)
            prefix = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            for filename in sorted(filenames):
                src = Path(dirpath) / filename
                if src.is_symlink() or not src.is_file():
                    continue
                rel = f"{prefix}/{filename}" if prefix else filename
                if (
                    not _is_safe_rel_path(rel)
                    or _has_excluded_part(rel)
                    or is_secret_path(rel)
                ):
                    continue
                dest = root / rel
                if dest.resolve() != dest or dest.is_symlink():
                    raise MoveError(409, words.MOVE_CONFLICT)
                dest.parent.mkdir(parents=True, exist_ok=True)
                backup_path: Path | None = None
                old_mode = 0o644
                if backup_dir is not None and dest.exists() and not dest.is_symlink() and dest.is_file():
                    old_mode = os.lstat(dest).st_mode & 0o777
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    backup_path = backup_dir / f"{len(backups)}"
                    shutil.copy2(dest, backup_path)
                mode = os.lstat(src).st_mode & 0o755
                fd, tmp_name = tempfile.mkstemp(prefix=".hg-move-", dir=str(dest.parent))
                try:
                    with os.fdopen(fd, "wb") as out_handle, open(src, "rb") as in_handle:
                        shutil.copyfileobj(in_handle, out_handle, _ARCHIVE_CHUNK_BYTES)
                    with suppress(OSError):
                        os.chmod(tmp_name, mode)
                    installed = os.stat(tmp_name)
                    if backup_dir is None:
                        # Another session can create the same file after preflight.
                        try:
                            os.link(tmp_name, dest)
                        except FileExistsError:
                            raise MoveError(409, words.MOVE_CONFLICT) from None
                        backups.append((dest, None, old_mode, installed))
                        os.unlink(tmp_name)
                    else:
                        os.replace(tmp_name, dest)
                        backups.append((dest, backup_path, old_mode, installed))
                except BaseException:
                    with suppress(OSError):
                        os.unlink(tmp_name)
                    raise
    except BaseException:
        _restore_overlay_backups(backups)
        raise
    return backups


def _validate_move_payload(req: ReceiveMoveRequest) -> None:
    """Validate all structured move fields before staging or acknowledging `ready_ack`."""
    try:
        SessionSummary.model_validate({
            "id": req.session_id, "workspace_path": req.target_path, "title": "", "model_id": "default",
            "created_at": utc_now(), "updated_at": utc_now(), **req.session,
        })
        for path in req.deleted:
            if not _is_safe_rel_path(path) or _has_excluded_part(path) or looks_secret(path):
                raise ValueError("Invalid deletion")
        meta = req.session
        for key in (
            "title",
            "agent_id",
            "model_id",
            "reasoning_effort",
            "agent_mode",
            "sandbox_policy",
            "current_focus",
            "created_at",
            "updated_at",
        ):
            value = meta.get(key)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"Invalid session field: {key}")
        ctx = meta.get("context_length")
        if ctx is not None and (isinstance(ctx, bool) or not isinstance(ctx, int)):
            raise ValueError("Invalid session field: context_length")
        auto_approve = meta.get("auto_approve")
        if auto_approve is not None and not isinstance(auto_approve, bool):
            raise ValueError("Invalid session field: auto_approve")
        plan_steps = meta.get("plan_steps")
        if plan_steps is not None:
            if not isinstance(plan_steps, list):
                raise ValueError("Invalid session field: plan_steps")
            for step in plan_steps:
                PlanStep.model_validate(step)
        last_run = meta.get("last_run")
        if last_run is not None:
            LastRun.model_validate(last_run)
        for raw_msg in req.messages:
            if not isinstance(raw_msg, dict):
                raise ValueError("Invalid message entry")
            ChatMessage.model_validate({**raw_msg, "session_id": req.session_id})
        for raw_comment in req.comments:
            if not isinstance(raw_comment, dict):
                raise ValueError("Invalid comment entry")
            LineComment.model_validate(raw_comment)
        if req.agreed is not None:
            Agreed.model_validate(req.agreed)
        for item in req.failed_tries:
            FailedTry.model_validate(item)
        for item in req.check_results:
            if not isinstance(item, dict):
                raise ValueError("Invalid check result entry")
            CheckResult.model_validate({**item, "state": "old"})
        for item in req.checks:
            ChosenCheck.model_validate(item)
    except (ValidationError, ValueError, TypeError) as exc:
        raise MoveError(422, f"Invalid move payload ({type(exc).__name__}).") from exc


class RegistryMoveTransport:
    """Dispatches move protocol calls over `MacClient` (Noise) or `SshStdioClient` (stdio)."""

    def __init__(self, registry: PlaceRegistry) -> None:
        self._registry = registry

    async def _post(
        self, target_id: str, path: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        kind = self._registry.place_kind(target_id)
        if kind == "mac":
            try:
                client = self._registry.client_for_peer(target_id)
                reply = await client.request(
                    "POST", path, json_body=payload, timeout=MOVE_TIMEOUT_SECONDS
                )
            except (MacChannelError, KeyError, OSError, TimeoutError) as exc:
                raise MoveTransportError(str(exc)) from exc
            if reply.status >= 400:
                detail = _detail_from_bytes(reply.body)
                if reply.status in (400, 403, 409, 422):
                    raise MoveError(reply.status, detail)
                raise MoveTransportError(detail)
            try:
                parsed = reply.json()
            except ValueError as exc:
                raise MoveTransportError("Invalid JSON reply from target place.") from exc
            if not isinstance(parsed, dict):
                raise MoveTransportError("Unexpected reply format from target place.")
            return parsed

        if kind == "ssh":
            place = self._registry.get_ssh_place(target_id)
            if place is None:
                raise MoveError(404, words.PLACE_NOT_FOUND)
            try:
                stdio = await self._registry._stdio_for(place)
                await stdio.start()
                self._registry._stdio_started.add(target_id)
                # An SSH alias is local to the sender. The receiver uses its server ID.
                if "target_id" in payload:
                    status, _, raw = await stdio.request("GET", "/api/status", timeout=10)
                    info = json.loads(raw) if status == 200 else {}
                    remote_id = info.get("server_id") if isinstance(info, dict) else None
                    if not isinstance(remote_id, str) or not remote_id:
                        raise MoveTransportError(words.MOVE_TARGET_NOT_READY)
                    payload = {**payload, "target_id": remote_id}
                body = json.dumps(payload).encode("utf-8")
                status, _, raw_body = await stdio.request(
                    "POST",
                    path,
                    headers={"content-type": "application/json"},
                    body=body,
                    timeout=MOVE_TIMEOUT_SECONDS,
                )
            except (SshError, OSError, TimeoutError, ValueError) as exc:
                raise MoveTransportError(str(exc)) from exc
            if status >= 400:
                detail = _detail_from_bytes(raw_body)
                if status in (400, 403, 409, 422):
                    raise MoveError(status, detail)
                raise MoveTransportError(detail)
            try:
                parsed = json.loads(raw_body)
            except ValueError as exc:
                raise MoveTransportError("Invalid JSON reply from SSH helper.") from exc
            if not isinstance(parsed, dict):
                raise MoveTransportError("Unexpected reply format from SSH helper.")
            return parsed

        raise MoveError(404, words.PLACE_NOT_FOUND)

    async def receive(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._post(target_id, "/api/places/move/receive", payload)

    async def finalize(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._post(target_id, "/api/places/move/finalize", payload)

    async def abort(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._post(target_id, "/api/places/move/abort", payload)


def _detail_from_bytes(raw: bytes) -> str:
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get("detail"), str):
            return parsed["detail"]
    except (ValueError, UnicodeDecodeError):
        pass
    return words.MOVE_DROPPED


def _scrub_check_results(
    results: list[CheckResult], scrub: Callable[[str], str]
) -> list[dict[str, Any]]:
    exported: list[dict[str, Any]] = []
    for item in results:
        dumped = item.model_copy(
            update={
                "state": "old",
                "name": scrub(item.name),
                "first_failure": scrub(item.first_failure) if item.first_failure else None,
                "failures": [scrub(line) for line in item.failures]
                if item.failures is not None
                else None,
            }
        ).model_dump(mode="json")
        exported.append(dumped)
    return exported


class MoveManager:
    """Owns the lazy `session_moves` table, write-lock cache, and two-phase move state machine."""

    def __init__(
        self,
        *,
        database: Database,
        agent: AgentRunner,
        work: WorkKeeper,
        projects: Projects,
        registry: PlaceRegistry,
        config: ServerConfig,
        transport: MoveTransport | None = None,
    ) -> None:
        self._db = database
        self._agent = agent
        self._work = work
        self._projects = projects
        self._registry = registry
        self._config = config
        self._transport: MoveTransport = transport or RegistryMoveTransport(registry)
        self._cache: dict[str, MoveRecord] = {}
        self._table_ready = False
        self._op_locks: dict[str, asyncio.Lock] = {}

    @property
    def this_place(self) -> str:
        return self._config.server_id or THIS_MAC_ID

    def _op_lock(self, session_id: str) -> asyncio.Lock:
        return self._op_locks.setdefault(session_id, asyncio.Lock())

    def _place_label(self, place_id: str | None) -> str | None:
        if not place_id:
            return None
        return self._registry.place_name(place_id) or place_id

    async def start(self) -> None:
        """Load existing fencing rows if `session_moves` exists without creating it lazily."""
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'session_moves'"
            ) as cur:
                exists = await cur.fetchone() is not None
            if not exists:
                self._table_ready = False
                self._cache.clear()
                return
            async with conn.execute("PRAGMA table_info(session_moves)") as cur:
                columns = {str(row[1]) for row in await cur.fetchall()}
        missing_cols = [
            (col, col_type)
            for col, col_type in (
                ("pending_abort_epoch", "INTEGER"),
                ("source_device_id", "TEXT"),
            )
            if col not in columns
        ]
        if missing_cols:
            async def _migrate() -> None:
                async with self._db._connect() as conn:
                    await self._db._configure_conn(conn)
                    for col, col_type in missing_cols:
                        await conn.execute(
                            f"ALTER TABLE session_moves ADD COLUMN {col} {col_type}"
                        )
                    await conn.commit()

            await self._db._run_write(_migrate)
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute("SELECT * FROM session_moves") as cur:
                rows = await cur.fetchall()
        self._table_ready = True
        self._cache = {str(row["session_id"]): _row_to_move(row) for row in rows}

    async def _ensure_table(self) -> None:
        if self._table_ready:
            return

        async def _op() -> None:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                await conn.execute(_SESSION_MOVES_SCHEMA)
                await conn.commit()

        await self._db._run_write(_op)
        self._table_ready = True

    @staticmethod
    async def _write_record(conn: aiosqlite.Connection, record: MoveRecord) -> None:
        await conn.execute(
            """
            INSERT INTO session_moves (
                session_id, held_by, epoch, move_id, move_state,
                target_id, source_id, finalize_sent,
                pending_abort_move_id, pending_abort_target_id,
                pending_abort_epoch, source_device_id,
                missing_env_keys_json, forked_from, forked_to, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                held_by = excluded.held_by,
                epoch = excluded.epoch,
                move_id = excluded.move_id,
                move_state = excluded.move_state,
                target_id = excluded.target_id,
                source_id = excluded.source_id,
                finalize_sent = excluded.finalize_sent,
                pending_abort_move_id = excluded.pending_abort_move_id,
                pending_abort_target_id = excluded.pending_abort_target_id,
                pending_abort_epoch = excluded.pending_abort_epoch,
                source_device_id = excluded.source_device_id,
                missing_env_keys_json = excluded.missing_env_keys_json,
                forked_from = excluded.forked_from,
                forked_to = excluded.forked_to,
                updated_at = excluded.updated_at
            """,
            (
                record.session_id,
                record.held_by,
                record.epoch,
                record.move_id,
                record.move_state,
                record.target_id,
                record.source_id,
                int(record.finalize_sent),
                record.pending_abort_move_id,
                record.pending_abort_target_id,
                record.pending_abort_epoch,
                record.source_device_id,
                json.dumps(record.missing_env_keys),
                record.forked_from,
                record.forked_to,
                record.updated_at,
            ),
        )

    async def _persist(self, record: MoveRecord) -> MoveRecord:
        await self._ensure_table()
        record.updated_at = utc_now()

        async def _op() -> None:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                await self._write_record(conn, record)
                await conn.commit()

        await self._db._run_write(_op)
        self._cache[record.session_id] = record
        return record

    def record_for(self, session_id: str) -> MoveRecord | None:
        return self._cache.get(session_id)

    def summary_for(self, session_id: str) -> SessionMove | None:
        record = self._cache.get(session_id)
        return record.to_model() if record is not None else None

    def lock_reason(self, session_id: str) -> str | None:
        record = self._cache.get(session_id)
        if record is None or not record.is_locked(self.this_place):
            return None
        if record.move_state in ("transferring", "verifying", "awaiting_finalize"):
            return words.move_in_progress(self._place_label(record.target_id))
        return words.move_held_elsewhere(self._place_label(record.held_by))

    def lock_reason_for_folder(
        self, folder: str, sessions: list[SessionSummary]
    ) -> str | None:
        if not self._cache or not folder:
            return None
        target = os.path.realpath(folder)
        locked_exact: str | None = None
        locked_overlap: str | None = None
        has_unlocked_exact = False
        for session in sessions:
            ws = os.path.realpath(session.workspace_path)
            if not _paths_overlap(ws, target):
                continue
            record = self._cache.get(session.id)
            if record is not None and record.move_state in (
                "transferring",
                "verifying",
                "awaiting_finalize",
            ):
                return words.move_in_progress(self._place_label(record.target_id))
            if record is not None and record.is_locked(self.this_place):
                reason = words.move_held_elsewhere(self._place_label(record.held_by))
                if ws == target:
                    if locked_exact is None:
                        locked_exact = reason
                elif locked_overlap is None:
                    locked_overlap = reason
            elif ws == target:
                has_unlocked_exact = True
        if has_unlocked_exact:
            return None
        return locked_exact or locked_overlap

    def lock_reason_for_env_spread(
        self,
        folder: str,
        place_session: SessionSummary | None,
        sessions: list[SessionSummary],
        *,
        everywhere: Sequence[str] = (),
    ) -> str | None:
        """Refuse `.env` writes that `Keys._spread()` would mirror into a move-locked sibling."""
        if not self._cache:
            return None
        is_copy = bool(
            place_session is not None and place_session.is_in_copy and place_session.copy_of
        )
        if is_copy and not everywhere:
            return None
        project_root = os.path.realpath(
            place_session.copy_of if is_copy and place_session and place_session.copy_of else folder
        )
        seen_folders: set[str] = set()
        for session in sessions:
            if place_session is not None and session.id == place_session.id:
                continue
            if session.is_in_copy and session.copy_of:
                if not _paths_overlap(os.path.realpath(session.copy_of), project_root):
                    continue
            elif is_copy:
                if not _paths_overlap(os.path.realpath(session.workspace_path), project_root):
                    continue
            else:
                continue
            ws = os.path.realpath(session.workspace_path)
            if ws in seen_folders:
                continue
            seen_folders.add(ws)
            if reason := self.lock_reason_for_folder(ws, sessions):
                return reason
        return None

    def _staging_root(self) -> Path:
        return Path(self._db.db_path).resolve().parent / "move_staging"

    def _staging_dir(self, session_id: str, move_id: str, epoch: int) -> Path:
        digest = hashlib.sha256(
            f"{session_id}\0{move_id}\0{epoch}".encode("utf-8")
        ).hexdigest()
        return self._staging_root() / digest

    def _prepare_staging_dir(self, stage_dir: Path) -> None:
        root = self._staging_root()
        root.mkdir(parents=True, exist_ok=True)
        with suppress(OSError):
            os.chmod(root, 0o700)
        shutil.rmtree(stage_dir, ignore_errors=True)
        stage_dir.mkdir(parents=True, exist_ok=True)
        with suppress(OSError):
            os.chmod(stage_dir, 0o700)

    def _remove_staging_dir(self, stage_dir: Path) -> None:
        shutil.rmtree(stage_dir, ignore_errors=True)

    def _check_target_not_running(
        self,
        session_id: str,
        resolved_target: str,
        sessions: list[SessionSummary],
    ) -> None:
        if self._agent.is_running(session_id):
            raise MoveError(409, words.MOVE_WHILE_WORKING)
        for other in sessions:
            if _paths_overlap(os.path.realpath(other.workspace_path), resolved_target):
                if self._agent.is_running(other.id):
                    raise MoveError(409, words.MOVE_WHILE_WORKING)

    async def _delete_move_row(self, session_id: str) -> None:
        if not self._table_ready:
            return

        async def _op() -> None:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                await conn.execute(
                    "DELETE FROM session_moves WHERE session_id = ?", (session_id,)
                )
                await conn.commit()

        await self._db._run_write(_op)

    async def get_move(self, session_id: str) -> MoveRecord | None:
        if session_id in self._cache:
            return self._cache[session_id]
        if not self._table_ready:
            return None
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM session_moves WHERE session_id = ?", (session_id,)
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return None
        record = _row_to_move(row)
        self._cache[session_id] = record
        return record

    def _check_not_working(self, session: SessionSummary) -> None:
        if self._agent.is_running(session.id) or self._work._setup_tasks.get(session.id):
            raise MoveError(409, words.MOVE_WHILE_WORKING)
        live = self._work.live(session.id)
        if live.checking is not None or live.landing is not None or self._work.is_landing_to_end(session.id):
            raise MoveError(409, words.MOVE_WHILE_WORKING)
        project = self._work.project_of(session)
        if self._work.checkpoints.is_restoring(project):
            raise MoveError(409, words.RESTORE_IN_PROGRESS)

    async def _resolve_target(
        self,
        session: SessionSummary,
        target_id: str,
        explicit_target_path: str | None,
    ) -> tuple[str, str | None]:
        if target_id in (THIS_MAC_ID, self.this_place):
            raise MoveError(400, words.MOVE_SAME_PLACE)
        place = await self._registry.get_place(target_id, refresh=False)
        if place is None:
            raise MoveError(404, words.PLACE_NOT_FOUND)
        if place.get("os") == "windows":
            raise MoveError(409, words.WINDOWS_MOVE)
        if place.get("state") != "ready":
            raise MoveError(409, words.MOVE_TARGET_NOT_READY)
        preflight = place.get("preflight")
        if isinstance(preflight, dict):
            free_gb = preflight.get("free_disk_gb")
            if isinstance(free_gb, (int, float)) and free_gb < MIN_FREE_DISK_GB:
                raise MoveError(409, words.MOVE_TARGET_LOW_DISK)

        source_project = self._work.project_of(session)
        source_remote = await _git_remote_origin(source_project)
        remote_projects = place.get("projects") if isinstance(place.get("projects"), list) else []

        if explicit_target_path and explicit_target_path.strip():
            chosen = explicit_target_path.strip()
            for entry in remote_projects:
                if isinstance(entry, dict) and entry.get("path") == chosen:
                    entry_remote = canonical_remote(entry.get("canonical_remote") or entry.get("remote")) or entry.get("canonical_remote")
                    if (source_remote or entry_remote) and entry_remote != source_remote:
                        raise MoveError(409, words.MOVE_REMOTE_MISMATCH)
            return chosen, source_remote

        if source_remote is None:
            raise MoveError(409, words.MOVE_NO_REMOTE_TARGET)

        matches = match_projects_by_remote(
            [{"path": source_project, "canonical_remote": source_remote}],
            remote_projects,
        )
        if not matches:
            raise MoveError(409, words.MOVE_NO_REMOTE_TARGET)
        return matches[0]["remote_path"], source_remote

    async def export_session_package(
        self,
        session: SessionSummary,
        *,
        move_id: str,
        epoch: int,
        target_id: str,
        target_path: str,
        source_remote: str | None,
    ) -> dict[str, Any]:
        """Build a secret-free move payload, scrubbing all messages including `role == 'user'`."""
        record = self._work.record_of(session.id)
        candidates = (
            session.workspace_path,
            session.copy_of,
            record.project if record else None,
        )
        folders = tuple(
            dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder))
        )
        await self._agent.nets.begin(session.id, *folders)
        merged = await _fresh_values(folders)
        _merge_net_values(merged, self._agent.nets, session.id)

        def scrub(text: str) -> str:
            if not text:
                return text
            return without_secrets(str(self._agent.nets.out_of(session.id, merged.out_of(text))))

        def image_scrub(url: str) -> str:
            if not url:
                return url
            cleaned = scrub_image_data_url(merged, url)
            cleaned = self._agent.nets.out_of_image_data_url(session.id, cleaned)
            if not _is_valid_image_data_url(cleaned):
                cleaned = without_secrets(cleaned)
            return cleaned

        repo_root = await git_run.ask(session.workspace_path, "rev-parse", "--show-toplevel")
        if repo_root:
            tracked_secrets = await scan_git_secret_history(repo_root)
            if tracked_secrets:
                raise MoveError(
                    409,
                    words.move_blocked_by_secrets(tracked_secrets),
                    secret_paths=tracked_secrets,
                )

        env_key_names = await collect_env_key_names(folders)
        messages = await self._db.list_messages(session.id)
        scrubbed_messages = [
            _scrub_message(msg, scrub, image_scrub=image_scrub) for msg in messages
        ]

        comments = await self._db.list_line_comments(session.id, pending_only=False)
        raw_comments = await self._load_comment_links(session.id)
        scrubbed_comments = [
            {
                "id": c.id,
                "path": scrub(c.path),
                "line": c.line,
                "side": c.side,
                "excerpt": "" if is_secret_path(c.path) else scrub(c.excerpt),
                "body": scrub(c.body),
                "created_at": c.created_at,
                "sent_in_message_id": raw_comments.get(c.id),
            }
            for c in comments
        ]

        agreed_dict: dict[str, Any] | None = None
        tries_list: list[dict[str, Any]] = []
        check_results: list[dict[str, Any]] = []
        if record is not None:
            if record.agreed is not None:
                agreed_dict = _scrub_agreed(record.agreed, scrub).model_dump(mode="json")
            tries_list = [_scrub_try(item, scrub).model_dump(mode="json") for item in record.failed_tries]
            if record.facts is not None and record.facts.results:
                check_results = _scrub_check_results(record.facts.results, scrub)

        project_path = self._work.project_of(session)
        checks: list[dict[str, Any]] = []
        for check in self._projects.of(project_path).checks:
            if scrub(check.command) != check.command or scrub(check.folder) != check.folder:
                continue
            checks.append(
                check.model_copy(update={"name": scrub(check.name)}).model_dump(mode="json")
            )

        session_payload = {
            "id": session.id,
            "title": scrub(session.title),
            "agent_id": scrub(session.agent_id),
            "model_id": scrub(session.model_id),
            "reasoning_effort": session.reasoning_effort,
            "agent_mode": session.agent_mode,
            "sandbox_policy": session.sandbox_policy,
            "context_length": session.context_length,
            "auto_approve": session.auto_approve,
            "plan_steps": [
                {"title": scrub(step.title), "status": step.status} for step in session.plan_steps
            ],
            "current_focus": scrub(session.current_focus) if session.current_focus else None,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
            "last_run": (
                {
                    "outcome": session.last_run.outcome,
                    "detail": scrub(session.last_run.detail) if session.last_run.detail else None,
                    "started_at": session.last_run.started_at,
                    "ended_at": session.last_run.ended_at,
                }
                if session.last_run is not None
                else None
            ),
        }

        deleted: list[str] = []
        archive_bytes, archive_sha = await _build_archive_bytes(
            session.workspace_path, repo_root, scrub, deleted, merged
        )

        return {
            "session_id": session.id,
            "move_id": move_id,
            "epoch": epoch,
            "source_id": self.this_place,
            "target_id": target_id,
            "target_path": target_path,
            "canonical_remote": source_remote,
            "session": session_payload,
            "messages": scrubbed_messages,
            "comments": scrubbed_comments,
            "agreed": agreed_dict,
            "failed_tries": tries_list,
            "checks": checks,
            "check_results": check_results,
            "env_key_names": env_key_names,
            "snapshot": True,
            "deleted": deleted,
            "archive_b64": base64.b64encode(archive_bytes).decode("ascii"),
            "archive_sha256": archive_sha,
        }

    async def _load_comment_links(self, session_id: str) -> dict[str, str | None]:
        async with self._db._connect() as conn:
            await self._db._configure_conn(conn)
            async with conn.execute(
                "SELECT id, sent_in_message_id FROM line_comments WHERE session_id = ?",
                (session_id,),
            ) as cur:
                rows = await cur.fetchall()
        return {str(row[0]): (str(row[1]) if row[1] is not None else None) for row in rows}

    async def _retry_abort(
        self, target_id: str, session_id: str, move_id: str, epoch: int
    ) -> bool:
        payload = {
            "session_id": session_id,
            "move_id": move_id,
            "epoch": epoch,
            "source_id": self.this_place,
        }
        for delay in (0.0, *ABORT_RETRY_DELAYS):
            if delay:
                await asyncio.sleep(delay)
            try:
                reply = await self._transport.abort(target_id, payload)
                if reply.get("status") == "aborted":
                    return True
            except Exception as exc:
                logger.info("Abort retry failed for %s: %s", session_id, type(exc).__name__)
        return False

    async def _retry_pending_abort_for(self, session_id: str) -> bool:
        """Retry one session's pending abort; caller must hold `_op_lock(session_id)`."""
        record = self._cache.get(session_id)
        if (
            record is None
            or not record.pending_abort_move_id
            or not record.pending_abort_target_id
        ):
            return False
        target_id = record.pending_abort_target_id
        abort_move_id = record.pending_abort_move_id
        abort_epoch = (
            record.pending_abort_epoch
            if record.pending_abort_epoch is not None
            else max(0, record.epoch - 1)
        )
        if not await self._retry_abort(target_id, session_id, abort_move_id, abort_epoch):
            return False
        latest = self._cache.get(session_id)
        if (
            latest is not None
            and latest.pending_abort_move_id == abort_move_id
            and latest.pending_abort_target_id == target_id
        ):
            latest.pending_abort_move_id = None
            latest.pending_abort_target_id = None
            latest.pending_abort_epoch = None
            await self._persist(latest)
            return True
        return False

    async def retry_pending_aborts(self) -> int:
        """Retry abort notifications queued when a move dropped before finalize."""
        retried = 0
        for session_id, record in list(self._cache.items()):
            if not record.pending_abort_move_id or not record.pending_abort_target_id:
                continue
            async with self._op_lock(session_id):
                if await self._retry_pending_abort_for(session_id):
                    retried += 1
        return retried

    async def move_session(
        self,
        session_id: str,
        target_id: str,
        *,
        target_path: str | None = None,
        session_lock: asyncio.Lock | None = None,
    ) -> dict[str, Any]:
        """Run the fenced two-phase move from this place to `target_id`."""
        async with self._op_lock(session_id):
            session = await self._db.get_session(session_id)
            if session is None:
                raise MoveError(404, "Session not found")

            current = await self.get_move(session_id)
            if current is not None:
                if current.move_state == "moved":
                    raise MoveError(409, words.MOVE_ALREADY_MOVED, move=current.to_model())
                if current.is_locked(self.this_place):
                    reason = self.lock_reason(session_id) or words.MOVE_CONFLICT
                    raise MoveError(409, reason, move=current.to_model())
                if current.pending_abort_move_id and current.pending_abort_target_id:
                    await self._retry_pending_abort_for(session_id)
                    current = await self.get_move(session_id)

            self._check_not_working(session)

            # Phase 1: preflight (remote check, disk, canonical remote match).
            resolved_target_path, source_remote = await self._resolve_target(
                session, target_id, target_path
            )
            epoch = current.epoch if current is not None else 0
            move_id = uuid.uuid4().hex

            # Phase 2: claim `transferring` under session_lock + rt.lock BEFORE exporting,
            # so concurrent writes either finish before export starts or fail with 409.
            rt = self._agent._rt(session_id)
            previous_cached = self._cache.get(session_id)
            had_row = current is not None
            transfer_record = MoveRecord(
                session_id=session_id,
                held_by=self.this_place,
                epoch=epoch,
                move_id=move_id,
                move_state="transferring",
                target_id=target_id,
                source_id=self.this_place,
                finalize_sent=False,
                pending_abort_move_id=(
                    current.pending_abort_move_id if current is not None else None
                ),
                pending_abort_target_id=(
                    current.pending_abort_target_id if current is not None else None
                ),
                pending_abort_epoch=(
                    current.pending_abort_epoch if current is not None else None
                ),
                forked_from=current.forked_from if current is not None else None,
            )
            load_task: asyncio.Task[None] | None = None
            async with AsyncExitStack() as stack:
                if session_lock is not None:
                    await stack.enter_async_context(session_lock)
                fresh = await self._db.get_session(session_id)
                if fresh is None:
                    raise MoveError(404, "Session not found")
                latest = await self.get_move(session_id)
                if latest is not None:
                    if latest.move_state == "moved":
                        raise MoveError(409, words.MOVE_ALREADY_MOVED, move=latest.to_model())
                    if latest.is_locked(self.this_place):
                        reason = self.lock_reason(session_id) or words.MOVE_CONFLICT
                        raise MoveError(409, reason, move=latest.to_model())
                self._check_not_working(fresh)
                async with rt.lock:
                    if self._agent.is_running(session_id):
                        raise MoveError(409, words.MOVE_WHILE_WORKING)
                    load_task = self._agent._load_tasks.pop(session_id, None)
                    if load_task is not None and not load_task.done():
                        load_task.cancel()
                    self._cache[session_id] = transfer_record
                try:
                    await self._persist(transfer_record)
                except BaseException:
                    async with rt.lock:
                        if previous_cached is None:
                            self._cache.pop(session_id, None)
                        else:
                            self._cache[session_id] = previous_cached
                    raise
            # Export while fenced. Roll back the fence if export fails.
            try:
                if load_task is not None:
                    await asyncio.gather(load_task, return_exceptions=True)
                package = await self.export_session_package(
                    fresh,
                    move_id=move_id,
                    epoch=epoch,
                    target_id=target_id,
                    target_path=resolved_target_path,
                    source_remote=source_remote,
                )
            except BaseException:
                if had_row and previous_cached is not None:
                    with suppress(Exception):
                        await self._persist(previous_cached)
                else:
                    async with rt.lock:
                        self._cache.pop(session_id, None)
                    with suppress(Exception):
                        await self._delete_move_row(session_id)
                raise

            # Phase 3: send bundle and wait for `ready_ack(move_id, epoch)`.
            try:
                ack = await self._transport.receive(target_id, package)
                if (
                    ack.get("type") != "ready_ack"
                    or ack.get("session_id", session_id) != session_id
                    or ack.get("move_id") != move_id
                    or ack.get("epoch") != epoch
                ):
                    raise MoveTransportError(words.MOVE_CONFLICT)
                raw_missing = ack.get("missing_env_keys")
                missing_keys = (
                    [str(item) for item in raw_missing] if isinstance(raw_missing, list) else []
                )
            except (Exception, asyncio.CancelledError) as exc:
                # Only abort on transport ambiguity; a 4xx from receive_move did not enter awaiting_finalize.
                if isinstance(exc, MoveError):
                    pending_id = current.pending_abort_move_id if current is not None else None
                    pending_target = (
                        current.pending_abort_target_id if current is not None else None
                    )
                    pending_epoch = current.pending_abort_epoch if current is not None else None
                else:
                    aborted = await self._retry_abort(target_id, session_id, move_id, epoch)
                    if aborted:
                        pending_id = current.pending_abort_move_id if current is not None else None
                        pending_target = (
                            current.pending_abort_target_id if current is not None else None
                        )
                        pending_epoch = current.pending_abort_epoch if current is not None else None
                    else:
                        pending_id = move_id
                        pending_target = target_id
                        pending_epoch = epoch
                rolled = MoveRecord(
                    session_id=session_id,
                    held_by=self.this_place,
                    epoch=epoch + 1,
                    move_id=move_id,
                    move_state="idle",
                    target_id=None,
                    source_id=self.this_place,
                    finalize_sent=False,
                    pending_abort_move_id=pending_id,
                    pending_abort_target_id=pending_target,
                    pending_abort_epoch=pending_epoch,
                    forked_from=current.forked_from if current is not None else None,
                )
                await self._persist(rolled)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                if isinstance(exc, MoveError):
                    raise MoveError(
                        exc.status_code,
                        str(exc),
                        status="rolled_back",
                        move=rolled.to_model(),
                    ) from exc
                raise MoveError(
                    502,
                    words.MOVE_DROPPED,
                    status="rolled_back",
                    move=rolled.to_model(),
                ) from exc

            # Phase 4: persist committed ownership & finalize_sent BEFORE sending finalize.
            new_epoch = epoch + 1
            committed = MoveRecord(
                session_id=session_id,
                held_by=target_id,
                epoch=new_epoch,
                move_id=move_id,
                move_state="committed",
                target_id=target_id,
                source_id=self.this_place,
                finalize_sent=True,
                pending_abort_move_id=(
                    current.pending_abort_move_id if current is not None else None
                ),
                pending_abort_target_id=(
                    current.pending_abort_target_id if current is not None else None
                ),
                pending_abort_epoch=(
                    current.pending_abort_epoch if current is not None else None
                ),
                missing_env_keys=missing_keys,
                forked_from=current.forked_from if current is not None else None,
            )
            await self._persist(committed)

            try:
                fin = await self._transport.finalize(
                    target_id,
                    {
                        "session_id": session_id,
                        "move_id": move_id,
                        "epoch": new_epoch,
                        "target_id": target_id,
                    },
                )
                if fin.get("status") != "finalized":
                    raise MoveTransportError(words.MOVE_CONFLICT)
            except Exception as exc:
                # Never auto-rollback once finalize may have been sent; require Fork here.
                raise MoveError(
                    502,
                    words.MOVE_DROPPED,
                    status="unacked_finalize",
                    can_fork=True,
                    move=committed.to_model(),
                ) from exc

            return {
                "status": "committed",
                "session_id": session_id,
                "move_id": move_id,
                "held_by": target_id,
                "target_id": target_id,
                "epoch": new_epoch,
                "move_state": "committed",
                "missing_env_keys": missing_keys,
                "move": committed.to_model().model_dump(),
            }

    async def _known_project_paths(self) -> set[str]:
        paths: set[str] = set()
        for session in await self._db.list_sessions(include_deleted=False):
            paths.add(os.path.realpath(self._work.project_of(session)))
            if not session.is_in_copy and session.workspace_path:
                paths.add(os.path.realpath(session.workspace_path))
        for project_path in await self._db.load_projects():
            if project_path:
                paths.add(os.path.realpath(project_path))
        return paths

    @staticmethod
    def _check_mac_peer(
        caller_device_id: str | None,
        caller_device_kind: str | None,
    ) -> None:
        if caller_device_id is not None and caller_device_kind != "mac":
            raise MoveError(403, words.INSUFFICIENT_RIGHTS)

    async def receive_move(
        self,
        req: ReceiveMoveRequest,
        *,
        caller_device_id: str | None = None,
        caller_device_kind: str | None = None,
    ) -> dict[str, Any]:
        """Target side: verify checksum and payload, stage into read-only `awaiting_finalize`, reply `ready_ack`."""
        self._check_mac_peer(caller_device_id, caller_device_kind)
        if not _SAFE_MOVE_ID_RE.fullmatch(req.move_id) or ".." in req.move_id or req.move_id.startswith("."):
            raise MoveError(400, words.MOVE_CONFLICT)
        if not re.fullmatch(r"[a-fA-F0-9]{64}", req.archive_sha256):
            raise MoveError(409, words.MOVE_CHECKSUM_MISMATCH)
        if req.source_id == self.this_place:
            raise MoveError(400, words.MOVE_SAME_PLACE)
        if req.target_id != self.this_place:
            raise MoveError(409, words.MOVE_CONFLICT)
        if isinstance(req.epoch, bool):
            raise MoveError(422, words.MOVE_CONFLICT)

        target_path = Path(req.target_path).expanduser()
        if not target_path.is_dir():
            raise MoveError(409, words.NO_SUCH_FOLDER)
        resolved_target = os.path.realpath(str(target_path))
        if resolved_target not in await self._known_project_paths():
            raise MoveError(403, words.NO_KNOWN_PROJECT)

        target_remote = await _git_remote_origin(resolved_target)
        if (req.canonical_remote or target_remote) and target_remote != req.canonical_remote:
            raise MoveError(409, words.MOVE_REMOTE_MISMATCH)

        try:
            archive_bytes = (
                base64.b64decode(req.archive_b64.encode("ascii"), validate=True)
                if req.archive_b64
                else b""
            )
        except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
            raise MoveError(400, words.MOVE_CHECKSUM_MISMATCH) from exc
        if len(archive_bytes) > MAX_BUNDLE_BYTES:
            raise MoveError(409, words.MOVE_BUNDLE_TOO_LARGE)
        actual_sha = sha256_bytes(archive_bytes)
        if not hmac.compare_digest(actual_sha.lower(), req.archive_sha256.lower()):
            raise MoveError(409, words.MOVE_CHECKSUM_MISMATCH)

        _validate_move_payload(req)
        if shutil.disk_usage(resolved_target).free < MAX_BUNDLE_BYTES * 2:
            raise MoveError(409, words.MOVE_TARGET_LOW_DISK)

        async with self._op_lock(req.session_id):
            existing = await self.get_move(req.session_id)
            if existing is not None:
                if (
                    caller_device_id is not None
                    and existing.source_device_id is not None
                    and existing.source_device_id != caller_device_id
                ):
                    raise MoveError(403, words.INSUFFICIENT_RIGHTS)
                if existing.move_state == "moved":
                    raise MoveError(409, words.MOVE_ALREADY_MOVED, move=existing.to_model())
                if existing.held_by == self.this_place and existing.move_state == "idle":
                    raise MoveError(409, words.MOVE_CONFLICT, move=existing.to_model())
                if existing.move_state in ("transferring", "verifying", "awaiting_finalize"):
                    raise MoveError(409, words.MOVE_CONFLICT, move=existing.to_model())
                if req.epoch < existing.epoch:
                    raise MoveError(409, words.MOVE_CONFLICT, move=existing.to_model())
                if req.epoch == existing.epoch and req.source_id != existing.held_by:
                    raise MoveError(409, words.MOVE_CONFLICT, move=existing.to_model())
                if (
                    existing.move_state == "rolled_back"
                    and req.epoch == existing.epoch
                    and req.move_id == existing.move_id
                ):
                    raise MoveError(409, words.MOVE_CONFLICT, move=existing.to_model())
            elif await self._db.get_session(req.session_id, include_deleted=True) is not None:
                raise MoveError(409, words.MOVE_CONFLICT)

            self._check_target_not_running(
                req.session_id, resolved_target, await self._db.list_sessions()
            )

            verifying = MoveRecord(
                session_id=req.session_id,
                held_by=req.source_id,
                epoch=req.epoch,
                move_id=req.move_id,
                move_state="verifying",
                target_id=self.this_place,
                source_id=req.source_id,
                finalize_sent=False,
                source_device_id=caller_device_id,
            )
            await self._persist(verifying)

            stage_dir = self._staging_dir(req.session_id, req.move_id, req.epoch)
            try:
                target_env_keys = await collect_env_key_names((resolved_target,))
                missing_env_keys = sorted(set(req.env_key_names) - set(target_env_keys))

                await asyncio.to_thread(self._prepare_staging_dir, stage_dir)
                if archive_bytes:
                    archive_path = stage_dir / "move.tar.gz"
                    await asyncio.to_thread(archive_path.write_bytes, archive_bytes)
                    with suppress(OSError):
                        os.chmod(archive_path, 0o600)
                    await asyncio.to_thread(_check_archive_size_and_members, archive_path)
                    bundle_path = await asyncio.to_thread(
                        _stage_archive_contents, archive_path, stage_dir
                    )
                    with suppress(OSError):
                        archive_path.unlink(missing_ok=True)
                    if bundle_path is not None and (Path(resolved_target) / ".git").exists():
                        code, _, err = await git_run.run(
                            ["git", "bundle", "verify", str(bundle_path)],
                            resolved_target,
                            limit=30,
                        )
                        if code != 0:
                            raise MoveError(409, git_run.in_words(err))

                if (stage_dir / "repo.bundle").exists():
                    if not (Path(resolved_target) / ".git").exists():
                        raise MoveError(409, words.MOVE_REMOTE_MISMATCH)
                elif req.deleted:
                    raise MoveError(409, words.MOVE_CONFLICT)
                else:
                    _check_new_files(stage_dir / "files", Path(resolved_target))
                payload_path = stage_dir / "payload.json"
                staged_payload = json.dumps(
                    {
                        "req": {**req.model_dump(mode="json"), "archive_b64": ""},
                        "resolved_target": resolved_target,
                    }
                ).encode("utf-8")
                await asyncio.to_thread(payload_path.write_bytes, staged_payload)
                with suppress(OSError):
                    os.chmod(payload_path, 0o600)
            except BaseException:
                await asyncio.to_thread(self._remove_staging_dir, stage_dir)
                if existing is not None:
                    with suppress(Exception):
                        await self._persist(existing)
                else:
                    self._cache.pop(req.session_id, None)
                    with suppress(Exception):
                        await self._delete_move_row(req.session_id)
                raise

            awaiting = MoveRecord(
                session_id=req.session_id,
                held_by=req.source_id,
                epoch=req.epoch,
                move_id=req.move_id,
                move_state="awaiting_finalize",
                target_id=self.this_place,
                source_id=req.source_id,
                finalize_sent=False,
                source_device_id=caller_device_id,
                missing_env_keys=missing_env_keys,
            )
            await self._persist(awaiting)
            return {
                "type": "ready_ack",
                "session_id": req.session_id,
                "move_id": req.move_id,
                "epoch": req.epoch,
                "move_state": "awaiting_finalize",
                "missing_env_keys": missing_env_keys,
            }

    async def _list_moved_refs(self, target_path: str, move_id: str) -> set[str]:
        prefix = f"refs/hypergravity/moved/{move_id}/"
        code, out, _ = await git_run.run(
            ["git", "for-each-ref", "--format=%(refname)", prefix],
            target_path,
            limit=30,
        )
        if code != 0:
            return set()
        return {line.strip() for line in out.splitlines() if line.strip()}

    async def _delete_git_refs(self, target_path: str, refs: Sequence[str]) -> None:
        for ref in refs:
            with suppress(Exception):
                await git_run.run(["git", "update-ref", "-d", ref], target_path, limit=15)

    async def _import_git_bundle_path(
        self, target_path: str, move_id: str, bundle_file: Path
    ) -> list[str]:
        if not (Path(target_path) / ".git").exists():
            return []
        code, _, err = await git_run.run(
            ["git", "bundle", "verify", str(bundle_file)], target_path, limit=30
        )
        if code != 0:
            raise MoveError(409, git_run.in_words(err))
        before_refs = await self._list_moved_refs(target_path, move_id)
        # Fetch under a namespaced ref so existing local branches and worktrees stay untouched.
        ref_target = f"HEAD:refs/hypergravity/moved/{move_id}/head"
        if before_refs:
            raise MoveError(409, words.MOVE_CONFLICT)
        await git_run.do(
            target_path, "fetch", "--no-tags", "--no-write-fetch-head", "--atomic",
            "--no-recurse-submodules", str(bundle_file), ref_target,
        )
        after_refs = await self._list_moved_refs(target_path, move_id)
        return sorted(after_refs - before_refs)

    async def _import_session_state(
        self, req: ReceiveMoveRequest, resolved_target: str, finalized: MoveRecord, workspace: str
    ) -> None:
        original = resolved_target if workspace != resolved_target else None
        meta = req.session
        now = utc_now()
        last_run = meta.get("last_run") if isinstance(meta.get("last_run"), dict) else None
        plan_steps = meta.get("plan_steps") if isinstance(meta.get("plan_steps"), list) else []

        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute(
                        """
                        INSERT INTO sessions (
                            id, title, workspace_path, agent_id, copy_of, model_id,
                            reasoning_effort, agent_mode, sandbox_policy, context_length,
                            auto_approve, plan_steps_json, current_focus,
                            run_outcome, run_detail, run_started_at, run_ended_at,
                            created_at, updated_at, deleted_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                        ON CONFLICT(id) DO UPDATE SET
                            title = excluded.title,
                            workspace_path = excluded.workspace_path,
                            agent_id = excluded.agent_id,
                            copy_of = excluded.copy_of,
                            model_id = excluded.model_id,
                            reasoning_effort = excluded.reasoning_effort,
                            agent_mode = excluded.agent_mode, bypass = 0,
                            sandbox_policy = excluded.sandbox_policy,
                            context_length = excluded.context_length,
                            auto_approve = excluded.auto_approve,
                            plan_steps_json = excluded.plan_steps_json,
                            current_focus = excluded.current_focus,
                            run_outcome = excluded.run_outcome,
                            run_detail = excluded.run_detail,
                            run_started_at = excluded.run_started_at,
                            run_ended_at = excluded.run_ended_at,
                            updated_at = excluded.updated_at,
                            deleted_at = NULL
                        """,
                        (
                            req.session_id,
                            str(meta.get("title") or "Moved session"),
                            workspace,
                            str(meta.get("agent_id") or "local"),
                            original,
                            str(meta.get("model_id") or "default"),
                            str(meta.get("reasoning_effort") or "medium"),
                            str(meta.get("agent_mode") or "agent"),
                            str(meta.get("sandbox_policy") or "workspace"),
                            int(meta.get("context_length") or 32768),
                            int(bool(meta.get("auto_approve", False))),
                            json.dumps(plan_steps),
                            meta.get("current_focus"),
                            last_run.get("outcome") if last_run else None,
                            last_run.get("detail") if last_run else None,
                            last_run.get("started_at") if last_run else None,
                            last_run.get("ended_at") if last_run else None,
                            str(meta.get("created_at") or now),
                            now,
                        ),
                    )
                    await conn.execute(
                        "DELETE FROM line_comments WHERE session_id = ?", (req.session_id,)
                    )
                    await conn.execute(
                        "DELETE FROM messages WHERE session_id = ?", (req.session_id,)
                    )
                    for seq, raw_msg in enumerate(req.messages, start=1):
                        msg = ChatMessage.model_validate(
                            {**raw_msg, "session_id": req.session_id}
                        )
                        catalog_json = (
                            json.dumps(dict(msg.catalog)) if msg.catalog is not None else None
                        )
                        instructions_json = (
                            json.dumps(dict(msg.instructions))
                            if msg.instructions is not None
                            else None
                        )
                        pins_json = (
                            json.dumps([pin.model_dump() for pin in msg.pins])
                            if msg.pins
                            else None
                        )
                        attachments_json = _encode_attachments(
                            msg.attachments, scrub=lambda text: text
                        )
                        await conn.execute(
                            """
                            INSERT INTO messages (
                                id, session_id, role, content, reasoning_content,
                                thinking_seconds, image_data_urls_json, audio_clips_json, tool_calls_json,
                                agent_mode, created_at, seq, asked_json,
                                instructions_json, catalog_json, by_hand_json, pins_json,
                                attachments_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                msg.id,
                                req.session_id,
                                msg.role,
                                msg.content,
                                msg.reasoning_content,
                                msg.thinking_seconds,
                                json.dumps(msg.image_data_urls),
                                json.dumps([clip.model_dump() for clip in msg.audio_clips]),
                                json.dumps([tc.model_dump() for tc in msg.tool_calls]),
                                msg.agent_mode,
                                msg.created_at,
                                seq,
                                msg.asked.model_dump_json() if msg.asked else None,
                                instructions_json,
                                catalog_json,
                                json.dumps(msg.by_hand) if msg.by_hand else None,
                                pins_json,
                                attachments_json,
                            ),
                        )
                    for raw_comment in req.comments:
                        comment = LineComment.model_validate(raw_comment)
                        await conn.execute(
                            """
                            INSERT INTO line_comments (
                                id, session_id, path, line, side, excerpt, body, created_at, sent_in_message_id
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                comment.id,
                                req.session_id,
                                comment.path,
                                comment.line,
                                comment.side,
                                comment.excerpt,
                                comment.body,
                                comment.created_at,
                                raw_comment.get("sent_in_message_id"),
                            ),
                        )
                    cleaned = self._db.without_values(
                        req.session_id, work_record.model_dump_json(exclude_defaults=True), "record_json"
                    )
                    await conn.execute(
                        "INSERT OR REPLACE INTO session_work (session_id, record_json) VALUES (?, ?)",
                        (req.session_id, cleaned),
                    )
                    await self._db._sync_session_search_row(conn, req.session_id, record_json=cleaned)
                    if changed:
                        await conn.execute(
                            "INSERT OR REPLACE INTO projects (path, project_json) VALUES (?, ?)",
                            (project_path, changed.model_dump_json(exclude_defaults=True)),
                        )
                    await self._write_record(conn, finalized)
                    await conn.commit()
                except BaseException:
                    if conn.in_transaction:
                        await conn.rollback()
                    raise

        # Save agreed state, failed tries, and check definitions (marking results `old`).
        agreed = Agreed.model_validate(req.agreed) if req.agreed else None
        failed_tries = [FailedTry.model_validate(item) for item in req.failed_tries]
        old_results = [
            CheckResult.model_validate({**item, "state": "old"})
            for item in req.check_results
            if isinstance(item, dict)
        ]
        target_root = await git_run.ask(resolved_target, "rev-parse", "--show-toplevel")
        work_record = WorkRecord(
            folder=workspace,
            is_copy=original is not None,
            root=workspace,
            target=await git_run.ask(resolved_target, "branch", "--show-current") if original else None,
            project=target_root or resolved_target,
            agreed=agreed,
            failed_tries=failed_tries,
            facts=Facts(is_repo=bool(target_root), results=old_results)
            if old_results
            else None,
        )
        project_path = target_root or resolved_target
        async with self._projects._lock:
            project = self._projects.of(project_path)
            ids = {check.id for check in project.checks}
            added = [ChosenCheck.model_validate(item) for item in req.checks if item.get("id") not in ids]
            changed = project.model_copy(update={"checks": [*project.checks, *added]}) if added else None
            await self._db._run_write(_op)
            self._work._records[req.session_id] = work_record
            if changed:
                self._projects._known[project_path] = changed
            self._cache[req.session_id] = finalized

    async def finalize_move(
        self,
        req: FinalizeMoveRequest,
        *,
        caller_device_id: str | None = None,
        caller_device_kind: str | None = None,
    ) -> dict[str, Any]:
        """Target side: apply staged state and unlock writes only on matching `move_id` and incremented `epoch`."""
        self._check_mac_peer(caller_device_id, caller_device_kind)
        async with self._op_lock(req.session_id):
            current = await self.get_move(req.session_id)
            if current is None:
                raise MoveError(409, words.MOVE_CONFLICT)
            if (
                caller_device_id is not None
                and current.source_device_id is not None
                and current.source_device_id != caller_device_id
            ):
                raise MoveError(403, words.INSUFFICIENT_RIGHTS)
            if req.target_id is not None and req.target_id != self.this_place:
                raise MoveError(409, words.MOVE_CONFLICT, move=current.to_model())
            if (
                current.move_state == "idle"
                and current.held_by == self.this_place
                and current.move_id == req.move_id
                and current.epoch == req.epoch
            ):
                return {"status": "finalized", "move": current.to_model().model_dump()}
            if (
                current.move_state != "awaiting_finalize"
                or current.move_id != req.move_id
                or req.epoch != current.epoch + 1
            ):
                raise MoveError(409, words.MOVE_CONFLICT, move=current.to_model())

            stage_dir = self._staging_dir(req.session_id, req.move_id, current.epoch)
            payload_path = stage_dir / "payload.json"
            if not payload_path.is_file():
                raise MoveError(409, words.MOVE_CONFLICT, move=current.to_model())
            try:
                raw_payload = json.loads(await asyncio.to_thread(payload_path.read_text, "utf-8"))
                staged_req = ReceiveMoveRequest.model_validate(raw_payload["req"])
                resolved_target = os.path.realpath(str(raw_payload["resolved_target"]))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise MoveError(409, words.MOVE_CONFLICT, move=current.to_model()) from exc

            if (staged_req.session_id, staged_req.move_id, staged_req.epoch) != (
                req.session_id, req.move_id, current.epoch
            ):
                raise MoveError(409, words.MOVE_CONFLICT)
            if not Path(resolved_target).is_dir():
                raise MoveError(409, words.NO_SUCH_FOLDER, move=current.to_model())
            if resolved_target not in await self._known_project_paths():
                raise MoveError(403, words.NO_KNOWN_PROJECT, move=current.to_model())
            _validate_move_payload(staged_req)
            self._check_target_not_running(
                req.session_id, resolved_target, await self._db.list_sessions()
            )

            created_refs: list[str] = []
            overlay_backups: list[_OverlayBackup] = []
            if await _git_remote_origin(resolved_target) != staged_req.canonical_remote:
                raise MoveError(409, words.MOVE_REMOTE_MISMATCH)
            bundle_path = stage_dir / "repo.bundle"
            workspace = resolved_target
            branch = f"hypergravity/move-{uuid.uuid4().hex}"
            try:
                if bundle_path.is_file():
                    created_refs = await self._import_git_bundle_path(
                        resolved_target, req.move_id, bundle_path
                    )
                    if staged_req.snapshot or caller_device_id is not None:
                        # Work in a fresh checkout even when the existing checkout looks clean.
                        path = (copies_folder() / branch.split("/")[1]).resolve()
                        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                        await git_run.do(
                            resolved_target, "-c", "core.hooksPath=/dev/null",
                            "worktree", "add", "--quiet", "-b", branch, str(path),
                            f"refs/hypergravity/moved/{req.move_id}/head",
                        )
                        workspace = str(path)
                        for rel in staged_req.deleted:
                            dest = path / rel
                            if dest.parent.resolve() != dest.parent or dest == path:
                                raise MoveError(409, words.MOVE_CONFLICT)
                            dest.unlink(missing_ok=True)
                else:
                    _check_new_files(stage_dir / "files", Path(resolved_target))
                overlay = asyncio.create_task(asyncio.to_thread(
                    _apply_staged_overlay, stage_dir / "files", workspace,
                    stage_dir / "backup" if bundle_path.is_file() else None,
                ))
                try:
                    overlay_backups = await asyncio.shield(overlay)
                except asyncio.CancelledError:
                    # The thread continues writing until it returns. Roll back only then.
                    overlay_backups = await overlay
                    raise
                finalized = MoveRecord(
                    session_id=req.session_id,
                    held_by=self.this_place,
                    epoch=req.epoch,
                    move_id=req.move_id,
                    move_state="idle",
                    target_id=None,
                    source_id=current.source_id,
                    finalize_sent=False,
                    pending_abort_move_id=current.pending_abort_move_id,
                    pending_abort_target_id=current.pending_abort_target_id,
                    pending_abort_epoch=current.pending_abort_epoch,
                    source_device_id=None,
                    missing_env_keys=list(current.missing_env_keys),
                    forked_from=current.forked_from,
                    forked_to=current.forked_to,
                )
                task = asyncio.create_task(
                    self._import_session_state(staged_req, resolved_target, finalized, workspace)
                )
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    # Finish the SQLite commit before deciding whether files must roll back.
                    await task
            except BaseException:
                if overlay_backups:
                    await asyncio.to_thread(_restore_overlay_backups, overlay_backups)
                if workspace != resolved_target:
                    await git_run.run(["git", "worktree", "remove", "--force", workspace], resolved_target)
                    await git_run.run(["git", "branch", "-D", branch], resolved_target)
                if created_refs:
                    await self._delete_git_refs(resolved_target, created_refs)
                raise
            if workspace == resolved_target and (stage_dir / "backup").is_dir():
                # Keep displaced files from older local imports outside temporary staging.
                with suppress(OSError):
                    (stage_dir / "backup").rename(stage_dir.parent.parent / f"before-{stage_dir.name}")
            await asyncio.to_thread(self._remove_staging_dir, stage_dir)
            return {"status": "finalized", "move": finalized.to_model().model_dump()}

    async def abort_move(
        self,
        req: AbortMoveRequest,
        *,
        caller_device_id: str | None = None,
        caller_device_kind: str | None = None,
    ) -> dict[str, Any]:
        """Target side: keep unfinalized target fenced as `rolled_back` with incremented epoch."""
        self._check_mac_peer(caller_device_id, caller_device_kind)
        async with self._op_lock(req.session_id):
            current = await self.get_move(req.session_id)
            if current is None:
                if await self._db.get_session(req.session_id, include_deleted=True) is not None:
                    raise MoveError(409, words.MOVE_CONFLICT)
                await asyncio.to_thread(
                    self._remove_staging_dir,
                    self._staging_dir(req.session_id, req.move_id, req.epoch),
                )
                # Persist a tombstone so a delayed receive for this epoch is rejected.
                tombstone = MoveRecord(
                    session_id=req.session_id,
                    held_by=req.source_id or "remote",
                    epoch=req.epoch + 1,
                    move_id=req.move_id,
                    move_state="rolled_back",
                    target_id=self.this_place,
                    source_id=req.source_id,
                    finalize_sent=False,
                    source_device_id=caller_device_id,
                )
                await self._persist(tombstone)
                return {
                    "status": "aborted",
                    "move_state": "rolled_back",
                    "epoch": tombstone.epoch,
                }
            if (
                caller_device_id is not None
                and current.source_device_id is not None
                and current.source_device_id != caller_device_id
            ):
                raise MoveError(403, words.INSUFFICIENT_RIGHTS)
            if current.move_state == "idle" and current.held_by == self.this_place:
                raise MoveError(409, words.MOVE_CONFLICT, move=current.to_model())
            if current.move_state == "moved":
                return {"status": "already_moved", "move_state": "moved", "epoch": current.epoch}
            if current.move_state == "rolled_back" and current.move_id == req.move_id:
                return {"status": "aborted", "move_state": "rolled_back", "epoch": current.epoch}
            if (
                current.move_state not in ("verifying", "awaiting_finalize")
                or current.move_id != req.move_id
                or req.epoch != current.epoch
                or (
                    current.source_id is not None
                    and req.source_id is not None
                    and req.source_id != current.source_id
                )
            ):
                raise MoveError(409, words.MOVE_CONFLICT, move=current.to_model())

            await asyncio.to_thread(
                self._remove_staging_dir,
                self._staging_dir(req.session_id, req.move_id, current.epoch),
            )
            rolled = MoveRecord(
                session_id=req.session_id,
                held_by=current.source_id or req.source_id or "remote",
                epoch=max(req.epoch, current.epoch) + 1,
                move_id=req.move_id,
                move_state="rolled_back",
                target_id=current.target_id,
                source_id=current.source_id or req.source_id,
                finalize_sent=False,
                source_device_id=current.source_device_id or caller_device_id,
                missing_env_keys=list(current.missing_env_keys),
            )
            await self._persist(rolled)
            return {"status": "aborted", "move_state": "rolled_back", "epoch": rolled.epoch}

    async def reclaim_session(
        self,
        session_id: str,
        *,
        title: str | None = None,
        session_lock: asyncio.Lock | None = None,
    ) -> dict[str, Any]:
        """Fork-on-reclaim: create a new `session_id` at `epoch + 1`, fencing the old row as `moved`."""
        async with self._op_lock(session_id), AsyncExitStack() as stack:
            if session_lock is not None:
                await stack.enter_async_context(session_lock)
            old_session = await self._db.get_session(session_id)
            if old_session is None:
                raise MoveError(404, "Session not found")
            current = await self.get_move(session_id)
            if current is None or current.move_state not in _RECLAIMABLE_STATES:
                raise MoveError(
                    409,
                    words.MOVE_NOT_INTERRUPTED,
                    move=current.to_model() if current is not None else None,
                )
            if self._agent.is_running(session_id):
                raise MoveError(409, words.MOVE_WHILE_WORKING)

            await self._ensure_table()
            new_session_id = str(uuid.uuid4())
            new_epoch = current.epoch + 1
            new_title = (title or "").strip() or old_session.title
            fenced_owner = current.target_id or current.held_by
            if fenced_owner == self.this_place:
                fenced_owner = current.source_id or "remote"
            now = utc_now()
            old_work = self._work.record_of(session_id)
            new_work_json = (
                old_work.model_dump_json(exclude_defaults=True) if old_work is not None else None
            )

            messages = await self._db.list_messages(session_id)
            comments = await self._db.list_line_comments(session_id, pending_only=False)
            comment_links = await self._load_comment_links(session_id)
            msg_id_map = {msg.id: str(uuid.uuid4()) for msg in messages}

            async def _op() -> None:
                async with self._db._connect(isolation_level=None) as conn:
                    await self._db._configure_conn(conn)
                    await conn.execute("BEGIN IMMEDIATE")
                    try:
                        await conn.execute(
                            """
                            INSERT INTO sessions (
                                id, title, workspace_path, agent_id, copy_of, model_id,
                                reasoning_effort, agent_mode, sandbox_policy, context_length,
                                auto_approve, plan_steps_json, current_focus,
                                run_outcome, run_detail, run_started_at, run_ended_at,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_session_id,
                                new_title,
                                old_session.workspace_path,
                                old_session.agent_id,
                                old_session.copy_of,
                                old_session.model_id,
                                old_session.reasoning_effort,
                                old_session.agent_mode,
                                old_session.sandbox_policy,
                                int(old_session.context_length),
                                int(old_session.auto_approve),
                                json.dumps([step.model_dump() for step in old_session.plan_steps]),
                                old_session.current_focus,
                                old_session.last_run.outcome if old_session.last_run else None,
                                old_session.last_run.detail if old_session.last_run else None,
                                old_session.last_run.started_at if old_session.last_run else None,
                                old_session.last_run.ended_at if old_session.last_run else None,
                                now,
                                now,
                            ),
                        )
                        for seq, msg in enumerate(messages, start=1):
                            new_msg_id = msg_id_map[msg.id]
                            catalog_json = (
                                json.dumps(dict(msg.catalog)) if msg.catalog is not None else None
                            )
                            instructions_json = (
                                json.dumps(dict(msg.instructions))
                                if msg.instructions is not None
                                else None
                            )
                            pins_json = (
                                json.dumps([pin.model_dump() for pin in msg.pins])
                                if msg.pins
                                else None
                            )
                            attachments_json = _encode_attachments(
                                msg.attachments, scrub=lambda text: text
                            )
                            await conn.execute(
                                """
                                INSERT INTO messages (
                                    id, session_id, role, content, reasoning_content,
                                    thinking_seconds, image_data_urls_json, audio_clips_json, tool_calls_json,
                                    agent_mode, created_at, seq, asked_json,
                                    instructions_json, catalog_json, by_hand_json, pins_json,
                                    attachments_json
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    new_msg_id,
                                    new_session_id,
                                    msg.role,
                                    msg.content,
                                    msg.reasoning_content,
                                    msg.thinking_seconds,
                                    json.dumps(msg.image_data_urls),
                                    json.dumps([clip.model_dump() for clip in msg.audio_clips]),
                                    json.dumps([tc.model_dump() for tc in msg.tool_calls]),
                                    msg.agent_mode,
                                    msg.created_at,
                                    seq,
                                    msg.asked.model_dump_json() if msg.asked else None,
                                    instructions_json,
                                    catalog_json,
                                    json.dumps(msg.by_hand) if msg.by_hand else None,
                                    pins_json,
                                    attachments_json,
                                ),
                            )
                        for comment in comments:
                            old_sent = comment_links.get(comment.id)
                            new_sent = msg_id_map.get(old_sent) if old_sent else None
                            await conn.execute(
                                """
                                INSERT INTO line_comments (
                                    id, session_id, path, line, side, excerpt, body, created_at, sent_in_message_id
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    str(uuid.uuid4()),
                                    new_session_id,
                                    comment.path,
                                    comment.line,
                                    comment.side,
                                    comment.excerpt,
                                    comment.body,
                                    comment.created_at,
                                    new_sent,
                                ),
                            )
                        if new_work_json is not None:
                            await conn.execute(
                                "INSERT INTO session_work (session_id, record_json) VALUES (?, ?)",
                                (new_session_id, new_work_json),
                            )
                        await conn.execute(
                            """
                            UPDATE session_moves
                            SET held_by = ?, epoch = ?, move_state = 'moved',
                                forked_to = ?, updated_at = ?
                            WHERE session_id = ?
                            """,
                            (fenced_owner, new_epoch, new_session_id, now, session_id),
                        )
                        await conn.execute(
                            """
                            INSERT INTO session_moves (
                                session_id, held_by, epoch, move_id, move_state,
                                target_id, source_id, finalize_sent,
                                pending_abort_move_id, pending_abort_target_id,
                                pending_abort_epoch, source_device_id,
                                missing_env_keys_json, forked_from, forked_to, updated_at
                            ) VALUES (?, ?, ?, NULL, 'idle', NULL, NULL, 0, NULL, NULL, NULL, NULL, '[]', ?, NULL, ?)
                            """,
                            (new_session_id, self.this_place, new_epoch, session_id, now),
                        )
                        await conn.commit()
                    except Exception:
                        await conn.execute("ROLLBACK")
                        raise

            await self._db._run_write(_op)

            if old_work is not None:
                self._work._records[new_session_id] = old_work.model_copy(deep=True)
                self._work.live(new_session_id).folder = old_work.folder
                self._work.live(new_session_id).title = new_title

            fenced = MoveRecord(
                session_id=session_id,
                held_by=fenced_owner,
                epoch=new_epoch,
                move_id=current.move_id,
                move_state="moved",
                target_id=current.target_id,
                source_id=current.source_id,
                finalize_sent=current.finalize_sent,
                pending_abort_move_id=current.pending_abort_move_id,
                pending_abort_target_id=current.pending_abort_target_id,
                pending_abort_epoch=current.pending_abort_epoch,
                source_device_id=current.source_device_id,
                missing_env_keys=list(current.missing_env_keys),
                forked_from=current.forked_from,
                forked_to=new_session_id,
                updated_at=now,
            )
            forked = MoveRecord(
                session_id=new_session_id,
                held_by=self.this_place,
                epoch=new_epoch,
                move_id=None,
                move_state="idle",
                target_id=None,
                source_id=None,
                finalize_sent=False,
                forked_from=session_id,
                forked_to=None,
                updated_at=now,
            )
            self._cache[session_id] = fenced
            self._cache[new_session_id] = forked

            created = await self._db.get_session(new_session_id)
            assert created is not None
            shown = self._work.with_work(self._agent.with_status(created))
            return {
                "session_id": new_session_id,
                "old_session_id": session_id,
                "held_by": self.this_place,
                "epoch": new_epoch,
                "move_state": "idle",
                "old_move_state": "moved",
                "session": shown.model_dump(),
            }
