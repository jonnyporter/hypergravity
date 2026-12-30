"""SSH transport and length-framed JSON stdio server/client.

Spawns `/usr/bin/ssh` with the person's `~/.ssh/config`, `SSH_AUTH_SOCK`, and strict host key
checking. Key files are never read, and no TCP or UDP port is opened on the remote computer.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
import logging
import os
import re
import select
import shutil
import signal
import stat
import struct
import sys
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import unquote

from starlette.types import ASGIApp, Message, Scope

from .. import __version__, platform, words
from ..files.hiding import looks_secret
from ..lifecycle import CommandRegistry
from ..starting import find_program, newest_path, own_group, startable, system_reason

logger = logging.getLogger(__name__)



def _ssh_program() -> str:
    """The one of the system, which knows the keys that the person has unlocked. Windows can be without it, and Git brings one."""
    if platform.IS_WINDOWS:
        own = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe")
        if os.path.isfile(own):
            return own
        git = find_program("git", newest_path())
        beside = [os.path.join(folder, "usr", "bin", "ssh.exe") for folder in Path(git).parents[1:3]] if git else []
        return next((one for one in beside if os.path.isfile(one)), own)
    if sys.platform == "linux" and not os.path.exists("/usr/bin/ssh"):
        return shutil.which("ssh") or "/usr/bin/ssh"
    return "/usr/bin/ssh"


SSH_BINARY = _ssh_program()
STRICT_SSH_OPTIONS: tuple[str, ...] = (
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=yes",
    "-o", "ClearAllForwardings=yes",
    "-o", "ConnectTimeout=10",
    "-o", "ServerAliveInterval=15",
    "-o", "ServerAliveCountMax=3",
)

FRAME_HEADER = struct.Struct(">I")
MAX_FRAME_BYTES = 16 * 1024 * 1024
# Base64 expands raw bytes by 4/3, so leave headroom for the JSON envelope.
_MAX_HTTP_BODY_BYTES = (MAX_FRAME_BYTES * 3) // 4 - 4096
_STDERR_TAIL_BYTES = 4000
_MAX_INCLUDE_DEPTH = 8
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()

_ALLOWED_SSH_ENV = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SSH_AUTH_SOCK",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    # Windows. Without the first, ssh cannot open a connection there.
    "SystemRoot",
    "SystemDrive",
    "ProgramData",
    "USERPROFILE",
    "USERNAME",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
)

_SAFE_HOST_RE = re.compile(
    r"^(?:[A-Za-z0-9_][A-Za-z0-9._-]{0,63}@)?"
    r"(?:[A-Za-z0-9][A-Za-z0-9._:%-]{0,252}|\[[0-9A-Fa-f:]+(?:%[A-Za-z0-9._-]+)?\])$"
)
_SAFE_VERSION_RE = re.compile(r"^[0-9][0-9A-Za-z._+-]{0,63}$")
_HOST_KEY_MARKERS = (
    "host key verification failed",
    "remote host identification has changed",
    "offending",
    "no host key is known",
)
_UNREACHABLE_MARKERS = (
    "could not resolve hostname",
    "connection refused",
    "connection timed out",
    "operation timed out",
    "no route to host",
    "network is unreachable",
    "connection closed by",
    "connection reset by peer",
)


class SshError(RuntimeError):
    """An SSH transport or framing failure, safe to show to the person."""

    def __init__(
        self,
        message: str,
        *,
        kind: str = "command_failed",
        stderr: str = "",
        returncode: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.stderr = stderr
        self.returncode = returncode


@dataclass(frozen=True)
class SshResult:
    returncode: int
    stdout: bytes
    stderr: str


def validate_host(host: str) -> str:
    """Validate an SSH alias or destination before passing it to `/usr/bin/ssh`."""
    if not isinstance(host, str) or not _SAFE_HOST_RE.fullmatch(host):
        raise SshError("Invalid SSH host name.", kind="invalid_host")  # words: draft
    return host


def _validate_stdio_version(version: str) -> str:
    if not isinstance(version, str) or not _SAFE_VERSION_RE.fullmatch(version) or ".." in version:
        raise SshError("Invalid Hypergravity version.", kind="invalid_version")  # words: draft
    return version


def ssh_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Keep SSH essentials such as `SSH_AUTH_SOCK` while dropping app and `.env` secrets."""
    source = os.environ if base is None else base
    env = {key: source[key] for key in _ALLOWED_SSH_ENV if key in source}
    env.setdefault("PATH", "/usr/bin:/bin" if not platform.IS_WINDOWS else os.path.dirname(SSH_BINARY))
    return env


