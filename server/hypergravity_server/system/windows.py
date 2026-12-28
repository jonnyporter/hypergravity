"""Windows host primitives. No workspace command may run without isolation."""

from __future__ import annotations

import ctypes as c
import errno
import os
import sys
import threading
from pathlib import Path

command_problem = "Windows cannot isolate commands yet. The command did not run."  # words: draft
sandbox_exec = None
close_on_exec = 0  # Python opens non-inheritable handles.
force = 9
fcntl = None
terminal_available = False
config_mode = 0o700


def command_args(command: str, profile: str | None) -> list[str]:
    raise PermissionError(command_problem)


def lock(fd: int, *, shared: bool = False, wait: bool = False) -> None:
    import msvcrt

    # Lock beyond the JSON so another instance can still read it.
    mode = msvcrt.LK_RLCK if shared else msvcrt.LK_LOCK
    if not wait:
        mode = msvcrt.LK_NBRLCK if shared else msvcrt.LK_NBLCK
    offset = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, 4096, os.SEEK_SET)
        try:
            msvcrt.locking(fd, mode, 1)
        except OSError as exc:
            if exc.errno == errno.EACCES:
                raise BlockingIOError(errno.EAGAIN, "Lock held") from exc
            raise
    finally:
        os.lseek(fd, offset, os.SEEK_SET)


def unlock(fd: int) -> None:
    import msvcrt

    offset = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, 4096, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.lseek(fd, offset, os.SEEK_SET)


def read_at(fd: int, size: int, offset: int) -> bytes:
    os.lseek(fd, offset, os.SEEK_SET)
    return os.read(fd, size)


def write_at(fd: int, data: bytes, offset: int) -> None:
    os.lseek(fd, offset, os.SEEK_SET)
    os.write(fd, data)


def private_dir(path: Path, *, chmod_existing: bool = False) -> None:
    # Python 3.13 creates this with a user and administrators ACL.
    if sys.version_info < (3, 13):
        raise PermissionError("Private Windows folders require Python 3.13.")
    existed = path.exists()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if existed and chmod_existing:
        protect(path, 0o700)


def protect(path: Path, mode: int) -> None:
    if path.is_symlink() or path.is_junction():
        raise PermissionError("Refusing a redirected private path.")
    api = c.WinDLL("advapi32", use_last_error=True)
    descriptor = c.c_void_p()
    # Protected DACL. Owner rights, inherited by children of a private folder.
    flags = "OICI" if mode == 0o700 else ""
    sddl = f"D:P(A;{flags};FA;;;OW)"
    if not api.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, c.byref(descriptor), None):
        raise c.WinError(c.get_last_error())
    try:
        if not api.SetFileSecurityW(str(path), c.c_ulong(0x80000004), descriptor):
            raise c.WinError(c.get_last_error())
    finally:
        c.windll.kernel32.LocalFree(descriptor)


def open_at_login(program: Path | None) -> None:
    import winreg

    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as run:
        if program is None:
            try:
                winreg.DeleteValue(run, "Hypergravity")
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(run, "Hypergravity", 0, winreg.REG_SZ, f'"{program.resolve(strict=True)}"')


def open_terminal() -> tuple[int, int]:
    raise OSError("This terminal needs ConPTY.")  # words: draft


def allow_many_connections(count: int = 4096) -> None:
    # Winsock does not use the POSIX file descriptor limit.
    return None


def barrier(fd: int) -> None:
    os.fsync(fd)


def opened_path(fd: int) -> bytes:
    import msvcrt

    buf = c.create_unicode_buffer(32768)
    handle = c.c_void_p(msvcrt.get_osfhandle(fd))
    size = c.windll.kernel32.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
    if not 0 < size < len(buf):
        raise c.WinError()
    return os.fsencode(buf.value)


class _Limits(c.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION, including the embedded basic limits."""

    _fields_ = [
        ("times", c.c_int64 * 2), ("flags", c.c_uint32), ("working_set", c.c_size_t * 2),
        ("active", c.c_uint32), ("affinity", c.c_size_t), ("priority", c.c_uint32),
        ("scheduling", c.c_uint32), ("io", c.c_uint64 * 6), ("memory", c.c_size_t * 4),
    ]


_jobs: dict[int, c.c_void_p] = {}
_guard = threading.Lock()


def register_tree(pid: int, process: int) -> None:
    """The broker must hold the original suspended process and abort launch on failure."""
    api = c.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.restype = c.c_void_p
    with _guard:
        if pid in _jobs:
            raise ValueError("Job still registered")
        job = c.c_void_p(api.CreateJobObjectW(None, None))
        if not job:
            raise c.WinError(c.get_last_error())
        limits = _Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)) or not (
            api.AssignProcessToJobObject(job, c.c_void_p(process))
        ):
            error = c.get_last_error()
            api.CloseHandle(job)
            raise c.WinError(error)
        _jobs[pid] = job


def signal_tree(pid: int, number: int) -> None:
    """Closing our sole handle stops descendants even if their parent already ended."""
    with _guard:
        job = _jobs.get(pid)
        if not job:
            raise ProcessLookupError(pid)
        if number:
            api = c.WinDLL("kernel32", use_last_error=True)
            if not api.CloseHandle(job):
                raise c.WinError(c.get_last_error())
            del _jobs[pid]


class Console:
    """ConPTY endpoint for the broker. Its synchronous pipes belong to the caller."""

    def __init__(self, incoming: int, outgoing: int, rows: int, cols: int) -> None:
        self.handle = c.c_void_p()
        self.api = c.WinDLL("kernel32")
        result = self.api.CreatePseudoConsole(
            self._size(rows, cols), c.c_void_p(incoming), c.c_void_p(outgoing), 0, c.byref(self.handle)
        )
        if result:
            raise c.WinError(result)

    @staticmethod
    def _size(rows: int, cols: int) -> int:
        # COORD has two signed 16-bit fields, X then Y.
        if not 0 < rows <= 32767 or not 0 < cols <= 32767:
            raise ValueError("Invalid terminal size")
        return rows << 16 | cols

    def resize(self, rows: int, cols: int) -> None:
        result = self.api.ResizePseudoConsole(self.handle, self._size(rows, cols))
        if result:
            raise c.WinError(result)

    def close(self) -> None:
        # Keep draining output on a separate thread until this returns.
        if self.handle:
            self.api.ClosePseudoConsole(self.handle)
            self.handle = c.c_void_p()


permissions = protect
# This is a liveness hint only. Windows may satisfy the read from cache.
probe_drive = read_at
