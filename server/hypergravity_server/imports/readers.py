"""Allowlisted, symlink-safe read-only readers for Claude Code, Codex, and Pi transcripts."""

from __future__ import annotations

import errno
import json
import os
import re
import stat
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from ..platform import at, is_elsewhere

ALLOWED_SOURCES = ("claude", "codex", "pi", "t3code")
SUMMARY_MAX_CHARS = 1200
EXCERPT_MAX_CHARS = 4000
TITLE_MAX_CHARS = 120
_MAX_FILES_PER_SOURCE = 20_000
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_LINE_BYTES = 2 * 1024 * 1024
_TAIL_READ_BYTES = 4 * 1024 * 1024
_MAX_MENTIONED_FILES = 10

_UUID_JSONL_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.jsonl$",
    re.IGNORECASE | re.ASCII,
)
_YEAR_RE = re.compile(r"^\d{4}$", re.ASCII)
_MONTH_RE = re.compile(r"^(?:0[1-9]|1[0-2])$", re.ASCII)
_DAY_RE = re.compile(r"^(?:0[1-9]|[12]\d|3[01])$", re.ASCII)
_CODEX_ROLLOUT_RE = re.compile(r"^rollout-[A-Za-z0-9][A-Za-z0-9._:-]*\.jsonl$", re.ASCII)
_T3_DB_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.(?:sqlite|sqlite3|db)$", re.IGNORECASE | re.ASCII)

# Where the app keeps its own data under the home folder.
T3_APP_FOLDER: tuple[str, ...] = {
    "win32": ("AppData", "Roaming", "T3 Code"),
    "darwin": ("Library", "Application Support", "T3 Code"),
}.get(sys.platform, (".config", "T3 Code"))
_CLAUDE_FORBIDDEN_DIRS = frozenset(
    {
        "settings.json",
        "settings.local.json",
        ".credentials.json",
        "history.jsonl",
        "claude.md",
        "statsig",
        "todos",
        "ide",
        "plugins",
        ".ds_store",
    }
)
_PI_FORBIDDEN_NAMES = frozenset({"auth.json", "settings.json", "models.json", "history.jsonl", ".ds_store"})
_NON_DIR_SUFFIXES = (".json", ".jsonl", ".toml", ".md", ".sqlite", ".sqlite3", ".db", ".txt", ".log")
_T3_FORBIDDEN_WORDS = (
    "cookie",
    "preference",
    "auth",
    "token",
    "account",
    "credential",
    "cred",
    "secret",
    "setting",
    "password",
    "localstorage",
    "sessionstore",
    "keychain",
    "key",
    "history",
    "config",
    "login",
    "oauth",
    "vault",
)
_FILE_ARG_KEYS = ("file_path", "path", "notebook_path", "target_file", "file")
_CODEX_WRAPPER_PREFIXES = (
    "<environment_context>",
    "<user_instructions>",
    "<permissions instructions>",
    "# AGENTS.md instructions",
)


class RefusedPath(ValueError):
    """Raised when a path fails allowlist or symlink checks."""


@dataclass(frozen=True)
class ConversationRecord:
    """One parsed external conversation, before secret scrubbing and indexing."""

    source: str
    source_id: str
    project: str
    title: str
    updated_at: str
    message_count: int
    resume_kind: Literal["native", "summary"]
    summary: str
    excerpt: str
    source_path: str
    source_mtime_ns: int
    source_size: int


@dataclass(frozen=True)
class SourceScan:
    """Result of reading one external tool source."""

    source: str
    items: tuple[ConversationRecord, ...]
    error: str | None = None
    skipped: int = 0


def _is_safe_segment(part: str) -> bool:
    if not part or part in (".", "..") or "/" in part or "\0" in part:
        return False
    return sys.platform != "win32" or not ("\\" in part or ":" in part)


def _is_allowed_pi_filename(name: str) -> bool:
    if not _is_safe_segment(name) or name.startswith(".") or name.lower() in _PI_FORBIDDEN_NAMES:
        return False
    return name.lower().endswith(".jsonl") and len(name) > len(".jsonl")


def is_allowed_t3_db_filename(name: str) -> bool:
    """Check whether a filename in Application Support/T3 Code may be opened as a DB."""
    if not _is_safe_segment(name) or name.startswith(".") or not _T3_DB_FILE_RE.fullmatch(name):
        return False
    stem = re.sub(r"[^a-z0-9]", "", name.rsplit(".", 1)[0].lower())
    return not any(word in stem for word in _T3_FORBIDDEN_WORDS)