def build_ssh_argv(
    host: str,
    remote_command: str,
    *,
    ssh_binary: str = SSH_BINARY,
) -> list[str]:
    """Build strict non-interactive SSH argv using the person's config and known hosts."""
    checked_host = validate_host(host)
    if not isinstance(remote_command, str) or not remote_command or "\x00" in remote_command:
        raise SshError("Remote command is empty or invalid.", kind="invalid_command")  # words: draft
    return [ssh_binary, "-T", *STRICT_SSH_OPTIONS, "--", checked_host, remote_command]


def build_stdio_command(version: str = __version__) -> str:
    checked = _validate_stdio_version(version)
    return f"~/.hypergravity/remote/{checked}/bin/python -m hypergravity_server --stdio"


def classify_ssh_error(
    host: str,
    returncode: int | None,
    stderr: str,
) -> SshError:
    """Turn SSH exit status and stderr into a sanitized error without hiding host key failures."""
    # Match markers on the full redacted stderr so long banners cannot hide them.
    full_cleaned = words.clean_said(stderr)
    lowered = full_cleaned.lower()
    cleaned = words.clean_error(full_cleaned)
    if any(marker in lowered for marker in _HOST_KEY_MARKERS):
        opening = (
            f"Host key for {host} wasn’t accepted. Connect once in Terminal to verify it."
        )  # words: draft
        message = words.program_failed(opening, cleaned, empty=opening)
        return SshError(message, kind="host_key", stderr=cleaned, returncode=returncode)
    if "permission denied" in lowered:
        opening = f"Couldn’t sign in to {host} over SSH."  # words: draft
        message = words.program_failed(opening, cleaned, empty=opening)
        return SshError(message, kind="auth", stderr=cleaned, returncode=returncode)
    if any(marker in lowered for marker in _UNREACHABLE_MARKERS):
        opening = f"Couldn’t reach {host} over SSH."  # words: draft
        message = words.program_failed(opening, cleaned, empty=opening)
        return SshError(message, kind="unreachable", stderr=cleaned, returncode=returncode)
    opening = f"SSH command failed on {host}."  # words: draft
    message = words.program_failed(opening, cleaned, empty=opening)
    return SshError(message, kind="command_failed", stderr=cleaned, returncode=returncode)


def _is_forbidden_ssh_name(name: str) -> bool:
    return name.startswith("id_") or looks_secret(name)


def _norm_lexical(path: Path) -> Path:
    return Path(os.path.normpath(os.path.abspath(str(path))))


def _iter_include_paths(pattern: str, ssh_dir: Path, norm_ssh_dir: Path) -> list[Path]:
    raw = pattern.strip().strip('"')
    if not raw or "\x00" in raw:
        return []
    expanded = os.path.expanduser(raw)
    base = Path(expanded) if os.path.isabs(expanded) else ssh_dir / expanded
    if any(ch in str(base) for ch in ("*", "?", "[")):
        parent = base.parent
        matches = sorted(parent.glob(base.name)) if parent.is_dir() else []
    else:
        matches = [base]
    safe: list[Path] = []
    for candidate in matches:
        # Check containment before resolving symlinks so dotfiles linked inside ~/.ssh work
        # while Include /tmp/outside.conf and Include ../outside.conf remain rejected.
        if not _norm_lexical(candidate).is_relative_to(norm_ssh_dir):
            continue
        if _is_forbidden_ssh_name(candidate.name):
            continue
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_file() or _is_forbidden_ssh_name(resolved.name):
            continue
        safe.append(candidate)
    return safe


