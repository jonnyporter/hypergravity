"""Single-port loopback preview tunnels for paired Macs and SSH computers.

Paired Macs bridge strictly to remote `127.0.0.1:<port>` over `WS /ws/places/tunnel/{port}` using
base64 ASCII text frames (because `channel.py` expects UTF-8 text from the initiator). SSH uses
`ssh -N -o BatchMode=yes -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -L`.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import signal
import socket
import uuid
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from ..system import host as native
from .. import words
from ..db import utc_now
from ..lifecycle import CommandRegistry
from .client import MacChannelError
from .registry import THIS_MAC_ID, PlaceRegistry
from .ssh import SSH_BINARY, classify_ssh_error, ssh_env, validate_host

MIN_TUNNEL_PORT = 1024
MAX_TUNNEL_PORT = 65535
MAX_TUNNELS_PER_PLACE = 4
MAX_CONNECTIONS_PER_TUNNEL = 32
TUNNEL_CHUNK_BYTES = 32 * 1024
REMOTE_CONNECT_TIMEOUT = 5.0
SSH_CONNECT_TIMEOUT_SECONDS = 12.0
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()
_SSH_READY_MARKER = "local forwarding listening on"
_SSH_DEBUG_PREFIXES = ("debug1:", "debug2:", "debug3:")

SSH_TUNNEL_OPTIONS: tuple[str, ...] = (
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=yes",
    "-o", "ExitOnForwardFailure=yes",
    "-o", "ConnectTimeout=10",
    "-o", "ServerAliveInterval=15",
    "-o", "ServerAliveCountMax=3",
)


class TunnelError(RuntimeError):
    """Raised when opening or validating a single-port preview tunnel fails."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


def parse_tunnel_port(raw: str) -> int:
    """Strictly parse a decimal port path parameter inside 1024..65535."""
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or len(raw) > 5:
        raise TunnelError(400, words.INVALID_TUNNEL_PORT)
    return validate_tunnel_port(int(raw))


def validate_tunnel_port(port: Any, *, blocked_port: int | None = None) -> int:
    """Reject booleans, privileged ports, wildcard port 0, and the helper's own port."""
    if isinstance(port, bool) or not isinstance(port, int):
        raise TunnelError(422, words.INVALID_TUNNEL_PORT)
    if not (MIN_TUNNEL_PORT <= port <= MAX_TUNNEL_PORT):
        raise TunnelError(400, words.INVALID_TUNNEL_PORT)
    if blocked_port is not None and port == blocked_port:
        raise TunnelError(403, words.TUNNEL_HELPER_PORT_BLOCKED)
    return port


def build_ssh_tunnel_argv(
    host: str,
    local_port: int,
    remote_port: int,
    *,
    ssh_binary: str = SSH_BINARY,
) -> list[str]:
    """Build strict SSH `-N -L` argv forwarding loopback to loopback only."""
    checked_host = validate_host(host)
    validate_tunnel_port(local_port)
    validate_tunnel_port(remote_port)
    return [
        ssh_binary,
        "-N",
        "-v",
        *SSH_TUNNEL_OPTIONS,
        "-L",
        f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}",
        "--",
        checked_host,
    ]


def _pick_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _kill_group(pid: int, sig: signal.Signals) -> None:
    with suppress(ProcessLookupError, PermissionError, OSError):
        native.signal_tree(pid, sig)


def _track_task(task: asyncio.Task[None]) -> None:
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


def _finish_registered(task: asyncio.Task[None], pid: int) -> None:
    if not task.cancelled():
        with suppress(BaseException):
            task.result()
    CommandRegistry.shared().finished(pid)


def _finish_ssh_registration(
    register: asyncio.Task[None] | None,
    pid: int,
) -> None:
    if register is not None:
        if register.done():
            _finish_registered(register, pid)
        else:
            register.add_done_callback(lambda done, proc_pid=pid: _finish_registered(done, proc_pid))
    else:
        CommandRegistry.shared().finished(pid)


def _is_ssh_debug_line(line: str) -> bool:
    return line.lstrip().startswith(_SSH_DEBUG_PREFIXES)


def _strip_ssh_debug(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not _is_ssh_debug_line(line))


def _ws_reason(text: str) -> str:
    return text.encode("utf-8")[:123].decode("utf-8", errors="ignore")