def _is_strictly_inside(target_real: str, allow_real: str) -> bool:
    prefix = allow_real if allow_real.endswith(os.sep) else allow_real + os.sep
    return target_real.startswith(prefix) and target_real != allow_real


def _is_candidate_dir_name(name: str, forbidden: frozenset[str]) -> bool:
    lowered = name.lower()
    return _is_safe_segment(name) and lowered not in forbidden and not lowered.endswith(_NON_DIR_SUFFIXES)


def _relative_parts(path: Path, home: Path) -> tuple[str, ...] | None:
    if "\0" in str(path) or ".." in path.parts:
        return None
    # Reject relative paths so callers cannot depend on the current working directory.
    if not path.is_absolute():
        return None
    abs_path = Path(os.path.abspath(path))
    for base in (Path(os.path.abspath(home)), Path(os.path.realpath(home))):
        try:
            rel = abs_path.relative_to(base)
            return rel.parts
        except ValueError:
            continue
    return None


def match_allowlist(source: str, path: Path, home: Path | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return `(allow_subdir_parts, rel_file_parts)` under `home`, or raise `RefusedPath`."""
    base = Path.home() if home is None else home
    rel = _relative_parts(path, base)
    if not rel or not all(_is_safe_segment(part) for part in rel):
        raise RefusedPath("Path is outside the allowlisted directory.")

    if source == "claude":
        if (
            len(rel) == 4
            and rel[:2] == (".claude", "projects")
            and _is_candidate_dir_name(rel[2], _CLAUDE_FORBIDDEN_DIRS)
            and _UUID_JSONL_RE.fullmatch(rel[3])
        ):
            return (".claude", "projects"), rel
    elif source == "codex":
        if (
            len(rel) == 6
            and rel[:2] == (".codex", "sessions")
            and _YEAR_RE.fullmatch(rel[2])
            and _MONTH_RE.fullmatch(rel[3])
            and _DAY_RE.fullmatch(rel[4])
            and _CODEX_ROLLOUT_RE.fullmatch(rel[5])
        ):
            return (".codex", "sessions"), rel
        if len(rel) == 3 and rel[:2] == (".codex", "archived_sessions") and _CODEX_ROLLOUT_RE.fullmatch(rel[2]):
            return (".codex", "archived_sessions"), rel
    elif source == "pi":
        if (
            len(rel) == 5
            and rel[:3] == (".pi", "agent", "sessions")
            and _is_candidate_dir_name(rel[3], _PI_FORBIDDEN_NAMES)
            and _is_allowed_pi_filename(rel[4])
        ):
            return (".pi", "agent", "sessions"), rel
    elif source == "t3code":
        if rel == (".t3", "userdata", "state.sqlite"):
            return (".t3", "userdata"), rel
        if (
            rel[:-1] == T3_APP_FOLDER
            and is_allowed_t3_db_filename(rel[-1])
        ):
            return T3_APP_FOLDER, rel
    raise RefusedPath(f"Path is not allowlisted for {source}.")


def is_allowlisted_path(source: str, path: str | Path, home: Path | None = None) -> bool:
    """Return True if `path` matches the exact allowlist pattern for `source`."""
    try:
        match_allowlist(source, Path(path), home)
    except RefusedPath:
        return False
    return True


def open_sub_dir(parent_fd: int, name: str) -> int | None:
    """Open one child directory without following symlinks."""
    if not _is_safe_segment(name):
        raise RefusedPath(f"Invalid directory segment: {name!r}")
    try:
        lst = at.lstat(name, dir_fd=parent_fd)
    except FileNotFoundError:
        return None
    except OSError:
        return None
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISDIR(lst.st_mode):
        raise RefusedPath(f"Refused symlink or non-directory: {name!r}")
    try:
        next_fd = at.open(name, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise RefusedPath(f"Refused symlink directory: {name!r}") from exc
        return None
    next_st = os.fstat(next_fd)
    if not stat.S_ISDIR(next_st.st_mode) or (next_st.st_dev, next_st.st_ino) != (lst.st_dev, lst.st_ino):
        os.close(next_fd)
        raise RefusedPath(f"Directory changed while opening: {name!r}")
    return next_fd


def open_dir_chain(base: Path, parts: tuple[str, ...]) -> int | None:
    """Traverse `parts` below `base`, refusing symlinks at every segment."""
    try:
        fd = at.open(base, os.O_RDONLY | at.O_DIRECTORY)
    except OSError:
        return None
    for part in parts:
        try:
            next_fd = open_sub_dir(fd, part)
        except BaseException:
            os.close(fd)
            raise
        os.close(fd)
        if next_fd is None:
            return None
        fd = next_fd
    return fd


@contextmanager
def open_safe_file(
    base: Path,
    allow_parts: tuple[str, ...],
    rel_parts: tuple[str, ...],
) -> Iterator[tuple[int, os.stat_result, str, int]]:
    """Open an allowlisted regular file after lstat, realpath, and O_NOFOLLOW checks.

    Yields `(file_fd, fstat_result, real_path, dir_fd)` so callers can also inspect
    adjacent sidecar files pinned to the same directory descriptor.
    """
    if len(rel_parts) <= len(allow_parts) or rel_parts[: len(allow_parts)] != allow_parts:
        raise RefusedPath("Path is outside the allowlisted directory.")
    if not all(_is_safe_segment(part) for part in rel_parts):
        raise RefusedPath("Invalid path segment.")
    dir_fd = open_dir_chain(base, rel_parts[:-1])
    if dir_fd is None:
        raise FileNotFoundError(base.joinpath(*rel_parts))
    name = rel_parts[-1]
    file_fd = -1
    try:
        lst = at.lstat(name, dir_fd=dir_fd)
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
            raise RefusedPath(f"Refused symlink or non-regular file: {name!r}")
        if is_elsewhere(lst):
            raise RefusedPath(f"Skipped cloud-only file: {name!r}")
        allow_real = os.path.realpath(base.joinpath(*allow_parts))
        target_real = os.path.realpath(base.joinpath(*rel_parts))
        if not _is_strictly_inside(target_real, allow_real):
            raise RefusedPath(f"Resolved path escapes allowlist: {name!r}")
        try:
            file_fd = at.open(name, os.O_RDONLY | at.O_NOFOLLOW | at.O_NONBLOCK, dir_fd=dir_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise RefusedPath(f"Refused symlink file: {name!r}") from exc
            raise
        fst = os.fstat(file_fd)
        if not stat.S_ISREG(fst.st_mode) or (fst.st_dev, fst.st_ino) != (lst.st_dev, lst.st_ino):
            raise RefusedPath(f"File changed while opening: {name!r}")
        yield file_fd, fst, target_real, dir_fd
    finally:
        if file_fd >= 0:
            os.close(file_fd)
        os.close(dir_fd)


def _drain_to_newline(stream: Any, limit: int) -> tuple[bool, int]:
    """Advance until the next newline or `limit` bytes. Return `(reached_newline, bytes_read)`."""
    read = 0
    while read < limit:
        step = min(_MAX_LINE_BYTES, limit - read)
        chunk = stream.readline(step)
        if not chunk:
            return True, read
        read += len(chunk)
        if chunk.endswith(b"\n"):
            return True, read
    return False, read


def _parse_jsonl_line(raw: bytes) -> dict[str, Any] | None:
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        obj = json.loads(stripped)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


def _iter_jsonl_objects(file_fd: int, file_size: int) -> Iterator[dict[str, Any]]:
    total = 0
    last_complete_pos = 0
    in_oversized = False
    hit_cap = False
    with os.fdopen(file_fd, "rb", closefd=False) as stream:
        while True:
            if total >= _MAX_FILE_BYTES:
                hit_cap = True
                break
            line = stream.readline(_MAX_LINE_BYTES + 1)
            if not line:
                break
            total += len(line)
            if len(line) > _MAX_LINE_BYTES and not line.endswith(b"\n"):
                # Oversized lines are usually base64 images or tool dumps; drain within budget.
                drained, used = _drain_to_newline(stream, _MAX_FILE_BYTES - total)
                total += used
                in_oversized = not drained
                if drained:
                    last_complete_pos = stream.tell()
                    continue
                hit_cap = True
                break
            last_complete_pos = stream.tell()
            if len(line) > _MAX_LINE_BYTES:
                continue
            if (obj := _parse_jsonl_line(line)) is not None:
                yield obj

        if not hit_cap:
            return
        pos = stream.tell()
        if pos >= file_size:
            return
        # Seek to the end when the head budget runs out so late replies and titles are kept.
        tail_start = max(pos, file_size - _TAIL_READ_BYTES)
        skip_partial = (tail_start > last_complete_pos) or in_oversized
        if tail_start > pos:
            stream.seek(tail_start)
        tail_budget = file_size - tail_start
        tail_read = 0
        if skip_partial:
            drained, used = _drain_to_newline(stream, tail_budget)
            tail_read += used
            if not drained:
                return
        while tail_read < tail_budget:
            line = stream.readline(_MAX_LINE_BYTES + 1)
            if not line:
                break
            tail_read += len(line)
            if len(line) > _MAX_LINE_BYTES and not line.endswith(b"\n"):
                drained, used = _drain_to_newline(stream, max(0, tail_budget - tail_read))
                tail_read += used
                if not drained:
                    break
                continue
            if len(line) > _MAX_LINE_BYTES:
                continue
            if (obj := _parse_jsonl_line(line)) is not None:
                yield obj


def _trim_words(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return "…"[:limit]
    cut = text[: limit - 1]
    if text[limit - 1].isspace():
        short = cut.rstrip()
    elif " " in cut:
        short = cut.rsplit(None, 1)[0]
    else:
        short = cut
    return short.rstrip(" ,;:") + "…"


def _collapse(text: str) -> str:
    return " ".join(text.split())


def format_timestamp(raw: Any, fallback_mtime_ns: int) -> str:
    """Normalize an ISO string or epoch timestamp to UTC ISO-8601 second precision."""
    dt: datetime | None = None
    if isinstance(raw, str) and raw.strip():
        candidate = raw.strip()
        if candidate.endswith("Z"):
            candidate = candidate[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(candidate)
            dt = parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
        except ValueError:
            dt = None
    elif isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        seconds = raw / 1000.0 if raw >= 1e11 else float(raw)
        try:
            dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            dt = None
    if dt is None:
        dt = datetime.fromtimestamp(fallback_mtime_ns / 1e9, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _pick_latest_timestamp(current: str, candidate: str) -> str:
    return candidate if candidate > current else current


def parse_timestamp(raw: Any) -> str | None:
    """Parse an ISO string or epoch timestamp to UTC ISO-8601, or return None."""
    if isinstance(raw, str) and raw.strip():
        candidate = raw.strip()
        if candidate.endswith("Z"):
            candidate = candidate[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(candidate)
            dt = parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        seconds = raw / 1000.0 if raw >= 1e11 else float(raw)
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OSError, OverflowError, ValueError):
            return None
    return None


def _extract_file_hints(raw_args: Any, seen: list[str], seen_set: set[str]) -> None:
    if len(seen) >= _MAX_MENTIONED_FILES:
        return
    if isinstance(raw_args, str):
        try:
            raw_args = json.loads(raw_args)
        except (ValueError, RecursionError):
            return
    if not isinstance(raw_args, dict):
        return
    for key in _FILE_ARG_KEYS:
        val = raw_args.get(key)
        if isinstance(val, str) and val and "\n" not in val and len(val) <= 300:
            name = os.path.basename(val.rstrip("/")) or val
            if name not in seen_set:
                seen_set.add(name)
                seen.append(name)
                if len(seen) >= _MAX_MENTIONED_FILES:
                    return


def extract_text_blocks(content: Any, *, allowed_types: tuple[str, ...] = ("text",)) -> str:
    """Extract only plain text content blocks, dropping tool outputs and binary blocks."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") in allowed_types:
            text = block.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts)