def _collect_ssh_hosts(
    path: Path,
    ssh_dir: Path,
    norm_ssh_dir: Path,
    seen_files: set[Path],
    out: list[str],
    seen_hosts: set[str],
    depth: int,
    *,
    allow_outside: bool = False,
) -> None:
    if depth > _MAX_INCLUDE_DEPTH:
        return
    if not allow_outside and not _norm_lexical(path).is_relative_to(norm_ssh_dir):
        return
    if _is_forbidden_ssh_name(path.name):
        return
    try:
        resolved = path.resolve()
    except OSError:
        return
    if resolved in seen_files or not resolved.is_file() or _is_forbidden_ssh_name(resolved.name):
        return
    seen_files.add(resolved)
    try:
        text = resolved.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = re.split(r"[\s=]+", line, maxsplit=1)
        if len(parts) < 2:
            continue
        keyword, value = parts[0].lower(), parts[1].strip()
        if keyword == "include":
            for pattern in value.split():
                for inc in _iter_include_paths(pattern, ssh_dir, norm_ssh_dir):
                    _collect_ssh_hosts(
                        inc, ssh_dir, norm_ssh_dir, seen_files, out, seen_hosts, depth + 1
                    )
        elif keyword == "host":
            for alias in value.split():
                if any(ch in alias for ch in ("*", "?", "!")):
                    continue
                if alias not in seen_hosts and _SAFE_HOST_RE.fullmatch(alias):
                    seen_hosts.add(alias)
                    out.append(alias)


def list_ssh_hosts(config_path: Path | None = None) -> list[str]:
    """Read concrete `Host` aliases from `~/.ssh/config` without reading any key files."""
    target = Path.home() / ".ssh" / "config" if config_path is None else config_path
    ssh_dir = target.parent
    norm_ssh_dir = _norm_lexical(ssh_dir)
    hosts: list[str] = []
    _collect_ssh_hosts(target, ssh_dir, norm_ssh_dir, set(), hosts, set(), 0, allow_outside=True)
    return hosts


def _track_task(task: asyncio.Task[None]) -> None:
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


def _finish_registered(task: asyncio.Task[None], pid: int) -> None:
    if not task.cancelled():
        with suppress(BaseException):
            task.result()
    CommandRegistry.shared().finished(pid)


def _kill_group(pid: int, sig: int) -> None:
    platform.signal_process_group(pid, sig, force=(sig == platform.SIGKILL))


async def run_ssh(
    host: str,
    remote_command: str,
    *,
    stdin_data: bytes | None = None,
    timeout: float = 30.0,
    ssh_binary: str = SSH_BINARY,
) -> SshResult:
    """Run one non-interactive command over strict SSH and return captured bytes."""
    argv = build_ssh_argv(host, remote_command, ssh_binary=ssh_binary)
    try:
        process = await asyncio.create_subprocess_exec(
            *startable(argv, ssh_env()["PATH"]),
            env=ssh_env(),
            stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **own_group(),
        )
    except OSError as exc:
        raise SshError(
            f"Couldn’t start SSH: {system_reason(exc)}.",  # words: draft
            kind="command_failed",
        ) from exc
    register: asyncio.Task[None] | None = None
    try:
        register = asyncio.create_task(
            asyncio.to_thread(CommandRegistry.shared().started, process.pid)
        )
        _track_task(register)
        await asyncio.shield(register)
        stdout, stderr = await asyncio.wait_for(process.communicate(stdin_data), timeout=timeout)
    except TimeoutError as exc:
        _kill_group(process.pid, platform.SIGKILL)
        await process.wait()
        raise SshError(
            f"SSH to {host} timed out.",  # words: draft
            kind="timeout",
        ) from exc
    except BaseException:
        _kill_group(process.pid, platform.SIGKILL)
        if process.returncode is None:
            with suppress(BaseException):
                await asyncio.shield(process.wait())
        raise
    finally:
        if register is not None:
            if register.done():
                _finish_registered(register, process.pid)
            else:
                register.add_done_callback(
                    lambda done, pid=process.pid: _finish_registered(done, pid)
                )
        else:
            CommandRegistry.shared().finished(process.pid)
    # Redact before slicing so long banners cannot hide markers or split a secret.
    err_full = words.clean_said(stderr.decode("utf-8", "replace"))
    err_text = err_full[-_STDERR_TAIL_BYTES:] if len(err_full) > _STDERR_TAIL_BYTES else err_full
    return SshResult(returncode=process.returncode or 0, stdout=stdout, stderr=err_text)


# ------------------------------------------------------------ length-framed JSON


def encode_frame(message: dict[str, Any]) -> bytes:
    payload = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if not payload or len(payload) > MAX_FRAME_BYTES:
        raise ValueError(f"Frame size {len(payload)} is out of bounds.")
    return FRAME_HEADER.pack(len(payload)) + payload