@dataclass
class _ActiveTunnel:
    id: str
    place_id: str
    remote_port: int
    local_port: int
    session_id: str | None
    created_at: str
    kind: str
    server: asyncio.Server | None = None
    process: asyncio.subprocess.Process | None = None
    tasks: set[asyncio.Task[None]] | None = None
    stderr_task: asyncio.Task[None] | None = None
    stderr: bytearray | None = None
    register_task: asyncio.Task[None] | None = None
    watch_task: asyncio.Task[None] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "place_id": self.place_id,
            "remote_port": self.remote_port,
            "local_port": self.local_port,
            "local_url": f"http://127.0.0.1:{self.local_port}",
            "session_id": self.session_id,
            "created_at": self.created_at,
        }


class TunnelManager:
    """Tracks and closes single-port preview tunnels across paired Macs and SSH hosts."""

    def __init__(
        self,
        registry: PlaceRegistry,
        *,
        own_port: int,
        ssh_binary: str = SSH_BINARY,
        start_grace_seconds: float = SSH_CONNECT_TIMEOUT_SECONDS,
    ) -> None:
        self._registry = registry
        self._own_port = own_port
        self._ssh_binary = ssh_binary
        self._start_grace_seconds = start_grace_seconds
        self._tunnels: dict[str, _ActiveTunnel] = {}
        self._pending_by_place: dict[str, int] = {}
        self._pending_by_session: dict[str, int] = {}
        self._place_gen: dict[str, int] = {}
        self._session_gen: dict[str, int] = {}
        self._global_gen = 0
        self._lock = asyncio.Lock()

    def _count_for_place(self, place_id: str) -> int:
        active = sum(1 for item in self._tunnels.values() if item.place_id == place_id)
        return active + self._pending_by_place.get(place_id, 0)

    def _reserve_slot(self, place_id: str, session_id: str | None) -> tuple[int, int, int]:
        self._pending_by_place[place_id] = self._pending_by_place.get(place_id, 0) + 1
        if session_id is not None:
            self._pending_by_session[session_id] = self._pending_by_session.get(session_id, 0) + 1
        return (
            self._place_gen.get(place_id, 0),
            self._session_gen.get(session_id, 0) if session_id is not None else 0,
            self._global_gen,
        )

    def _release_slot(self, place_id: str, session_id: str | None) -> None:
        left_place = self._pending_by_place.get(place_id, 0) - 1
        if left_place <= 0:
            self._pending_by_place.pop(place_id, None)
            self._place_gen.pop(place_id, None)
        else:
            self._pending_by_place[place_id] = left_place
        if session_id is not None:
            left_session = self._pending_by_session.get(session_id, 0) - 1
            if left_session <= 0:
                self._pending_by_session.pop(session_id, None)
                self._session_gen.pop(session_id, None)
            else:
                self._pending_by_session[session_id] = left_session

    async def open_tunnel(
        self,
        place_id: str,
        port: Any,
        *,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        kind = self._registry.place_kind(place_id)
        if kind is None:
            validate_tunnel_port(port)
            raise TunnelError(404, words.PLACE_NOT_FOUND)
        if kind == "this_mac" or place_id == THIS_MAC_ID:
            validate_tunnel_port(port, blocked_port=self._own_port)
            raise TunnelError(400, "Ports on this Mac don’t need a tunnel.")  # words: draft

        blocked = self._registry.helper_port_of(place_id) if kind == "mac" else None
        remote_port = validate_tunnel_port(port, blocked_port=blocked)
        place_name = self._registry.place_name(place_id) or place_id

        async with self._lock:
            if self._count_for_place(place_id) >= MAX_TUNNELS_PER_PLACE:
                raise TunnelError(409, words.TUNNEL_LIMIT_REACHED)
            tid = uuid.uuid4().hex[:12]
            place_gen, session_gen, global_gen = self._reserve_slot(place_id, session_id)

        tunnel: _ActiveTunnel | None = None
        wait_task: asyncio.Task[int] | None = None
        slot_released = False
        committed = False
        try:
            if kind == "mac":
                tunnel = await self._open_peer_tunnel(
                    tid, place_id, place_name, remote_port, session_id
                )
            else:
                tunnel, wait_task = await self._open_ssh_tunnel(
                    tid, place_id, place_name, remote_port, session_id
                )
            async with self._lock:
                invalidated = (
                    self._global_gen != global_gen
                    or self._place_gen.get(place_id, 0) != place_gen
                    or (
                        session_id is not None
                        and self._session_gen.get(session_id, 0) != session_gen
                    )
                )
                self._release_slot(place_id, session_id)
                slot_released = True
                if not invalidated:
                    self._tunnels[tid] = tunnel
                    if wait_task is not None:
                        tunnel.watch_task = asyncio.create_task(
                            self._watch_ssh_tunnel(tunnel, wait_task)
                        )
                        wait_task = None
                    committed = True
            if not committed:
                if wait_task is not None and not wait_task.done():
                    wait_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await wait_task
                stale_tunnel, tunnel = tunnel, None
                await self._shutdown_tunnel(stale_tunnel)
                raise TunnelError(409, "Tunnel closed before it finished opening.")  # words: draft
            return tunnel.to_dict()
        except BaseException:
            if tunnel is not None and not committed:
                if wait_task is not None and not wait_task.done():
                    wait_task.cancel()
                if tunnel.process is not None and tunnel.process.returncode is None:
                    _kill_group(tunnel.process.pid, native.force)
                cleanup = asyncio.create_task(self._shutdown_tunnel(tunnel))
                _track_task(cleanup)
            raise
        finally:
            if not slot_released:
                self._release_slot(place_id, session_id)

    async def _open_peer_tunnel(
        self,
        tid: str,
        place_id: str,
        place_name: str,
        remote_port: int,
        session_id: str | None,
    ) -> _ActiveTunnel:
        client = self._registry.client_for_peer(place_id)
        ws_path = f"/ws/places/tunnel/{remote_port}"
        try:
            probe = await client.open_ws(ws_path, timeout=REMOTE_CONNECT_TIMEOUT)
        except MacChannelError as exc:
            if exc.code == 4403:
                raise TunnelError(403, exc.reason or words.TUNNEL_HELPER_PORT_BLOCKED) from exc
            if exc.code == 4400:
                raise TunnelError(400, exc.reason or words.INVALID_TUNNEL_PORT) from exc
            raise TunnelError(502, words.tunnel_unreachable(remote_port, place_name)) from exc
        with suppress(Exception):
            await probe.close()

        tasks: set[asyncio.Task[None]] = set()
        active = 0

        async def handle_local(
            reader: asyncio.StreamReader,
            writer: asyncio.StreamWriter,
        ) -> None:
            nonlocal active
            if active >= MAX_CONNECTIONS_PER_TUNNEL:
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()
                return
            active += 1
            current = asyncio.current_task()
            if current is not None:
                tasks.add(current)
            try:
                await _bridge_local_to_peer(client, ws_path, reader, writer)
            finally:
                active -= 1
                if current is not None:
                    tasks.discard(current)
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()

        server = await asyncio.start_server(handle_local, host="127.0.0.1", port=0)
        sock = server.sockets[0]
        local_port = int(sock.getsockname()[1])
        return _ActiveTunnel(
            id=tid,
            place_id=place_id,
            remote_port=remote_port,
            local_port=local_port,
            session_id=session_id,
            created_at=utc_now(),
            kind="mac",
            server=server,
            tasks=tasks,
        )

    async def _open_ssh_tunnel(
        self,
        tid: str,
        place_id: str,
        place_name: str,
        remote_port: int,
        session_id: str | None,
    ) -> tuple[_ActiveTunnel, asyncio.Task[int]]:
        place = self._registry.get_ssh_place(place_id)
        if place is None:
            raise TunnelError(404, words.PLACE_NOT_FOUND)
        local_port = _pick_free_local_port()
        argv = build_ssh_tunnel_argv(
            place.host,
            local_port,
            remote_port,
            ssh_binary=self._ssh_binary,
        )
        if native.command_problem:
            raise TunnelError(503, native.command_problem)
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                env=ssh_env(),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            raise TunnelError(502, words.tunnel_unreachable(remote_port, place_name)) from exc

        stderr_buf = bytearray()
        ready_event = asyncio.Event()

        def handle_stderr_line(raw_line: bytes) -> None:
            text = raw_line.decode("utf-8", errors="replace").rstrip("\r")
            if _SSH_READY_MARKER in text.lower():
                ready_event.set()
            if not _is_ssh_debug_line(text):
                stderr_buf.extend((text + "\n").encode("utf-8"))
                if len(stderr_buf) > 4000:
                    del stderr_buf[:-4000]

        async def drain_stderr() -> None:
            assert process.stderr is not None
            pending = bytearray()
            while chunk := await process.stderr.read(4096):
                pending.extend(chunk)
                while (newline := pending.find(b"\n")) != -1:
                    raw_line = bytes(pending[:newline])
                    del pending[: newline + 1]
                    handle_stderr_line(raw_line)
                if _SSH_READY_MARKER.encode("ascii") in pending.lower():
                    ready_event.set()
            if pending:
                handle_stderr_line(bytes(pending))

        register_task: asyncio.Task[None] | None = None
        stderr_task = asyncio.create_task(drain_stderr())
        ready_task = asyncio.create_task(ready_event.wait())
        wait_task = asyncio.create_task(process.wait())
        handed_off = False
        try:
            register_task = asyncio.create_task(
                asyncio.to_thread(CommandRegistry.shared().started, process.pid)
            )
            _track_task(register_task)
            await asyncio.shield(register_task)

            done, _pending = await asyncio.wait(
                {ready_task, wait_task},
                timeout=self._start_grace_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if wait_task in done:
                if not ready_task.done():
                    ready_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await ready_task
                with suppress(TimeoutError, OSError):
                    await asyncio.wait_for(stderr_task, timeout=0.5)
                err_text = _strip_ssh_debug(stderr_buf.decode("utf-8", errors="replace"))
                classified = classify_ssh_error(place.host, process.returncode, err_text)
                status = 403 if classified.kind in ("host_key", "auth") else 502
                message = (
                    str(classified)
                    if classified.kind in ("host_key", "auth")
                    else words.tunnel_unreachable(remote_port, place_name)
                )
                raise TunnelError(status, message)
            if ready_task not in done:
                raise TunnelError(502, words.tunnel_unreachable(remote_port, place_name))

            handed_off = True
            return (
                _ActiveTunnel(
                    id=tid,
                    place_id=place_id,
                    remote_port=remote_port,
                    local_port=local_port,
                    session_id=session_id,
                    created_at=utc_now(),
                    kind="ssh",
                    process=process,
                    stderr_task=stderr_task,
                    stderr=stderr_buf,
                    register_task=register_task,
                ),
                wait_task,
            )
        finally:
            if not handed_off:
                if process.returncode is None:
                    _kill_group(process.pid, native.force)
                    with suppress(BaseException):
                        await asyncio.shield(process.wait())
                _finish_ssh_registration(register_task, process.pid)
                tasks_to_cancel = [ready_task, wait_task, stderr_task]
                for task in tasks_to_cancel:
                    if not task.done():
                        task.cancel()
                with suppress(asyncio.CancelledError):
                    await asyncio.gather(*tasks_to_cancel, return_exceptions=True)

    async def _watch_ssh_tunnel(
        self,
        tunnel: _ActiveTunnel,
        wait_task: asyncio.Task[int],
    ) -> None:
        try:
            await wait_task
        except asyncio.CancelledError:
            return
        except Exception:
            return
        evicted = False
        async with self._lock:
            if self._tunnels.get(tunnel.id) is tunnel:
                self._tunnels.pop(tunnel.id, None)
                evicted = True
        if evicted:
            await self._shutdown_tunnel(tunnel)

    async def _shutdown_tunnel(self, tunnel: _ActiveTunnel) -> None:
        if tunnel.server is not None:
            tunnel.server.close()
        if tunnel.tasks:
            pending = list(tunnel.tasks)
            tunnel.tasks.clear()
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        if tunnel.server is not None:
            # On Python 3.12+, wait_closed() blocks until active handler tasks finish.
            with suppress(OSError, TimeoutError):
                await asyncio.wait_for(tunnel.server.wait_closed(), timeout=2.0)
        current = None
        with suppress(RuntimeError):
            current = asyncio.current_task()
        if tunnel.watch_task is not None and tunnel.watch_task is not current:
            tunnel.watch_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await tunnel.watch_task
            tunnel.watch_task = None
        if tunnel.process is not None:
            proc = tunnel.process
            for sig in (signal.SIGTERM, native.force):
                if proc.returncode is not None:
                    break
                _kill_group(proc.pid, sig)
                with suppress(TimeoutError):
                    await asyncio.wait_for(proc.wait(), timeout=1.5)
            if proc.returncode is None:
                _kill_group(proc.pid, native.force)
            _finish_ssh_registration(tunnel.register_task, proc.pid)
            tunnel.register_task = None
        if tunnel.stderr_task is not None:
            tunnel.stderr_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await tunnel.stderr_task
            tunnel.stderr_task = None

    async def close_tunnel(self, place_id: str, tunnel_id: str) -> bool:
        async with self._lock:
            tunnel = self._tunnels.get(tunnel_id)
            if tunnel is None or tunnel.place_id != place_id:
                return False
            self._tunnels.pop(tunnel_id, None)
        await self._shutdown_tunnel(tunnel)
        return True

    async def close_for_session(self, session_id: str) -> int:
        async with self._lock:
            if session_id in self._pending_by_session:
                self._session_gen[session_id] = self._session_gen.get(session_id, 0) + 1
            matched = [item for item in self._tunnels.values() if item.session_id == session_id]
            for item in matched:
                self._tunnels.pop(item.id, None)
        for item in matched:
            await self._shutdown_tunnel(item)
        return len(matched)

    async def close_for_place(self, place_id: str) -> int:
        async with self._lock:
            if place_id in self._pending_by_place:
                self._place_gen[place_id] = self._place_gen.get(place_id, 0) + 1
            matched = [item for item in self._tunnels.values() if item.place_id == place_id]
            for item in matched:
                self._tunnels.pop(item.id, None)
        for item in matched:
            await self._shutdown_tunnel(item)
        return len(matched)

    async def close_all(self) -> None:
        async with self._lock:
            self._global_gen += 1
            matched = list(self._tunnels.values())
            self._tunnels.clear()
        for item in matched:
            await self._shutdown_tunnel(item)


async def _bridge_local_to_peer(
    client: Any,
    ws_path: str,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    try:
        ws = await client.open_ws(ws_path, timeout=REMOTE_CONNECT_TIMEOUT)
    except MacChannelError:
        return

    async def tcp_to_ws() -> None:
        while chunk := await reader.read(TUNNEL_CHUNK_BYTES):
            await ws.send_text(base64.b64encode(chunk).decode("ascii"))

    async def ws_to_tcp() -> None:
        while True:
            text = await ws.receive_text()
            data = base64.b64decode(text.encode("ascii"), validate=True)
            if data:
                writer.write(data)
                await writer.drain()

    tasks = [
        asyncio.create_task(tcp_to_ws()),
        asyncio.create_task(ws_to_tcp()),
    ]
    tcp_task, ws_task = tasks
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if ws_task not in done and not ws_task.done():
            # Allow a half-closed client to receive the rest of the reply before closing.
            with suppress(TimeoutError, asyncio.CancelledError, Exception):
                await asyncio.wait_for(ws_task, timeout=2.0)
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        with suppress(Exception):
            await ws.close()


async def serve_tunnel_websocket(websocket: WebSocket, port_raw: str, own_port: int) -> None:
    """Server side of `WS /ws/places/tunnel/{port}`, forwarding strictly to `127.0.0.1:<port>`."""
    try:
        port = parse_tunnel_port(port_raw)
        validate_tunnel_port(port, blocked_port=own_port)
    except TunnelError as exc:
        code = 4403 if exc.status_code == 403 else 4400
        await websocket.close(code=code, reason=_ws_reason(str(exc)))
        return

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", port),
            timeout=REMOTE_CONNECT_TIMEOUT,
        )
    except (OSError, TimeoutError):
        await websocket.close(code=4502, reason=_ws_reason(words.tunnel_unreachable(port)))
        return

    await websocket.accept()
    live_sockets: set[WebSocket] = websocket.app.state.live_sockets
    live_sockets.add(websocket)

    async def tcp_to_ws() -> None:
        while chunk := await reader.read(TUNNEL_CHUNK_BYTES):
            await websocket.send_text(base64.b64encode(chunk).decode("ascii"))

    async def ws_to_tcp() -> None:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            text = message.get("text")
            if text is None:
                await websocket.close(code=4400, reason="Tunnel requires base64 text frames.")
                return
            try:
                data = base64.b64decode(text.encode("ascii"), validate=True)
            except (UnicodeEncodeError, binascii.Error, ValueError):
                await websocket.close(code=4400, reason="Invalid base64 tunnel frame.")
                return
            if data:
                writer.write(data)
                await writer.drain()

    tasks = [
        asyncio.create_task(tcp_to_ws()),
        asyncio.create_task(ws_to_tcp()),
    ]
    try:
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        live_sockets.discard(websocket)
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()
        with suppress(Exception):
            await websocket.close()