def derive_title(explicit_title: str | None, messages: list[tuple[str, str]], fallback: str) -> str:
    """Pick a concise single-line title from explicit metadata or the first prompt."""
    if explicit_title and _collapse(explicit_title):
        return _trim_words(_collapse(explicit_title), TITLE_MAX_CHARS)
    for role, text in messages:
        if role == "user":
            first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
            if first_line:
                return _trim_words(_collapse(first_line), TITLE_MAX_CHARS)
    for _, text in messages:
        first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if first_line:
            return _trim_words(_collapse(first_line), TITLE_MAX_CHARS)
    return _trim_words(_collapse(fallback), TITLE_MAX_CHARS)


def build_summary(
    messages: list[tuple[str, str]],
    mentioned_files: list[str],
    *,
    limit: int = SUMMARY_MAX_CHARS,
) -> str:
    """Build an extractive summary (first prompt, last turns, mentioned files)."""
    if not messages and not mentioned_files:
        return ""
    sections: list[str] = []
    first_index = next((idx for idx, (role, _) in enumerate(messages) if role == "user"), None)
    if first_index is not None:
        first_text = _trim_words(_collapse(messages[first_index][1]), 360)
        sections.append(f"First prompt: {first_text}")

    tail_candidates = [
        (idx, role, _collapse(text))
        for idx, (role, text) in enumerate(messages)
        if idx != first_index and _collapse(text)
    ][-2:]
    for _, role, text in tail_candidates:
        label = "Person" if role == "user" else "Assistant"
        sections.append(f"{label}: {_trim_words(text, 300)}")

    if mentioned_files:
        sections.append("Files: " + ", ".join(mentioned_files[:_MAX_MENTIONED_FILES]))

    joined = "\n".join(sections)
    return _trim_words(joined, limit)


