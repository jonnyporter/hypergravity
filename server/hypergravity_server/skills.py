"""Read-only discovery, frontmatter parsing, safety scanning, and search for SKILL.md skills."""

from __future__ import annotations

import codecs
import errno
import hashlib
import os
import re
import stat
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .config import is_config_file
from .files.hiding import looks_secret
from .files.spots import _is_git
from .files.text import _UNSEEN, unseen
from .platform import at
from .platform.names import here
from .tools import MAX_OUTPUT_CHARS, _SETS_THINGS_IN_MOTION, truncate_output

MAX_SKILL_BODY_BYTES = 64 * 1024
MAX_SKILL_READ_BYTES = 256 * 1024
MAX_SKILL_SCAN_BYTES = 256 * 1024
MAX_SKILL_OUTPUT_CHARS = MAX_OUTPUT_CHARS
_MAX_SKILLS_PER_ROOT = 500
_MAX_WALK_ENTRIES = 500
_MAX_WALK_DEPTH = 4
_MAX_SCRIPTS_LISTED = 100
_MAX_FILES_LISTED = 200
_MAX_ALLOWED_TOOLS = 64
_MAX_NAME_CHARS = 120
_MAX_DESC_CHARS = 240
_MAX_QUERY_MATCHES = 100

CUES = ("commands", "network", "outside_files")
_SKIP_ENTRIES = frozenset({".git", "__pycache__", "node_modules", ".venv", "venv", ".DS_Store"})
_KNOWN_AGENT_DIRS: tuple[tuple[str, str, str], ...] = (
    (".claude", "claude", "Claude Code"),
    (".codex", "codex", "Codex"),
    (".agents", "agents", "Agents"),
)
_NON_AGENT_DIRS = frozenset({".git", ".mcp.json", ".hypergravity", ".githooks", ".husky"})


def _agent_skill_dirs() -> tuple[tuple[str, str, str], ...]:
    known = {entry[0] for entry in _KNOWN_AGENT_DIRS}
    extra = sorted(_SETS_THINGS_IN_MOTION - known - _NON_AGENT_DIRS)
    entries = [entry for entry in _KNOWN_AGENT_DIRS if entry[0] in _SETS_THINGS_IN_MOTION]
    # The remaining agent dot-folder in _SETS_THINGS_IN_MOTION belongs to Antigravity.
    entries.extend((dot_dir, "antigravity", "Antigravity") for dot_dir in extra)
    return tuple(entries)


AGENT_SKILL_DIRS: tuple[tuple[str, str, str], ...] = _agent_skill_dirs()

_DIR_FLAGS = os.O_RDONLY | at.O_DIRECTORY
_NOFOLLOW = at.O_NOFOLLOW
_FILLERS = frozenset("\u115f\u1160\u3164\uffa0")
_FM_DELIM_RE = re.compile(r"^(?:---|\.\.\.)[ \t]*$")
_FM_OPEN_RE = re.compile(r"^---[ \t]*$")
_FM_KEY_RE = re.compile(r"^([A-Za-z0-9_-]+)[ \t]*:(?:[ \t]+(.*)|[ \t]*)$")
_FM_BLOCK_RE = re.compile(r"^[>|](?:[+-]?[1-9]?|[1-9]?[+-]?)$")
_SHEBANG_RE = re.compile(r"(?m)^#![^\n]*")

_COMMANDS_RE = re.compile(
    r"(?im)"
    r"(?:^#![^\n]*\b(?:(?:ba|z|da)?sh|fish)\b"
    r"|```[ \t]*(?:ba|z)?sh\b|```[ \t]*shell\b"
    r"|\b(?:subprocess|os\.system|os\.popen|child_process|execFile|execSync|spawnSync|NSTask)\b"
    r"|\b(?:bash|zsh|sh)\s+-c\b"
    r"|\b(?:chmod|chown|sudo|pkill|killall|rm\s+-rf)\b|\beval\s*\("
    r"|\b(?:run_command|Bash)\s*\()"
)
_NETWORK_RE = re.compile(
    r"(?i)"
    r"(?:https?://|wss?://"
    r"|\b(?:curl|wget|urllib|httpx|aiohttp|URLSession|WebFetch|WebSearch|web_fetch|web_search|netcat)\b"
    r"|\b(?:import|from)\s+requests\b"
    r"|\b(?:requests\.(?:get|post|put|patch|delete|request|Session)|fetch\s*\(|socket\.(?:socket|create_connection))"
    r"|\b(?:ssh|scp|rsync|nc)\s+\S)"
)
_OUTSIDE_FILES_RE = re.compile(
    r"(?m)"
    r"(?:\.\./"
    r"|~/"
    r"|\$\{?HOME\}?\b"
    r"|\b(?:Path\.home|os\.path\.expanduser)\s*\("
    r"|/(?:etc|var|usr|opt|Library|Users|root|private)/"
    r"|\.(?:ssh|aws|gnupg|netrc|npmrc|pypirc|git-credentials|hypergravity|env)\b"
    r"|\b(?:Keychain|id_rsa|id_ed25519)\b)"
)
_ALLOWED_COMMANDS_RE = re.compile(r"(?i)^(?:bash|shell|sh|zsh|run_command|terminal)(?:\(|$|\s)")
_ALLOWED_NETWORK_RE = re.compile(r"(?i)^(?:webfetch|websearch|web_fetch|web_search|http|curl)(?:\(|$|\s)")


