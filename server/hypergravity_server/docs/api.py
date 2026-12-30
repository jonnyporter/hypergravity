"""Routes for raw ranged file streams, paged tables, archive previews, and MCP App HTML."""

from __future__ import annotations

import asyncio
import errno
import json
import mimetypes
import os
import re
import threading
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Annotated, Any
from urllib.parse import quote, urlsplit

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .. import platform, words
from ..agent import _ToolCallBlocked, _visible_to_project
from ..channel import ReadInterrupted
from ..files.api import place_for
from ..files.hiding import looks_secret
from ..files.pages import (
    Place,
    list_archive_fh,
    open_safe_file,
    read_archive_entry_fh,
    read_csv_page_fh,
    read_ooxml_table_fh,
)
from ..files.spots import Refused, Spot, find, refused
from ..mcp_client import (
    INIT_LIST_TIMEOUT_SECONDS,
    MAX_LIST_PAGES,
    MAX_TOOLS,
    McpAuthError,
    McpError,
    McpTimeoutError,
    clamp_call_timeout,
    normalize_tools,
)
from ..rights import allow
from ..tools_store import ServerRecord, ToolsStore
from . import archives, tables
from .ooxml_safe import OOXMLSafeError

MAX_MCP_APP_BYTES = 256 * 1024
DEFAULT_MCP_APP_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:"
)

_STREAM_CHUNK = 64 * 1024
_RANGE_RE = re.compile(r"^([0-9]*)-([0-9]*)$")
_MAX_RANGE_DIGITS = 20
_SIZE_ERROR_REASONS = frozenset({"size", "ratio", "entries", "depth"})
_CONTROL_AND_BIDI_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)
_NO_SNIFF_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}
_ACTIVE_WEB_EXTS = frozenset(
    {".html", ".htm", ".xhtml", ".js", ".mjs", ".cjs", ".xml", ".svg", ".svgz", ".xsl", ".xslt"}
)
_UNSAFE_MIME_SUBSTRINGS = ("javascript", "ecmascript", "vbscript", "html")
_MIME_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".ico": "image/x-icon",
    ".icns": "image/icns",
    ".avif": "image/avif",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/opus",
    ".flac": "audio/flac",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".caf": "audio/x-caf",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".m4v": "video/x-m4v",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".ogv": "video/ogg",
    ".csv": "text/csv; charset=utf-8",
    ".tsv": "text/tab-separated-values; charset=utf-8",
    ".tab": "text/tab-separated-values; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".doc": "application/msword",
    ".xls": "application/vnd.ms-excel",
    ".ppt": "application/vnd.ms-powerpoint",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".rtf": "application/rtf",
    ".pages": "application/vnd.apple.pages",
    ".key": "application/vnd.apple.keynote",
    ".numbers": "application/vnd.apple.numbers",
    ".zip": "application/zip",
    ".tar": "application/x-tar",
    ".tgz": "application/gzip",
    ".gz": "application/gzip",
    ".bz2": "application/x-bzip2",
    ".xz": "application/x-xz",
    ".7z": "application/x-7z-compressed",
    ".rar": "application/vnd.rar",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".json": "application/json",
}


class _OpenedRawFile:
    """Reads via positional `os.pread` so close on disconnect never blocks on an in-flight read."""

    def __init__(self, fd: int, start: int = 0) -> None:
        self._fd = fd
        self._offset = start
        self._lock = threading.Lock()
        self._active = 0
        self._closed = False

    def read(self, size: int) -> bytes:
        with self._lock:
            if self._closed or self._fd < 0:
                return b""
            fd = self._fd
            offset = self._offset
            self._active += 1
        data: bytes | None = None
        is_closed = False
        try:
            data = platform.pread(fd, size, offset)
        finally:
            fd_to_close = -1
            with self._lock:
                self._active -= 1
                is_closed = self._closed
                if data is not None and not is_closed:
                    self._offset += len(data)
                if is_closed and self._active == 0 and self._fd >= 0:
                    fd_to_close = self._fd
                    self._fd = -1
            if fd_to_close >= 0:
                os.close(fd_to_close)
        return data if data is not None and not is_closed else b""

    def close(self) -> None:
        fd_to_close = -1
        with self._lock:
            self._closed = True
            if self._active == 0 and self._fd >= 0:
                fd_to_close = self._fd
                self._fd = -1
        if fd_to_close >= 0:
            os.close(fd_to_close)