def build_excerpt(messages: list[tuple[str, str]], *, limit: int = EXCERPT_MAX_CHARS) -> str:
    """Build a bounded plain-text excerpt of user and assistant turns for FTS5."""
    if not messages:
        return ""
    chunks: list[str] = []
    used = 0
    for _, text in messages:
        compact = _collapse(text)
        if not compact:
            continue
        remaining = limit - used - (1 if chunks else 0)
        if remaining <= 0:
            break
        piece = compact if len(compact) <= remaining else _trim_words(compact, remaining)
        chunks.append(piece)
        used += len(piece) + (1 if len(chunks) > 1 else 0)
    return " ".join(chunks)


def _make_record(
    *,
    source: str,
    source_id: str,
    project: str,
    explicit_title: str | None,
    latest_ts: str,
    messages: list[tuple[str, str]],
    mentioned_files: list[str],
    resume_kind: Literal["native", "summary"],
    target_real: str,
    fst: os.stat_result,
) -> ConversationRecord | None:
    if not messages:
        return None
    updated_at = latest_ts or format_timestamp(None, fst.st_mtime_ns)
    title = derive_title(explicit_title, messages, source_id)
    return ConversationRecord(
        source=source,
        source_id=source_id,
        project=project,
        title=title,
        updated_at=updated_at,
        message_count=len(messages),
        resume_kind=resume_kind,
        summary=build_summary(messages, mentioned_files),
        excerpt=build_excerpt(messages),
        source_path=target_real,
        source_mtime_ns=fst.st_mtime_ns,
        source_size=fst.st_size,
    )