class SkillSecurityError(ValueError):
    """Raised when a skill path escapes its folder, uses a symlink, or names a protected file."""


class SkillFolder(BaseModel):
    path: str
    name: str
    kind: Literal["project", "agent", "own", "added"]
    skill_count: int = 0


class SkillSummary(BaseModel):
    id: str
    name: str
    description: str = ""
    source: str
    path: str
    enabled: bool = True
    is_hidden: bool = False
    # ID of the winning skill when another skill shares the same name.
    shadowed_by: str | None = None
    scope: Literal["project", "global"] = "global"
    projects: list[str] = Field(default_factory=list)
    script_count: int = 0
    cues: list[str] = Field(default_factory=list)
    has_unseen: bool = False


class SkillDetail(SkillSummary):
    allowed_tools: list[str] = Field(default_factory=list)
    scripts: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    file_count: int = 0
    total_bytes: int = 0
    body: str = ""
    body_truncated: bool = False


class SkillScanResult(BaseModel):
    skills: list[SkillSummary] = Field(default_factory=list)
    skill_folders: list[SkillFolder] = Field(default_factory=list)


@dataclass(frozen=True)
class _SkillRoot:
    path: str
    name: str
    source: str
    kind: Literal["project", "agent", "own", "added"]
    scope: Literal["project", "global"]
    projects: tuple[str, ...] = ()
    keep_if_missing: bool = False


@dataclass
class _InspectedSkill:
    raw_text: str
    search_text: str
    body_truncated: bool
    meta: dict[str, Any]
    scripts: list[str]
    script_count: int
    files: list[str]
    file_count: int
    total_bytes: int
    cues: list[str]
    has_unseen: bool


def skill_id_for(real_path: str) -> str:
    return f"sk_{hashlib.sha256(real_path.encode('utf-8')).hexdigest()[:12]}"


def has_unseen_chars(text: str) -> bool:
    """Return True if text contains invisible, bidi, tag, or stray control characters."""
    # CRLF is ordinary line formatting on some platforms; bare CR remains flagged.
    return bool(unseen(text.replace("\r\n", "\n")))


def _strip_unseen(text: str) -> str:
    while (stripped := _UNSEEN.sub("", text)) != text:
        text = stripped
    return text


