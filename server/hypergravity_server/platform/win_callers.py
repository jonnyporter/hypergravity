"""Mandatory Windows loopback peer verification (`GetExtendedTcpTable` + `ProcessIdentity`).

Prevents agent-spawned children or grandchildren possessing a valid localhost bearer token
from authenticating to the Hypergravity server. Fails closed on missing/ambiguous TCP rows,
dead supervisor handles, or creation-time mismatches.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import socket
import struct
import threading
from contextlib import suppress
from ctypes import wintypes

from .win_jobs import WindowsJobObject

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)

_AF_INET = 2
_TCP_TABLE_OWNER_PID_CONNECTIONS = 4
_MIB_TCP_STATE_ESTAB = 5
_ERROR_INSUFFICIENT_BUFFER = 122
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_WAIT_TIMEOUT = 0x00000102
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_THIS_PROCESS = -1  # As `GetCurrentProcess` answers
_WEB_VIEW = "msedgewebview2.exe"
_LOOPBACK_ADDR_NET = struct.unpack("<I", socket.inet_aton("127.0.0.1"))[0]


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD

_kernel32.GetProcessId.argtypes = [wintypes.HANDLE]
_kernel32.GetProcessId.restype = wintypes.DWORD

_kernel32.GetProcessTimes.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
]
_kernel32.GetProcessTimes.restype = wintypes.BOOL

_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE

_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL

_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL

_kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
_kernel32.IsProcessInJob.restype = wintypes.BOOL

_iphlpapi.GetExtendedTcpTable.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.BOOL,
    wintypes.ULONG,
    ctypes.c_int,
    wintypes.ULONG,
]
_iphlpapi.GetExtendedTcpTable.restype = wintypes.DWORD


_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL


def query_pid_image_path(pid: int) -> str | None:
    if pid <= 0:
        return None
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        return buf.value
    finally:
        _kernel32.CloseHandle(handle)


def resolve_supervisor_pid(explicit_pid: int | None = None) -> int:
    """Resolve the launching supervisor PID, stepping past a Python venv launcher trampoline.

    On Windows, `.venv\\Scripts\\python.exe` is a trampoline process that spawns the base
    `python.exe` (`sys._base_executable`). When `os.getppid()` is that venv launcher, the true
    supervisor (e.g. Tauri Rust host) is the launcher's parent process.
    """
    if explicit_pid is not None:
        return int(explicit_pid)
    import sys

    ppid = os.getppid()
    base_exe = getattr(sys, "_base_executable", None)
    if base_exe and os.path.normcase(os.path.abspath(sys.executable)) != os.path.normcase(os.path.abspath(base_exe)):
        parent_img = query_pid_image_path(ppid)
        if parent_img and os.path.normcase(os.path.abspath(parent_img)) == os.path.normcase(os.path.abspath(sys.executable)):
            gp = snapshot_parent_pids().get(ppid)
            if gp is not None and gp > 4:
                return int(gp)
    return ppid


def _query_creation_time(handle: int) -> int | None:
    creation, exit_t, kernel_t, user_t = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
    if not _kernel32.GetProcessTimes(
        handle,
        ctypes.byref(creation),
        ctypes.byref(exit_t),
        ctypes.byref(kernel_t),
        ctypes.byref(user_t),
    ):
        return None
    return (creation.dwHighDateTime << 32) | creation.dwLowDateTime


def query_pid_creation_time(pid: int) -> int | None:
    if pid <= 0:
        return None
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        return _query_creation_time(handle)
    finally:
        _kernel32.CloseHandle(handle)


def snapshot_parent_pids() -> dict[int, int]:
    """Return `{pid: parent_pid}` for all currently running processes."""
    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE_VALUE:
        return {}
    parents: dict[int, int] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return parents
        while True:
            parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        _kernel32.CloseHandle(snap)
    return parents


def _is_older(pid: int, parent: int) -> bool:
    """Whether a program was there before the one that now has the number of its parent."""
    own, theirs = query_pid_creation_time(pid), query_pid_creation_time(parent)
    return own is not None and theirs is not None and own < theirs


class ProcessIdentity:
    """Retained Win32 process handle + creation timestamp immune to PID reuse races."""

    def __init__(self, pid: int, *, expected_creation_time: int | None = None) -> None:
        handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, int(pid))
        if not handle:
            raise OSError(f"Cannot open process {pid} for identity verification")
        creation = _query_creation_time(handle)
        if creation is None:
            _kernel32.CloseHandle(handle)
            raise OSError(f"Cannot query creation time for process {pid}")
        self.pid = int(pid)
        self._handle: int | None = int(handle)
        self.creation_time = int(expected_creation_time) if expected_creation_time is not None else int(creation)

    def is_alive(self) -> bool:
        if self._handle is None:
            return False
        return _kernel32.WaitForSingleObject(self._handle, 0) == _WAIT_TIMEOUT

    def creation_time_matches(self) -> bool:
        if self._handle is None:
            return False
        if int(_kernel32.GetProcessId(self._handle)) != self.pid:
            return False
        live_creation = _query_creation_time(self._handle)
        return live_creation is not None and live_creation == self.creation_time

    def matches_pid(self, candidate_pid: int) -> bool:
        if candidate_pid != self.pid:
            return False
        if not self.is_alive():
            return False
        return self.creation_time_matches()

    def is_in(self, job: WindowsJobObject) -> bool | None:
        """`None` when Windows doesn't say."""
        inside = wintypes.BOOL(False)
        if self._handle is None or not job.handle or not _kernel32.IsProcessInJob(self._handle, job.handle, ctypes.byref(inside)):
            return None
        return bool(inside.value)

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            _kernel32.CloseHandle(handle)

    def __del__(self) -> None:
        with suppress(Exception):
            self.close()


