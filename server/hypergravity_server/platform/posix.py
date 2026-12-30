"""POSIX (macOS/Linux) platform primitives preserving original macOS behavior."""

from __future__ import annotations

import errno
import getpass
import os
import platform as stdlib_platform
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

if sys.platform != "win32":
    import fcntl
    import pwd
    import resource
else:
    fcntl = None  # type: ignore[assignment]
    pwd = None  # type: ignore[assignment]
    resource = None  # type: ignore[assignment]

O_NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)
O_NOFOLLOW_ANY: int = getattr(os, "O_NOFOLLOW_ANY", O_NOFOLLOW)
O_NONBLOCK: int = getattr(os, "O_NONBLOCK", 0)
O_CLOEXEC: int = getattr(os, "O_CLOEXEC", 0)
O_DIRECTORY: int = getattr(os, "O_DIRECTORY", 0)
O_BINARY: int = 0

SIGKILL: int = getattr(signal, "SIGKILL", signal.SIGTERM)
SIGHUP: int = getattr(signal, "SIGHUP", signal.SIGTERM)

# macOS F_BARRIERFSYNC: flushes written data to disk before subsequent metadata updates.
_BARRIER = 85
_GIB = float(1024**3)
_VOLUMES_ROOT = Path("/Volumes")

CONFIG_DPAPI_FORMAT = "hypergravity.windows.dpapi"
CONFIG_DPAPI_VERSION = 1
CRYPTPROTECT_UI_FORBIDDEN = 0x01
DPAPI_MAGIC = b"HGDP\x01"


class SecretProtectionError(RuntimeError):
    """Raised when OS secret protection fails."""


DpapiError = SecretProtectionError
DpapiSecretStore: Any = None
WindowsJobObject: Any = None
JobManagedProcess: Any = None
ProcessIdentity: Any = None
WindowsCallers: Any = None


def lock_file(
    fd: int,
    *,
    exclusive: bool = True,
    nonblocking: bool = False,
    advisory_offset: bool = False,
) -> None:
    """Acquire an advisory flock on `fd`."""
    assert fcntl is not None
    flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
    if nonblocking:
        flags |= fcntl.LOCK_NB
    fcntl.flock(fd, flags)


def unlock_file(fd: int, *, advisory_offset: bool = False) -> None:
    """Release an advisory flock on `fd`."""
    assert fcntl is not None
    fcntl.flock(fd, fcntl.LOCK_UN)


def fsync_barrier(fd: int) -> None:
    """Flush `fd` with macOS F_BARRIERFSYNC when available, falling back to `os.fsync`."""
    assert fcntl is not None
    try:
        fcntl.fcntl(fd, _BARRIER)
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
            raise
        os.fsync(fd)


def pread(fd: int, length: int, offset: int) -> bytes:
    return os.pread(fd, length, offset)


def pwrite(fd: int, data: bytes, offset: int) -> int:
    return os.pwrite(fd, data, offset)


def fchmod(fd: int, mode: int) -> None:
    os.fchmod(fd, mode)


def chmod_private(path: Path | str, mode: int = 0o600) -> None:
    os.chmod(path, mode)


def create_private_dir(path: Path | str, *, apply_existing: bool = False) -> Path:
    target = Path(path)
    existed = target.exists()
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not existed or apply_existing:
        os.chmod(target, 0o700)
    return target


def apply_private_acl(path: Path | str, *, directory: bool) -> None:
    os.chmod(path, 0o700 if directory else 0o600)


def verify_private_acl(path: Path | str, *, directory: bool | None = None) -> bool:
    try:
        st = os.stat(path)
    except OSError:
        return False
    return st.st_uid == os.getuid() and not (st.st_mode & 0o077)


def is_reparse_point(path: Path | str) -> bool:
    return Path(path).is_symlink()


def read_shared_bytes(path: Path | str, *, max_bytes: int | None = None) -> bytes:
    with open(path, "rb") as f:
        return f.read() if max_bytes is None else f.read(max_bytes)