def _decode_payload(payload: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"Invalid JSON frame: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("JSON frame must be an object.")
    return parsed


def _check_frame_length(length: int) -> int:
    if length == 0 or length > MAX_FRAME_BYTES:
        raise ValueError(f"Invalid frame length: {length}.")
    return length


def _read_exact(stream: BinaryIO, count: int) -> bytes:
    chunks = bytearray()
    remaining = count
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks += chunk
        remaining -= len(chunk)
    return bytes(chunks)


def _selectable_fd(stream: BinaryIO) -> int | None:
    if not isinstance(stream, io.RawIOBase):
        return None
    try:
        fd = stream.fileno()
        if stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return fd
    except (AttributeError, OSError, io.UnsupportedOperation, ValueError):
        return None


def _has_words(fd: int) -> bool:
    """Whether a read would answer at once, the end included. Windows waits only for sockets, so there it looks into the pipe."""
    if not platform.IS_WINDOWS:
        return bool(select.select([fd], [], [], 0.1)[0])
    import _winapi
    import msvcrt

    try:
        if _winapi.PeekNamedPipe(msvcrt.get_osfhandle(fd), 0)[0]:
            return True
    except OSError:
        return True
    time.sleep(0.01)
    return False


def _read_exact_stop(
    stream: BinaryIO,
    count: int,
    fd: int | None,
    stop_event: threading.Event,
) -> bytes | None:
    if fd is None:
        return None if stop_event.is_set() else _read_exact(stream, count)
    chunks = bytearray()
    remaining = count
    while remaining > 0:
        if stop_event.is_set():
            return None
        try:
            readable = _has_words(fd)
        except InterruptedError:
            continue
        except (OSError, ValueError):
            break
        if not readable:
            continue
        try:
            chunk = os.read(fd, remaining)
        except (BlockingIOError, InterruptedError):
            continue
        except OSError:
            break
        if not chunk:
            break
        chunks.extend(chunk)
        remaining -= len(chunk)
    return bytes(chunks)


def read_frame_stop(
    stream: BinaryIO,
    stop_event: threading.Event | None,
) -> dict[str, Any] | None:
    if stop_event is None:
        return read_frame_sync(stream)
    fd = _selectable_fd(stream)
    header = _read_exact_stop(stream, FRAME_HEADER.size, fd, stop_event)
    if not header:
        return None
    if len(header) != FRAME_HEADER.size:
        raise ValueError("Truncated frame header.")
    (length,) = FRAME_HEADER.unpack(header)
    _check_frame_length(length)
    payload = _read_exact_stop(stream, length, fd, stop_event)
    if payload is None:
        return None
    if len(payload) != length:
        raise ValueError("Truncated frame payload.")
    return _decode_payload(payload)


def read_frame_sync(stream: BinaryIO) -> dict[str, Any] | None:
    header = _read_exact(stream, FRAME_HEADER.size)
    if not header:
        return None
    if len(header) != FRAME_HEADER.size:
        raise ValueError("Truncated frame header.")
    (length,) = FRAME_HEADER.unpack(header)
    _check_frame_length(length)
    payload = _read_exact(stream, length)
    if len(payload) != length:
        raise ValueError("Truncated frame payload.")
    return _decode_payload(payload)


def write_frame_sync(stream: BinaryIO, message: dict[str, Any]) -> None:
    data = encode_frame(message)
    view = memoryview(data)
    written = 0
    while written < len(view):
        count = stream.write(view[written:])
        if count is None:
            written = len(view)
        elif count <= 0:
            raise OSError("Short write to stdio stream.")
        else:
            written += count
    stream.flush()


async def read_frame(reader: asyncio.StreamReader) -> dict[str, Any] | None:
    try:
        header = await reader.readexactly(FRAME_HEADER.size)
    except asyncio.IncompleteReadError as exc:
        if not exc.partial:
            return None
        raise ValueError("Truncated frame header.") from exc
    (length,) = FRAME_HEADER.unpack(header)
    _check_frame_length(length)
    try:
        payload = await reader.readexactly(length)
    except asyncio.IncompleteReadError as exc:
        raise ValueError("Truncated frame payload.") from exc
    return _decode_payload(payload)


# ------------------------------------------------------------ stdio server


async def _run_asgi_http(
    app: ASGIApp,
    req_id: Any,
    message: dict[str, Any],
    *,
    token: str | None,
) -> dict[str, Any]:
    raw_target = message.get("path")
    method = str(message.get("method") or "GET").upper()
    if not isinstance(raw_target, str) or not raw_target.startswith("/"):
        return {"id": req_id, "type": "error", "message": "Invalid request path."}
    raw_path, _, query = raw_target.partition("?")
    try:
        raw_path_bytes = raw_path.encode("ascii")
        query_bytes = query.encode("ascii")
    except UnicodeEncodeError:
        return {"id": req_id, "type": "error", "message": "Request path must be ASCII."}

    body_b64 = message.get("body_b64") or ""
    if not isinstance(body_b64, str):
        return {"id": req_id, "type": "error", "message": "Invalid body encoding."}
    try:
        body = base64.b64decode(body_b64.encode("ascii"), validate=True) if body_b64 else b""
    except (UnicodeEncodeError, binascii.Error, ValueError):
        return {"id": req_id, "type": "error", "message": "Invalid base64 request body."}
    if len(body) > _MAX_HTTP_BODY_BYTES:
        return {"id": req_id, "type": "error", "message": "Request body is too large."}

    raw_headers = message.get("headers") or {}
    if not isinstance(raw_headers, dict):
        return {"id": req_id, "type": "error", "message": "Invalid headers object."}
    headers: list[tuple[bytes, bytes]] = []
    has_host = False
    for name, value in raw_headers.items():
        lower_name = str(name).lower()
        if token is not None and lower_name == "authorization":
            continue
        if lower_name == "host":
            has_host = True
        try:
            headers.append((lower_name.encode("latin-1"), str(value).encode("latin-1")))
        except UnicodeEncodeError:
            return {"id": req_id, "type": "error", "message": "Headers must be latin-1."}
    if not has_host:
        headers.append((b"host", b"stdio"))
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode("latin-1")))

    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "scheme": "http",
        "method": method,
        "path": unquote(raw_path),
        "raw_path": raw_path_bytes,
        "query_string": query_bytes,
        "headers": headers,
        "root_path": "",
        "server": ("stdio", 0),
        "client": ("127.0.0.1", 0),
        "stdio": True,
    }

    sent_body = False
    finished = asyncio.Event()
    status = 500
    response_headers: dict[str, str] = {}
    chunks = bytearray()
    too_large = False

    async def receive() -> Message:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        await finished.wait()
        return {"type": "http.disconnect"}

    async def send(event: Message) -> None:
        nonlocal status, response_headers, too_large
        event_type = event["type"]
        if event_type == "http.response.start":
            status = int(event["status"])
            response_headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in event.get("headers", [])
            }
        elif event_type == "http.response.body":
            part = event.get("body", b"")
            if len(chunks) + len(part) > _MAX_HTTP_BODY_BYTES:
                too_large = True
                finished.set()
                raise ValueError("Response body exceeds stdio frame limit.")
            chunks.extend(part)
            if not event.get("more_body", False):
                finished.set()

    try:
        await app(scope, receive, send)
    except Exception as exc:
        if too_large:
            return {"id": req_id, "type": "error", "message": "Response body is too large."}
        # Exception text can quote request values or secrets.
        logger.error("Stdio request failed: %s", type(exc).__name__)
        return {"id": req_id, "type": "error", "message": f"Request failed: {type(exc).__name__}"}
    finally:
        finished.set()

    return {
        "id": req_id,
        "type": "http_response",
        "status": status,
        "headers": response_headers,
        "body_b64": base64.b64encode(bytes(chunks)).decode("ascii"),
    }