def _parse_claude_jsonl(file_fd: int, fst: os.stat_result, target_real: str) -> ConversationRecord | None:
    source_id = Path(target_real).stem
    project = ""
    explicit_title: str | None = None
    summary_title: str | None = None
    latest_ts = ""
    messages: list[tuple[str, str]] = []
    files: list[str] = []
    files_set: set[str] = set()

    for obj in _iter_jsonl_objects(file_fd, fst.st_size):
        if not project and isinstance(obj.get("cwd"), str) and obj["cwd"]:
            project = obj["cwd"]
        if (ts := parse_timestamp(obj.get("timestamp"))) is not None:
            latest_ts = _pick_latest_timestamp(latest_ts, ts)

        kind = obj.get("type")
        if kind == "custom-title" and isinstance(obj.get("customTitle"), str):
            explicit_title = obj["customTitle"]
        elif kind == "summary" and isinstance(obj.get("summary"), str) and not summary_title:
            summary_title = obj["summary"]
        elif kind == "user":
            if obj.get("isMeta"):
                continue
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            text = extract_text_blocks(msg.get("content"))
            if text:
                messages.append(("user", text))
        elif kind == "assistant":
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        _extract_file_hints(block.get("input"), files, files_set)
            text = extract_text_blocks(content)
            if text:
                messages.append(("assistant", text))

    return _make_record(
        source="claude",
        source_id=source_id,
        project=project,
        explicit_title=explicit_title or summary_title,
        latest_ts=latest_ts,
        messages=messages,
        mentioned_files=files,
        resume_kind="native",
        target_real=target_real,
        fst=fst,
    )


def _is_codex_wrapper(text: str) -> bool:
    stripped = text.lstrip()
    return stripped.startswith(_CODEX_WRAPPER_PREFIXES)