def _preview_headers(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


async def _place(request: Request, session: str | None = None, project: str | None = None) -> Place:
    return await place_for(request, session, project)


AnyPlace = Annotated[Place, Depends(_place)]


async def _checked_spot(place: Place, path: str) -> Spot:
    spot = await asyncio.to_thread(find, place.folder, path)
    if any(looks_secret(name) for name in (path, spot.path)):
        raise Refused(403, words.FILE_NOT_ALLOWED)
    if not spot.path:
        raise Refused(404, words.NOT_A_FILE)
    return spot


def _read_table_safe(spot: Spot, sheet: str | None, offset: int, limit: int) -> dict[str, Any]:
    is_delimited = tables.table_format(spot.path) is not None
    ext = os.path.splitext(spot.path)[1].lower()
    if not is_delimited and ext not in (".xlsx", ".ods"):
        raise Refused(415, words.DOC_UNSUPPORTED)
    fd, info = open_safe_file(spot)
    try:
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            if is_delimited:
                return read_csv_page_fh(fh, spot.full, info, sheet=sheet, offset=offset, limit=limit).to_dict()
            try:
                ox_page = read_ooxml_table_fh(fh, spot.name, sheet=sheet, offset=offset, limit=limit)
            except OOXMLSafeError as exc:
                raise _ooxml_error(exc) from exc
            except ValueError as exc:
                raise Refused(404, words.TABLE_BAD_SHEET) from exc
            except OSError as exc:
                raise refused(exc) from exc
            return {
                "sheet": ox_page.sheet,
                "sheets": list(ox_page.sheets),
                "headers": ox_page.headers,
                "rows": ox_page.rows,
                "total_rows": ox_page.total_rows,
                "total_cols": ox_page.total_cols,
                "offset": ox_page.offset,
                "is_complete": ox_page.is_complete,
                "truncated_cells": ox_page.truncated_cells,
            }
    finally:
        if fd >= 0:
            os.close(fd)


def _list_archive_safe(spot: Spot, offset: int, limit: int) -> dict[str, Any]:
    fd, info = open_safe_file(spot)
    try:
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return list_archive_fh(fh, info.st_size, spot.name, offset=offset, limit=limit).to_dict()
    finally:
        if fd >= 0:
            os.close(fd)


def _read_archive_entry_safe(spot: Spot, member: str) -> dict[str, Any]:
    fd, info = open_safe_file(spot)
    try:
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return read_archive_entry_fh(fh, info.st_size, spot.name, member).to_dict()
    finally:
        if fd >= 0:
            os.close(fd)


def _media_type_for(filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".tar.gz") or lower.endswith(".tgz"):
        return "application/gzip"
    if lower.endswith(".tar.bz2"):
        return "application/x-bzip2"
    if lower.endswith(".tar.xz"):
        return "application/x-xz"
    ext = os.path.splitext(lower)[1]
    if ext in _ACTIVE_WEB_EXTS:
        return "application/octet-stream"
    if ext in _MIME_TYPES:
        return _MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(filename)
    if not guessed:
        return "application/octet-stream"
    low_mime = guessed.lower()
    if (
        low_mime in ("text/xml", "application/xml")
        or low_mime.endswith("+xml")
        or any(part in low_mime for part in _UNSAFE_MIME_SUBSTRINGS)
    ):
        return "application/octet-stream"
    return guessed


def _content_disposition_inline(filename: str) -> str:
    ascii_name = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in ('"', "\\", ";", "\r", "\n") else "_"
        for ch in filename
    )
    ascii_name = ascii_name or "file"
    return f'inline; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename, safe="")}'


def _parse_int_or_overflow(raw: str) -> int | None:
    stripped = raw.lstrip("0") or "0"
    if len(stripped) > _MAX_RANGE_DIGITS:
        return None
    try:
        return int(stripped)
    except ValueError:
        return None


