"""One helper per database, clean starts and stops, and no leftovers after a crash.

The Mac app starts the helper as a child process. It holds the writing end of the helper's
standard input open for as long as it lives, so the helper notices when the app is gone, even
after a crash. A lock file next to the database keeps a second helper away from it, whether the
first one was started by the app or in Terminal.
"""

from __future__ import annotations

import errno
import ipaddress
import json
import os
import socket
import subprocess
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from . import __version__, platform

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


def lock_guard_path_for(db_path: Path) -> Path:
    """Permanent byte-range lock sentinel on Windows; same file as `.lock` on POSIX."""
    if platform.IS_WINDOWS:
        return db_path.with_name(db_path.name + ".lock.guard")
    return lock_path_for(db_path)


class InstanceLock:
    """Exclusive lock on the database, held until the process ends.

    On Windows, separates the permanent LockFileEx guard (`*.lock.guard`, locked at byte 0,
    never truncated or unlinked) from atomically replaced JSON metadata (`*.lock`).
    """

    def __init__(self, db_path: Path) -> None:
        self.path = lock_path_for(db_path)
        self.guard_path = lock_guard_path_for(db_path)
        self._fd: int | None = None
        self._payload: dict[str, Any] | None = None

    def acquire(self, *, port: int, server_id: str, started_by: str) -> None:
        if platform.IS_WINDOWS:
            platform.create_private_dir(self.guard_path.parent)
            fd = os.open(
                self.guard_path,
                os.O_RDWR | os.O_CREAT | platform.O_CLOEXEC | platform.O_BINARY,
                0o600,
            )
            try:
                platform.lock_file(fd, exclusive=True, nonblocking=True)
            except OSError as exc:
                os.close(fd)
                info = _read_metadata_file(self.path)
                if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                    raise AlreadyRunningError(info) from exc
                raise
            payload: dict[str, Any] = {
                "pid": os.getpid(),
                "creation_time": platform.process_start_time(os.getpid()),
                "port": port,
                "server_id": server_id,
                "started_by": started_by,
                "version": __version__,
            }
            self._fd = fd
            self._payload = payload
            platform.atomic_write_private(self.path, json.dumps(payload).encode("utf-8"))
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | platform.O_CLOEXEC | platform.O_BINARY, 0o600)
        try:
            platform.lock_file(fd, exclusive=True, nonblocking=True)
        except OSError as exc:
            info = _read_json(fd)
            os.close(fd)
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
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
        platform.pwrite(fd, json.dumps(payload).encode("utf-8"), 0)
        self._fd = fd
        self._payload = payload

    def update_port(self, port: int) -> None:
        """Update recorded port in metadata after an ephemeral (`--port 0`) socket bind."""
        if self._fd is None or self._payload is None:
            return
        self._payload["port"] = port
        encoded = json.dumps(self._payload).encode("utf-8")
        if platform.IS_WINDOWS:
            platform.atomic_write_private(self.path, encoded)
        else:
            os.ftruncate(self._fd, 0)
            platform.pwrite(self._fd, encoded, 0)

    def release(self) -> None:
        if self._fd is None:
            return
        if platform.IS_WINDOWS:
            with suppress(OSError):
                self.path.unlink(missing_ok=True)
            with suppress(OSError):
                platform.unlock_file(self._fd)
            os.close(self._fd)
            self._fd = None
            self._payload = None
            return
        try:
            os.ftruncate(self._fd, 0)
        except OSError:
            pass
        with suppress(OSError):
            platform.unlock_file(self._fd)
        os.close(self._fd)
        self._fd = None
        self._payload = None


