"""Document agent tools (`read_document`, `write_document`), guards, and `/changes` doc diffs."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import os
import posixpath
import re
import secrets
import stat
import tempfile
import time
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import platform, tools_web, words
from ..config import get_config_path, is_config_file
from ..files import disk
from ..files.hiding import looks_secret
from ..files.spots import Refused
from ..platform.names import here
from . import create, diff, extract
from ..platform import at

if TYPE_CHECKING:
    from ..agent import AgentRunner
    from ..models import SessionSummary
    from ..tools import FileMutationPlan, ToolPreview

READ_DOCUMENT_TOOL_NAME = "read_document"
WRITE_DOCUMENT_TOOL_NAME = "write_document"
DOC_TOOL_NAMES: tuple[str, ...] = (READ_DOCUMENT_TOOL_NAME, WRITE_DOCUMENT_TOOL_NAME)
DOC_READ_ONLY_TOOLS = frozenset({READ_DOCUMENT_TOOL_NAME})
DOC_APPROVAL_REQUIRED_TOOLS = frozenset({WRITE_DOCUMENT_TOOL_NAME})
DOC_INT_PARAM_NAMES = frozenset({"page_start", "page_end", "row_start", "row_end"})
DOC_JSON_PARAM_NAMES = frozenset({"spec"})
MAX_DOC_OUTPUT_CHARS = 16_384
_MAX_DOC_SNAPSHOT_BYTES = 256 * 1024 * 1024
_MAX_DOC_DIFF_FILES = 10
_MAX_DOC_DIFF_TOTAL_SECONDS = 15.0
_COPY_CHUNK_BYTES = 64 * 1024

_DOC_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": READ_DOCUMENT_TOOL_NAME,
        "description": (
            "Read a bounded slice of a PDF, Word, Excel, PowerPoint, OpenDocument, or CSV/TSV file "
            "inside the workspace (max 3 pages, 5 slides, or 200 rows per call). Returns untrusted "
            "external content wrapped in <external_content>."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path to the document inside the workspace.",
                },
                "page_start": {
                    "type": "integer",
                    "description": "1-based starting page or slide number (default 1).",
                    "default": 1,
                },
                "page_end": {
                    "type": "integer",
                    "description": "1-based ending page or slide number inclusive (default 1).",
                    "default": 1,
                },
                "sheet": {
                    "type": "string",
                    "description": "Optional sheet name for spreadsheets.",
                },
                "row_start": {
                    "type": "integer",
                    "description": "1-based starting row number for tables (default 1).",
                    "default": 1,
                },
                "row_end": {
                    "type": "integer",
                    "description": "1-based ending row number inclusive for tables (default 50).",
                    "default": 50,
                },
                "ocr": {
                    "type": "boolean",
                    "description": "Run local OCR on scanned PDF pages (default false).",
                    "default": False,
                },
            },
            "required": ["path"],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": WRITE_DOCUMENT_TOOL_NAME,
        "description": (
            "Create a new .docx, .xlsx, or .pptx file inside the workspace from a validated JSON spec. "
            "Blocked in ask/plan modes; requires approval in agent mode."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path to the document inside the workspace.",
                },
                "kind": {
                    "type": "string",
                    "enum": ["docx", "xlsx", "pptx"],
                    "description": "Output document format.",
                },
                "spec": {
                    "type": "object",
                    "description": (
                        "Document structure object (blocks for docx, sheets for xlsx, slides for pptx)."
                    ),
                },
            },
            "required": ["path", "kind", "spec"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
)

DOC_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": spec["name"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        },
    }
    for spec in _DOC_SPECS
]


def bridge_read_document_definition() -> dict[str, Any]:
    """MCP tool definition for `read_document` proxied through PermissionBridge."""
    spec = _DOC_SPECS[0]
    return {
        "name": spec["name"],
        "description": spec["description"],
        "inputSchema": spec["parameters"],
        "annotations": spec["annotations"],
    }


def _is_git_component(name: str) -> bool:
    plain = "".join(
        ch for ch in unicodedata.normalize("NFKC", name) if unicodedata.category(ch) != "Cf"
    )
    return plain.casefold() == ".git"


def _has_git_component(path: str) -> bool:
    return any(_is_git_component(part) for part in Path(path.replace("\\", "/")).parts)


def _has_secret_path(path: str) -> bool:
    normalized = path.replace("\\", "/").strip()
    if looks_secret(normalized):
        return True
    parts = [part for part in normalized.split("/") if part and part != "."]
    return any(looks_secret("/".join(parts[: idx + 1])) for idx in range(len(parts)))


def _parse_int_arg(arguments: Mapping[str, Any], key: str, default: int) -> int:
    raw = arguments.get(key, default)
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise ValueError(f"read_document '{key}' must be an integer")
    if isinstance(raw, int):
        return max(1, raw)
    if isinstance(raw, str):
        text = raw.strip()
        if re.fullmatch(r"[+-]?[0-9]+", text):
            return max(1, int(text))
    raise ValueError(f"read_document '{key}' must be an integer")


def validate_doc_tool_arguments(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate arguments for `read_document` and `write_document`."""
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object")

    if tool_name == READ_DOCUMENT_TOOL_NAME:
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("read_document requires a non-empty string 'path'")
        raw_sheet = arguments.get("sheet")
        if raw_sheet is None:
            sheet: str | None = None
        elif isinstance(raw_sheet, str):
            sheet = raw_sheet.strip() or None
        else:
            raise ValueError("read_document 'sheet' must be a string")
        raw_ocr = arguments.get("ocr", False)
        if not isinstance(raw_ocr, bool):
            raise ValueError("read_document 'ocr' must be a boolean")
        return {
            "path": path,
            "page_start": _parse_int_arg(arguments, "page_start", 1),
            "page_end": _parse_int_arg(arguments, "page_end", 1),
            "sheet": sheet,
            "row_start": _parse_int_arg(arguments, "row_start", 1),
            "row_end": _parse_int_arg(arguments, "row_end", 50),
            "ocr": raw_ocr,
        }

    if tool_name == WRITE_DOCUMENT_TOOL_NAME:
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("write_document requires a non-empty string 'path'")
        raw_kind = arguments.get("kind")
        if not isinstance(raw_kind, str) or not raw_kind.strip():
            raise ValueError("write_document requires a string 'kind'")
        kind = raw_kind.strip().lower().lstrip(".")
        if kind not in create.SUPPORTED_KINDS:
            raise ValueError("write_document 'kind' must be 'docx', 'xlsx', or 'pptx'")
        if "spec" not in arguments:
            raise ValueError("write_document requires a 'spec' object")
        parsed_spec = create._parse_spec(arguments["spec"])
        return {
            "path": path,
            "kind": kind,
            "spec": dict(parsed_spec),
        }

    raise ValueError(f"Unknown document tool: {tool_name}")