def _parse_range(header: str | None, total_size: int) -> tuple[str, int, int] | None:
    """Returns `("range", start, end)`, `("unsatisfiable", 0, 0)`, or `None` to serve full 200."""
    if not header:
        return None
    cleaned = header.strip()
    if not cleaned.lower().startswith("bytes="):
        return None
    spec = cleaned[6:].strip()
    if not spec or "," in spec:
        return None
    match = _RANGE_RE.fullmatch(spec)
    if match is None:
        return None
    start_str, end_str = match.group(1), match.group(2)
    if not start_str and not end_str:
        return None
    if not start_str:
        suffix = _parse_int_or_overflow(end_str)
        if suffix == 0 or total_size <= 0:
            return ("unsatisfiable", 0, 0)
        if suffix is None:
            return ("range", 0, total_size - 1)
        return ("range", max(0, total_size - suffix), total_size - 1)
    start = _parse_int_or_overflow(start_str)
    if start is None or start >= total_size:
        return ("unsatisfiable", 0, 0)
    if not end_str:
        return ("range", start, total_size - 1)
    end = _parse_int_or_overflow(end_str)
    if end is None:
        return ("range", start, total_size - 1)
    if end < start:
        return ("unsatisfiable", 0, 0)
    return ("range", start, min(end, total_size - 1))


def _ooxml_error(exc: OOXMLSafeError) -> Refused:
    if exc.reason == "encrypted":
        return Refused(400, words.DOC_FILE_ENCRYPTED)
    status = 413 if exc.reason in _SIZE_ERROR_REASONS else 400
    return Refused(status, words.DOC_UNREADABLE)


def _validate_ui_uri(raw: str) -> str:
    if not raw or any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in raw):
        raise Refused(400, words.MCP_APP_BAD_URI)
    try:
        parsed = urlsplit(raw)
    except ValueError as exc:
        raise Refused(400, words.MCP_APP_BAD_URI) from exc
    if parsed.scheme.lower() != "ui" or not (parsed.netloc or parsed.path):
        raise Refused(400, words.MCP_APP_BAD_URI)
    return raw


def _resource_uri_of(tool: Mapping[str, Any]) -> str | None:
    meta = tool.get("_meta")
    if not isinstance(meta, Mapping):
        return None
    ui = meta.get("ui")
    if not isinstance(ui, Mapping):
        return None
    found = ui.get("resourceUri")
    return found if isinstance(found, str) and found else None


def _is_mcp_app_mime(raw: Any) -> bool:
    if not isinstance(raw, str):
        return False
    parts = [part.strip() for part in raw.split(";")]
    if not parts or parts[0].lower() != "text/html":
        return False
    for param in parts[1:]:
        key, sep, value = param.partition("=")
        if sep and key.strip().lower() == "profile" and value.strip().strip('"').lower() == "mcp-app":
            return True
    return False


def _clean_title(raw: Any, fallback: str) -> str:
    candidate = raw if isinstance(raw, str) and raw.strip() else fallback
    cleaned = _CONTROL_AND_BIDI_RE.sub(" ", candidate)
    cleaned = " ".join(cleaned.split())
    return cleaned[:120] if cleaned else fallback[:120]


def _is_idle_stopped(client: Any) -> bool:
    return (
        hasattr(client, "_ensure_ready")
        and getattr(client, "state", None) == "stopped"
        and bool(getattr(client, "_idle_stopped", False))
    )