async def serve_stdio(
    app: ASGIApp,
    *,
    token: str | None = None,
    reader: BinaryIO | None = None,
    writer: BinaryIO | None = None,
    stop_event: threading.Event | None = None,
) -> int:
    """Serve length-framed JSON requests over stdin and stdout until EOF or shutdown."""
    in_stream = sys.stdin.buffer if reader is None else reader
    out_stream = sys.stdout.buffer if writer is None else writer
    write_lock = asyncio.Lock()
    tasks: set[asyncio.Task[None]] = set()
    pipe_broken = False

    async def reply(payload: dict[str, Any]) -> bool:
        nonlocal pipe_broken
        async with write_lock:
            if pipe_broken:
                return False
            try:
                await asyncio.to_thread(write_frame_sync, out_stream, payload)
                return True
            except (BrokenPipeError, OSError):
                pipe_broken = True
                return False

    async def handle_http(req_id: Any, message: dict[str, Any]) -> None:
        response = await _run_asgi_http(app, req_id, message, token=token)
        await reply(response)

    try:
        while not pipe_broken and not (stop_event is not None and stop_event.is_set()):
            try:
                frame = await asyncio.to_thread(read_frame_stop, in_stream, stop_event)
            except ValueError as exc:
                await reply({"id": None, "type": "error", "message": str(exc)})
                return 1
            if frame is None:
                return 0
            req_id = frame.get("id")
            msg_type = frame.get("type")
            if msg_type == "ping":
                if not await reply({"id": req_id, "type": "pong", "version": __version__}):
                    return 0
            elif msg_type == "shutdown":
                await reply({"id": req_id, "type": "shutdown_ok"})
                return 0
            elif msg_type == "http":
                task = asyncio.create_task(handle_http(req_id, frame))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
            else:
                await reply({"id": req_id, "type": "error", "message": f"Unknown frame type: {msg_type}."})
        return 0
    finally:
        for task in list(tasks):
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