def _read_metadata_file(path: Path) -> dict[str, Any]:
    try:
        raw = platform.read_shared_bytes(path, max_bytes=8192)
        parsed = json.loads(raw or b"{}")
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _read_json(fd: int) -> dict[str, Any]:
    try:
        parsed = json.loads(platform.pread(fd, 4096, 0) or b"{}")
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _non_loopback_bind_hosts() -> list[str]:
    """Concrete local interface IPv4 addresses for platforms where 0.0.0.0 conflicts with 127.0.0.1."""
    hosts: list[str] = []

    def add(candidate: str) -> None:
        try:
            addr = ipaddress.IPv4Address(candidate)
        except ValueError:
            return
        if not addr.is_loopback and not addr.is_unspecified and candidate not in hosts:
            hosts.append(candidate)

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            add(probe.getsockname()[0])
    except OSError:
        pass

    try:
        from .config import get_tailscale_ip

        if ts_ip := get_tailscale_ip(use_cache=False):
            add(ts_ip)
    except Exception:
        pass

    if sys.platform.startswith("linux"):
        try:
            proc = subprocess.run(
                ["ip", "-4", "-o", "addr", "show"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    parts = line.split()
                    if "inet" in parts:
                        idx = parts.index("inet")
                        if idx + 1 < len(parts):
                            add(parts[idx + 1].split("/", 1)[0])
        except (OSError, subprocess.SubprocessError):
            pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM):
            add(str(info[4][0]))
    except OSError:
        pass

    return hosts


def open_listening_socket(host: str, port: int, *, check_loopback: bool = True) -> socket.socket:
    """Bind the port before anything else starts, so a taken port is a clear answer.

    A listener on the loopback address does not stop macOS from binding 0.0.0.0 as well, and
    the app would then talk to the wrong program. So loopback is asked first.
    On Windows, `SO_EXCLUSIVEADDRUSE` is always set (never `SO_REUSEADDR`).
    """
    if check_loopback and port != 0:
        try:
            # Windows asks a closed port again and again until the time is over. An open one answers at once.
            with socket.create_connection(("127.0.0.1", port), timeout=0.1 if platform.IS_WINDOWS else 0.5):
                raise PortInUseError(port)
        except PortInUseError:
            raise
        except OSError:
            pass

    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    if platform.IS_WINDOWS:
        exclusive_opt = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive_opt is not None:
            sock.setsockopt(socket.SOL_SOCKET, exclusive_opt, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as exc:
        sock.close()
        if exc.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(exc, "winerror", None) in (10013, 10048):
            raise PortInUseError(port) from exc
        raise
    sock.set_inheritable(False)
    return sock


def open_listening_sockets(
    host: str, port: int
) -> tuple[socket.socket, socket.socket | list[socket.socket] | None]:
    """One socket for local programs on 127.0.0.1, and network socket(s) for paired devices."""
    local = open_listening_socket("127.0.0.1", port)
    if host in ("127.0.0.1", "::1", "localhost"):
        return local, None
    try:
        if platform.IS_WINDOWS and host in ("0.0.0.0", "::", ""):
            hosts = _non_loopback_bind_hosts()
            if not hosts:
                return local, None
            bound: list[socket.socket] = []
            for concrete in hosts:
                try:
                    bound.append(open_listening_socket(concrete, port, check_loopback=False))
                except OSError:
                    continue
            if bound:
                return local, bound[0] if len(bound) == 1 else bound
            return local, None
        # Loopback was just checked and bound above; probing 127.0.0.1 again hits the
        # unbound-for-listen local socket on macOS and stalls for the full 500ms timeout.
        try:
            return local, open_listening_socket(host, port, check_loopback=False)
        except PortInUseError:
            if sys.platform != "darwin" and host in ("0.0.0.0", "::", ""):
                # Linux forbids binding 0.0.0.0 on the same port as an existing 127.0.0.1 socket.
                hosts = _non_loopback_bind_hosts()
                if not hosts:
                    return local, None
                bound = []
                for concrete in hosts:
                    try:
                        bound.append(open_listening_socket(concrete, port, check_loopback=False))
                    except OSError:
                        continue
                if bound:
                    return local, bound[0] if len(bound) == 1 else bound
                return local, None
            raise
    except BaseException:
        local.close()
        raise


def allow_many_connections(count: int = 4096) -> None:
    """Raise the open-file limit where supported (macOS Dock apps default to 256)."""
    platform.allow_many_open_files(count)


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
    return platform.process_start_time(pid)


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
    platform.kill_process_tree(pid, grace_seconds=0.2)