def _parse_codex_jsonl(file_fd: int, fst: os.stat_result, target_real: str) -> ConversationRecord | None:
    source_id = Path(target_real).stem
    project = ""
    latest_ts = ""
    messages: list[tuple[str, str]] = []
    event_messages: list[tuple[str, str]] = []
    files: list[str] = []
    files_set: set[str] = set()

    for obj in _iter_jsonl_objects(file_fd, fst.st_size):
        if (ts := parse_timestamp(obj.get("timestamp"))) is not None:
            latest_ts = _pick_latest_timestamp(latest_ts, ts)
        payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
        if (pts := parse_timestamp(payload.get("timestamp"))) is not None:
            latest_ts = _pick_latest_timestamp(latest_ts, pts)

        kind = obj.get("type")
        if kind == "session_meta":
            if isinstance(payload.get("id"), str) and payload["id"]:
                source_id = payload["id"]
            if not project and isinstance(payload.get("cwd"), str) and payload["cwd"]:
                project = payload["cwd"]
        elif kind == "turn_context":
            if not project and isinstance(payload.get("cwd"), str) and payload["cwd"]:
                project = payload["cwd"]
        elif kind == "response_item":
            ptype = payload.get("type")
            if ptype == "function_call":
                _extract_file_hints(payload.get("arguments"), files, files_set)
            elif ptype == "message":
                role = payload.get("role")
                if role not in ("user", "assistant"):
                    continue
                text = extract_text_blocks(
                    payload.get("content"),
                    allowed_types=("text", "input_text", "output_text"),
                )
                if text and not (role == "user" and _is_codex_wrapper(text)):
                    messages.append((role, text))
        elif kind == "event_msg":
            ptype = payload.get("type")
            if ptype == "user_message" and isinstance(payload.get("message"), str):
                text = payload["message"].strip()
                if text and not _is_codex_wrapper(text):
                    event_messages.append(("user", text))
            elif ptype == "agent_message" and isinstance(payload.get("message"), str):
                text = payload["message"].strip()
                if text:
                    event_messages.append(("assistant", text))

    # Avoid double-counting turns when Codex logs both response_item and event_msg.
    chosen = messages if messages else event_messages
    return _make_record(
        source="codex",
        source_id=source_id,
        project=project,
        explicit_title=None,
        latest_ts=latest_ts,
        messages=chosen,
        mentioned_files=files,
        resume_kind="native",
        target_real=target_real,
        fst=fst,
    )


def _parse_pi_jsonl(file_fd: int, fst: os.stat_result, target_real: str) -> ConversationRecord | None:
    source_id = Path(target_real).stem
    project = ""
    explicit_title: str | None = None
    latest_ts = ""
    messages: list[tuple[str, str]] = []
    files: list[str] = []
    files_set: set[str] = set()

    for obj in _iter_jsonl_objects(file_fd, fst.st_size):
        if (ts := parse_timestamp(obj.get("timestamp"))) is not None:
            latest_ts = _pick_latest_timestamp(latest_ts, ts)

        kind = obj.get("type")
        if kind == "session":
            if isinstance(obj.get("id"), str) and obj["id"]:
                source_id = obj["id"]
            if not project and isinstance(obj.get("cwd"), str) and obj["cwd"]:
                project = obj["cwd"]
        elif kind == "session_info" and isinstance(obj.get("name"), str):
            explicit_title = obj["name"]
        elif kind == "message":
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            if (mts := parse_timestamp(msg.get("timestamp"))) is not None:
                latest_ts = _pick_latest_timestamp(latest_ts, mts)
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            content = msg.get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "toolCall":
                        _extract_file_hints(block.get("arguments"), files, files_set)
            text = extract_text_blocks(content)
            if text:
                messages.append((role, text))

    return _make_record(
        source="pi",
        source_id=source_id,
        project=project,
        explicit_title=explicit_title,
        latest_ts=latest_ts,
        messages=messages,
        mentioned_files=files,
        resume_kind="summary",
        target_real=target_real,
        fst=fst,
    )


_PARSERS = {
    "claude": _parse_claude_jsonl,
    "codex": _parse_codex_jsonl,
    "pi": _parse_pi_jsonl,
}


def read_jsonl_conversation(source: str, path: str | Path, home: Path | None = None) -> ConversationRecord | None:
    """Read one allowlisted JSONL conversation with lstat, realpath, and O_NOFOLLOW checks."""
    if source not in _PARSERS:
        raise RefusedPath(f"Unsupported JSONL source: {source!r}")
    base = Path.home() if home is None else home
    allow_parts, rel_parts = match_allowlist(source, Path(path), base)
    with open_safe_file(base, allow_parts, rel_parts) as (file_fd, fst, target_real, _):
        return _PARSERS[source](file_fd, fst, target_real)