def tcp_connection_owners(
    *,
    local_address: str,
    local_port: int,
    remote_address: str,
    remote_port: int,
    require_established: bool = True,
) -> list[int]:
    """Return all owning PIDs matching `(local_address, local_port) -> (remote_address, remote_port)`."""
    try:
        local_net = struct.unpack("<I", socket.inet_aton(local_address))[0]
        remote_net = struct.unpack("<I", socket.inet_aton(remote_address))[0]
    except OSError:
        return []

    size = wintypes.DWORD(0)
    ret = _iphlpapi.GetExtendedTcpTable(
        None, ctypes.byref(size), False, _AF_INET, _TCP_TABLE_OWNER_PID_CONNECTIONS, 0
    )
    if ret != _ERROR_INSUFFICIENT_BUFFER or size.value < 4:
        return []

    buf = None
    for _ in range(5):
        size.value = max(size.value, 4096) + 4096
        buf = ctypes.create_string_buffer(size.value)
        ret = _iphlpapi.GetExtendedTcpTable(
            buf, ctypes.byref(size), False, _AF_INET, _TCP_TABLE_OWNER_PID_CONNECTIONS, 0
        )
        if ret == 0:
            break
        if ret != _ERROR_INSUFFICIENT_BUFFER:
            return []
    else:
        return []

    assert buf is not None
    raw = buf.raw
    count = struct.unpack_from("<I", raw, 0)[0]
    offset = 4
    row_size = 24
    if offset + count * row_size > len(raw):
        count = (len(raw) - offset) // row_size

    owners: list[int] = []
    for idx in range(count):
        state, l_addr, l_port, r_addr, r_port, pid = struct.unpack_from("<6I", raw, offset + idx * row_size)
        if require_established and state != _MIB_TCP_STATE_ESTAB:
            continue
        if l_addr != local_net or r_addr != remote_net:
            continue
        if socket.ntohs(l_port & 0xFFFF) == local_port and socket.ntohs(r_port & 0xFFFF) == remote_port:
            owners.append(int(pid))
    return owners


def owner_of_loopback_connection(local_port: int, remote_port: int) -> int | None:
    """Return the unique owning PID of an ESTABLISHED loopback connection, or None if missing/ambiguous."""
    owners = tcp_connection_owners(
        local_address="127.0.0.1",
        local_port=local_port,
        remote_address="127.0.0.1",
        remote_port=remote_port,
        require_established=True,
    )
    return owners[0] if len(owners) == 1 else None


_together: WindowsJobObject | None = None
_together_lock = threading.Lock()


def _kept_together() -> WindowsJobObject | None:
    """The job that this process is in with everything it starts from now on, as a coalition on macOS.

    What has left its parent stays in there, and nothing may break away from it. Nothing if Windows refuses one.
    """
    global _together
    with _together_lock:
        if _together is None:
            with suppress(OSError):
                job = WindowsJobObject(kill_on_close=False)
                if job.assign_handle(_THIS_PROCESS):
                    _together = job
                else:
                    job.close()
        return _together