def atomic_write_private(path: Path | str, data: bytes) -> None:
    target = Path(path)
    create_private_dir(target.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.{secrets.token_hex(4)}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(tmp_path, target)
        os.chmod(target, 0o600)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def validate_windows_relative_path(root: Path | str, rel_path: str, *, reject_hardlinks: bool = True) -> Path:
    resolved_root = Path(root).resolve()
    target = (resolved_root / rel_path).resolve()
    target.relative_to(resolved_root)
    return target


class DirHandle:
    """Directory handle backed by an open POSIX directory file descriptor."""

    def __init__(self, fd: int, path: Path) -> None:
        self.fd = fd
        self.path = path
        self._closed = False

    def open(self, name: str, flags: int, mode: int = 0o600) -> int:
        return os.open(name, flags, mode, dir_fd=self.fd)

    def stat(self, name: str, *, follow_symlinks: bool = False) -> os.stat_result:
        return os.stat(name, dir_fd=self.fd, follow_symlinks=follow_symlinks)

    def unlink(self, name: str) -> None:
        os.unlink(name, dir_fd=self.fd)

    def replace(self, src_name: str, dst_name: str, dst_dir: DirHandle | None = None) -> None:
        dst_fd = self.fd if dst_dir is None else dst_dir.fd
        os.replace(src_name, dst_name, src_dir_fd=self.fd, dst_dir_fd=dst_fd)

    def listdir(self) -> list[str]:
        return os.listdir(self.fd)

    def fchmod(self, mode: int) -> None:
        os.fchmod(self.fd, mode)

    def fsync(self) -> None:
        try:
            os.fsync(self.fd)
        except OSError as exc:
            if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
                raise

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            os.close(self.fd)

    def __enter__(self) -> DirHandle:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


@contextmanager
def open_dir(path: Path | str, *, nofollow_any: bool = False) -> Iterator[DirHandle]:
    flags = os.O_RDONLY | O_DIRECTORY | (O_NOFOLLOW_ANY if nofollow_any else O_NOFOLLOW)
    fd = os.open(path, flags)
    handle = DirHandle(fd, Path(path))
    try:
        yield handle
    finally:
        handle.close()


def current_uid() -> int:
    return os.getuid()


def current_user_id_str() -> str:
    return str(os.getuid())


def user_home_dir() -> Path:
    try:
        assert pwd is not None
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (KeyError, OSError, AssertionError):
        return Path.home()


def current_username() -> str:
    try:
        assert pwd is not None
        return pwd.getpwuid(os.getuid()).pw_name
    except (KeyError, OSError, AssertionError):
        return getpass.getuser()


def is_owned_by_current_user(st: os.stat_result) -> bool:
    return st.st_uid == os.getuid()


def is_private_to_current_user(st: os.stat_result) -> bool:
    return st.st_uid == os.getuid() and not (st.st_mode & 0o077)


def new_session_kwargs() -> dict[str, Any]:
    return {"start_new_session": True}


def set_own_process_group() -> None:
    with suppress(OSError):
        os.setpgid(0, 0)


def allow_many_open_files(count: int = 4096) -> None:
    if resource is None:
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < count:
        with suppress(OSError, ValueError):
            resource.setrlimit(resource.RLIMIT_NOFILE, (count if hard < 0 else min(count, hard), hard))


def is_process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return True


def is_process_group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def signal_process_group(pid: int, sig: int | None = None, *, force: bool = False) -> None:
    chosen = SIGKILL if force else (signal.SIGTERM if sig is None else sig)
    try:
        os.killpg(pid, chosen)
    except OSError:
        pass


def kill_process_tree(pid: int, *, grace_seconds: float = 0.2) -> None:
    for sig in (signal.SIGTERM, SIGKILL):
        try:
            os.killpg(pid, sig)
        except OSError:
            return
        if grace_seconds > 0:
            time.sleep(grace_seconds)


def process_start_time(pid: int) -> str | None:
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


def machine_arch() -> str:
    try:
        return os.uname().machine
    except AttributeError:
        return stdlib_platform.machine()


def disk_free_gb(path: Path | str) -> float | None:
    try:
        current = Path(path).expanduser()
        while True:
            if current.is_symlink() and not current.exists():
                return None
            if current.exists():
                break
            parent = current.parent
            if parent == current or parent == _VOLUMES_ROOT:
                return None
            current = parent
        st = os.statvfs(current)
        if st.f_frsize <= 0 or st.f_bavail < 0:
            return None
        return (st.f_bavail * st.f_frsize) / _GIB
    except OSError:
        return None


def get_total_memory_bytes() -> int | None:
    return None


def get_memory_telemetry() -> dict[str, float] | None:
    return None


def get_power_status() -> tuple[str, int | None] | None:
    return None


def get_idle_seconds() -> float | None:
    return None


def is_memory_pressure_high() -> bool | None:
    return None


def prevent_sleep(enabled: bool) -> bool:
    return False


class KeepAwakeGuard:
    """No-op sleep guard on POSIX (macOS app handles sleep assertions)."""

    def __init__(self, reason: str = "") -> None:
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def set_enabled(self, enabled: bool) -> bool:
        self._active = bool(enabled)
        return False

    def close(self) -> None:
        self._active = False

    def __enter__(self) -> KeepAwakeGuard:
        self.set_enabled(True)
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def copy_to_clipboard(text: str) -> bool:
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        exe = shutil.which(cmd[0])
        if not exe:
            continue
        try:
            proc = subprocess.run(
                [exe, *cmd[1:]],
                input=text.encode("utf-8"),
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def read_from_clipboard() -> str | None:
    for cmd in (["pbpaste"], ["wl-paste"], ["xclip", "-o", "-selection", "clipboard"]):
        exe = shutil.which(cmd[0])
        if not exe:
            continue
        try:
            proc = subprocess.run(
                [exe, *cmd[1:]],
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                return proc.stdout.decode("utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def discover_lan_ip() -> str | None:
    return None


def discover_tailscale_ip() -> str | None:
    return None


def owner_of_loopback_connection(local_port: int, remote_port: int) -> int | None:
    return None


def tcp_connection_owners(
    *,
    local_address: str,
    local_port: int,
    remote_address: str,
    remote_port: int,
    require_established: bool = True,
) -> list[int]:
    return []


def snapshot_processes() -> dict[int, int]:
    return {}


def dpapi_protect(data: bytes, *, entropy: bytes | None = None, description: str | None = None) -> bytes:
    raise NotImplementedError("Windows DPAPI is only available on Windows.")


def dpapi_unprotect(blob: bytes, *, entropy: bytes | None = None) -> bytes:
    raise NotImplementedError("Windows DPAPI is only available on Windows.")


def protect(value: bytes, *, service: str, account: str) -> bytes:
    raise NotImplementedError("Windows DPAPI is only available on Windows.")


def unprotect(blob: bytes, *, service: str, account: str) -> bytes:
    raise NotImplementedError("Windows DPAPI is only available on Windows.")


def wrap_config_dict(data: dict[str, Any]) -> str:
    raise NotImplementedError("Windows DPAPI is only available on Windows.")


def unwrap_config_dict(parsed: dict[str, Any]) -> dict[str, Any]:
    raise NotImplementedError("Windows DPAPI is only available on Windows.")


def spawn_in_job(*args: Any, **kwargs: Any) -> Any:
    raise NotImplementedError("Windows Job Objects are only available on Windows.")