def _read_if_changed(
    source: str,
    base: Path,
    allow_parts: tuple[str, ...],
    rel_parts: tuple[str, ...],
    skip: Mapping[str, tuple[int, int]] | None,
) -> ConversationRecord | None:
    with open_safe_file(base, allow_parts, rel_parts) as (file_fd, fst, target_real, _):
        if skip is not None and skip.get(target_real) == (fst.st_mtime_ns, fst.st_size):
            return None
        return _PARSERS[source](file_fd, fst, target_real)


def read_claude_conversations(
    home: Path | None = None,
    *,
    skip: Mapping[str, tuple[int, int]] | None = None,
) -> SourceScan:
    """Read allowlisted `~/.claude/projects/<encoded-cwd>/<uuid>.jsonl` files."""
    base = Path.home() if home is None else home
    allow_parts = (".claude", "projects")
    items: list[ConversationRecord] = []
    skipped = 0
    try:
        projects_fd = open_dir_chain(base, allow_parts)
    except RefusedPath:
        return SourceScan("claude", (), error="Couldn’t read Claude Code sessions on this computer.", skipped=1)  # words: draft
    if projects_fd is None:
        return SourceScan("claude", ())
    try:
        with at.scandir(projects_fd) as project_entries:
            for entry in project_entries:
                if len(items) >= _MAX_FILES_PER_SOURCE:
                    break
                if not _is_candidate_dir_name(entry.name, _CLAUDE_FORBIDDEN_DIRS):
                    continue
                try:
                    cwd_fd = open_sub_dir(projects_fd, entry.name)
                except RefusedPath:
                    skipped += 1
                    continue
                if cwd_fd is None:
                    continue
                try:
                    with at.scandir(cwd_fd) as file_entries:
                        for file_entry in file_entries:
                            if len(items) >= _MAX_FILES_PER_SOURCE:
                                break
                            if not _UUID_JSONL_RE.fullmatch(file_entry.name):
                                continue
                            rel = (*allow_parts, entry.name, file_entry.name)
                            try:
                                record = _read_if_changed("claude", base, allow_parts, rel, skip)
                            except (RefusedPath, OSError):
                                skipped += 1
                                continue
                            if record is not None:
                                items.append(record)
                finally:
                    os.close(cwd_fd)
    finally:
        os.close(projects_fd)
    items.sort(key=lambda item: item.updated_at, reverse=True)
    return SourceScan("claude", tuple(items), skipped=skipped)


def _scan_codex_date_tree(
    base: Path,
    skip: Mapping[str, tuple[int, int]] | None,
    items: list[ConversationRecord],
) -> tuple[int, str | None]:
    allow_parts = (".codex", "sessions")
    skipped = 0
    try:
        sessions_fd = open_dir_chain(base, allow_parts)
    except RefusedPath:
        return 1, "Couldn’t read Codex sessions on this computer."  # words: draft
    if sessions_fd is None:
        return 0, None
    try:
        with at.scandir(sessions_fd) as years:
            for year in years:
                if len(items) >= _MAX_FILES_PER_SOURCE or not _YEAR_RE.fullmatch(year.name):
                    continue
                try:
                    year_fd = open_sub_dir(sessions_fd, year.name)
                except RefusedPath:
                    skipped += 1
                    continue
                if year_fd is None:
                    continue
                try:
                    with at.scandir(year_fd) as months:
                        for month in months:
                            if len(items) >= _MAX_FILES_PER_SOURCE or not _MONTH_RE.fullmatch(month.name):
                                continue
                            try:
                                month_fd = open_sub_dir(year_fd, month.name)
                            except RefusedPath:
                                skipped += 1
                                continue
                            if month_fd is None:
                                continue
                            try:
                                with at.scandir(month_fd) as days:
                                    for day in days:
                                        if len(items) >= _MAX_FILES_PER_SOURCE or not _DAY_RE.fullmatch(day.name):
                                            continue
                                        try:
                                            day_fd = open_sub_dir(month_fd, day.name)
                                        except RefusedPath:
                                            skipped += 1
                                            continue
                                        if day_fd is None:
                                            continue
                                        try:
                                            with at.scandir(day_fd) as files:
                                                for file_entry in files:
                                                    if len(items) >= _MAX_FILES_PER_SOURCE:
                                                        break
                                                    if not _CODEX_ROLLOUT_RE.fullmatch(file_entry.name):
                                                        continue
                                                    rel = (*allow_parts, year.name, month.name, day.name, file_entry.name)
                                                    try:
                                                        record = _read_if_changed("codex", base, allow_parts, rel, skip)
                                                    except (RefusedPath, OSError):
                                                        skipped += 1
                                                        continue
                                                    if record is not None:
                                                        items.append(record)
                                        finally:
                                            os.close(day_fd)
                            finally:
                                os.close(month_fd)
                finally:
                    os.close(year_fd)
    finally:
        os.close(sessions_fd)
    return skipped, None