class WindowsCallers:
    """Fail-closed Windows peer verifier for loopback HTTP and WebSocket connections.

    In app-owned mode (`supervisor` provided) the exact live supervisor process (PID + creation time) is let in,
    and so are other programs of the person, such as `hyg` in a terminal. This server, all that it has started, also
    what has left its parent since, and pages in the app's web views are rejected as `FROM_AN_AGENT`.
    In terminal mode (`supervisor` is None), connections from this server or any of its
    descendants are rejected as `FROM_AN_AGENT`. Unknown/ambiguous sockets fail closed in both.
    """

    def __init__(
        self,
        *,
        port: int,
        supervisor: ProcessIdentity | None = None,
        from_agent_message: str = "An agent started this program, so it can\u2019t use Hypergravity.",
        unknown_message: str = "Hypergravity can\u2019t tell which program this is. Try again without running it as administrator.",
    ) -> None:
        self._port = int(port)
        self._supervisor = supervisor
        self._from_agent = from_agent_message
        self._unknown = unknown_message
        self._self_pid = os.getpid()
        self._self_creation = query_pid_creation_time(self._self_pid)
        # Without it nobody can tell where a program comes from whose parent has gone. Then only the app is let in.
        self._together = _kept_together() if supervisor is not None else None

    @property
    def supervisor(self) -> ProcessIdentity | None:
        return self._supervisor

    def _owners(self, own: int, theirs: int) -> list[int]:
        return tcp_connection_owners(
            local_address="127.0.0.1",
            local_port=own,
            remote_address="127.0.0.1",
            remote_port=theirs,
            require_established=True,
        )

    def holds(self, pid: int, own: int, theirs: int) -> bool:
        return self._owners(own, theirs) == [pid]

    def is_app(self, host: str, port: int) -> bool:
        if host != "127.0.0.1" or self._supervisor is None:
            return False
        if not self._supervisor.is_alive() or not self._supervisor.creation_time_matches():
            return False
        return self.holds(self._supervisor.pid, port, self._port)

    async def problem(self, host: str, port: int) -> str | None:
        if host != "127.0.0.1":
            return self._unknown
        return await asyncio.to_thread(self._check, port)

    def _check(self, client_port: int) -> str | None:
        owners = self._owners(client_port, self._port)
        if len(owners) != 1:
            return self._unknown

        owner_pid = owners[0]

        if self._supervisor is not None:
            if not self._supervisor.is_alive() or not self._supervisor.creation_time_matches():
                return self._unknown
            if owner_pid == self._supervisor.pid:
                return None
            return self._problem_with_other(owner_pid, client_port)

        # Terminal-started mode: reject self and any descendant of the helper process.
        return self._problem_with_pid(owner_pid)

    def _problem_with_other(self, pid: int, client_port: int) -> str | None:
        """What is wrong with a program that isn't the app. Only one that surely comes from elsewhere is let in."""
        if pid == self._self_pid or self._together is None:
            return self._from_agent
        try:
            program = ProcessIdentity(pid)
        except OSError:
            return self._unknown
        try:
            # While it is held, no other program can get this number.
            if not program.matches_pid(pid) or not self.holds(pid, client_port, self._port):
                return self._unknown
            is_ours = program.is_in(self._together)
            if is_ours is None:
                return self._unknown
            return self._from_agent if is_ours else self._problem_above(pid)
        finally:
            program.close()

    def _problem_above(self, pid: int) -> str | None:
        parents = snapshot_parent_pids()
        if pid not in parents:
            return self._unknown
        assert self._supervisor is not None
        below, seen = pid, {pid}
        while (above := parents.get(below)) is not None and above > 4 and above not in seen:
            if _is_older(below, above):
                return None  # The parent has gone, and its number belongs to another program now.
            if above == self._self_pid:
                return self._from_agent
            if above == self._supervisor.pid:
                # A terminal or an editor that the app has opened is the person's. What a page in the app asks isn't.
                image = query_pid_image_path(below)
                if image is None:
                    return self._unknown
                return self._from_agent if os.path.basename(image).casefold() == _WEB_VIEW else None
            seen.add(above)
            below = above
        return None

    def _problem_with_pid(self, pid: int) -> str | None:
        if pid == self._self_pid:
            return self._from_agent
        parents = snapshot_parent_pids()
        if pid not in parents:
            return self._unknown
        above: int | None = pid
        seen: set[int] = set()
        while above is not None and above > 4 and above not in seen:
            if above == self._self_pid:
                # Guard against recycled PIDs older than this server process.
                if self._self_creation is not None:
                    child_ct = query_pid_creation_time(pid)
                    if child_ct is not None and child_ct < self._self_creation:
                        return None
                return self._from_agent
            seen.add(above)
            above = parents.get(above)
        return None