# ------------------------------------------------------------ stdio client


class SshStdioClient:
    """Client talking length-framed JSON to a remote helper over `ssh -T ... --stdio`."""

    def __init__(
        self,
        host: str,
        *,
        version: str = __version__,
        ssh_binary: str = SSH_BINARY,
    ) -> None:
        self.host = validate_host(host)
        self.version = _validate_stdio_version(version)
        self._ssh_binary = ssh_binary
        self._process: asyncio.subprocess.Process | None = None
        self._register_task: asyncio.Task[None] | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr = bytearray()
        self._write_lock = asyncio.Lock()
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._next_id = 0
        self._closing = False

    async def __aenter__(self) -> SshStdioClient:
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    async def start(self) -> None:
        if self._process is not None:
            return
        argv = build_ssh_argv(
            self.host,
            build_stdio_command(self.version),
            ssh_binary=self._ssh_binary,
        )
        try:
            process = await asyncio.create_subprocess_exec(
                *startable(argv, ssh_env()["PATH"]),
                env=ssh_env(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **own_group(),
            )
        except OSError as exc:
            raise SshError(
                f"Couldn’t start SSH: {system_reason(exc)}.",  # words: draft
                kind="command_failed",
            ) from exc
        self._process = process
        try:
            register = asyncio.create_task(
                asyncio.to_thread(CommandRegistry.shared().started, process.pid)
            )
            self._register_task = register
            _track_task(register)
            await asyncio.shield(register)
            self._stderr_task = asyncio.create_task(self._read_stderr())
            self._reader_task = asyncio.create_task(self._read_stdout())
        except BaseException:
            await self._abort_process(process)
            raise

    async def _read_stderr(self) -> None:
        assert self._process is not None and self._process.stderr is not None
        while chunk := await self._process.stderr.read(4096):
            self._stderr += chunk
            del self._stderr[:-_STDERR_TAIL_BYTES]

    async def _read_stdout(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        cause: Exception | None = None
        try:
            while (frame := await read_frame(self._process.stdout)) is not None:
                req_id = frame.get("id")
                if isinstance(req_id, int) and (future := self._pending.get(req_id)) is not None:
                    if not future.done():
                        future.set_result(frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            cause = exc
        finally:
            await self._fail_pending(cause)

    async def _exit_error(self, cause: Exception | None = None) -> SshError:
        stderr_text = ""
        returncode: int | None = None
        if self._process is not None and not self._closing:
            with suppress(TimeoutError):
                await asyncio.wait_for(self._process.wait(), timeout=0.5)
            returncode = self._process.returncode
            if self._stderr_task is not None:
                with suppress(TimeoutError, Exception):
                    await asyncio.wait_for(asyncio.shield(self._stderr_task), timeout=0.5)
            stderr_text = self._stderr.decode("utf-8", "replace")
        if self._closing:
            return SshError("SSH connection closed.", kind="closed")  # words: draft
        if stderr_text.strip() or (returncode is not None and returncode != 0):
            return classify_ssh_error(self.host, returncode, stderr_text)
        if cause is not None:
            return SshError(f"SSH connection error: {cause}", kind="protocol")  # words: draft
        return SshError(f"SSH connection to {self.host} closed.", kind="closed")  # words: draft

    async def _fail_pending(self, cause: Exception | None = None) -> None:
        error = await self._exit_error(cause)
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)

    async def _send(self, message: dict[str, Any], *, wrote: list[bool] | None = None) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise SshError("SSH connection isn’t open.", kind="closed")  # words: draft
        data = encode_frame(message)
        async with self._write_lock:
            if self._process is not process or process.stdin is None:
                raise SshError("SSH connection isn’t open.", kind="closed")  # words: draft
            if wrote is not None:
                wrote[0] = True
            try:
                process.stdin.write(data)
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise await self._exit_error(exc) from exc
            except BaseException:
                # Close the pipe so a partial frame cannot corrupt later requests.
                if not process.stdin.is_closing():
                    with suppress(OSError):
                        process.stdin.close()
                _kill_group(process.pid, platform.SIGKILL)
                raise

    async def call(self, message: dict[str, Any], *, timeout: float = 30.0) -> dict[str, Any]:
        process = self._process
        if process is None:
            raise SshError("SSH connection isn’t open.", kind="closed")  # words: draft
        self._next_id += 1
        req_id = self._next_id
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = future
        sending = True
        wrote = [False]
        try:
            async with asyncio.timeout(timeout):
                await self._send({**message, "id": req_id}, wrote=wrote)
                sending = False
                return await future
        except TimeoutError as exc:
            if sending and wrote[0]:
                self._closing = True
                await self._abort_process(process)
            raise SshError(f"SSH request to {self.host} timed out.", kind="timeout") from exc  # words: draft
        finally:
            self._pending.pop(req_id, None)

    async def ping(self, *, timeout: float = 10.0) -> dict[str, Any]:
        reply = await self.call({"type": "ping"}, timeout=timeout)
        if reply.get("type") != "pong":
            raise SshError(str(reply.get("message") or "Unexpected SSH ping reply."), kind="protocol")
        return reply

    async def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, str], bytes]:
        if len(body) > _MAX_HTTP_BODY_BYTES:
            raise SshError("Request body is too large.", kind="protocol")
        reply = await self.call(
            {
                "type": "http",
                "method": method.upper(),
                "path": path,
                "headers": headers or {},
                "body_b64": base64.b64encode(body).decode("ascii") if body else "",
            },
            timeout=timeout,
        )
        if reply.get("type") == "error":
            raise SshError(str(reply.get("message") or "Remote request failed."), kind="protocol")
        if reply.get("type") != "http_response":
            raise SshError("Unexpected SSH response frame.", kind="protocol")
        try:
            raw_b64 = str(reply.get("body_b64") or "")
            resp_body = base64.b64decode(raw_b64.encode("ascii"), validate=True) if raw_b64 else b""
            status = int(reply["status"])
        except (KeyError, TypeError, ValueError, UnicodeEncodeError, binascii.Error) as exc:
            raise SshError("Invalid SSH response frame.", kind="protocol") from exc
        resp_headers = {str(k): str(v) for k, v in dict(reply.get("headers") or {}).items()}
        return status, resp_headers, resp_body

    async def _abort_process(self, process: asyncio.subprocess.Process) -> None:
        if self._process is process:
            self._process = None
        if process.stdin is not None and not process.stdin.is_closing():
            with suppress(OSError):
                process.stdin.close()
        try:
            for sig in (None, signal.SIGTERM, platform.SIGKILL):
                if sig is not None:
                    _kill_group(process.pid, sig)
                try:
                    await asyncio.wait_for(process.wait(), timeout=1.5)
                    break
                except TimeoutError:
                    continue
        finally:
            if process.returncode is None:
                _kill_group(process.pid, platform.SIGKILL)
            register, self._register_task = self._register_task, None
            if register is not None:
                if register.done():
                    _finish_registered(register, process.pid)
                else:
                    register.add_done_callback(
                        lambda done, pid=process.pid: _finish_registered(done, pid)
                    )
            else:
                CommandRegistry.shared().finished(process.pid)
            tasks = [t for t in (self._reader_task, self._stderr_task) if t is not None]
            self._reader_task = None
            self._stderr_task = None
            for task in tasks:
                task.cancel()
            error = SshError("SSH connection closed.", kind="closed")  # words: draft
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(error)
            self._pending.clear()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        process = self._process
        if process is None:
            return
        self._closing = True
        try:
            if process.returncode is None and process.stdin is not None and not process.stdin.is_closing():
                with suppress(Exception):
                    await asyncio.wait_for(self.call({"type": "shutdown"}, timeout=1.0), timeout=1.0)
        finally:
            await self._abort_process(process)
