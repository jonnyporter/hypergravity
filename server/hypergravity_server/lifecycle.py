"""One helper per database, clean starts and stops, and no leftovers after a crash.

The Mac app starts the helper as a child process. It holds the writing end of the helper's
standard input open for as long as it lives, so the helper notices when the app is gone, even
after a crash. A lock file next to the database keeps a second helper away from it, whether the
first one was started by the app or in Terminal.
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import resource
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from . import __version__

EXIT_ALREADY_RUNNING = 75
EXIT_PORT_IN_USE = 76
EXIT_BAD_SETTINGS = 78

STARTED_BY_APP = "app"
STARTED_BY_TERMINAL = "terminal"


class AlreadyRunningError(RuntimeError):
    """Another helper holds the lock for this database."""

    def __init__(self, info: dict[str, Any]) -> None:
        self.info = info
        port = info.get("port")
        where = f" on port {port}" if port else ""
        super().__init__(f"Hypergravity is already using this database{where}.")


class PortInUseError(RuntimeError):
    """Something else is listening on the port."""

    def __init__(self, port: int) -> None:
        self.port = port
        super().__init__(f"Port {port} is already in use.")


def lock_path_for(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".lock")


class InstanceLock:
    """Exclusive lock on the database, held until the process ends."""

    def __init__(self, db_path: Path) -> None:
        self.path = lock_path_for(db_path)
        self._fd: int | None = None

    def acquire(self, *, port: int, server_id: str, started_by: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            info = _read_json(fd)
            os.close(fd)
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                raise AlreadyRunningError(info) from exc
            raise
        payload = {
            "pid": os.getpid(),
            "port": port,
            "server_id": server_id,
            "started_by": started_by,
            "version": __version__,
        }
        os.ftruncate(fd, 0)
        os.pwrite(fd, json.dumps(payload).encode("utf-8"), 0)
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            os.ftruncate(self._fd, 0)
        except OSError:
            pass
        os.close(self._fd)
        self._fd = None


def _read_json(fd: int) -> dict[str, Any]:
    try:
        parsed = json.loads(os.pread(fd, 4096, 0) or b"{}")
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def open_listening_socket(host: str, port: int) -> socket.socket:
    """Bind the port before anything else starts, so a taken port is a clear answer.

    A listener on the loopback address does not stop macOS from binding 0.0.0.0 as well, and
    the app would then talk to the wrong program. So loopback is asked first.
    """
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            raise PortInUseError(port)
    except PortInUseError:
        raise
    except OSError:
        pass

    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as exc:
        sock.close()
        if exc.errno in (errno.EADDRINUSE, errno.EACCES):
            raise PortInUseError(port) from exc
        raise
    sock.set_inheritable(False)
    return sock


def open_listening_sockets(host: str, port: int) -> tuple[socket.socket, socket.socket | None]:
    """One for programs on this Mac, and one for the network with the same number, where only the
    channel for phones answers. There is no second one when `host` is this Mac itself."""
    local = open_listening_socket("127.0.0.1", port)
    if host in ("127.0.0.1", "::1", "localhost"):
        return local, None
    try:
        return local, open_listening_socket(host, port)
    except BaseException:
        local.close()
        raise


def allow_many_connections(count: int = 4096) -> None:
    """What the Dock starts may only have 256 files open, and every connection is one."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < count:
        with suppress(OSError, ValueError):
            resource.setrlimit(resource.RLIMIT_NOFILE, (count if hard < 0 else min(count, hard), hard))


def watch_owner(on_gone: Callable[[], None], committed: threading.Event | None = None) -> threading.Thread:
    """Call `on_gone` once the process that started the helper has closed its end of stdin."""

    def _wait() -> None:
        try:
            if committed is not None and os.read(sys.stdin.fileno(), 1) == b"\x01":
                committed.set()
            while os.read(sys.stdin.fileno(), 1024):
                pass
        except (OSError, ValueError):
            pass
        on_gone()

    thread = threading.Thread(target=_wait, name="hg-owner-watch", daemon=True)
    thread.start()
    return thread


def exit_after(seconds: float, code: int = 0) -> threading.Timer:
    """Last resort when a clean stop hangs."""

    def _leave() -> None:
        CommandRegistry.shared().terminate_all()
        os._exit(code)

    timer = threading.Timer(seconds, _leave)
    timer.daemon = True
    timer.start()
    return timer


def _process_start(pid: int) -> str | None:
    """Start time of a process, to tell it from a later one with the same number."""
    try:
        proc = subprocess.run(
            ["/bin/ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.strip() or None


class CommandRegistry:
    """Remembers running commands on disk, so the next helper can end what a crash left behind."""

    _shared: CommandRegistry | None = None

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._survivors: dict[int, str] = {}
        self._running: dict[int, str | None] = {}
        self._lock = threading.Lock()

    @classmethod
    def shared(cls) -> CommandRegistry:
        if cls._shared is None:
            cls._shared = cls()
        return cls._shared

    def use_file_for(self, db_path: Path) -> None:
        self.path = db_path.with_name(db_path.name + ".commands")

    def started(self, pid: int) -> None:
        if self.path is None:
            return
        start = _process_start(pid)
        with self._lock:
            self._running[pid] = start
            self._save()

    def finished(self, pid: int) -> None:
        with self._lock:
            if pid in self._running:
                del self._running[pid]
                self._save()

    def terminate_all(self) -> None:
        with self._lock:
            pids = list(self._running)
        for pid in pids:
            _kill_group(pid)

    def leftovers(self) -> dict[int, str]:
        """Only commands identified at startup that survived the initial stop."""
        with self._lock:
            possible = self._survivors.copy()
            for pid in self._running:
                possible.pop(pid, None)
        return {pid: start for pid, start in possible.items() if _process_start(pid) == start}

    def stop_leftovers(self, approved: dict[int, str]) -> None:
        for pid, start in self.leftovers().items():
            if approved.get(pid) == start and _process_start(pid) == start:
                _kill_group(pid)

    def end_leftovers(self) -> int:
        """End commands of a helper that crashed. Returns how many were still running."""
        if self.path is None:
            return 0
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        ended = 0
        if isinstance(saved, dict):
            for raw_pid, start in saved.items():
                try:
                    pid = int(raw_pid)
                except ValueError:
                    continue
                if pid > 1 and start and _process_start(pid) == start:
                    _kill_group(pid)
                    if _process_start(pid) == start:
                        self._survivors[pid] = start
                    ended += 1
        with self._lock:
            self._save()
        return ended

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            if self._running:
                self.path.write_text(
                    json.dumps({str(k): v for k, v in self._running.items()}),
                    encoding="utf-8",
                )
                os.chmod(self.path, 0o600)
            else:
                self.path.unlink(missing_ok=True)
        except OSError:
            pass


def _kill_group(pid: int) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except OSError:
            return
        time.sleep(0.2)
