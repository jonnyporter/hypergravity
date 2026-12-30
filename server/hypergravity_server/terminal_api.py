"""HTTP and WebSocket routes for pseudo terminals, with per-phone access gating."""

from __future__ import annotations

import asyncio
import binascii
import json
import logging
import os
import re
import stat
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

import aiosqlite
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    WebSocketException,
)
from fastapi.requests import HTTPConnection
from pydantic import BaseModel, Field, field_validator

from . import platform, words
from .db import Database, TerminalRecord
from .files.hiding import Values, without_secrets
from .git_run import GitProblem
from .local_api import require_this_mac
from .rights import ALL, MAC_ONLY, allow, caller_rights
from .terminal import (
    DEFAULT_COLS,
    DEFAULT_EXCERPT_LINES,
    DEFAULT_LOG_TAIL_BYTES,
    DEFAULT_ROWS,
    MAX_LOG_BYTES,
    NoSuchTerminal,
    TerminalError,
    TerminalInfo,
    TerminalManager,
    TerminalSession,
    TooManyTerminals,
    decode_input_frame,
    encode_output_frame,
    validate_id,
)

logger = logging.getLogger(__name__)

_WS_MAX_REASON_BYTES = 123
_MAX_INPUT_B64_CHARS = 1_048_576
_MAX_EXCERPT_INPUT_CHARS = 256 * 1024
_OUTPUT_CHUNK_CHARS = 16_384
_READ_CHUNK_BYTES = 65_536
_SCRUB_OVERLAP_BYTES = 64 * 1024
_SEND_TIMEOUT_SECONDS = 5.0
_CLOSE_TIMEOUT_SECONDS = 1.0
# The makers write their lines for this one, see `agents.adapters`.
_SETUP_SHELL = "powershell.exe" if platform.IS_WINDOWS else "/bin/bash"


def _ws_reason(text: str) -> str:
    return text.encode("utf-8")[:_WS_MAX_REASON_BYTES].decode("utf-8", errors="ignore")


async def _safe_close(ws: WebSocket, code: int, reason: str = "") -> None:
    with suppress(Exception):
        await asyncio.wait_for(
            ws.close(code=code, reason=_ws_reason(reason) if reason else ""),
            timeout=_CLOSE_TIMEOUT_SECONDS,
        )


def has_terminal_access(connection: HTTPConnection) -> bool:
    """True for verified Mac callers and paired phones with both `all` rights and `allow_terminal`."""
    if "guest" in connection.scope:
        return False
    rights = caller_rights(connection)
    if rights == MAC_ONLY:
        return True
    if rights != ALL or "phone" not in connection.scope:
        return False
    app = connection.scope.get("app")
    state = getattr(app, "state", None)
    devices = getattr(state, "devices", None)
    if devices is None:
        return False
    return bool(devices.allows_terminal(connection.scope["phone"]))


def require_terminal_access(connection: HTTPConnection) -> None:
    """Fail closed unless the caller is allowed to open or control terminals."""
    if has_terminal_access(connection):
        return
    if isinstance(connection, WebSocket):
        raise WebSocketException(code=4403, reason=_ws_reason(words.TERMINAL_NOT_ALLOWED))
    raise HTTPException(status_code=403, detail=words.TERMINAL_NOT_ALLOWED)


class CreateTerminalRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    title: str | None = Field(default=None, max_length=200)
    cols: int = DEFAULT_COLS
    rows: int = DEFAULT_ROWS

    @field_validator("cols", "rows", mode="before")
    @classmethod
    def _reject_bool_size(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("size must be an integer")
        return value


class TerminalExcerptRequest(BaseModel):
    text: str | None = Field(default=None, max_length=_MAX_EXCERPT_INPUT_CHARS)
    lines: int = Field(default=DEFAULT_EXCERPT_LINES, ge=0, le=5000)

    @field_validator("lines", mode="before")
    @classmethod
    def _reject_bool_lines(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("lines must be an integer")
        return value


@dataclass(eq=False)
class _TerminalSocket:
    ws: WebSocket
    device_id: str | None
    session_id: str
    terminal_id: str
    revoked: bool = False
    closing: bool = False
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    close_done: asyncio.Event = field(default_factory=asyncio.Event)
    sender_task: asyncio.Task[None] | None = None
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def mark_revoked(self) -> None:
        self.revoked = True
        self.closed.set()


class TerminalSocketHub:
    """Tracks live `/ws/terminal/{id}` sockets so revoking a phone or closing a session ends them."""

    def __init__(self) -> None:
        self._entries: set[_TerminalSocket] = set()
        self._close_tasks: set[asyncio.Task[None]] = set()
        self._closed = False

    def add(self, entry: _TerminalSocket) -> bool:
        if self._closed:
            entry.mark_revoked()
            return False
        self._entries.add(entry)
        return True

    def remove(self, entry: _TerminalSocket) -> None:
        self._entries.discard(entry)

    async def _close_entry(self, entry: _TerminalSocket, code: int, reason: str = "") -> None:
        entry.closing = True
        entry.mark_revoked()
        self._entries.discard(entry)
        task = entry.sender_task
        task_timed_out = False
        if task is not None and task is not asyncio.current_task():
            if not task.done():
                task.cancel()
            try:
                await asyncio.wait_for(task, timeout=_CLOSE_TIMEOUT_SECONDS)
            except TimeoutError:
                task_timed_out = True
            except (asyncio.CancelledError, Exception):
                pass
        lock_acquired = False
        if not task_timed_out:
            try:
                await asyncio.wait_for(entry.send_lock.acquire(), timeout=_CLOSE_TIMEOUT_SECONDS)
                lock_acquired = True
            except TimeoutError:
                pass
        try:
            await _safe_close(entry.ws, code, reason)
        finally:
            if lock_acquired:
                entry.send_lock.release()
            entry.close_done.set()

    def _schedule_close(self, entry: _TerminalSocket, code: int, reason: str = "") -> None:
        entry.mark_revoked()
        self._entries.discard(entry)
        task = entry.sender_task
        if task is not None and not task.done():
            task.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        entry.closing = True
        close_task = loop.create_task(self._close_entry(entry, code, reason))
        self._close_tasks.add(close_task)
        close_task.add_done_callback(self._close_tasks.discard)

    def revoke_device(self, device_id: str) -> None:
        targets = [entry for entry in list(self._entries) if entry.device_id == device_id]
        for entry in targets:
            self._schedule_close(entry, 4403, words.TERMINAL_NOT_ALLOWED)

    async def close_terminal(self, terminal_id: str, code: int = 1000, reason: str = "") -> None:
        targets = [entry for entry in list(self._entries) if entry.terminal_id == terminal_id]
        if targets:
            await asyncio.gather(*(self._close_entry(entry, code, reason) for entry in targets))

    async def close_session(self, session_id: str, code: int = 1000, reason: str = "") -> None:
        targets = [entry for entry in list(self._entries) if entry.session_id == session_id]
        if targets:
            await asyncio.gather(*(self._close_entry(entry, code, reason) for entry in targets))

    async def close_all(self, code: int = 1001, reason: str = "") -> None:
        self._closed = True
        targets = list(self._entries)
        if targets:
            await asyncio.gather(*(self._close_entry(entry, code, reason) for entry in targets))
        pending = list(self._close_tasks)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


def _check_id(value: str, label: str) -> str:
    try:
        return validate_id(value, label)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _merge_terminal_info(
    info: TerminalInfo, row: TerminalRecord | None, *, is_live: bool
) -> dict[str, Any]:
    data = info.to_dict()
    data["port"] = None
    if row is not None and not is_live:
        # Keep persisted metadata across helper restarts without claiming a dead PTY still runs.
        data["cwd"] = row.cwd or data["cwd"]
        data["title"] = row.title or data["title"]
        data["cols"] = row.cols
        data["rows"] = row.rows
        if data["exit_code"] is None and row.exit_code is not None:
            data["exit_code"] = row.exit_code
        data["created_at"] = row.created_at or data["created_at"]
        data["updated_at"] = row.updated_at or data["updated_at"]
        data["status"] = "exited"
        data["is_history"] = True
    return data


def _skip_utf8_continuation(data: bytes) -> bytes:
    start = 0
    while start < len(data) and start < 3 and (data[start] & 0xC0) == 0x80:
        start += 1
    return data[start:]


def _read_log_snapshot_sync(live: TerminalSession, tail_bytes: int) -> bytes:
    """Read and scrub the live log tail synchronously so subscribe() shares one event-loop turn."""
    if tail_bytes <= 0:
        return b""
    read_cap = min(MAX_LOG_BYTES, tail_bytes + _SCRUB_OVERLAP_BYTES)
    if platform.IS_WINDOWS and live.log_path.is_symlink():
        return b""
    try:
        fd = os.open(
            live.log_path,
            os.O_RDONLY | platform.O_NONBLOCK | platform.O_NOFOLLOW | platform.O_BINARY,
        )
    except OSError as exc:
        if not isinstance(exc, FileNotFoundError):
            logger.warning("Failed to read terminal log %s: %s", live.log_path, exc)
        return b""
    try:
        about = os.fstat(fd)
        if not stat.S_ISREG(about.st_mode):
            return b""
        if about.st_size > read_cap:
            os.lseek(fd, about.st_size - read_cap, os.SEEK_SET)
        chunks: list[bytes] = []
        remaining = read_cap
        while remaining > 0 and (piece := os.read(fd, min(remaining, _READ_CHUNK_BYTES))):
            chunks.append(piece)
            remaining -= len(piece)
        raw = b"".join(chunks)
        if about.st_size > read_cap:
            raw = _skip_utf8_continuation(raw)
    except OSError as exc:
        logger.warning("Failed to read terminal log %s: %s", live.log_path, exc)
        return b""
    finally:
        os.close(fd)
    if not raw:
        return b""
    snap = Values()
    snap.merge(live._tracker.values)
    scrubbed = snap.out_of(raw.decode("utf-8", errors="replace")).encode("utf-8")
    if len(scrubbed) > tail_bytes:
        return _skip_utf8_continuation(scrubbed[-tail_bytes:])
    return scrubbed


async def _save_terminal_if_session_live(
    database: Database,
    info: TerminalInfo,
    *,
    title: str,
) -> TerminalRecord | None:
    """Insert terminal metadata only while its session row still exists and is not soft-deleted."""
    clean_title = database._scrub_text(info.session_id, title)

    async def _op() -> TerminalRecord | None:
        async with database._connect(isolation_level=None) as conn:
            conn.row_factory = aiosqlite.Row
            await database._configure_conn(conn)
            await conn.execute("BEGIN IMMEDIATE")
            try:
                async with conn.execute(
                    "SELECT 1 FROM sessions WHERE id = ? AND deleted_at IS NULL",
                    (info.session_id,),
                ) as cur:
                    if await cur.fetchone() is None:
                        await conn.execute("COMMIT")
                        return None
                await conn.execute(
                    """
                    INSERT INTO terminals (
                        id, session_id, cwd, title, cols, rows,
                        status, exit_code, log_path, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        session_id = excluded.session_id,
                        cwd = excluded.cwd,
                        title = excluded.title,
                        cols = excluded.cols,
                        rows = excluded.rows,
                        status = excluded.status,
                        exit_code = excluded.exit_code,
                        log_path = excluded.log_path,
                        updated_at = excluded.updated_at
                    """,
                    (
                        info.id,
                        info.session_id,
                        info.cwd,
                        clean_title,
                        int(info.cols),
                        int(info.rows),
                        info.status,
                        int(info.exit_code) if info.exit_code is not None else None,
                        info.log_path,
                        info.created_at,
                        info.updated_at,
                    ),
                )
                async with conn.execute(
                    "SELECT * FROM terminals WHERE id = ?", (info.id,)
                ) as cur:
                    row = await cur.fetchone()
                await conn.execute("COMMIT")
                assert row is not None
                raw_exit = row["exit_code"]
                return TerminalRecord(
                    id=str(row["id"]),
                    session_id=str(row["session_id"]),
                    cwd=str(row["cwd"]),
                    title=str(row["title"]),
                    cols=int(row["cols"]),
                    rows=int(row["rows"]),
                    status=str(row["status"]),
                    exit_code=int(raw_exit) if raw_exit is not None else None,
                    log_path=str(row["log_path"]),
                    created_at=str(row["created_at"]),
                    updated_at=str(row["updated_at"]),
                )
            except Exception:
                await conn.execute("ROLLBACK")
                raise

    return await database._run_write(_op)


async def _terminal_roots(
    database: Database,
    terminals: TerminalManager,
    terminal_id: str,
) -> tuple[str | None, str | None]:
    live = terminals.get_session(terminal_id)
    if live is not None:
        return live.cwd, live.project_root
    info = terminals.get(terminal_id)
    if info is None:
        return None, None
    session = await database.get_session(info.session_id, include_deleted=True)
    row = await database.get_terminal(terminal_id)
    cwd = (row.cwd if row and row.cwd else None) or (session.workspace_path if session else None)
    project_root = (
        (session.copy_of if session and session.copy_of else None)
        or (session.workspace_path if session and session.workspace_path != cwd else None)
    )
    return cwd, project_root


async def _send_frame(entry: _TerminalSocket, frame: dict[str, Any]) -> bool:
    if entry.revoked:
        return False
    try:
        async with entry.send_lock:
            if entry.revoked:
                return False
            await asyncio.wait_for(entry.ws.send_json(frame), timeout=_SEND_TIMEOUT_SECONDS)
            return True
    except Exception:
        return False


async def _receive_until_closed(entry: _TerminalSocket) -> Any | None:
    if entry.revoked:
        return None
    recv_task = asyncio.create_task(entry.ws.receive())
    closed_task = asyncio.create_task(entry.closed.wait())
    try:
        done, pending = await asyncio.wait(
            (recv_task, closed_task),
            return_when=asyncio.FIRST_COMPLETED,
        )
    except BaseException:
        for task in (recv_task, closed_task):
            task.cancel()
        await asyncio.gather(recv_task, closed_task, return_exceptions=True)
        raise
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    if closed_task in done or entry.revoked:
        if recv_task in done and not recv_task.cancelled():
            with suppress(BaseException):
                recv_task.exception()
        return None
    return recv_task.result()


async def _send_replay(entry: _TerminalSocket, raw: bytes) -> bool:
    if not raw:
        return True
    text = raw.decode("utf-8", errors="replace")
    for start in range(0, len(text), _OUTPUT_CHUNK_CHARS):
        if entry.revoked:
            return False
        if not has_terminal_access(entry.ws):
            entry.mark_revoked()
            await _safe_close(entry.ws, 4403, words.TERMINAL_NOT_ALLOWED)
            return False
        if not await _send_frame(entry, encode_output_frame(text[start : start + _OUTPUT_CHUNK_CHARS])):
            return False
    return True


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def register_terminal_routes(
    app: FastAPI, require_auth: Callable[..., Awaitable[None]]
) -> None:
    terminal_guards = [
        Depends(require_auth),
        allow("all"),
        Depends(require_terminal_access),
        Depends(_no_store),
    ]

    here_guards = [
        Depends(require_auth),
        Depends(require_this_mac),
        allow("mac_only"),
        Depends(_no_store),
    ]
    signing_in: set[asyncio.Task[None]] = set()

    @app.get("/api/terminals", dependencies=terminal_guards)
    async def list_terminals(
        request: Request,
        session: str | None = Query(default=None),
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        terminals: TerminalManager = request.app.state.terminals
        session_filter = _check_id(session.strip(), "session_id") if session and session.strip() else None
        infos = terminals.list_terminals(session_filter)
        rows = {row.id: row for row in await database.list_terminals(session_filter)}
        items: list[dict[str, Any]] = []
        for info in infos:
            live = terminals.get_session(info.id) is not None
            row = rows.get(info.id)
            if live and info.status == "exited" and row is not None and row.status != "exited":
                with suppress(Exception):
                    await database.update_terminal(
                        info.id, status="exited", exit_code=info.exit_code
                    )
            items.append(_merge_terminal_info(info, row, is_live=live))
        items.sort(key=lambda item: (item["created_at"], item["id"]))
        return {"terminals": items}

    setup_lock = asyncio.Lock()

    @app.get("/api/agents/{id}/update", dependencies=terminal_guards)
    async def agent_release(id: str, request: Request) -> dict[str, Any]:
        from .agents.process import AgentProblem

        catalog = request.app.state.agent.agents
        try:
            offer = await catalog.release(id)
        except (AgentProblem, OSError, TimeoutError, ValueError) as exc:
            raise HTTPException(503, words.SURE_UNAVAILABLE) from exc
        if offer is None:
            raise HTTPException(409, words.SURE_UNAVAILABLE)
        if catalog.offers.get(id) != offer:
            return {"latest": None, "manager": offer.manager}
        return {"latest": offer.latest, "manager": offer.manager,
                "copy": offer.command if offer.copy_only else None}

    @app.post("/api/agents/{id}/update", dependencies=terminal_guards)
    async def update_agent(id: str, request: Request) -> dict[str, Any]:
        from .agents.adapters import ADAPTERS
        from .agents.programs import marks_of, search_path
        from .sure import recheck

        if not getattr(request.state, "receipt", None):
            raise HTTPException(409, words.SURE_UNAVAILABLE)
        state = request.app.state
        catalog = state.agent.agents
        async with setup_lock:
            path = await search_path()
            await recheck(request)
            offer = catalog.offers.get(id)
            spec = ADAPTERS.get(id)
            if (not spec or not offer or offer.copy_only
                    or offer.marks != marks_of(spec.program, path) + marks_of(offer.manager, path)):
                raise HTTPException(409, words.SURE_CHANGED)
            if getattr(state, "terminals_closing", False):
                raise HTTPException(503, words.SURE_UNAVAILABLE)
            busy = catalog.updating.get(id)
            if busy and busy():
                raise HTTPException(409, words.AGENT_RUNNING_UNDO)
            catalog.updating[id] = lambda: True
            try:
                ids = {id, *(info.id for info in catalog.infos() if info.parent_id == id)}
                sessions = await state.db.list_sessions(include_deleted=True)
                if any(state.agent.using_agent(s, ids) for s in sessions):
                    raise HTTPException(409, words.AGENT_RUNNING_UNDO)
                state.terminals.logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                command = offer.command
                if offer.folders and platform.IS_WINDOWS:
                    command = "$env:CI='1'; $env:GIT_TERMINAL_PROMPT='0'; $null | " + command
                elif offer.folders:
                    command = ("CI=1 GIT_TERMINAL_PROMPT=0 SUDO_ASKPASS=/usr/bin/false "
                               "HOMEBREW_NO_AUTO_UPDATE=1 " + command + " </dev/null")
                term = await state.terminals.create(
                    "install-" + id, state.terminals.logs_dir, title=spec.name, shell=_SETUP_SHELL,
                    setup_command=command, setup_path=path,
                )
            except BaseException:
                catalog.updating.pop(id, None)
                raise
            catalog.updating[id] = lambda: term.status == "running"
            catalog.offers.pop(id, None)
            return term.info().to_dict()

    @app.post("/api/agents/{id}/install", dependencies=terminal_guards)
    async def install_agent(id: str, request: Request) -> dict[str, Any]:
        from .agents.adapters import ADAPTERS
        from .agents.programs import find_places, search_path

        spec = ADAPTERS.get(id)
        if not getattr(request.state, "receipt", None) or not spec or not spec.install_command:
            raise HTTPException(409, words.SURE_UNAVAILABLE)
        state = request.app.state
        async with setup_lock:
            path = await search_path()
            group = "install-" + id
            if find_places(spec.program, path) or any(
                t.status == "running" for t in state.terminals.list_terminals(group)
            ):
                raise HTTPException(409, words.SURE_CHANGED)
            if getattr(state, "terminals_closing", False):
                raise HTTPException(503, words.SURE_UNAVAILABLE)
            state.terminals.logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            term = await state.terminals.create(
                group, state.terminals.logs_dir, title=spec.name, shell=_SETUP_SHELL,
                setup_command=spec.install_command, setup_path=path,
            )
            return term.info().to_dict()

    @app.post("/api/agents/{id}/sign-in/terminal", dependencies=here_guards)
    async def sign_in_with_questions(id: str, request: Request) -> dict[str, Any]:
        """For one that asks while it signs in. The person answers its program here, and nothing of that is kept."""
        from .agents.process import AgentProblem
        from .agents.setup import LONGEST_SECONDS

        state = request.app.state
        group = "sign-in-" + re.sub(r"[^\w-]", "-", id)
        async with setup_lock:
            for open_one in state.terminals.list_terminals(group):
                if open_one.status == "running":
                    return open_one.to_dict()
            try:
                name, command, path = await state.agent.agents.questions(id)
            except AgentProblem as exc:
                raise HTTPException(409, str(exc)) from exc
            if getattr(state, "terminals_closing", False):
                raise HTTPException(503, words.SURE_UNAVAILABLE)
            state.terminals.logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            term = await state.terminals.create(
                group, state.terminals.logs_dir, title=name, shell=_SETUP_SHELL,
                setup_command=command, setup_path=path,
            )

        async def forget() -> None:
            try:
                # Whoever has gone away leaves nothing that waits for ever.
                with suppress(TimeoutError):
                    async with asyncio.timeout(3 * LONGEST_SECONDS):
                        while term.status == "running":
                            await asyncio.sleep(0.25)
                # The app still hears how it ended.
                await asyncio.sleep(2)
                await state.terminal_sockets.close_terminal(term.id)
                await state.terminals.delete(term.id, keep_log=False)
            finally:
                term.log_path.unlink(missing_ok=True)

        task = asyncio.create_task(forget())
        signing_in.add(task)
        task.add_done_callback(signing_in.discard)
        return term.info().to_dict()

    @app.post("/api/terminals", dependencies=terminal_guards)
    async def create_terminal(
        body: CreateTerminalRequest, request: Request
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        terminals: TerminalManager = request.app.state.terminals
        if getattr(request.app.state, "terminals_closing", False):
            raise HTTPException(status_code=503, detail="Server is shutting down.")
        session_id = _check_id(body.session_id, "session_id")
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")

        cwd = session.workspace_path
        project_root = session.copy_of or session.workspace_path
        try:
            if session.without_project:
                await request.app.state.agent.own_folders.ready(cwd)
            term = await terminals.create(
                session.id,
                cwd,
                project_root=project_root,
                title=body.title,
                cols=body.cols,
                rows=body.rows,
            )
        except (TooManyTerminals, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (TerminalError, OSError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        if getattr(request.app.state, "terminals_closing", False):
            await terminals.delete(term.id, keep_log=False)
            raise HTTPException(status_code=503, detail="Server is shutting down.")

        # Scrub title against the newly loaded project .env before storing or listing it.
        scrubbed_title = without_secrets(term._tracker.values.out_of(term.title))
        term.title = scrubbed_title
        info = term.info()
        try:
            saved = await _save_terminal_if_session_live(
                database, info, title=scrubbed_title
            )
        except BaseException:
            await terminals.delete(term.id, keep_log=False)
            raise
        if saved is None:
            await terminals.delete(term.id, keep_log=False)
            raise HTTPException(status_code=404, detail="Session not found")
        if terminals.get_session(term.id) is not term:
            await database.delete_terminal(term.id)
            await terminals.delete(term.id, keep_log=False)
            raise HTTPException(status_code=404, detail="Session not found")
        if getattr(request.app.state, "terminals_closing", False):
            await database.delete_terminal(term.id)
            await terminals.delete(term.id, keep_log=False)
            raise HTTPException(status_code=503, detail="Server is shutting down.")
        if term.status != "running":
            with suppress(Exception):
                await database.update_terminal(
                    term.id, status=term.status, exit_code=term.exit_code
                )
        term.title = saved.title
        data = term.info().to_dict()
        data["port"] = None
        return data

    @app.get("/api/terminals/{terminal_id}/log", dependencies=terminal_guards)
    async def get_terminal_log(
        terminal_id: str,
        request: Request,
        tail_bytes: int = Query(default=DEFAULT_LOG_TAIL_BYTES, ge=0),
        as_text: bool = False,
    ) -> Response:
        database: Database = request.app.state.db
        terminals: TerminalManager = request.app.state.terminals
        safe_tid = _check_id(terminal_id, "terminal_id")
        cwd, project_root = await _terminal_roots(database, terminals, safe_tid)
        try:
            raw = await terminals.read_log(
                safe_tid,
                min(tail_bytes, MAX_LOG_BYTES),
                cwd=cwd,
                project_root=project_root,
            )
        except NoSuchTerminal as exc:
            raise HTTPException(status_code=404, detail="Terminal not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if as_text:
            from fastapi.responses import JSONResponse

            return JSONResponse({"text": raw.decode(errors="replace")}, headers={"Cache-Control": "no-store"})
        return Response(
            content=raw,
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/terminals/{terminal_id}/excerpt", dependencies=terminal_guards)
    async def get_terminal_excerpt(
        terminal_id: str,
        body: TerminalExcerptRequest,
        request: Request,
    ) -> dict[str, str]:
        database: Database = request.app.state.db
        terminals: TerminalManager = request.app.state.terminals
        safe_tid = _check_id(terminal_id, "terminal_id")
        cwd, project_root = await _terminal_roots(database, terminals, safe_tid)
        try:
            wrapped = await terminals.excerpt(
                safe_tid,
                text=body.text,
                lines=body.lines,
                cwd=cwd,
                project_root=project_root,
            )
        except NoSuchTerminal as exc:
            raise HTTPException(status_code=404, detail="Terminal not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"text": wrapped}

    @app.delete("/api/terminals/{terminal_id}", dependencies=terminal_guards)
    async def delete_terminal(
        terminal_id: str,
        request: Request,
        keep_log: bool = Query(default=False),
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        terminals: TerminalManager = request.app.state.terminals
        hub: TerminalSocketHub = request.app.state.terminal_sockets
        safe_tid = _check_id(terminal_id, "terminal_id")
        if keep_log:
            live = terminals.get_session(safe_tid)
            deleted = await terminals.delete(safe_tid, keep_log=True)
            if not deleted:
                raise HTTPException(status_code=404, detail="Terminal not found")
            if live is not None:
                await database.update_terminal(
                    safe_tid, status="exited", exit_code=live.exit_code
                )
        else:
            # Close attached sockets before PTY teardown so no input/resize or exit frame leaks.
            await hub.close_terminal(safe_tid)
            deleted = await terminals.delete(safe_tid, keep_log=False)
            removed_row = await database.delete_terminal(safe_tid)
            if not deleted and not removed_row:
                raise HTTPException(status_code=404, detail="Terminal not found")
        return {"deleted": True, "id": safe_tid, "keep_log": keep_log}

    @app.websocket(
        "/ws/terminal/{terminal_id}",
        dependencies=[allow("all"), Depends(require_terminal_access)],
    )
    async def terminal_websocket(websocket: WebSocket, terminal_id: str) -> None:
        database: Database = websocket.app.state.db
        terminals: TerminalManager = websocket.app.state.terminals
        hub: TerminalSocketHub = websocket.app.state.terminal_sockets
        live_sockets: set[WebSocket] = websocket.app.state.live_sockets

        try:
            safe_tid = validate_id(terminal_id, "terminal_id")
        except ValueError:
            await _safe_close(websocket, 4400)
            return

        if not has_terminal_access(websocket):
            await _safe_close(websocket, 4403, words.TERMINAL_NOT_ALLOWED)
            return

        live = terminals.get_session(safe_tid)
        info = live.info() if live is not None else terminals.get(safe_tid)
        if info is None:
            await _safe_close(websocket, 4404)
            return

        cwd, project_root = await _terminal_roots(database, terminals, safe_tid)
        if not has_terminal_access(websocket):
            await _safe_close(websocket, 4403, words.TERMINAL_NOT_ALLOWED)
            return
        await websocket.accept()
        if not has_terminal_access(websocket):
            await _safe_close(websocket, 4403, words.TERMINAL_NOT_ALLOWED)
            return

        device_id = str(websocket.scope["phone"]) if "phone" in websocket.scope else None
        entry = _TerminalSocket(
            ws=websocket,
            device_id=device_id,
            session_id=info.session_id,
            terminal_id=safe_tid,
        )
        if not hub.add(entry):
            await _safe_close(websocket, 1001)
            return
        live_sockets.add(websocket)
        queue: asyncio.Queue[dict[str, Any]] | None = None

        try:
            is_history = live is None or live.status != "running"
            try:
                if not is_history and live is not None:
                    await live.refresh_secrets(force=True)
                    if terminals.get_session(safe_tid) is not live:
                        await _safe_close(websocket, 4404)
                        return
                    if live.status == "running":
                        # Read the tail and subscribe with no await between them so live output cannot slip through.
                        replay = _read_log_snapshot_sync(live, DEFAULT_LOG_TAIL_BYTES)
                        queue = live.subscribe()
                    else:
                        is_history = True
                        replay = await live.read_log(DEFAULT_LOG_TAIL_BYTES)
                else:
                    replay = await terminals.read_log(
                        safe_tid,
                        DEFAULT_LOG_TAIL_BYTES,
                        cwd=cwd,
                        project_root=project_root,
                    )
            except NoSuchTerminal:
                await _safe_close(websocket, 4404)
                return

            if entry.revoked:
                return
            if not has_terminal_access(websocket):
                entry.mark_revoked()
                await _safe_close(websocket, 4403, words.TERMINAL_NOT_ALLOWED)
                return

            if not await _send_frame(entry, {"type": "ready", "is_history": is_history}):
                return
            if not await _send_replay(entry, replay):
                return

            if is_history:
                if live is not None:
                    exit_code = live.exit_code
                else:
                    row = await database.get_terminal(safe_tid)
                    exit_code = row.exit_code if row is not None else None
                if not await _send_frame(entry, {"type": "exit", "code": exit_code}):
                    return
            elif queue is not None and live is not None:
                live_queue = queue

                async def _forward() -> None:
                    while not entry.revoked:
                        frame = await live_queue.get()
                        if entry.revoked:
                            return
                        if not has_terminal_access(websocket):
                            entry.mark_revoked()
                            await _safe_close(websocket, 4403, words.TERMINAL_NOT_ALLOWED)
                            return
                        if not await _send_frame(entry, frame):
                            if not entry.revoked:
                                entry.mark_revoked()
                                await _safe_close(websocket, 1011)
                            return
                        if frame.get("type") == "exit":
                            with suppress(Exception):
                                await database.update_terminal(
                                    safe_tid, status="exited", exit_code=frame.get("code")
                                )

                entry.sender_task = asyncio.create_task(_forward(), name=f"hg-ws-term-{safe_tid[:8]}")

            while not entry.revoked:
                message = await _receive_until_closed(entry)
                if message is None or message["type"] == "websocket.disconnect":
                    break
                if entry.revoked:
                    break
                if not has_terminal_access(websocket):
                    entry.mark_revoked()
                    await _safe_close(websocket, 4403, words.TERMINAL_NOT_ALLOWED)
                    break
                raw_text = message.get("text")
                if raw_text is None:
                    if not await _send_frame(entry, {"type": "error", "message": "Expected JSON text frame."}):
                        break
                    continue
                try:
                    payload = json.loads(raw_text)
                except json.JSONDecodeError:
                    if not await _send_frame(entry, {"type": "error", "message": "Invalid JSON frame."}):
                        break
                    continue
                if not isinstance(payload, dict) or live is None or live.status != "running":
                    continue
                msg_type = payload.get("type")
                if msg_type == "input":
                    data_b64 = payload.get("data")
                    if not isinstance(data_b64, str) or len(data_b64) > _MAX_INPUT_B64_CHARS:
                        if not await _send_frame(entry, {"type": "error", "message": "Invalid base64 input."}):
                            break
                        continue
                    try:
                        data = decode_input_frame(data_b64)
                    except (binascii.Error, ValueError):
                        if not await _send_frame(entry, {"type": "error", "message": "Invalid base64 input."}):
                            break
                        continue
                    live.write(data)
                elif msg_type == "resize":
                    cols, rows = payload.get("cols"), payload.get("rows")
                    if (
                        isinstance(cols, bool)
                        or isinstance(rows, bool)
                        or not isinstance(cols, int)
                        or not isinstance(rows, int)
                    ):
                        if not await _send_frame(entry, {"type": "error", "message": "Invalid terminal size."}):
                            break
                        continue
                    live.resize(cols, rows)
                    try:
                        await database.update_terminal(safe_tid, cols=live.cols, rows=live.rows)
                    except Exception as exc:
                        logger.warning("Failed to persist terminal size for %s: %s", safe_tid, exc)
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            entry.mark_revoked()
            hub.remove(entry)
            live_sockets.discard(websocket)
            if queue is not None and live is not None:
                live.unsubscribe(queue)
            if entry.sender_task is not None:
                entry.sender_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await entry.sender_task
            if entry.closing and not entry.close_done.is_set():
                # Wait briefly so hub-initiated closes emit their close frame before ASGI returns.
                with suppress(TimeoutError, asyncio.CancelledError):
                    await asyncio.wait_for(entry.close_done.wait(), timeout=_CLOSE_TIMEOUT_SECONDS)
