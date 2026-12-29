"""Stdlib PTY manager with secret-scrubbed streaming output, idle echo flush, and capped logs."""

from __future__ import annotations

import asyncio
import base64
import codecs
import errno
import logging
import os
import re
import select
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import weakref

try:
    import fcntl
    import pty
    import termios
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
    pty = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]
from collections import deque
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import words
from .config import get_db_path
from .db import utc_now
from .files import text as texts
from .files.hiding import Stream, Values, looks_secret, without_secrets
from .files.net import get_global_values
from .files.where import LARGEST, files_with_keys
from .git_run import GitProblem, ask

logger = logging.getLogger(__name__)

MAX_TERMINALS_PER_SESSION = 12
MAX_LOG_BYTES = 2 * 1024 * 1024
DEFAULT_LOG_TAIL_BYTES = 262_144
IDLE_FLUSH_SECONDS = 0.15
SECRET_REFRESH_SECONDS = 2.0
DEFAULT_COLS = 80
DEFAULT_ROWS = 24
MIN_COLS = 1
MAX_COLS = 500
MIN_ROWS = 1
MAX_ROWS = 200
MAX_EXCERPT_CHARS = 16_384
DEFAULT_EXCERPT_LINES = 40
TERMINATE_TIMEOUT_SECONDS = 1.0
TERMINAL_BEGIN = "<terminal_output>"
TERMINAL_END = "</terminal_output>"

_IS_ELSEWHERE = 0x40000000
_MOST_FOLDERS = 40
_READ_CHUNK_BYTES = 65_536
_SUBSCRIBER_QUEUE_SIZE = 1024
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]+$")
_END_TAG = re.compile(r"<(/\s*terminal_output\b)", re.IGNORECASE)
_STRIPPED_ENV_PREFIXES = ("HYPERGRAVITY_", "CLAUDE_CODE_", "CLAUDE_AGENT_")
_STRIPPED_ENV_KEYS = frozenset({"CLAUDECODE", "CLAUDE_EFFORT", "CLAUDE_PID"})
_PTY_TRAMPOLINE = (
    "import fcntl, os, sys, termios; "
    "os.setsid(); "
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "os.execve(sys.argv[1], sys.argv[1:], os.environ)"
)


class TerminalError(RuntimeError):
    """Base error for PTY management failures."""


class TooManyTerminals(TerminalError):
    """Raised when a session tries to open more than 12 active PTYs."""


class NoSuchTerminal(LookupError):
    """Raised when a terminal ID has neither a live PTY nor a persisted log."""


@dataclass(frozen=True)
class TerminalInfo:
    id: str
    session_id: str
    cwd: str
    title: str
    cols: int
    rows: int
    status: str
    exit_code: int | None
    log_path: str
    is_history: bool
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "cwd": self.cwd,
            "title": self.title,
            "cols": self.cols,
            "rows": self.rows,
            "status": self.status,
            "exit_code": self.exit_code,
            "log_path": self.log_path,
            "is_history": self.is_history,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def validate_id(value: str, label: str = "id") -> str:
    if not value or value in (".", "..") or _SAFE_ID.fullmatch(value) is None:
        raise ValueError(f"Invalid {label}.")
    return value


def clamp_size(cols: int, rows: int) -> tuple[int, int]:
    return (
        max(MIN_COLS, min(MAX_COLS, int(cols))),
        max(MIN_ROWS, min(MAX_ROWS, int(rows))),
    )


def neutralize_end_tag(text: str) -> str:
    return _END_TAG.sub(r"<\\\1", text)


def encode_output_frame(text: str) -> dict[str, str]:
    return {"type": "output", "data": base64.b64encode(text.encode("utf-8")).decode("ascii")}


def decode_input_frame(data_b64: str) -> bytes:
    return base64.b64decode(data_b64, validate=True)


def resolve_shell(shell: str | None = None) -> str:
    chosen = shell or os.environ.get("SHELL") or "/bin/zsh"
    if os.path.isabs(chosen) and os.path.isfile(chosen) and os.access(chosen, os.X_OK):
        return chosen
    if os.path.isfile("/bin/zsh") and os.access("/bin/zsh", os.X_OK):
        return "/bin/zsh"
    return "/bin/sh"


def terminal_env(
    cwd: str | Path,
    project_root: str | Path | None = None,
    *,
    base: Mapping[str, str] | None = None,
) -> dict[str, str]:
    source = os.environ if base is None else base
    env = {
        key: value
        for key, value in source.items()
        if not key.startswith(_STRIPPED_ENV_PREFIXES) and key not in _STRIPPED_ENV_KEYS
    }
    cwd_str = str(cwd)
    env["T3CODE_PROJECT_ROOT"] = str(project_root) if project_root is not None else cwd_str
    env["T3CODE_WORKTREE_PATH"] = cwd_str
    env["PWD"] = cwd_str
    if not env.get("TERM") or env.get("TERM") == "dumb":
        env["TERM"] = "xterm-256color"
    env.setdefault("COLORTERM", "truecolor")
    env.setdefault("LANG", "en_US.UTF-8")
    return env