def _utf8_length(text: str) -> int:
    try:
        return len(text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise Refused(415, words.MCP_APP_BAD_MIME) from exc


def _scrub_mcp_text(text: str, *, tools: ToolsStore, nets: Any, session_id: str | None) -> str:
    if not text:
        return text
    out = tools.secrets.scrubber.out_of(text)
    if nets is None:
        return out
    if session_id is not None:
        return str(nets.out_of(session_id, out))
    for active_id in list(getattr(nets, "_of", ())):
        out = str(nets.out_of(active_id, out))
    return out


async def _rpc_call(client: Any, method: str, params: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    if hasattr(client, "_request"):
        if hasattr(client, "_ensure_ready"):
            await client._ensure_ready()
        result = await client._request(method, params, timeout=timeout)
    elif hasattr(client, "_post_rpc"):
        if getattr(client, "state", "ready") != "ready":
            raise Refused(503, words.MCP_APP_UNAVAILABLE)
        result = await client._post_rpc(method, params, timeout=timeout)
    else:
        raise Refused(503, words.MCP_APP_UNAVAILABLE)
    return dict(result) if isinstance(result, Mapping) else {}


async def _list_raw_tools(client: Any) -> list[dict[str, Any]]:
    if hasattr(client, "list_raw_tools"):
        listed = await client.list_raw_tools()
        return [dict(item) for item in listed if isinstance(item, Mapping)]
    raw_tools: list[dict[str, Any]] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    async with asyncio.timeout(INIT_LIST_TIMEOUT_SECONDS):
        for _ in range(MAX_LIST_PAGES):
            params: dict[str, Any] = {"cursor": cursor} if cursor else {}
            result = await _rpc_call(client, "tools/list", params, timeout=INIT_LIST_TIMEOUT_SECONDS)
            page = result.get("tools")
            if isinstance(page, list):
                raw_tools.extend(dict(item) for item in page if isinstance(item, Mapping))
            next_cursor = result.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
    return raw_tools


async def _read_raw_resource(client: Any, uri: str, *, timeout: float) -> dict[str, Any]:
    if hasattr(client, "read_resource"):
        result = await client.read_resource(uri)
        return dict(result) if isinstance(result, Mapping) else {}
    return await _rpc_call(client, "resources/read", {"uri": uri}, timeout=timeout)


def _match_app_tools(record: ServerRecord, raw_tools: list[dict[str, Any]], uri: str) -> tuple[list[str], str | None]:
    policy_by_name = {tool.name: tool for tool in record.tools}
    matched: list[str] = []
    first_title: str | None = None
    for raw_tool in raw_tools[:MAX_TOOLS]:
        name = raw_tool.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        name = name.strip()
        policy = policy_by_name.get(name)
        if policy is None or not policy.enabled or policy.mode == "blocked":
            continue
        if _resource_uri_of(raw_tool) != uri:
            continue
        if name not in matched:
            matched.append(name)
            if first_title is None:
                raw_title = raw_tool.get("title")
                if not isinstance(raw_title, str) or not raw_title.strip():
                    ann = raw_tool.get("annotations")
                    raw_title = ann.get("title") if isinstance(ann, Mapping) else None
                first_title = raw_title if isinstance(raw_title, str) and raw_title.strip() else name
    return matched, first_title


class AppCall(BaseModel):
    session: str = Field(min_length=1, max_length=200)
    server: str = Field(min_length=1, max_length=200)
    uri: str = Field(min_length=1, max_length=2048)
    tool: str = Field(min_length=1, max_length=200)
    arguments: str = Field(max_length=MAX_MCP_APP_BYTES)


def register_docs_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    """Registers raw ranged file, table, archive, and MCP App preview routes."""
    look_guards = [Depends(require_auth), Depends(_preview_headers), allow("look")]

    @app.get("/api/files/raw", dependencies=look_guards)
    async def raw_file(place: AnyPlace, path: str, request: Request) -> Response:
        spot = await _checked_spot(place, path)
        fd, info = await asyncio.to_thread(open_safe_file, spot)
        total_size = info.st_size
        parsed_range = _parse_range(request.headers.get("range"), total_size)
        if parsed_range is not None and parsed_range[0] == "unsatisfiable":
            os.close(fd)
            return Response(
                status_code=416,
                headers={
                    **_NO_SNIFF_HEADERS,
                    "Accept-Ranges": "bytes",
                    "Content-Range": f"bytes */{total_size}",
                },
            )
        if parsed_range is not None:
            _, start, end = parsed_range
            status = 206
            length = end - start + 1
        else:
            start = 0
            end = max(0, total_size - 1)
            status = 200
            length = total_size

        headers = {
            **_NO_SNIFF_HEADERS,
            "Accept-Ranges": "bytes",
            "Content-Disposition": _content_disposition_inline(spot.name),
            "Content-Length": str(length),
        }
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"

        raw = _OpenedRawFile(fd, start=start)

        async def read(remaining: int) -> bytes:
            chunk = await asyncio.to_thread(raw.read, min(_STREAM_CHUNK, remaining))
            if not chunk and remaining:
                raise OSError(errno.EIO, "Short read")
            return chunk

        # StreamingResponse commits the status before asking for the first byte.
        try:
            first = await read(length)
        except BaseException:
            raw.close()
            raise

        async def body() -> AsyncIterator[bytes]:
            remaining = length - len(first)
            try:
                yield first
                while remaining > 0:
                    try:
                        chunk = await read(remaining)
                    except OSError as exc:
                        # A second status line would corrupt the file.
                        raise ReadInterrupted(words.DRIVE_UNAVAILABLE) from exc
                    remaining -= len(chunk)
                    yield chunk
            finally:
                raw.close()

        return StreamingResponse(
            body(),
            status_code=status,
            media_type=_media_type_for(spot.name),
            headers=headers,
            background=BackgroundTask(raw.close),
        )

    @app.get("/api/files/table", dependencies=look_guards)
    async def file_table(
        place: AnyPlace,
        path: str,
        sheet: str | None = None,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1)] = tables.DEFAULT_PAGE_LIMIT,
    ) -> dict[str, Any]:
        spot = await _checked_spot(place, path)
        safe_limit = min(limit, tables.MAX_PAGE_LIMIT)
        return await asyncio.to_thread(_read_table_safe, spot, sheet, offset, safe_limit)

    @app.get("/api/files/archive", dependencies=look_guards)
    async def file_archive(
        place: AnyPlace,
        path: str,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1)] = archives.DEFAULT_ARCHIVE_LIMIT,
    ) -> dict[str, Any]:
        spot = await _checked_spot(place, path)
        safe_limit = min(limit, archives.MAX_ARCHIVE_LIMIT)
        return await asyncio.to_thread(_list_archive_safe, spot, offset, safe_limit)

    @app.get("/api/files/archive/entry", dependencies=look_guards)
    async def file_archive_entry(place: AnyPlace, path: str, member: str) -> dict[str, Any]:
        spot = await _checked_spot(place, path)
        return await asyncio.to_thread(_read_archive_entry_safe, spot, member)

    @app.get("/api/tools/mcp-app", dependencies=look_guards)
    async def mcp_app_resource(
        request: Request,
        server: Annotated[str, Query(min_length=1, max_length=200)],
        uri: Annotated[str, Query(min_length=1, max_length=2048)],
        session: Annotated[str | None, Query(max_length=200)] = None,
    ) -> dict[str, Any]:
        clean_uri = _validate_ui_uri(uri)
        tools: ToolsStore | None = getattr(request.app.state, "tools", None)
        if tools is None:
            raise Refused(503, words.MCP_APP_UNAVAILABLE)
        agent = getattr(request.app.state, "agent", None)
        nets = getattr(agent, "nets", None) if agent is not None else None
        if session is not None:
            found_session = await request.app.state.db.get_session(session)
            if found_session is None:
                raise Refused(404, "Session not found")
            if nets is not None and not nets.knows(session):
                folders = [found_session.workspace_path]
                if found_session.copy_of:
                    folders.append(found_session.copy_of)
                await nets.begin(session, *folders)

        record = next((item for item in tools.config.servers if item.id == server), None)
        if record is None:
            raise Refused(404, words.MCP_APP_SERVER_NOT_FOUND)
        if not record.enabled:
            raise Refused(403, words.MCP_APP_SERVER_DISABLED)
        client = tools._clients.get(record.id)
        if client is None or (getattr(client, "state", "ready") != "ready" and not _is_idle_stopped(client)):
            raise Refused(503, words.MCP_APP_UNAVAILABLE)
        try:
            raw_tools = await _list_raw_tools(client)
        except (TimeoutError, McpTimeoutError) as exc:
            raise Refused(504, words.MCP_APP_UNAVAILABLE) from exc
        except (McpAuthError, McpError) as exc:
            raise Refused(502, words.MCP_APP_UNAVAILABLE) from exc

        allowed_tools, first_title = _match_app_tools(record, raw_tools, clean_uri)
        if not allowed_tools:
            raise Refused(403, words.MCP_APP_NOT_ALLOWED)

        timeout = clamp_call_timeout(record.timeout_seconds)
        try:
            result = await _read_raw_resource(client, clean_uri, timeout=timeout)
        except (TimeoutError, McpTimeoutError) as exc:
            raise Refused(504, words.MCP_APP_UNAVAILABLE) from exc
        except (McpAuthError, McpError) as exc:
            raise Refused(502, words.MCP_APP_UNAVAILABLE) from exc

        contents = result.get("contents")
        if not isinstance(contents, list) or not contents:
            raise Refused(502, words.MCP_APP_UNAVAILABLE)
        item = next(
            (entry for entry in contents if isinstance(entry, Mapping) and entry.get("uri") == clean_uri),
            None,
        )
        if item is None:
            raise Refused(502, words.MCP_APP_UNAVAILABLE)
        if not _is_mcp_app_mime(item.get("mimeType")):
            raise Refused(415, words.MCP_APP_BAD_MIME)
        html = item.get("text")
        if not isinstance(html, str):
            raise Refused(415, words.MCP_APP_BAD_MIME)
        if _utf8_length(html) > MAX_MCP_APP_BYTES:
            raise Refused(413, words.MCP_APP_TOO_LARGE)

        html = _scrub_mcp_text(html, tools=tools, nets=nets, session_id=session)
        if _utf8_length(html) > MAX_MCP_APP_BYTES:
            raise Refused(413, words.MCP_APP_TOO_LARGE)

        meta = item.get("_meta")
        ui_meta = meta.get("ui") if isinstance(meta, Mapping) else None
        raw_title = item.get("title")
        if not isinstance(raw_title, str) or not raw_title.strip():
            raw_title = ui_meta.get("title") if isinstance(ui_meta, Mapping) else None
        scrubbed_raw_title = (
            _scrub_mcp_text(raw_title, tools=tools, nets=nets, session_id=session)
            if isinstance(raw_title, str)
            else None
        )
        title = _clean_title(scrubbed_raw_title, first_title or record.name)
        title = _scrub_mcp_text(title, tools=tools, nets=nets, session_id=session)
        return {
            "html": html,
            "csp": DEFAULT_MCP_APP_CSP,
            "title": title,
            "server_id": record.id,
            "allowed_tools": allowed_tools,
        }

    @app.post("/api/tools/mcp-app/call", dependencies=[Depends(require_auth), Depends(_preview_headers), allow("all")])
    async def mcp_app_call(request: Request, body: AppCall) -> dict[str, str]:
        uri = _validate_ui_uri(body.uri)
        state = request.app.state
        session = await state.db.get_session(body.session)
        if session is None:
            raise Refused(404, "Session not found")
        tools: ToolsStore = state.tools
        record = next((s for s in tools.config.servers if s.id == body.server and s.enabled), None)
        client = tools._clients.get(body.server)
        if (record is None or client is None or session.agent_mode in ("ask", "plan")
                or session.agent_id == "phone" or not _visible_to_project(
                    record.scope, record.projects, state.agent._project_path_of(session)
                )):
            raise Refused(403, words.MCP_APP_NOT_ALLOWED)
        try:
            arguments = json.loads(body.arguments)
            if not isinstance(arguments, dict):
                raise ValueError
            json.dumps(arguments, allow_nan=False)
        except (ValueError, RecursionError) as exc:
            raise Refused(400, words.MCP_APP_NOT_ALLOWED) from exc
        try:
            async with asyncio.timeout(240):
                listed = await _list_raw_tools(client)
                allowed, _ = _match_app_tools(record, listed, uri)
                matches = [t for t in normalize_tools(listed).tools if t.name == body.tool]
                if body.tool not in allowed or len(matches) != 1:
                    raise Refused(403, words.MCP_APP_NOT_ALLOWED)
                call = await state.agent.call_from_app(
                    session, record.id, body.tool, arguments, client=client, schema=matches[0].schema_hash,
                )
        except _ToolCallBlocked as exc:
            raise Refused(403, words.MCP_APP_NOT_ALLOWED) from exc
        except (TimeoutError, McpTimeoutError) as exc:
            raise Refused(504, words.MCP_APP_UNAVAILABLE) from exc
        except McpError as exc:
            raise Refused(502, words.MCP_APP_UNAVAILABLE) from exc
        output = _scrub_mcp_text(call.output or "", tools=tools, nets=state.agent.nets, session_id=session.id)
        return {"status": call.status, "output": output}