def document_taint_source(raw_path: str, workspace_path: str | None = None) -> str:
    """Normalize a workspace document path into the `file:<path>` taint label."""
    cleaned = raw_path.replace("\\", "/").strip()
    if workspace_path and os.path.isabs(cleaned):
        try:
            root = Path(workspace_path).expanduser().resolve()
            rel = Path(cleaned).resolve().relative_to(root).as_posix()
            return f"file:{rel}"
        except (OSError, ValueError):
            pass
    normalized = posixpath.normpath(cleaned)
    if normalized.startswith("./"):
        normalized = normalized[2:]
    return f"file:{normalized or cleaned or 'document'}"


def _open_dir_nofollow(part: str, parent_fd: int, target_path: str) -> int:
    """Open one child directory without following symlinks, handling macOS `ENOTDIR`."""
    from ..tools import WorkspaceSecurityError

    dir_flags = os.O_RDONLY | at.O_DIRECTORY
    nofollow = at.O_NOFOLLOW
    try:
        return at.open(part, dir_flags | nofollow, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise WorkspaceSecurityError(
                f"Symlink component rejected for '{target_path}'"
            ) from exc
        if exc.errno == errno.ENOTDIR:
            # macOS returns ENOTDIR instead of ELOOP for O_DIRECTORY | O_NOFOLLOW on a symlink.
            try:
                is_link = stat.S_ISLNK(at.lstat(part, dir_fd=parent_fd).st_mode)
            except OSError:
                is_link = False
            if is_link:
                raise WorkspaceSecurityError(
                    f"Symlink component rejected for '{target_path}'"
                ) from exc
        raise


def _sha256_fd(fd: int, *, max_bytes: int = _MAX_DOC_SNAPSHOT_BYTES) -> str:
    hasher = hashlib.sha256()
    total = 0
    os.lseek(fd, 0, os.SEEK_SET)
    while chunk := os.read(fd, _COPY_CHUNK_BYTES):
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("Document is too large.")
        hasher.update(chunk)
    return hasher.hexdigest()


def _relative_parts_under_root(
    workspace_path: str | Path,
    root: Path,
    target_path: str,
) -> tuple[str, ...] | None:
    """Return un-resolved path parts beneath `root`, preserving symlinks and `..`."""
    raw_input = Path(target_path)
    if not raw_input.is_absolute():
        return raw_input.parts
    if raw_input.is_relative_to(root):
        return raw_input.relative_to(root).parts
    raw_ws = Path(workspace_path).expanduser()
    if raw_input.is_relative_to(raw_ws):
        return raw_input.relative_to(raw_ws).parts

    suffix: list[str] = []
    cur = raw_input
    while cur != cur.parent:
        if cur.name not in ("", ".", "..") and not cur.is_symlink():
            try:
                if cur.resolve() == root:
                    return tuple(reversed(suffix))
            except OSError:
                return None
        suffix.append(cur.name)
        cur = cur.parent
    return None


def _open_doc_readonly(
    workspace_path: str | Path,
    target_path: str,
) -> tuple[int, Path, str]:
    """Open a regular workspace file with `O_NOFOLLOW` on every component without pre-resolving."""
    from ..tools import WorkspaceSecurityError

    root = Path(workspace_path).expanduser().resolve()
    if "\x00" in target_path:
        raise WorkspaceSecurityError(f"Invalid path: {target_path!r}")
    rel_parts = _relative_parts_under_root(workspace_path, root, target_path)
    if rel_parts is None:
        raise WorkspaceSecurityError(f"Path '{target_path}' escapes workspace '{root}'")

    clean_parts = [part for part in rel_parts if part not in ("", ".")]
    if not clean_parts or target_path.endswith("/"):
        raise IsADirectoryError(f"Not a file: {target_path}")

    dir_flags = os.O_RDONLY | at.O_DIRECTORY
    nofollow = at.O_NOFOLLOW
    fd_stack = [at.open(str(root), dir_flags)]
    name_stack: list[str] = []
    file_fd = -1
    try:
        for part in clean_parts[:-1]:
            if part == "..":
                if len(fd_stack) <= 1:
                    raise WorkspaceSecurityError(
                        f"Path '{target_path}' escapes workspace '{root}'"
                    )
                os.close(fd_stack.pop())
                name_stack.pop()
                continue
            next_fd = _open_dir_nofollow(part, fd_stack[-1], target_path)
            fd_stack.append(next_fd)
            name_stack.append(part)

        leaf = clean_parts[-1]
        if leaf == "..":
            if len(fd_stack) <= 1:
                raise WorkspaceSecurityError(
                    f"Path '{target_path}' escapes workspace '{root}'"
                )
            raise IsADirectoryError(f"Not a file: {target_path}")
        try:
            # O_NONBLOCK prevents a named pipe from stalling the call.
            file_fd = at.open(
                leaf, os.O_RDONLY | at.O_NONBLOCK | nofollow, dir_fd=fd_stack[-1]
            )
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise WorkspaceSecurityError(
                    f"Symlink file rejected for '{target_path}'"
                ) from exc
            if exc.errno == errno.ENOENT:
                raise FileNotFoundError(f"File not found: {target_path}") from exc
            if exc.errno == errno.EISDIR:
                raise IsADirectoryError(f"Not a file: {target_path}") from exc
            raise
    finally:
        for dir_fd in reversed(fd_stack):
            os.close(dir_fd)

    try:
        st = os.fstat(file_fd)
        if is_config_file(file_fd):
            raise WorkspaceSecurityError(here("This file contains your Mac’s pairing key."))
        if stat.S_ISDIR(st.st_mode):
            raise IsADirectoryError(f"Not a file: {target_path}")
        if not stat.S_ISREG(st.st_mode):
            raise WorkspaceSecurityError(f"Not a regular file: {target_path}")
    except BaseException:
        os.close(file_fd)
        raise

    return file_fd, root, "/".join([*name_stack, leaf])


def _inspect_write_target(
    workspace_path: str | Path,
    path: str,
    kind: str,
) -> tuple[Path, str, bool, str | None]:
    """Validate un-resolved write components with `O_NOFOLLOW` and hash any existing target."""
    from ..tools import WorkspaceSecurityError, _holding_keys

    norm_kind = kind.strip().lower().lstrip(".")
    if norm_kind not in create.SUPPORTED_KINDS:
        raise ValueError(f"Unsupported document kind: {kind!r}. Expected docx, xlsx, or pptx.")
    root = Path(workspace_path).expanduser().resolve()
    if "\x00" in path:
        raise WorkspaceSecurityError(f"Invalid path: {path!r}")
    if _has_git_component(path):
        raise WorkspaceSecurityError(words.FILE_IN_GIT)
    if _holding_keys(path) or _has_secret_path(path):
        raise WorkspaceSecurityError(words.FILE_NOT_ALLOWED)
    rel_parts = _relative_parts_under_root(workspace_path, root, path)
    if rel_parts is None:
        raise WorkspaceSecurityError(f"Path '{path}' escapes workspace '{root}'")
    clean_parts = [part for part in rel_parts if part not in ("", ".")]
    if not clean_parts or path.endswith("/"):
        raise IsADirectoryError(f"Cannot overwrite directory: {path}")

    dir_flags = os.O_RDONLY | at.O_DIRECTORY
    nofollow = at.O_NOFOLLOW
    fd_stack = [at.open(str(root), dir_flags)]
    name_stack: list[str] = []
    missing_parts: list[str] = []
    exists = False
    expected_sha256: str | None = None
    try:
        for part in clean_parts[:-1]:
            if missing_parts:
                if part == "..":
                    raise WorkspaceSecurityError(f"Invalid path component in '{path}'")
                missing_parts.append(part)
                continue
            if part == "..":
                if len(fd_stack) <= 1:
                    raise WorkspaceSecurityError(f"Path '{path}' escapes workspace '{root}'")
                os.close(fd_stack.pop())
                name_stack.pop()
                continue
            try:
                next_fd = _open_dir_nofollow(part, fd_stack[-1], path)
            except FileNotFoundError:
                missing_parts.append(part)
                continue
            fd_stack.append(next_fd)
            name_stack.append(part)

        leaf = clean_parts[-1]
        if leaf == "..":
            if len(fd_stack) <= 1:
                raise WorkspaceSecurityError(f"Path '{path}' escapes workspace '{root}'")
            raise IsADirectoryError(f"Cannot overwrite directory: {path}")

        rel = "/".join([*name_stack, *missing_parts, leaf])
        if _has_git_component(rel):
            raise WorkspaceSecurityError(words.FILE_IN_GIT)
        if (root / rel) == get_config_path().resolve():
            raise WorkspaceSecurityError(here("This file contains your Mac’s pairing key."))
        if _holding_keys(rel) or _has_secret_path(rel):
            raise WorkspaceSecurityError(words.FILE_NOT_ALLOWED)
        if Path(leaf).suffix.lower() != f".{norm_kind}":
            raise ValueError(f"File extension must be .{norm_kind} for kind {norm_kind!r}.")

        if not missing_parts:
            file_fd = -1
            try:
                file_fd = at.open(
                    leaf, os.O_RDONLY | at.O_NONBLOCK | nofollow, dir_fd=fd_stack[-1]
                )
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise WorkspaceSecurityError(f"Refusing to overwrite symlink: {path}") from exc
                if exc.errno == errno.EISDIR:
                    raise IsADirectoryError(f"Cannot overwrite directory: {path}") from exc
                if exc.errno != errno.ENOENT:
                    raise
            if file_fd >= 0:
                try:
                    st = os.fstat(file_fd)
                    if is_config_file(file_fd):
                        raise WorkspaceSecurityError(here("This file contains your Mac’s pairing key."))
                    if stat.S_ISDIR(st.st_mode):
                        raise IsADirectoryError(f"Cannot overwrite directory: {path}")
                    if not stat.S_ISREG(st.st_mode):
                        raise WorkspaceSecurityError(f"Not a regular file: {path}")
                    expected_sha256 = _sha256_fd(file_fd)
                    exists = True
                finally:
                    os.close(file_fd)
    finally:
        for dir_fd in reversed(fd_stack):
            os.close(dir_fd)

    return root, rel, exists, expected_sha256


def _copy_fd_to_private_file(fd: int, dest_path: Path) -> None:
    """Stream an already-verified descriptor into a private `0600` temp file."""
    st = os.fstat(fd)
    if st.st_size > _MAX_DOC_SNAPSHOT_BYTES:
        raise ValueError("Document is too large to read.")
    out_fd = at.open(
        dest_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | at.O_NOFOLLOW,
        0o600,
    )
    total = 0
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        with os.fdopen(out_fd, "wb", closefd=True) as fh:
            out_fd = -1
            while chunk := os.read(fd, _COPY_CHUNK_BYTES):
                total += len(chunk)
                if total > _MAX_DOC_SNAPSHOT_BYTES:
                    raise ValueError("Document is too large to read.")
                fh.write(chunk)
    finally:
        if out_fd >= 0:
            os.close(out_fd)


def read_document(
    workspace_path: str | Path,
    path: str,
    page_start: int = 1,
    page_end: int = 1,
    sheet: str | None = None,
    row_start: int = 1,
    row_end: int = 50,
    ocr: bool = False,
    *,
    helper: Path | None = None,
) -> str:
    """Read a bounded slice of a workspace document wrapped in `<external_content>`."""
    from ..tools import WorkspaceSecurityError, _holding_keys

    if _has_git_component(path):
        raise WorkspaceSecurityError(words.FILE_IN_GIT)
    if _holding_keys(path) or _has_secret_path(path):
        raise WorkspaceSecurityError(words.FILE_NOT_ALLOWED)
    fd, _root, rel = _open_doc_readonly(workspace_path, path)
    try:
        if _has_git_component(rel):
            raise WorkspaceSecurityError(words.FILE_IN_GIT)
        if _holding_keys(rel) or _has_secret_path(rel):
            raise WorkspaceSecurityError(words.FILE_NOT_ALLOWED)
        fmt = extract.document_format(rel)
        if fmt is None:
            raise ValueError(words.DOC_UNSUPPORTED)
        snap_name = os.path.basename(rel)
        if not snap_name or snap_name in (".", "..") or "/" in snap_name or "\\" in snap_name:
            snap_name = f"document.{fmt}"
        # Extract from a private copy of the verified fd so path swaps cannot redirect reads.
        with tempfile.TemporaryDirectory(prefix="hg-docread-") as tmp_dir:
            snap_path = Path(tmp_dir) / snap_name
            _copy_fd_to_private_file(fd, snap_path)
            os.close(fd)
            fd = -1
            try:
                sliced = extract.extract_document(
                    snap_path,
                    page_start=page_start,
                    page_end=page_end,
                    sheet=sheet,
                    row_start=row_start,
                    row_end=row_end,
                    ocr=ocr,
                    max_chars=MAX_DOC_OUTPUT_CHARS,
                    helper=helper,
                )
            except Refused as exc:
                if exc.status == 403:
                    raise WorkspaceSecurityError(exc.detail) from exc
                raise ValueError(exc.detail) from exc
    finally:
        if fd >= 0:
            os.close(fd)
    return tools_web.wrap_external_content(
        sliced.text,
        document_taint_source(rel),
        limit=MAX_DOC_OUTPUT_CHARS,
    )


def preview_write_document(
    workspace_path: str | Path,
    path: str,
    kind: str,
    spec: Mapping[str, Any] | str,
) -> ToolPreview:
    """Validate path guards and document spec, returning an outline preview and mutation plan."""
    from ..tools import FileMutationPlan, ToolPreview, starts_programs

    root, rel, exists, expected_sha256 = _inspect_write_target(workspace_path, path, kind)
    norm_kind = kind.strip().lower().lstrip(".")
    with tempfile.TemporaryDirectory(prefix="hg-docwrite-") as tmp_dir:
        result = create.create_document(Path(tmp_dir) / f"doc.{norm_kind}", norm_kind, spec)
        proposed_bytes = result.path.read_bytes()
    at_stake = bool(
        result.at_stake
        or starts_programs(rel, str(root))
        or starts_programs(path, str(root))
    )
    action = "Overwrite" if exists else "Create"
    summary = f"{action} {rel}: {result.summary}"
    plan = FileMutationPlan(
        workspace_root=str(root),
        rel_path=rel,
        expected_existed=exists,
        expected_sha256=expected_sha256,
        proposed_bytes=proposed_bytes,
        summary=summary,
        diff_preview=result.summary,
        operation="write_document",
    )
    return ToolPreview(
        summary=summary,
        diff_preview=result.summary,
        mutation_plan=plan,
        at_stake=at_stake,
    )


def _may_write(name: str, parent_fd: int) -> bool:
    if platform.IS_WINDOWS:
        return os.access(os.path.join(at.path_of(parent_fd), "" if name == "." else name), os.W_OK)
    return os.access(name, os.W_OK, dir_fd=parent_fd, follow_symlinks=False)


def _open_write_parent_fd(root: Path, rel_path: str, *, create_missing: bool) -> tuple[int, str]:
    from ..tools import FilePreimageMismatchError, WorkspaceSecurityError

    parts = [part for part in Path(rel_path).parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise WorkspaceSecurityError(f"Invalid write path: {rel_path}")
    dir_flags = os.O_RDONLY | at.O_DIRECTORY
    cur_fd = at.open(str(root), dir_flags)
    try:
        for part in parts[:-1]:
            try:
                next_fd = _open_dir_nofollow(part, cur_fd, rel_path)
            except FileNotFoundError as exc:
                if not create_missing:
                    raise FilePreimageMismatchError(
                        f"File '{rel_path}' was removed after preview; aborting write."
                    ) from exc
                try:
                    at.mkdir(part, dir_fd=cur_fd)
                except FileExistsError:
                    pass
                next_fd = _open_dir_nofollow(part, cur_fd, rel_path)
            os.close(cur_fd)
            cur_fd = next_fd
    except BaseException:
        os.close(cur_fd)
        raise
    return cur_fd, parts[-1]


def commit_write_document(
    plan: FileMutationPlan,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> str:
    """Commit a previewed document under the workspace lock using `dir_fd` `O_NOFOLLOW`."""
    from ..tools import (
        FilePreimageMismatchError,
        WorkspaceSecurityError,
        _get_workspace_commit_lock,
        _holding_keys,
    )

    def go_on() -> None:
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("File mutation cancelled before commit.")

    root = Path(plan.workspace_root).expanduser().resolve()
    if _has_git_component(plan.rel_path):
        raise WorkspaceSecurityError(words.FILE_IN_GIT)
    if _holding_keys(plan.rel_path) or _has_secret_path(plan.rel_path):
        raise WorkspaceSecurityError(words.FILE_NOT_ALLOWED)
    if (root / plan.rel_path) == get_config_path().resolve():
        raise WorkspaceSecurityError(here("This file contains your Mac’s pairing key."))

    nofollow = at.O_NOFOLLOW
    changed = FilePreimageMismatchError(
        f"File '{plan.rel_path}' changed on disk since preview; aborting write."
    )
    with _get_workspace_commit_lock(str(root)):
        go_on()
        parent_fd, leaf = _open_write_parent_fd(
            root, plan.rel_path, create_missing=not plan.expected_existed
        )
        tmp_name = f".hg-doc-{secrets.token_hex(8)}.tmp"
        try:
            if plan.expected_existed:
                try:
                    old_fd = at.open(leaf, os.O_RDONLY | at.O_NONBLOCK | nofollow, dir_fd=parent_fd)
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        raise WorkspaceSecurityError(
                            f"Refusing to overwrite symlink: {plan.rel_path}"
                        ) from exc
                    if exc.errno == errno.ENOENT:
                        raise FilePreimageMismatchError(
                            f"File '{plan.rel_path}' was removed after preview; aborting write."
                        ) from exc
                    if exc.errno == errno.EISDIR:
                        raise IsADirectoryError(
                            f"Cannot overwrite directory: {plan.rel_path}"
                        ) from exc
                    raise
                try:
                    old_st = os.fstat(old_fd)
                    if is_config_file(old_fd):
                        raise WorkspaceSecurityError(here("This file contains your Mac’s pairing key."))
                    if stat.S_ISDIR(old_st.st_mode):
                        raise IsADirectoryError(f"Cannot overwrite directory: {plan.rel_path}")
                    if not stat.S_ISREG(old_st.st_mode):
                        raise WorkspaceSecurityError(f"Not a regular file: {plan.rel_path}")
                    if _sha256_fd(old_fd) != plan.expected_sha256:
                        raise changed
                    locked = getattr(old_st, "st_flags", 0) & disk._LOCKED
                    writable = not locked and all(_may_write(name, parent_fd) for name in (leaf, "."))
                    if not writable:
                        raise PermissionError(f"File '{plan.rel_path}' is read-only.")
                    expected_stamp = disk.stamp(old_st)
                finally:
                    os.close(old_fd)

                go_on()
                new_fd = at.open(
                    tmp_name, os.O_RDWR | os.O_CREAT | os.O_EXCL | nofollow, 0o600, dir_fd=parent_fd
                )
                try:
                    disk._fill(new_fd, plan.proposed_bytes)
                    platform.fchmod(new_fd, stat.S_IMODE(old_st.st_mode))
                    made_stamp = disk.stamp(os.fstat(new_fd))
                finally:
                    os.close(new_fd)
                try:
                    disk._swap_in(parent_fd, tmp_name, parent_fd, leaf, made_stamp, expected_stamp)
                except disk.Changed as exc:
                    raise changed from exc
            else:
                try:
                    at.lstat(leaf, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
                else:
                    raise FilePreimageMismatchError(
                        f"File '{plan.rel_path}' was created on disk since preview; aborting write."
                    )
                go_on()
                new_fd = at.open(
                    tmp_name, os.O_RDWR | os.O_CREAT | os.O_EXCL | nofollow, 0o666, dir_fd=parent_fd
                )
                try:
                    disk._fill(new_fd, plan.proposed_bytes)
                finally:
                    os.close(new_fd)
                try:
                    disk._rename(parent_fd, tmp_name, parent_fd, leaf, disk._ONLY_NEW)
                except FileExistsError as exc:
                    raise FilePreimageMismatchError(
                        f"File '{plan.rel_path}' was created on disk since preview; aborting write."
                    ) from exc
                except OSError as exc:
                    if exc.errno not in (errno.ENOTSUP, errno.EINVAL):
                        raise
                    try:
                        os.link(tmp_name, leaf, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                    except FileExistsError as exists_exc:
                        raise FilePreimageMismatchError(
                            f"File '{plan.rel_path}' was created on disk since preview; aborting write."
                        ) from exists_exc
        finally:
            try:
                at.unlink(tmp_name, dir_fd=parent_fd)
            except OSError:
                pass
            os.close(parent_fd)

    action = "Updated" if plan.expected_existed else "Created"
    return f"{action} {plan.rel_path} ({len(plan.proposed_bytes)} bytes)\n{plan.diff_preview}"


def write_document(
    workspace_path: str | Path,
    path: str,
    kind: str,
    spec: Mapping[str, Any] | str,
) -> str:
    """Validate guards and write a new `.docx`, `.xlsx`, or `.pptx` atomically."""
    preview = preview_write_document(workspace_path, path, kind, spec)
    assert preview.mutation_plan is not None
    return commit_write_document(preview.mutation_plan)


async def _git_blob_bytes(
    ws_root: Path,
    revision: str,
    rel_path: str,
    *,
    max_bytes: int = diff._MAX_DIFF_BYTES,
    timeout: float = 15.0,
) -> bytes | None:
    """Read raw blob bytes from Git up to `max_bytes`; returns `None` only when absent."""
    from .. import git_run

    proc = await git_run.start(["git", "cat-file", "blob", f"{revision}:./{rel_path}"], ws_root)
    assert proc.stdout is not None and proc.stderr is not None

    async def _drain_stderr() -> bytes:
        buf = bytearray()
        while chunk := await proc.stderr.read(4096):
            room = 8192 - len(buf)
            if room > 0:
                buf.extend(chunk[:room])
        return bytes(buf)

    async def _drain_stdout() -> bytes:
        chunks: list[bytes] = []
        total = 0
        while chunk := await proc.stdout.read(_COPY_CHUNK_BYTES):
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("Document revision exceeds diff size limit.")
            chunks.append(chunk)
        return b"".join(chunks)

    try:
        raw_bytes, stderr_bytes, _ = await asyncio.wait_for(
            asyncio.gather(_drain_stdout(), _drain_stderr(), proc.wait()),
            timeout=max(0.1, timeout),
        )
    except BaseException:
        await git_run.end(proc)
        raise
    if proc.returncode != 0:
        err_text = stderr_bytes.decode("utf-8", errors="replace").strip().lower()
        if "does not exist in" in err_text or "exists on disk, but not in" in err_text:
            return None
        raise OSError(f"git cat-file failed: {err_text or f'exit {proc.returncode}'}")
    return raw_bytes


def _parse_porcelain_renames(raw_bytes: bytes, ws_prefix: str) -> dict[str, str]:
    """Map workspace-relative destination paths to previous paths for Git renames."""
    renames: dict[str, str] = {}
    tokens = raw_bytes.split(b"\x00")
    idx = 0
    while idx < len(tokens):
        token = tokens[idx]
        idx += 1
        if not token:
            continue
        text = token.decode("utf-8", errors="replace")
        if len(text) < 4:
            continue
        xy = text[:2]
        dest_path = text[3:]
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            old_path = (
                tokens[idx].decode("utf-8", errors="replace")
                if idx < len(tokens)
                else ""
            )
            idx += 1
            if "R" not in xy or not old_path:
                continue
            if ws_prefix:
                if not dest_path.startswith(ws_prefix) or not old_path.startswith(ws_prefix):
                    continue
                dest_rel = dest_path[len(ws_prefix) :]
                old_rel = old_path[len(ws_prefix) :]
            else:
                dest_rel, old_rel = dest_path, old_path
            if dest_rel and old_rel:
                renames[dest_rel] = old_rel
    return renames


async def _git_rename_map(ws_root: Path, *, timeout: float) -> dict[str, str]:
    from .. import git_run

    prefix_out = await git_run.ask(ws_root, "rev-parse", "--show-prefix", limit=timeout)
    ws_prefix = (prefix_out or "").strip()
    if ws_prefix and not ws_prefix.endswith("/"):
        ws_prefix += "/"
    proc = await git_run.start(["git", "status", "--porcelain=v1", "-z", "-uall", "--", "."], ws_root)
    assert proc.stdout is not None and proc.stderr is not None
    try:
        stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=max(0.1, timeout))
    except BaseException:
        await git_run.end(proc)
        raise
    if proc.returncode != 0:
        return {}
    return _parse_porcelain_renames(stdout_b, ws_prefix)


def _read_current_doc_bytes(
    ws_root: Path,
    rel_path: str,
    *,
    max_bytes: int = diff._MAX_DIFF_BYTES,
) -> bytes:
    """Read current workspace document bytes through an `O_NOFOLLOW` descriptor."""
    fd, _, _ = _open_doc_readonly(ws_root, rel_path)
    try:
        st = os.fstat(fd)
        if st.st_size > max_bytes:
            raise ValueError("Document exceeds diff size limit.")
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            raw = fh.read(max_bytes + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > max_bytes:
        raise ValueError("Document exceeds diff size limit.")
    return raw


async def _doc_scrubber(
    session: SessionSummary,
    agent: AgentRunner,
) -> Any:
    from ..work_agreed import _fresh_values, _merge_net_values

    candidates = (session.workspace_path, session.copy_of)
    folders = tuple(
        dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder))
    )
    if folders and not agent.nets.knows(session.id):
        await agent.nets.begin(session.id, *folders)
    merged = await _fresh_values(folders)
    _merge_net_values(merged, agent.nets, session.id)
    return lambda text: str(agent.nets.out_of(session.id, merged.out_of(text)))


async def attach_doc_diffs(
    session: SessionSummary,
    changes: dict[str, Any],
    *,
    agent: AgentRunner,
    helper: Path | None = None,
) -> dict[str, Any]:
    """Attach bounded, scrubbed `doc_diff` sentences to diffable document entries."""
    if not changes.get("is_git_repo"):
        return changes
    files = changes.get("files") or []
    candidates = [
        item
        for item in files
        if isinstance(item, dict)
        and isinstance(item.get("path"), str)
        and diff.is_diffable_document(item["path"])
        and not _has_git_component(item["path"])
        and not looks_secret(item["path"])
        and not _has_secret_path(item["path"])
    ]
    if not candidates:
        return changes

    from .. import git_run
    from ..tools import WorkspaceSecurityError

    ws_root = Path(session.workspace_path)
    try:
        scrub = await _doc_scrubber(session, agent)
    except Exception:
        for item in candidates:
            item["doc_diff"] = [words.DOC_DIFF_UNCOMPARABLE]
            item["doc_diff_more"] = 0
        return changes

    deadline = time.monotonic() + _MAX_DOC_DIFF_TOTAL_SECONDS
    has_head = (await git_run.ask(ws_root, "rev-parse", "--verify", "HEAD")) is not None
    renames: dict[str, str] = {}
    if has_head and any(item.get("status") == "R" for item in candidates):
        try:
            renames = await _git_rename_map(ws_root, timeout=max(0.1, deadline - time.monotonic()))
        except Exception:
            renames = {}
    for idx, item in enumerate(candidates):
        if idx >= _MAX_DOC_DIFF_FILES or time.monotonic() >= deadline:
            item["doc_diff"] = [words.DOC_DIFF_UNCOMPARABLE]
            item["doc_diff_more"] = 0
            continue
        rel_path = item["path"]
        status = item.get("status", "M")
        remaining = max(0.1, deadline - time.monotonic())
        try:
            if has_head and status == "R":
                old_rel = renames.get(rel_path)
                if (
                    not old_rel
                    or _has_git_component(old_rel)
                    or looks_secret(old_rel)
                    or _has_secret_path(old_rel)
                ):
                    raise ValueError("Rename source unavailable for diff.")
                old_bytes = await _git_blob_bytes(ws_root, "HEAD", old_rel, timeout=remaining)
                if old_bytes is None:
                    raise ValueError("Rename source missing from HEAD.")
            elif has_head and status != "?":
                old_bytes = await _git_blob_bytes(ws_root, "HEAD", rel_path, timeout=remaining)
            else:
                old_bytes = None
            new_bytes = (
                None
                if status == "D"
                else await asyncio.to_thread(_read_current_doc_bytes, ws_root, rel_path)
            )
        except (OSError, ValueError, asyncio.TimeoutError, WorkspaceSecurityError, IsADirectoryError):
            item["doc_diff"] = [words.DOC_DIFF_UNCOMPARABLE]
            item["doc_diff_more"] = 0
            continue
        result = await asyncio.to_thread(
            diff.diff_document_bytes,
            old_bytes,
            new_bytes,
            path=rel_path,
            scrub=scrub,
            helper=helper,
        )
        if result.lines or result.more_count:
            item["doc_diff"] = result.lines
            item["doc_diff_more"] = result.more_count
    return changes