def _sanitize_inline(text: str, max_len: int) -> str:
    cleaned: list[str] = []
    for ch in text:
        if ch in "\r\n\t":
            cleaned.append(" ")
            continue
        if ch in "<>" or ch in _FILLERS:
            continue
        if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp", "Co", "Cn"):
            continue
        cleaned.append(ch)
    collapsed = " ".join(_strip_unseen("".join(cleaned)).split())
    if len(collapsed) <= max_len:
        return collapsed
    cut = collapsed[: max_len - 1]
    space = cut.rfind(" ")
    trimmed = _strip_unseen((cut[:space] if space > max_len // 2 else cut).rstrip(" ,;:."))
    return trimmed + "…"


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("''", "'")
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        inner = value[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                out.append({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
                i += 2
            else:
                out.append(ch)
                i += 1
        return "".join(out)
    return value


def _strip_comment(value: str) -> str:
    quote: str | None = None
    i = 0
    while i < len(value):
        ch = value[i]
        if quote:
            if ch == "\\" and quote == '"' and i + 1 < len(value):
                i += 2
                continue
            if ch == quote:
                if quote == "'" and i + 1 < len(value) and value[i + 1] == "'":
                    i += 2
                    continue
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (i == 0 or value[i - 1] in (" ", "\t")):
            return value[:i].rstrip()
        i += 1
    return value.rstrip()


def _split_respecting_groups(text: str, *, on_commas: bool) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                i += 1
                buf.append(text[i])
            elif ch == quote:
                if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                    i += 1
                    buf.append(text[i])
                else:
                    quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")" and depth > 0:
            depth -= 1
            buf.append(ch)
        elif depth == 0 and ((on_commas and ch == ",") or (not on_commas and ch.isspace())):
            item = _unquote("".join(buf))
            if item:
                parts.append(item)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = _unquote("".join(buf))
    if tail:
        parts.append(tail)
    return parts


def _has_top_level_comma(text: str) -> bool:
    quote: str | None = None
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                i += 2
                continue
            if ch == quote:
                if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                    i += 2
                    continue
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif ch == "," and depth == 0:
            return True
        i += 1
    return False


def _parse_allowed_tools(raw: str) -> list[str]:
    cleaned = _strip_comment(raw).strip()
    if not cleaned:
        return []
    if cleaned.startswith("[") and cleaned.endswith("]"):
        inner = cleaned[1:-1].strip()
        return _split_respecting_groups(inner, on_commas=True) if inner else []
    if _has_top_level_comma(cleaned):
        return _split_respecting_groups(cleaned, on_commas=True)
    return _split_respecting_groups(cleaned, on_commas=False)


def _dedent_block(lines: list[str]) -> list[str]:
    while lines and not lines[-1].strip():
        lines.pop()
    indents = [len(line) - len(line.lstrip(" \t")) for line in lines if line.strip()]
    trim = min(indents) if indents else 0
    return [line[trim:] if line.strip() else "" for line in lines]


def _fold_block(lines: list[str], *, literal: bool) -> str:
    dedented = _dedent_block(lines)
    if literal:
        return "\n".join(dedented).strip()
    paragraphs: list[str] = []
    current: list[str] = []
    for line in dedented:
        if not line.strip():
            if current:
                paragraphs.append(" ".join(current))
                current = []
        else:
            current.append(line.strip())
    if current:
        paragraphs.append(" ".join(current))
    return "\n".join(paragraphs).strip()


def _has_closing_quote(value: str, quote: str) -> bool:
    i = 1
    while i < len(value):
        ch = value[i]
        if quote == '"' and ch == "\\":
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < len(value) and value[i + 1] == "'":
                i += 2
                continue
            return True
        i += 1
    return False


def _fold_quoted(raw_val: str, cont: list[str]) -> str:
    trimmed = list(cont)
    while trimmed and not trimmed[-1].strip():
        trimmed.pop()
    paragraphs: list[str] = []
    current: list[str] = []
    for line in (raw_val.rstrip(), *trimmed):
        stripped = line.strip()
        if not stripped:
            if current:
                paragraphs.append(" ".join(current))
                current = []
        else:
            current.append(stripped)
    if current:
        paragraphs.append(" ".join(current))
    return "\n".join(paragraphs)


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse minimal YAML frontmatter (name, description, allowed-tools) using stdlib only."""
    empty: dict[str, Any] = {"name": None, "description": None, "allowed_tools": []}
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or not _FM_OPEN_RE.match(lines[0].removeprefix("\ufeff")):
        return empty, text

    end_idx = next((i for i in range(1, len(lines)) if _FM_DELIM_RE.match(lines[i])), -1)
    if end_idx < 0:
        return empty, text

    header = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    meta: dict[str, Any] = {"name": None, "description": None, "allowed_tools": []}
    i = 0
    while i < len(header):
        line = header[i]
        i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = _FM_KEY_RE.match(line)
        if match is None:
            continue
        key, raw_val = match.group(1), (match.group(2) or "").strip()
        cont: list[str] = []
        is_open_flow = (
            key == "allowed-tools" and raw_val.startswith("[") and "]" not in _strip_comment(raw_val)
        )
        if is_open_flow:
            while i < len(header):
                nxt = header[i]
                cont.append(nxt)
                i += 1
                if "]" in _strip_comment(nxt):
                    break
        elif key == "allowed-tools" and not raw_val:
            while i < len(header) and (
                not header[i].strip()
                or header[i][0] in (" ", "\t")
                or header[i] == "-"
                or header[i].startswith("- ")
            ):
                cont.append(header[i])
                i += 1
        else:
            while i < len(header) and (not header[i].strip() or header[i][0] in (" ", "\t")):
                cont.append(header[i])
                i += 1

        if key == "name":
            val = _unquote(_strip_comment(raw_val))
            meta["name"] = val or None
        elif key == "description":
            indicator = _strip_comment(raw_val).strip()
            if _FM_BLOCK_RE.match(indicator):
                meta["description"] = _fold_block(cont, literal=indicator.startswith("|")) or None
            elif raw_val.startswith(("'", '"')) and not _has_closing_quote(raw_val, raw_val[0]) and cont:
                joined = _fold_quoted(raw_val, cont)
                meta["description"] = _unquote(_strip_comment(joined)) or None
            else:
                val = _unquote(_strip_comment(raw_val))
                if not raw_val.startswith(("'", '"')) and cont:
                    extra = " ".join(c.strip() for c in cont if c.strip() and not c.lstrip().startswith("#"))
                    val = f"{val} {extra}".strip() if extra else val
                meta["description"] = val or None
        elif key == "allowed-tools":
            if is_open_flow:
                combined = " ".join(
                    part for part in (_strip_comment(raw_val), *(_strip_comment(c) for c in cont)) if part
                )
                items = _parse_allowed_tools(combined)
            else:
                items = _parse_allowed_tools(raw_val)
                if not items and cont:
                    for entry in cont:
                        stripped = entry.strip()
                        if stripped.startswith("- "):
                            item = _unquote(_strip_comment(stripped[2:]))
                            if item:
                                items.append(item)
                        elif stripped and stripped != "-" and not stripped.startswith("#"):
                            items.extend(_parse_allowed_tools(stripped))
            meta["allowed_tools"] = items[:_MAX_ALLOWED_TOOLS]

    return meta, body


def scan_cues(text: str, *, allowed_tools: Sequence[str] = ()) -> list[str]:
    """Detect static capability cues in skill text and declared allowed tools."""
    found: set[str] = set()
    if any(_ALLOWED_COMMANDS_RE.match(t.strip()) for t in allowed_tools) or _COMMANDS_RE.search(text):
        found.add("commands")
    if any(_ALLOWED_NETWORK_RE.match(t.strip()) for t in allowed_tools) or _NETWORK_RE.search(text):
        found.add("network")
    if _OUTSIDE_FILES_RE.search(_SHEBANG_RE.sub("", text)):
        found.add("outside_files")
    return [cue for cue in CUES if cue in found]


def _normalize_rel_path(rel_path: str) -> list[str]:
    if not rel_path or "\0" in rel_path:
        raise SkillSecurityError(f"Invalid path inside skill: {rel_path!r}")
    if os.sep == "\\":
        rel_path = rel_path.replace("\\", "/")
        if ":" in rel_path:
            raise SkillSecurityError(f"Absolute path rejected inside skill: {rel_path!r}")
    if rel_path.startswith("/"):
        raise SkillSecurityError(f"Absolute path rejected inside skill: {rel_path!r}")
    parts: list[str] = []
    for part in rel_path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise SkillSecurityError(f"Path traversal rejected inside skill: {rel_path!r}")
        if _is_git(part):
            raise SkillSecurityError(f"Git path rejected inside skill: {rel_path!r}")
        parts.append(part)
    if not parts:
        raise IsADirectoryError("Not a file inside skill.")
    return parts


def _is_symlink_path(name: str, *, dir_fd: int | None = None) -> bool:
    try:
        return stat.S_ISLNK(at.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode)
    except OSError:
        return False


def _open_dir_nofollow(real_dir: str) -> int:
    try:
        return at.open(real_dir, _DIR_FLAGS | _NOFOLLOW)
    except OSError as exc:
        if exc.errno == errno.ELOOP or (exc.errno == errno.ENOTDIR and _is_symlink_path(real_dir)):
            raise SkillSecurityError(f"Symlink skill folder rejected: {real_dir}") from exc
        raise


def _open_file_from_dir_fd(root_fd: int, parts: list[str], rel_display: str) -> int:
    if looks_secret(rel_display):
        raise SkillSecurityError(f"Secret file rejected inside skill: {rel_display}")
    cur_fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            try:
                next_fd = at.open(part, _DIR_FLAGS | _NOFOLLOW, dir_fd=cur_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP or (
                    exc.errno == errno.ENOTDIR and _is_symlink_path(part, dir_fd=cur_fd)
                ):
                    raise SkillSecurityError(f"Symlink component rejected: {rel_display}") from exc
                raise
            os.close(cur_fd)
            cur_fd = next_fd
        try:
            file_fd = at.open(parts[-1], os.O_RDONLY | at.O_NONBLOCK | _NOFOLLOW, dir_fd=cur_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise SkillSecurityError(f"Symlink rejected: {rel_display}") from exc
            if exc.errno == errno.ENOENT:
                raise FileNotFoundError(f"File not found in skill: {rel_display}") from exc
            if exc.errno == errno.EISDIR:
                raise IsADirectoryError(f"Not a file in skill: {rel_display}") from exc
            raise
    finally:
        os.close(cur_fd)

    try:
        st = os.fstat(file_fd)
        if is_config_file(file_fd):
            raise SkillSecurityError(here("This file contains your Mac’s pairing key."))
        if stat.S_ISDIR(st.st_mode):
            raise IsADirectoryError(f"Not a file in skill: {rel_display}")
        if not stat.S_ISREG(st.st_mode):
            raise SkillSecurityError(f"Not a regular file in skill: {rel_display}")
    except Exception:
        os.close(file_fd)
        raise
    return file_fd


def _read_fd_bounded(fd: int, max_bytes: int, *, truncate: bool) -> tuple[bytes, bool]:
    try:
        st = os.fstat(fd)
        if not truncate and st.st_size > max_bytes:
            raise ValueError(f"File exceeds {max_bytes} bytes limit.")
        with os.fdopen(fd, "rb", closefd=True) as stream:
            fd = -1
            raw = stream.read(max_bytes + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if not truncate and len(raw) > max_bytes:
        raise ValueError(f"File exceeds {max_bytes} bytes limit.")
    return raw, len(raw) > max_bytes


def _decode_prefix(raw: bytes, max_bytes: int) -> tuple[str, bool]:
    if len(raw) <= max_bytes:
        return raw.decode("utf-8", errors="replace"), False
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    return decoder.decode(raw[:max_bytes], final=False), True


def _read_skill_bytes(
    real_dir: str, rel_path: str, *, max_bytes: int, truncate: bool = False
) -> tuple[bytes, str, bool]:
    parts = _normalize_rel_path(rel_path)
    rel_display = "/".join(parts)
    root_fd = _open_dir_nofollow(real_dir)
    try:
        file_fd = _open_file_from_dir_fd(root_fd, parts, rel_display)
    finally:
        os.close(root_fd)
    raw, overflowed = _read_fd_bounded(file_fd, max_bytes, truncate=truncate)
    return raw, rel_display, overflowed


def read_skill_file(
    skill: SkillSummary, rel_path: str, *, max_bytes: int = MAX_SKILL_READ_BYTES
) -> str:
    """Read a regular UTF-8 text file inside a skill folder using O_NOFOLLOW traversal."""
    raw, rel_display, _ = _read_skill_bytes(skill.path, rel_path, max_bytes=max_bytes)
    if b"\x00" in raw[:8192]:
        raise ValueError(f"File appears to be binary: {rel_display}")
    return raw.decode("utf-8", errors="replace")


def _inspect_skill_dir(real_dir: str) -> _InspectedSkill | None:
    try:
        root_fd = _open_dir_nofollow(real_dir)
    except OSError:
        return None
    try:
        try:
            skill_fd = _open_file_from_dir_fd(root_fd, ["SKILL.md"], "SKILL.md")
            skill_raw, _ = _read_fd_bounded(skill_fd, MAX_SKILL_SCAN_BYTES, truncate=True)
        except (OSError, ValueError):
            return None
        if b"\x00" in skill_raw[:8192]:
            return None

        raw_text, body_truncated = _decode_prefix(skill_raw, MAX_SKILL_BODY_BYTES)
        scan_text, _ = _decode_prefix(skill_raw, MAX_SKILL_SCAN_BYTES)
        meta, _ = parse_frontmatter(raw_text)
        scripts: list[str] = []
        files: list[str] = []
        script_count = 0
        file_count = 0
        total_bytes = 0
        # Keep scripts/ isolated so large reference folders cannot starve script discovery or scanning.
        seen_entries = {"scripts": 0, "other": 0}
        scan_budget = {"scripts": MAX_SKILL_SCAN_BYTES, "other": MAX_SKILL_SCAN_BYTES}
        found_unseen = has_unseen_chars(scan_text) or has_unseen_chars(os.path.basename(real_dir))
        cues = set(scan_cues(scan_text, allowed_tools=meta["allowed_tools"]))

        def _walk(cur_fd: int, prefix: str, depth: int) -> None:
            nonlocal script_count, file_count, total_bytes, found_unseen
            try:
                names = at.listdir(cur_fd)
            except OSError:
                return
            names.sort(key=lambda n: (0 if depth == 0 and n == "scripts" else 1, n))
            for name in names:
                in_scripts = prefix == "scripts" or prefix.startswith("scripts/") or (depth == 0 and name == "scripts")
                bucket = "scripts" if in_scripts else "other"
                if name in _SKIP_ENTRIES or _is_git(name) or seen_entries[bucket] >= _MAX_WALK_ENTRIES:
                    continue
                seen_entries[bucket] += 1
                rel = f"{prefix}/{name}" if prefix else name
                if not found_unseen and has_unseen_chars(name):
                    found_unseen = True
                try:
                    st = at.stat(name, dir_fd=cur_fd, follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    continue
                if stat.S_ISDIR(st.st_mode):
                    if depth < _MAX_WALK_DEPTH:
                        try:
                            sub_fd = at.open(name, _DIR_FLAGS | _NOFOLLOW, dir_fd=cur_fd)
                        except OSError:
                            continue
                        try:
                            _walk(sub_fd, rel, depth + 1)
                        finally:
                            os.close(sub_fd)
                elif stat.S_ISREG(st.st_mode):
                    file_count += 1
                    total_bytes += st.st_size
                    if len(files) < _MAX_FILES_LISTED or rel == "SKILL.md":
                        files.append(rel)
                    if rel.startswith("scripts/"):
                        script_count += 1
                        if len(scripts) < _MAX_SCRIPTS_LISTED:
                            scripts.append(rel)
                    if rel == "SKILL.md" or looks_secret(rel) or scan_budget[bucket] <= 0:
                        continue
                    try:
                        chunk_fd = at.open(name, os.O_RDONLY | at.O_NONBLOCK | _NOFOLLOW, dir_fd=cur_fd)
                    except OSError:
                        continue
                    try:
                        chunk_st = os.fstat(chunk_fd)
                        if is_config_file(chunk_fd) or not stat.S_ISREG(chunk_st.st_mode):
                            os.close(chunk_fd)
                            chunk_fd = -1
                            continue
                        limit = min(MAX_SKILL_BODY_BYTES, scan_budget[bucket])
                        with os.fdopen(chunk_fd, "rb", closefd=True) as stream:
                            chunk_fd = -1
                            chunk = stream.read(limit)
                    except OSError:
                        if chunk_fd >= 0:
                            os.close(chunk_fd)
                        continue
                    if b"\x00" in chunk[:8192]:
                        continue
                    scan_budget[bucket] -= len(chunk)
                    text = chunk.decode("utf-8", errors="replace")
                    if not found_unseen and has_unseen_chars(text):
                        found_unseen = True
                    cues.update(scan_cues(text))

        _walk(root_fd, "", 0)
        scripts.sort()
        files.sort()
        return _InspectedSkill(
            raw_text=raw_text,
            search_text=scan_text,
            body_truncated=body_truncated,
            meta=meta,
            scripts=scripts,
            script_count=script_count,
            files=files,
            file_count=file_count,
            total_bytes=total_bytes,
            cues=[cue for cue in CUES if cue in cues],
            has_unseen=found_unseen,
        )
    finally:
        os.close(root_fd)


def _candidate_roots(
    project: str | Path | None, home: Path, extra_folders: Sequence[str | Path]
) -> list[_SkillRoot]:
    roots: list[_SkillRoot] = []
    if project is not None and str(project).strip():
        proj_path = Path(project).expanduser()
        if proj_path.is_dir():
            proj_real = os.path.realpath(str(proj_path))
            proj_name = Path(proj_real).name or proj_real
            for dot_dir, _, label in AGENT_SKILL_DIRS:
                roots.append(
                    _SkillRoot(
                        path=os.path.join(proj_real, dot_dir, "skills"),
                        name=f"{proj_name} ({label})",
                        source="project",
                        kind="project",
                        scope="project",
                        projects=(proj_real,),
                    )
                )

    roots.append(
        _SkillRoot(
            path=str(home / ".hypergravity" / "skills"),
            name="Hypergravity",
            source="hypergravity",
            kind="own",
            scope="global",
        )
    )
    for dot_dir, source, label in AGENT_SKILL_DIRS:
        roots.append(
            _SkillRoot(
                path=str(home / dot_dir / "skills"),
                name=label,
                source=source,
                kind="agent",
                scope="global",
            )
        )
    for folder in extra_folders:
        if not str(folder).strip():
            continue
        expanded = Path(folder).expanduser()
        roots.append(
            _SkillRoot(
                path=str(expanded),
                name=expanded.name or str(expanded),
                source="added",
                kind="added",
                scope="global",
                keep_if_missing=True,
            )
        )
    return roots


def _apply_override(summary: SkillSummary, override: Mapping[str, Any] | None) -> SkillSummary:
    if not override:
        return summary
    updates: dict[str, Any] = {}
    if isinstance(override.get("enabled"), bool):
        updates["enabled"] = override["enabled"]
    if isinstance(override.get("is_hidden"), bool):
        updates["is_hidden"] = override["is_hidden"]
    if override.get("scope") in ("project", "global"):
        updates["scope"] = override["scope"]
    if isinstance(override.get("projects"), list) and all(isinstance(p, str) for p in override["projects"]):
        updates["projects"] = [os.path.realpath(str(Path(p).expanduser())) for p in override["projects"]]
    return summary.model_copy(update=updates) if updates else summary


def discover_skills(
    *,
    project: str | Path | None = None,
    home: str | Path | None = None,
    extra_folders: Sequence[str | Path] = (),
    overrides: Mapping[str, Mapping[str, Any]] | None = None,
) -> SkillScanResult:
    """Scan all skill roots read-only, deduplicate by realpath, and mark shadowed names."""
    home_path = Path(home).expanduser() if home is not None else Path.home()
    roots = _candidate_roots(project, home_path, extra_folders)
    seen_roots: set[str] = set()
    seen_real_skills: set[str] = set()
    folders: list[SkillFolder] = []
    collected: list[tuple[int, SkillSummary]] = []
    scan_index = 0

    for root in roots:
        is_dir = os.path.isdir(root.path)
        if not is_dir and not root.keep_if_missing:
            continue
        real_root = os.path.realpath(root.path) if is_dir else str(Path(root.path))
        if real_root in seen_roots:
            continue
        seen_roots.add(real_root)
        count = 0
        if is_dir:
            try:
                entries = sorted(os.listdir(real_root))
            except OSError:
                entries = []
            for entry in entries:
                if count >= _MAX_SKILLS_PER_ROOT or entry.startswith("."):
                    continue
                real_skill = os.path.realpath(os.path.join(real_root, entry))
                if real_skill in seen_real_skills or not os.path.isdir(real_skill):
                    continue
                inspected = _inspect_skill_dir(real_skill)
                if inspected is None:
                    continue
                seen_real_skills.add(real_skill)
                sid = skill_id_for(real_skill)
                raw_name = inspected.meta["name"] or os.path.basename(real_skill)
                name = (
                    _sanitize_inline(raw_name, _MAX_NAME_CHARS)
                    or _sanitize_inline(os.path.basename(real_skill), _MAX_NAME_CHARS)
                    or sid
                )
                desc = _sanitize_inline(inspected.meta["description"] or "", _MAX_DESC_CHARS)
                summary = SkillSummary(
                    id=sid,
                    name=name,
                    description=desc,
                    source=root.source,
                    path=real_skill,
                    shadowed_by=None,
                    scope=root.scope,
                    projects=list(root.projects),
                    script_count=inspected.script_count,
                    cues=inspected.cues,
                    has_unseen=inspected.has_unseen,
                )
                if overrides:
                    summary = _apply_override(summary, overrides.get(sid))
                collected.append((scan_index, summary))
                scan_index += 1
                count += 1
        folders.append(SkillFolder(path=real_root, name=root.name, kind=root.kind, skill_count=count))

    # Apply shadowing after scope overrides so a promoted skill beats a global one.
    collected.sort(key=lambda item: (0 if item[1].scope == "project" else 1, item[0]))
    winners: dict[str, str] = {}
    skills: list[SkillSummary] = []
    for _, summary in collected:
        name_key = summary.name.casefold()
        shadowed_by = winners.get(name_key)
        if shadowed_by is None:
            winners[name_key] = summary.id
        else:
            summary = summary.model_copy(update={"shadowed_by": shadowed_by})
        skills.append(summary)

    skills.sort(
        key=lambda s: (
            0 if s.scope == "project" else 1,
            s.name.casefold(),
            s.shadowed_by is not None,
            s.source,
            s.path,
        )
    )
    return SkillScanResult(skills=skills, skill_folders=folders)


def get_skill_detail(skill: SkillSummary) -> SkillDetail:
    """Read a skill folder's SKILL.md preview (64 KB cap), scripts, files, cues, and unseen flag."""
    inspected = _inspect_skill_dir(skill.path)
    if inspected is None:
        raise FileNotFoundError(f"Skill not found or unreadable: {skill.name}")
    allowed = [_sanitize_inline(t, _MAX_NAME_CHARS) for t in inspected.meta["allowed_tools"]]
    return SkillDetail(
        **skill.model_copy(
            update={
                "script_count": inspected.script_count,
                "cues": inspected.cues,
                "has_unseen": inspected.has_unseen,
            }
        ).model_dump(),
        allowed_tools=[t for t in allowed if t],
        scripts=inspected.scripts,
        files=inspected.files,
        file_count=inspected.file_count,
        total_bytes=inspected.total_bytes,
        body=inspected.raw_text,
        body_truncated=inspected.body_truncated,
    )


def _match_rank(query_cf: str, terms: list[str], skill: SkillSummary, extra_cf: str = "") -> int | None:
    name_cf = skill.name.casefold()
    desc_cf = skill.description.casefold()
    meta_cf = " ".join((skill.source, skill.scope, *skill.cues)).casefold()
    if all(term in f"{name_cf} {desc_cf} {meta_cf}" for term in terms):
        if query_cf == name_cf:
            return 0
        if name_cf.startswith(query_cf):
            return 1
        if query_cf in name_cf:
            return 2
        if all(term in name_cf for term in terms):
            return 3
        if query_cf in desc_cf:
            return 4
        return 5
    if extra_cf and all(term in f"{name_cf} {desc_cf} {meta_cf} {extra_cf}" for term in terms):
        return 6
    return None


def search_skills(
    skills: Sequence[SkillSummary],
    query: str,
    *,
    include_shadowed: bool = False,
    include_hidden: bool = False,
    include_disabled: bool = False,
    read_content: bool = False,
    limit: int = 20,
) -> list[SkillSummary]:
    """Filter and rank skills by query terms, project before global then name."""
    pool = [
        s
        for s in skills
        if (include_disabled or s.enabled)
        and (include_hidden or not s.is_hidden)
        and (include_shadowed or s.shadowed_by is None)
    ]
    query_cf = query.strip().casefold()
    terms = query_cf.split()
    if not terms:
        pool.sort(
            key=lambda s: (0 if s.scope == "project" else 1, s.name.casefold(), s.shadowed_by is not None, s.source)
        )
        return pool[: max(0, limit)]

    scored: list[tuple[tuple[int, int, str, bool, str, str], SkillSummary]] = []
    for skill in pool:
        rank = _match_rank(query_cf, terms, skill)
        if rank is None and read_content:
            inspected = _inspect_skill_dir(skill.path)
            if inspected is not None:
                extra = " ".join((*inspected.scripts, inspected.search_text)).casefold()
                rank = _match_rank(query_cf, terms, skill, extra)
        if rank is not None:
            key = (rank, 0 if skill.scope == "project" else 1, skill.name.casefold(), skill.shadowed_by is not None, skill.source, skill.path)
            scored.append((key, skill))

    scored.sort(key=lambda item: item[0])
    return [skill for _, skill in scored[: max(0, limit)]]


def _format_skill_line(skill: SkillSummary) -> str:
    details = [skill.source]
    if skill.script_count:
        details.append(f"{skill.script_count} {'script' if skill.script_count == 1 else 'scripts'}")
    if skill.cues:
        details.append(f"cues: {', '.join(skill.cues)}")
    if skill.has_unseen:
        details.append("contains invisible characters")
    desc = f": {skill.description}" if skill.description else ""
    return f"- {skill.name} ({', '.join(details)}){desc}"


def _resolve_skill(skills: Sequence[SkillSummary], name: str) -> SkillSummary:
    wanted = name.strip().casefold()
    if not wanted:
        raise ValueError("Skill name must not be empty.")
    candidates = [s for s in skills if s.name.casefold() == wanted]
    if not candidates:
        raise FileNotFoundError(f"Skill not found: {name}")
    winner = next((s for s in candidates if s.shadowed_by is None), candidates[0])
    if not winner.enabled:
        raise PermissionError(f"Skill is disabled: {winner.name}")
    return winner


def _search_inside_skill(skill: SkillSummary, query: str, max_chars: int) -> str:
    needle = query.strip().casefold()
    if not needle:
        raise ValueError("Search query must not be empty.")
    inspected = _inspect_skill_dir(skill.path)
    if inspected is None:
        raise FileNotFoundError(f"Skill not found or unreadable: {skill.name}")
    matches: list[str] = []
    truncated = False
    for rel in inspected.files:
        if truncated:
            break
        if looks_secret(rel):
            continue
        try:
            content = read_skill_file(skill, rel, max_bytes=MAX_SKILL_READ_BYTES)
        except (OSError, ValueError):
            continue
        for lineno, line in enumerate(content.splitlines(), start=1):
            if needle in line.casefold():
                matches.append(f"{rel}:{lineno}:{line}")
                if len(matches) >= _MAX_QUERY_MATCHES:
                    matches.append("... (match limit reached)")
                    truncated = True
                    break
    if not matches:
        return f"No matches for {query!r} in skill {skill.name}."
    output = "\n".join(matches)
    if skill.has_unseen or any(has_unseen_chars(line) for line in matches):
        output = "Warning: this file or skill contains invisible characters.\n\n" + output
    return truncate_output(output, limit=max_chars)


def use_skill(
    skills: Sequence[SkillSummary],
    *,
    name: str | None = None,
    path: str | None = None,
    query: str | None = None,
    max_chars: int = MAX_SKILL_OUTPUT_CHARS,
) -> str:
    """Search skills, inspect SKILL.md, or read a file inside a skill using O_NOFOLLOW."""
    clean_name = (name or "").strip()
    clean_path = (path or "").strip()
    clean_query = (query or "").strip()

    if not clean_name:
        found = search_skills(skills, clean_query, read_content=bool(clean_query))
        if not found:
            return f"No skills matched {clean_query!r}." if clean_query else "No skills available."
        return truncate_output("\n".join(_format_skill_line(s) for s in found), limit=max_chars)

    skill = _resolve_skill(skills, clean_name)
    if clean_path and clean_path != ".":
        content = read_skill_file(skill, clean_path, max_bytes=MAX_SKILL_READ_BYTES)
        parts = _normalize_rel_path(clean_path)
        header = [f"Skill: {skill.name}", f"File: {'/'.join(parts)}"]
        if skill.has_unseen or has_unseen_chars(content):
            header.append("Warning: this file or skill contains invisible characters.")
        return truncate_output("\n".join(header) + "\n\n" + content, limit=max_chars)

    if clean_query:
        return _search_inside_skill(skill, clean_query, max_chars)

    detail = get_skill_detail(skill)
    header = [f"Skill: {detail.name}", f"Source: {detail.source}"]
    if detail.allowed_tools:
        header.append(f"Allowed tools: {', '.join(detail.allowed_tools)}")
    if detail.cues:
        header.append(f"Cues: {', '.join(detail.cues)}")
    if detail.has_unseen:
        header.append("Warning: this skill contains invisible characters.")
    if detail.scripts:
        header.append(f"Scripts: {', '.join(detail.scripts)}")
    other_files = [f for f in detail.files if f != "SKILL.md" and f not in detail.scripts]
    if other_files:
        header.append(f"Files: {', '.join(other_files)}")
    if detail.body_truncated:
        header.append("Note: SKILL.md preview truncated at 64 KB.")
    return truncate_output("\n".join(header) + "\n\n" + detail.body, limit=max_chars)