def _scan_codex_archived(
    base: Path,
    skip: Mapping[str, tuple[int, int]] | None,
    items: list[ConversationRecord],
) -> tuple[int, str | None]:
    allow_parts = (".codex", "archived_sessions")
    skipped = 0
    try:
        archived_fd = open_dir_chain(base, allow_parts)
    except RefusedPath:
        return 1, "Couldn’t read Codex sessions on this computer."  # words: draft
    if archived_fd is None:
        return 0, None
    try:
        with at.scandir(archived_fd) as files:
            for file_entry in files:
                if len(items) >= _MAX_FILES_PER_SOURCE:
                    break
                if not _CODEX_ROLLOUT_RE.fullmatch(file_entry.name):
                    continue
                rel = (*allow_parts, file_entry.name)
                try:
                    record = _read_if_changed("codex", base, allow_parts, rel, skip)
                except (RefusedPath, OSError):
                    skipped += 1
                    continue
                if record is not None:
                    items.append(record)
    finally:
        os.close(archived_fd)
    return skipped, None


def read_codex_conversations(
    home: Path | None = None,
    *,
    skip: Mapping[str, tuple[int, int]] | None = None,
) -> SourceScan:
    """Read allowlisted Codex rollout JSONL files from sessions and archived_sessions."""
    base = Path.home() if home is None else home
    items: list[ConversationRecord] = []
    skipped_active, err_active = _scan_codex_date_tree(base, skip, items)
    skipped_archived, err_archived = _scan_codex_archived(base, skip, items)
    items.sort(key=lambda item: item.updated_at, reverse=True)
    return SourceScan(
        "codex",
        tuple(items),
        error=err_active or err_archived,
        skipped=skipped_active + skipped_archived,
    )


def read_pi_conversations(
    home: Path | None = None,
    *,
    skip: Mapping[str, tuple[int, int]] | None = None,
) -> SourceScan:
    """Read allowlisted `~/.pi/agent/sessions/<encoded-cwd>/*.jsonl` files."""
    base = Path.home() if home is None else home
    allow_parts = (".pi", "agent", "sessions")
    items: list[ConversationRecord] = []
    skipped = 0
    try:
        sessions_fd = open_dir_chain(base, allow_parts)
    except RefusedPath:
        return SourceScan("pi", (), error="Couldn’t read Pi sessions on this computer.", skipped=1)  # words: draft
    if sessions_fd is None:
        return SourceScan("pi", ())
    try:
        with at.scandir(sessions_fd) as cwd_entries:
            for entry in cwd_entries:
                if len(items) >= _MAX_FILES_PER_SOURCE:
                    break
                if not _is_candidate_dir_name(entry.name, _PI_FORBIDDEN_NAMES):
                    continue
                try:
                    cwd_fd = open_sub_dir(sessions_fd, entry.name)
                except RefusedPath:
                    skipped += 1
                    continue
                if cwd_fd is None:
                    continue
                try:
                    with at.scandir(cwd_fd) as file_entries:
                        for file_entry in file_entries:
                            if len(items) >= _MAX_FILES_PER_SOURCE:
                                break
                            if not _is_allowed_pi_filename(file_entry.name):
                                continue
                            rel = (*allow_parts, entry.name, file_entry.name)
                            try:
                                record = _read_if_changed("pi", base, allow_parts, rel, skip)
                            except (RefusedPath, OSError):
                                skipped += 1
                                continue
                            if record is not None:
                                items.append(record)
                finally:
                    os.close(cwd_fd)
    finally:
        os.close(sessions_fd)
    items.sort(key=lambda item: item.updated_at, reverse=True)
    return SourceScan("pi", tuple(items), skipped=skipped)