def _set_winsize(fd: int, rows: int, cols: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _skip_utf8_continuation(data: bytes) -> bytes:
    start = 0
    while start < len(data) and start < 3 and (data[start] & 0xC0) == 0x80:
        start += 1
    return data[start:]


def _make_private_dir(path: Path, *, chmod_existing: bool = False) -> None:
    existed = path.exists()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not existed or chmod_existing:
        os.chmod(path, 0o700)


def _ensure_log_file(path: Path) -> int:
    if path.is_symlink():
        raise ValueError("Refusing symlink terminal log.")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        about = os.fstat(fd)
        if not stat.S_ISREG(about.st_mode):
            raise ValueError("Terminal log path is not a regular file.")
        os.fchmod(fd, 0o600)
        return about.st_size
    finally:
        os.close(fd)


def _write_ring_log_atomic(path: Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        os.close(fd)
        fd = -1
        os.replace(tmp_path, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def _read_file_tail(path: Path, max_bytes: int) -> bytes:
    if max_bytes <= 0:
        return b""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return b""
    try:
        about = os.fstat(fd)
        if not stat.S_ISREG(about.st_mode):
            return b""
        if about.st_size > max_bytes:
            os.lseek(fd, about.st_size - max_bytes, os.SEEK_SET)
        chunks: list[bytes] = []
        remaining = max_bytes
        while remaining > 0 and (piece := os.read(fd, min(remaining, _READ_CHUNK_BYTES))):
            chunks.append(piece)
            remaining -= len(piece)
        raw = b"".join(chunks)
        return _skip_utf8_continuation(raw) if about.st_size > max_bytes else raw
    finally:
        os.close(fd)


def _read_secret_file(path: str, known_mark: tuple[int, int, int] | None) -> tuple[tuple[int, int, int], str] | None:
    try:
        about = os.stat(path)
        mark = (about.st_mtime_ns, about.st_size, about.st_ino)
        if known_mark == mark or about.st_size > LARGEST or not stat.S_ISREG(about.st_mode):
            return None
        if getattr(about, "st_flags", 0) & _IS_ELSEWHERE:
            return None
        with open(path, "rb") as handle:
            data = handle.read(LARGEST)
        return mark, texts.read(data)[0]
    except (OSError, texts.NotText):
        return None


def _read_changed_in_folders(
    folders: list[str], known_marks: dict[str, tuple[int, int, int]]
) -> list[tuple[str, tuple[int, int, int], str]]:
    updates: list[tuple[str, tuple[int, int, int], str]] = []
    seen: set[str] = set()
    for folder in folders:
        try:
            with os.scandir(folder) as entries:
                paths = [entry.path for entry in entries if looks_secret(entry.name)]
        except OSError:
            continue
        for path in paths:
            if path in seen:
                continue
            seen.add(path)
            result = _read_secret_file(path, known_marks.get(path))
            if result is not None:
                updates.append((path, result[0], result[1]))
    return updates


def _shared_mark(shared: Values) -> tuple[int, int]:
    version = getattr(shared, "version", None)
    return id(shared), version if version is not None else len(shared._names)


def _iso_from_timestamp(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_excerpt(body: str) -> str:
    return f"{TERMINAL_BEGIN}\n{body}\n{TERMINAL_END}" if body else f"{TERMINAL_BEGIN}{TERMINAL_END}"


def _last_lines(text: str, count: int) -> str:
    if count <= 0:
        return ""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return "\n".join(line[:-1] if line.endswith("\r") else line for line in lines[-count:])


def _snapshot_values(source: Values) -> Values:
    snap = Values()
    snap.merge(source)
    return snap


async def _read_scrubbed_log(
    log_path: Path, tracker: _SecretTracker, max_log_bytes: int, tail_bytes: int
) -> bytes:
    tail = max(0, int(tail_bytes))
    await tracker.refresh(force=True)
    if tail == 0:
        return b""
    snapshot = _snapshot_values(tracker.values)

    def _work() -> bytes:
        raw = _read_file_tail(log_path, max_log_bytes)
        if not raw:
            return b""
        scrubbed = snapshot.out_of(raw.decode("utf-8", errors="replace")).encode("utf-8")
        if len(scrubbed) > tail:
            return _skip_utf8_continuation(scrubbed[-tail:])
        return scrubbed

    return await asyncio.to_thread(_work)


async def _build_excerpt(
    log_path: Path,
    tracker: _SecretTracker,
    max_log_bytes: int,
    *,
    text: str | None = None,
    lines: int = DEFAULT_EXCERPT_LINES,
) -> str:
    await tracker.refresh(force=True)
    snapshot = _snapshot_values(tracker.values)
    count = max(0, int(lines))

    def _work() -> str:
        if text is None or text == "":
            if count == 0:
                source = ""
            else:
                raw = _read_file_tail(log_path, max_log_bytes)
                source = _last_lines(raw.decode("utf-8", errors="replace"), count)
        else:
            source = text
        scrubbed = without_secrets(snapshot.out_of(source))
        neutralized = neutralize_end_tag(scrubbed)
        body = neutralized[-MAX_EXCERPT_CHARS:] if len(neutralized) > MAX_EXCERPT_CHARS else neutralized
        return _format_excerpt(body)

    return await asyncio.to_thread(_work)


class _SecretTracker:
    def __init__(self, roots: list[str], *, refresh_seconds: float = SECRET_REFRESH_SECONDS) -> None:
        self.values = Values()
        self._roots = list(dict.fromkeys(roots))
        self.folders: set[str] = set(self._roots)
        self._refresh_seconds = refresh_seconds
        self._read_marks: dict[str, tuple[int, int, int]] = {}
        self._last_refresh = 0.0
        self._shared_mark: tuple[int, int] | None = None

    def sync_shared(self, *, force: bool = False) -> None:
        shared = get_global_values()
        if shared is None:
            return
        mark = _shared_mark(shared)
        if not force and mark == self._shared_mark:
            return
        self._shared_mark = mark
        self.values.merge(shared)

    def _apply_updates(self, updates: list[tuple[str, tuple[int, int, int], str]]) -> None:
        for path, mark, content in updates:
            self._read_marks[path] = mark
            self.values.learn(path, content)

    def mark_refreshed(self) -> None:
        self._last_refresh = time.monotonic()

    def needs_refresh(self) -> bool:
        return (time.monotonic() - self._last_refresh) >= self._refresh_seconds

    async def discover_roots(self) -> None:
        new_folders: set[str] = set()
        for root in self._roots:
            if not os.path.isdir(root):
                continue
            new_folders.add(root)
            try:
                top = await ask(root, "rev-parse", "--show-toplevel")
                scan_root = top if top and os.path.isdir(top) else root
                new_folders.add(scan_root)
                kept = await files_with_keys(scan_root)
            except (OSError, GitProblem) as exc:
                logger.warning("Failed to scan secret files in %s: %s", root, exc)
                continue
            for rel in kept.paths[:_MOST_FOLDERS]:
                new_folders.add(os.path.dirname(os.path.join(scan_root, rel)))
        self.folders |= new_folders
        updates = await asyncio.to_thread(_read_changed_in_folders, sorted(self.folders), dict(self._read_marks))
        self._apply_updates(updates)

    async def refresh(self, *, force: bool = False) -> None:
        self.sync_shared(force=force)
        if not force and not self.needs_refresh():
            return
        self.mark_refreshed()
        await self.discover_roots()


class TerminalSession:
    def __init__(
        self,
        *,
        terminal_id: str,
        session_id: str,
        cwd: str,
        project_root: str | None,
        title: str,
        cols: int,
        rows: int,
        log_path: Path,
        shell_path: str,
        setup_command: str | None = None,
        setup_path: str | None = None,
        tracker: _SecretTracker,
        loop: asyncio.AbstractEventLoop,
        max_log_bytes: int = MAX_LOG_BYTES,
        idle_flush_seconds: float = IDLE_FLUSH_SECONDS,
    ) -> None:
        self.id = terminal_id
        self.session_id = session_id
        self.cwd = cwd
        self.project_root = project_root
        self.title = title
        self.cols = cols
        self.rows = rows
        self.log_path = log_path
        self.status = "running"
        self.exit_code: int | None = None
        self.created_at = utc_now()
        self.updated_at = self.created_at

        self._tracker = tracker
        self._stream = Stream(tracker.values)
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._loop = loop
        self._max_log_bytes = max_log_bytes
        self._idle_flush_seconds = idle_flush_seconds
        self._log_bytes = _ensure_log_file(log_path)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._flush_handle: asyncio.TimerHandle | None = None
        self._refresh_task: asyncio.Task[None] | None = None
        self._pending_chunks: deque[bytes] = deque()
        self._eof_task: asyncio.Task[None] | None = None
        self._close_lock = asyncio.Lock()
        self._write_lock = threading.Lock()
        self._write_buf = bytearray()
        self._stop_reader = False
        self._removing_log = False
        self._io_closed = False
        self._exit_sent = False

        self._setup_folder = tempfile.TemporaryDirectory(prefix="setup-") if setup_command else None
        if self._setup_folder:
            self.cwd = cwd = self._setup_folder.name
        wake_r: int | None = None
        wake_w: int | None = None
        master_fd: int | None = None
        slave_fd: int | None = None
        proc: subprocess.Popen[bytes] | None = None
        try:
            wake_r, wake_w = os.pipe()
            os.set_blocking(wake_r, False)
            os.set_blocking(wake_w, False)
            master_fd, slave_fd = pty.openpty()
            _set_winsize(slave_fd, rows, cols)
            env = terminal_env(cwd, project_root)
            args = ["-l"]
            if setup_command:
                args = ["-o", "pipefail", "-c", setup_command]
                env = {k: env[k] for k in ("HOME", "USER", "LANG", "TERM", "TMPDIR") if k in env}
                env["PATH"] = setup_path or os.defpath
            # Spawn a minimal trampoline without `preexec_fn` so the parent stays on `posix_spawn`.
            proc = subprocess.Popen(
                [sys.executable, "-S", "-c", _PTY_TRAMPOLINE, shell_path, *args],
                cwd=cwd,
                env=env,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                close_fds=True,
            )
            os.close(slave_fd)
            slave_fd = None
            os.set_blocking(master_fd, False)
        except BaseException:
            if slave_fd is not None:
                os.close(slave_fd)
            if master_fd is not None:
                os.close(master_fd)
            if wake_r is not None:
                os.close(wake_r)
            if wake_w is not None:
                os.close(wake_w)
            if proc is not None and proc.returncode is None:
                with suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with suppress(subprocess.TimeoutExpired, OSError):
                    proc.wait(timeout=1.0)
            if self._setup_folder is not None:
                with suppress(OSError):
                    self._setup_folder.cleanup()
            raise

        self._wake_r: int | None = wake_r
        self._wake_w: int | None = wake_w
        self._master_fd: int | None = master_fd
        self._proc = proc
        self._thread = threading.Thread(
            target=self._reader_main,
            name=f"pty-{terminal_id[:8]}",
            daemon=True,
        )
        self._thread.start()

    @property
    def is_history(self) -> bool:
        return self.status != "running"

    def info(self) -> TerminalInfo:
        return TerminalInfo(
            id=self.id,
            session_id=self.session_id,
            cwd=self.cwd,
            title=self.title,
            cols=self.cols,
            rows=self.rows,
            status=self.status,
            exit_code=self.exit_code,
            log_path=str(self.log_path),
            is_history=self.is_history,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=_SUBSCRIBER_QUEUE_SIZE)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def write(self, data: bytes) -> None:
        if not data or self._io_closed or self.status != "running":
            return
        should_wake = False
        with self._write_lock:
            if self._master_fd is None:
                return
            if not self._write_buf:
                try:
                    sent = os.write(self._master_fd, data)
                    if sent >= len(data):
                        return
                    data = data[sent:]
                except (BlockingIOError, InterruptedError):
                    pass
                except OSError:
                    return
            self._write_buf.extend(data)
            should_wake = True
        if should_wake:
            self._wake()

    def resize(self, cols: int, rows: int) -> None:
        new_cols, new_rows = clamp_size(cols, rows)
        self.cols, self.rows = new_cols, new_rows
        self.updated_at = utc_now()
        with self._write_lock:
            fd = self._master_fd
            if fd is None:
                return
            with suppress(OSError):
                _set_winsize(fd, new_rows, new_cols)

    async def refresh_secrets(self, *, force: bool = False) -> None:
        await self._tracker.refresh(force=force)

    async def read_log(self, tail_bytes: int = DEFAULT_LOG_TAIL_BYTES) -> bytes:
        return await _read_scrubbed_log(self.log_path, self._tracker, self._max_log_bytes, tail_bytes)

    async def excerpt(self, *, text: str | None = None, lines: int = DEFAULT_EXCERPT_LINES) -> str:
        return await _build_excerpt(self.log_path, self._tracker, self._max_log_bytes, text=text, lines=lines)

    async def close(self, *, remove_log: bool = False) -> int | None:
        if remove_log:
            self._removing_log = True
            self._pending_chunks.clear()
        self._cancel_flush()
        async with self._close_lock:
            current_task = asyncio.current_task()
            if self._eof_task is not None and self._eof_task is not current_task:
                self._eof_task.cancel()
                with suppress(asyncio.CancelledError):
                    await self._eof_task
                self._eof_task = None
            await self._terminate_process()
            await self._stop_reader_thread()
            await asyncio.sleep(0)
            await self._await_or_cancel_refresh(wait_seconds=0.0 if self._removing_log else 2.0)
            if not self._removing_log:
                self._drain_pending_chunks()
                self._flush_final()
            self._finish_status()
            self._close_fds()
            if self._removing_log:
                with suppress(OSError):
                    self.log_path.unlink(missing_ok=True)
                self._log_bytes = 0
            return self.exit_code

    def _wake(self) -> None:
        wake_w = self._wake_w
        if wake_w is None:
            return
        with suppress(BlockingIOError, OSError):
            os.write(wake_w, b"\x01")

    def _reader_main(self) -> None:
        master_fd, wake_r = self._master_fd, self._wake_r
        if master_fd is None or wake_r is None:
            return
        poller = select.poll()
        poller.register(wake_r, select.POLLIN)
        master_events = select.POLLIN
        poller.register(master_fd, master_events)
        unexpected_exit = False
        try:
            while True:
                with self._write_lock:
                    want_write = bool(self._write_buf)
                desired = select.POLLIN | select.POLLOUT if want_write else select.POLLIN
                if desired != master_events:
                    poller.modify(master_fd, desired)
                    master_events = desired
                try:
                    events = poller.poll()
                except InterruptedError:
                    continue
                except (OSError, ValueError):
                    unexpected_exit = True
                    break
                stop = False
                for fd, revents in events:
                    if fd == wake_r:
                        with suppress(BlockingIOError, OSError):
                            os.read(wake_r, 4096)
                        if self._stop_reader:
                            stop = True
                    elif fd == master_fd:
                        if revents & select.POLLOUT:
                            with self._write_lock:
                                if self._write_buf:
                                    try:
                                        sent = os.write(master_fd, self._write_buf)
                                        del self._write_buf[:sent]
                                    except (BlockingIOError, InterruptedError):
                                        pass
                                    except OSError:
                                        self._write_buf.clear()
                        if revents & (select.POLLIN | select.POLLHUP | select.POLLERR | select.POLLNVAL):
                            try:
                                chunk = os.read(master_fd, _READ_CHUNK_BYTES)
                            except (BlockingIOError, InterruptedError):
                                continue
                            except OSError:
                                chunk = b""
                            if not chunk:
                                with suppress(RuntimeError):
                                    self._loop.call_soon_threadsafe(self._schedule_eof)
                                return
                            with suppress(RuntimeError):
                                self._loop.call_soon_threadsafe(self._handle_chunk, chunk)
                if stop:
                    return
        finally:
            if unexpected_exit or not self._stop_reader:
                with suppress(RuntimeError):
                    self._loop.call_soon_threadsafe(self._schedule_eof)

    def _schedule_eof(self) -> None:
        if self._io_closed or self._eof_task is not None:
            return
        self._eof_task = self._loop.create_task(self._handle_eof())

    async def _handle_eof(self) -> None:
        self._cancel_flush()
        async with self._close_lock:
            if self._proc.returncode is None:
                with suppress(TimeoutError, subprocess.TimeoutExpired, OSError):
                    await asyncio.wait_for(asyncio.to_thread(self._proc.wait, 2.0), 2.5)
            await self._stop_reader_thread()
            await self._await_or_cancel_refresh(wait_seconds=0.0 if self._removing_log else 5.0)
            if not self._removing_log:
                self._drain_pending_chunks()
                self._flush_final()
            self._finish_status()
            self._close_fds()

    def _handle_chunk(self, data: bytes) -> None:
        if self._io_closed or self._removing_log:
            return
        if self._refresh_task is not None and not self._refresh_task.done():
            self._pending_chunks.append(data)
            return
        if self._tracker.needs_refresh():
            self._pending_chunks.append(data)
            self._tracker.mark_refreshed()
            self._refresh_task = self._loop.create_task(self._run_refresh_and_drain())
            return
        self._tracker.sync_shared()
        self._process_chunk(data)

    async def _run_refresh_and_drain(self) -> None:
        try:
            await self._tracker.discover_roots()
            self._tracker.sync_shared()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Failed to refresh terminal secrets: %s", exc)
        finally:
            self._refresh_task = None
        self._drain_pending_chunks()

    def _drain_pending_chunks(self) -> None:
        if self._io_closed or self._removing_log:
            self._pending_chunks.clear()
            return
        while self._pending_chunks:
            self._process_chunk(self._pending_chunks.popleft())

    def _process_chunk(self, data: bytes) -> None:
        text = self._decoder.decode(data, final=False)
        if not text:
            return
        emitted = self._stream.next(text)
        if emitted:
            self._emit_output(emitted)
        self._cancel_flush()
        if self._stream._kept or self._stream._tail_kept:
            self._flush_handle = self._loop.call_later(self._idle_flush_seconds, self._on_idle_flush)

    def _on_idle_flush(self) -> None:
        self._flush_handle = None
        if self._io_closed or self._removing_log or self._pending_chunks:
            return
        self._tracker.sync_shared()
        flushed = self._stream.flush_idle()
        if flushed:
            self._emit_output(flushed)

    def _flush_final(self) -> None:
        tail = self._decoder.decode(b"", final=True)
        out = (self._stream.next(tail) if tail else "") + self._stream.rest()
        if out:
            self._emit_output(out)

    def _cancel_flush(self) -> None:
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None

    def _emit_output(self, text: str) -> None:
        self._append_log(text.encode("utf-8"))
        self._broadcast(encode_output_frame(text))
        self.updated_at = utc_now()

    def _append_log(self, chunk: bytes) -> None:
        if self._removing_log or not chunk:
            return
        try:
            watermark = max(1, (self._max_log_bytes * 3) // 4)
            if len(chunk) >= self._max_log_bytes:
                trimmed = _skip_utf8_continuation(chunk[-watermark:])
                _write_ring_log_atomic(self.log_path, trimmed)
                self._log_bytes = len(trimmed)
                return
            if self._log_bytes + len(chunk) > self._max_log_bytes:
                # Compact to 3/4 capacity so steady output rewrites once per quarter log.
                existing = _read_file_tail(self.log_path, self._max_log_bytes)
                combined = existing + chunk
                trimmed = _skip_utf8_continuation(combined[-watermark:])
                _write_ring_log_atomic(self.log_path, trimmed)
                self._log_bytes = len(trimmed)
                return
            fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            try:
                os.fchmod(fd, 0o600)
                view = memoryview(chunk)
                while view:
                    view = view[os.write(fd, view) :]
            finally:
                os.close(fd)
            self._log_bytes += len(chunk)
        except OSError as exc:
            logger.warning("Failed to write terminal log %s: %s", self.log_path, exc)

    def _broadcast(self, frame: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with suppress(asyncio.QueueFull):
                queue.put_nowait(frame)

    def _finish_status(self) -> None:
        self.status = "exited"
        self.exit_code = self._proc.returncode
        if self._setup_folder:
            with suppress(OSError):
                self._setup_folder.cleanup()
        self.updated_at = utc_now()
        if not self._exit_sent:
            self._exit_sent = True
            self._broadcast({"type": "exit", "code": self.exit_code})

    def _target_pgids(self) -> list[int]:
        pgids = [self._proc.pid]
        with self._write_lock:
            fd = self._master_fd
            if fd is not None:
                with suppress(OSError):
                    fg_pgid = os.tcgetpgrp(fd)
                    if fg_pgid > 0 and fg_pgid != self._proc.pid:
                        pgids.append(fg_pgid)
        return pgids

    async def _terminate_process(self) -> None:
        if self._proc.returncode is not None:
            return
        # Interactive shells ignore SIGTERM; SIGHUP ends them promptly and propagates to child jobs.
        for sig, timeout in ((signal.SIGHUP, TERMINATE_TIMEOUT_SECONDS), (signal.SIGKILL, 1.0)):
            if self._proc.returncode is not None:
                return
            for pgid in self._target_pgids():
                try:
                    os.killpg(pgid, sig)
                except ProcessLookupError:
                    # Handle the brief window before the trampoline calls `os.setsid()`.
                    if pgid == self._proc.pid:
                        with suppress(ProcessLookupError, PermissionError, OSError):
                            os.kill(self._proc.pid, sig)
                except (PermissionError, OSError):
                    pass
            with suppress(TimeoutError, subprocess.TimeoutExpired, OSError):
                await asyncio.wait_for(asyncio.to_thread(self._proc.wait, timeout), timeout + 0.5)

    async def _stop_reader_thread(self) -> None:
        self._stop_reader = True
        self._wake()
        if self._thread.is_alive():
            await asyncio.to_thread(self._thread.join, 2.0)

    async def _await_or_cancel_refresh(self, *, wait_seconds: float) -> None:
        task = self._refresh_task
        if task is None or task.done():
            self._refresh_task = None
            return
        if wait_seconds > 0:
            try:
                await asyncio.wait_for(asyncio.shield(task), wait_seconds)
                self._refresh_task = None
                return
            except TimeoutError:
                pass
            except asyncio.CancelledError:
                self._refresh_task = None
                raise
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        self._refresh_task = None

    def _close_fds(self) -> None:
        self._io_closed = True
        with self._write_lock:
            self._write_buf.clear()
            master_fd, self._master_fd = self._master_fd, None
        wake_r, self._wake_r = self._wake_r, None
        wake_w, self._wake_w = self._wake_w, None
        for fd in (master_fd, wake_r, wake_w):
            if fd is not None:
                with suppress(OSError):
                    os.close(fd)


class TerminalManager:
    def __init__(
        self,
        *,
        logs_dir: Path | None = None,
        max_per_session: int = MAX_TERMINALS_PER_SESSION,
        max_log_bytes: int = MAX_LOG_BYTES,
        idle_flush_seconds: float = IDLE_FLUSH_SECONDS,
        secret_refresh_seconds: float = SECRET_REFRESH_SECONDS,
    ) -> None:
        self._chmod_root = logs_dir is None
        self.logs_dir = Path(logs_dir) if logs_dir is not None else get_db_path().parent / "terminals"
        self._max_per_session = max_per_session
        self._max_log_bytes = max_log_bytes
        self._idle_flush_seconds = idle_flush_seconds
        self._secret_refresh_seconds = secret_refresh_seconds
        self._sessions: dict[str, TerminalSession] = {}
        self._global_gen = 0
        self._opening: weakref.WeakValueDictionary[str, asyncio.Event] = weakref.WeakValueDictionary()

    def _session_dir(self, session_id: str) -> Path:
        safe_session = validate_id(session_id, "session_id")
        root = self.logs_dir.resolve()
        candidate = self.logs_dir / safe_session
        if candidate.is_symlink() or candidate.resolve().parent != root:
            raise ValueError("Invalid session log directory.")
        return candidate

    def _log_path(self, session_id: str, terminal_id: str) -> Path:
        safe_tid = validate_id(terminal_id, "terminal_id")
        session_dir = self._session_dir(session_id)
        candidate = session_dir / f"{safe_tid}.log"
        if candidate.is_symlink() or candidate.resolve().parent != session_dir.resolve():
            raise ValueError("Invalid terminal log path.")
        return candidate

    def save_history(self, session_id: str, scrubbed: str) -> TerminalInfo:
        """Keep a completed setup step alongside shell history without starting a shell."""
        tid = uuid.uuid4().hex
        path = self._log_path(session_id, tid)
        _make_private_dir(self.logs_dir, chmod_existing=self._chmod_root)
        _make_private_dir(path.parent)
        data = _skip_utf8_continuation(scrubbed.encode()[-self._max_log_bytes:])
        _write_ring_log_atomic(path, data)
        return self._history_info(session_id, tid, path)

    def has_command(self) -> bool:
        return any(item.status == "running" and len(item._target_pgids()) > 1 for item in self._sessions.values())

    def _active_count(self, session_id: str) -> int:
        return sum(1 for item in self._sessions.values() if item.session_id == session_id and item.status == "running")

    def _find_persisted_log(self, terminal_id: str) -> tuple[str, Path] | None:
        safe_tid = validate_id(terminal_id, "terminal_id")
        if not self.logs_dir.is_dir() or self.logs_dir.is_symlink():
            return None
        root = self.logs_dir.resolve()
        for entry in sorted(self.logs_dir.iterdir(), key=lambda p: p.name):
            if entry.is_symlink() or not entry.is_dir():
                continue
            if entry.resolve().parent != root:
                continue
            try:
                safe_session = validate_id(entry.name, "session_id")
            except ValueError:
                continue
            log_path = entry / f"{safe_tid}.log"
            if log_path.is_symlink() or log_path.resolve().parent != entry.resolve():
                continue
            if log_path.is_file():
                return safe_session, log_path
        return None

    async def create(
        self,
        session_id: str,
        cwd: str | Path,
        *,
        project_root: str | Path | None = None,
        title: str | None = None,
        cols: int = DEFAULT_COLS,
        rows: int = DEFAULT_ROWS,
        terminal_id: str | None = None,
        shell: str | None = None,
        setup_command: str | None = None,
        setup_path: str | None = None,
    ) -> TerminalSession:
        safe_session = validate_id(session_id, "session_id")
        safe_tid = validate_id(terminal_id, "terminal_id") if terminal_id is not None else uuid.uuid4().hex
        if safe_tid in self._sessions:
            raise ValueError(f"Terminal already exists: {safe_tid}")
        if self._active_count(safe_session) >= self._max_per_session:
            raise TooManyTerminals(words.TOO_MANY_TERMINALS)

        cwd_path = Path(cwd)
        if not cwd_path.is_dir():
            raise FileNotFoundError(f"Directory not found: {cwd}")
        cwd_str = str(cwd_path.resolve())
        root_str = str(Path(project_root).resolve()) if project_root is not None else None
        roots = [cwd_str] if root_str is None else [cwd_str, root_str]

        global_gen = self._global_gen
        closed = self._opening.setdefault(safe_session, asyncio.Event())
        tracker = _SecretTracker(roots, refresh_seconds=self._secret_refresh_seconds)
        await tracker.refresh(force=True)

        # Recheck after awaiting so concurrent closes or spawns cannot resurrect or pass the cap.
        if self._global_gen != global_gen or closed.is_set():
            raise TerminalError("Session was closed while opening terminal.")
        if safe_tid in self._sessions:
            raise ValueError(f"Terminal already exists: {safe_tid}")
        if self._active_count(safe_session) >= self._max_per_session:
            raise TooManyTerminals(words.TOO_MANY_TERMINALS)

        _make_private_dir(self.logs_dir, chmod_existing=self._chmod_root)
        session_dir = self._session_dir(safe_session)
        _make_private_dir(session_dir, chmod_existing=True)
        log_path = self._log_path(safe_session, safe_tid)

        shell_path = resolve_shell(shell)
        shown_title = (title or "").strip() or Path(shell_path).name
        clamped_cols, clamped_rows = clamp_size(cols, rows)
        session = TerminalSession(
            terminal_id=safe_tid,
            session_id=safe_session,
            cwd=cwd_str,
            project_root=root_str,
            title=shown_title,
            cols=clamped_cols,
            rows=clamped_rows,
            log_path=log_path,
            shell_path=shell_path,
            setup_command=setup_command,
            setup_path=setup_path,
            tracker=tracker,
            loop=asyncio.get_running_loop(),
            max_log_bytes=self._max_log_bytes,
            idle_flush_seconds=self._idle_flush_seconds,
        )
        self._sessions[safe_tid] = session
        return session

    def get_session(self, terminal_id: str) -> TerminalSession | None:
        safe_tid = validate_id(terminal_id, "terminal_id")
        return self._sessions.get(safe_tid)

    def get(self, terminal_id: str) -> TerminalInfo | None:
        safe_tid = validate_id(terminal_id, "terminal_id")
        if (session := self._sessions.get(safe_tid)) is not None:
            return session.info()
        found = self._find_persisted_log(safe_tid)
        if found is None:
            return None
        session_id, log_path = found
        return self._history_info(session_id, safe_tid, log_path)

    def _history_info(self, session_id: str, terminal_id: str, log_path: Path) -> TerminalInfo:
        stamp = _iso_from_timestamp(log_path.stat().st_mtime)
        return TerminalInfo(
            id=terminal_id,
            session_id=session_id,
            cwd="",
            title=Path(resolve_shell(None)).name,
            cols=DEFAULT_COLS,
            rows=DEFAULT_ROWS,
            status="exited",
            exit_code=None,
            log_path=str(log_path),
            is_history=True,
            created_at=stamp,
            updated_at=stamp,
        )

    def is_open_in(self, folder: str) -> bool:
        return any(item.cwd == folder and item.status == "running" for item in self._sessions.values())

    def list_terminals(self, session_id: str | None = None) -> list[TerminalInfo]:
        filter_session = validate_id(session_id, "session_id") if session_id is not None else None
        items: dict[str, TerminalInfo] = {}
        for tid, session in self._sessions.items():
            if filter_session is None or session.session_id == filter_session:
                items[tid] = session.info()

        if self.logs_dir.is_dir() and not self.logs_dir.is_symlink():
            root = self.logs_dir.resolve()
            dirs = (
                [self._session_dir(filter_session)]
                if filter_session is not None
                else sorted((p for p in self.logs_dir.iterdir() if p.is_dir() and not p.is_symlink()), key=lambda p: p.name)
            )
            for folder in dirs:
                if not folder.is_dir() or folder.is_symlink() or folder.resolve().parent != root:
                    continue
                try:
                    sid = validate_id(folder.name, "session_id")
                except ValueError:
                    continue
                for log_file in sorted(folder.glob("*.log"), key=lambda p: p.name):
                    if log_file.is_symlink() or not log_file.is_file():
                        continue
                    tid = log_file.stem
                    if tid in items:
                        continue
                    try:
                        validate_id(tid, "terminal_id")
                    except ValueError:
                        continue
                    items[tid] = self._history_info(sid, tid, log_file)

        return sorted(items.values(), key=lambda info: (info.created_at, info.id))

    async def _locate_for_read(
        self,
        terminal_id: str,
        *,
        cwd: str | Path | None = None,
        project_root: str | Path | None = None,
    ) -> tuple[TerminalSession | None, Path, _SecretTracker]:
        safe_tid = validate_id(terminal_id, "terminal_id")
        if (session := self._sessions.get(safe_tid)) is not None:
            return session, session.log_path, session._tracker
        found = self._find_persisted_log(safe_tid)
        if found is None:
            raise NoSuchTerminal(f"Terminal not found: {safe_tid}")
        _, log_path = found
        roots: list[str] = []
        if cwd is not None:
            roots.append(str(Path(cwd).resolve()))
        if project_root is not None:
            roots.append(str(Path(project_root).resolve()))
        tracker = _SecretTracker(roots, refresh_seconds=self._secret_refresh_seconds)
        return None, log_path, tracker

    async def read_log(
        self,
        terminal_id: str,
        tail_bytes: int = DEFAULT_LOG_TAIL_BYTES,
        *,
        cwd: str | Path | None = None,
        project_root: str | Path | None = None,
    ) -> bytes:
        session, log_path, tracker = await self._locate_for_read(terminal_id, cwd=cwd, project_root=project_root)
        if session is not None:
            return await session.read_log(tail_bytes)
        return await _read_scrubbed_log(log_path, tracker, self._max_log_bytes, tail_bytes)

    async def excerpt(
        self,
        terminal_id: str,
        *,
        text: str | None = None,
        lines: int = DEFAULT_EXCERPT_LINES,
        cwd: str | Path | None = None,
        project_root: str | Path | None = None,
    ) -> str:
        session, log_path, tracker = await self._locate_for_read(terminal_id, cwd=cwd, project_root=project_root)
        if session is not None:
            return await session.excerpt(text=text, lines=lines)
        return await _build_excerpt(log_path, tracker, self._max_log_bytes, text=text, lines=lines)

    async def delete(self, terminal_id: str, *, keep_log: bool = False) -> bool:
        safe_tid = validate_id(terminal_id, "terminal_id")
        session = self._sessions.get(safe_tid)
        if session is not None:
            await session.close(remove_log=not keep_log)
            if self._sessions.get(safe_tid) is session:
                self._sessions.pop(safe_tid)
            return True
        found = self._find_persisted_log(safe_tid)
        if found is None:
            return False
        if not keep_log:
            found[1].unlink(missing_ok=True)
        return True

    async def close_session(self, session_id: str, remove_logs: bool = True) -> None:
        safe_session = validate_id(session_id, "session_id")
        if closed := self._opening.pop(safe_session, None):
            closed.set()
        targets = [item for item in list(self._sessions.values()) if item.session_id == safe_session]
        await asyncio.gather(*(item.close(remove_log=remove_logs) for item in targets))
        for item in targets:
            if self._sessions.get(item.id) is item:
                self._sessions.pop(item.id)
        if remove_logs:
            session_dir = self._session_dir(safe_session)
            if session_dir.exists() and not session_dir.is_symlink():
                shutil.rmtree(session_dir, ignore_errors=True)

    async def close_all(self) -> None:
        self._global_gen += 1
        targets = list(self._sessions.values())
        await asyncio.gather(*(item.close(remove_log=False) for item in targets))
