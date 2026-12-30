"""Native Windows platform primitives via Win32 ctypes and msvcrt.

Unifies:
- `win_dpapi`: `CryptProtectData`/`CryptUnprotectData` (`CRYPTPROTECT_UI_FORBIDDEN`, `HGDP\\x01`, scoped entropy)
- `win_acl`: owner-only protected DACLs, atomic private replacement, shared readers, path hazard rejection
- `win_jobs`: `WindowsJobObject` (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) and race-free `spawn_in_job`
- `win_callers`: fail-closed `GetExtendedTcpTable` + retained `ProcessIdentity` (`WindowsCallers`)
- `LockFileEx` locking, `GlobalMemoryStatusEx`, `PowerCreateRequest`/`SetThreadExecutionState`,
  Win32 clipboard, `GetAdaptersAddresses` LAN & verified Tailscale discovery, and process tree teardown.
"""

from __future__ import annotations

import ctypes
import errno
import getpass
import ipaddress
import msvcrt
import os
import platform as stdlib_platform
import signal
import socket
import subprocess
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .win_acl import (
    apply_private_acl,
    atomic_write_private,
    create_private_dir,
    current_user_sid,
    get_owner_and_dacl_sddl,
    is_reparse_point,
    private_sddl,
    private_security_attributes,
    read_shared_bytes,
    validate_windows_relative_path,
    verify_private_acl,
)
from .win_callers import (
    ProcessIdentity,
    WindowsCallers,
    owner_of_loopback_connection,
    query_pid_creation_time,
    resolve_supervisor_pid,
    snapshot_parent_pids,
    tcp_connection_owners,
)
from .win_dpapi import (
    CONFIG_DPAPI_FORMAT,
    CONFIG_DPAPI_VERSION,
    CRYPTPROTECT_UI_FORBIDDEN,
    MAGIC as DPAPI_MAGIC,
    DpapiError,
    DpapiSecretStore,
    SecretProtectionError,
    dpapi_protect,
    dpapi_unprotect,
    protect,
    scope_entropy,
    unprotect,
    unwrap_config_dict,
    wrap_config_dict,
)
from .win_jobs import JobManagedProcess, WindowsJobObject, spawn_in_job

# POSIX open() flags unavailable on Windows; mask to 0 and pair with explicit reparse checks + O_BINARY.
O_NOFOLLOW: int = 0
O_NOFOLLOW_ANY: int = 0
O_NONBLOCK: int = 0
O_CLOEXEC: int = 0
O_DIRECTORY: int = 0
O_BINARY: int = getattr(os, "O_BINARY", 0)

SIGKILL: int = signal.SIGTERM
SIGHUP: int = signal.SIGTERM

_GIB = float(1024**3)
_TAILSCALE_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")
_RFC1918_NETS = (
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
)

# Byte-range locking constants
_ADVISORY_LOCK_OFFSET = 0x7FFF0000
_LOCKFILE_FAIL_IMMEDIATELY = 0x00000001
_LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
_ERROR_LOCK_VIOLATION = 33
_ERROR_SHARING_VIOLATION = 32
_ERROR_IO_PENDING = 997
_ERROR_NOT_LOCKED = 158
_ERROR_ACCESS_DENIED = 5
_ERROR_BUFFER_OVERFLOW = 111

# Process constants
_PROCESS_TERMINATE = 0x0001
_SYNCHRONIZE = 0x00100000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259

# Power request / sleep prevention constants
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_POWER_REQUEST_CONTEXT_VERSION = 0
_POWER_REQUEST_CONTEXT_SIMPLE_STRING = 0x00000001
_POWER_REQUEST_SYSTEM_REQUIRED = 1
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# Clipboard constants
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

# IP Helper API constants
_AF_INET = 2
_GAA_FLAG_SKIP_ANYCAST = 0x0002
_GAA_FLAG_SKIP_MULTICAST = 0x0004
_GAA_FLAG_SKIP_DNS_SERVER = 0x0008
_IF_OPER_STATUS_UP = 1
_IF_TYPE_ETHERNET_CSMACD = 6
_IF_TYPE_IEEE80211 = 71
_IF_TYPE_SOFTWARE_LOOPBACK = 24
_IP_DAD_STATE_PREFERRED = 4

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)


# ---------------------------------------------------------------------------
# Win32 ctypes structures
# ---------------------------------------------------------------------------


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


class _REASON_CONTEXT_REASON(ctypes.Union):
    _fields_ = [
        ("SimpleReasonString", wintypes.LPWSTR),
    ]


class _REASON_CONTEXT(ctypes.Structure):
    _fields_ = [
        ("Version", wintypes.ULONG),
        ("Flags", wintypes.DWORD),
        ("Reason", _REASON_CONTEXT_REASON),
    ]


class _SOCKADDR_IN(ctypes.Structure):
    _fields_ = [
        ("sin_family", ctypes.c_ushort),
        ("sin_port", ctypes.c_ushort),
        ("sin_addr", ctypes.c_ubyte * 4),
        ("sin_zero", ctypes.c_char * 8),
    ]


class _SOCKET_ADDRESS(ctypes.Structure):
    _fields_ = [
        ("lpSockaddr", ctypes.c_void_p),
        ("iSockaddrLength", ctypes.c_int),
    ]


class _IP_ADAPTER_UNICAST_ADDRESS_LH(ctypes.Structure):
    pass


_IP_ADAPTER_UNICAST_ADDRESS_LH._fields_ = [
    ("Length", wintypes.ULONG),
    ("Flags", wintypes.DWORD),
    ("Next", ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS_LH)),
    ("Address", _SOCKET_ADDRESS),
    ("PrefixOrigin", ctypes.c_int),
    ("SuffixOrigin", ctypes.c_int),
    ("DadState", ctypes.c_int),
    ("ValidLifetime", wintypes.ULONG),
    ("PreferredLifetime", wintypes.ULONG),
    ("LeaseLifetime", wintypes.ULONG),
    ("OnLinkPrefixLength", ctypes.c_ubyte),
]


class _IP_ADAPTER_ADDRESSES_LH(ctypes.Structure):
    pass


_IP_ADAPTER_ADDRESSES_LH._fields_ = [
    ("Length", wintypes.ULONG),
    ("IfIndex", wintypes.DWORD),
    ("Next", ctypes.POINTER(_IP_ADAPTER_ADDRESSES_LH)),
    ("AdapterName", ctypes.c_char_p),
    ("FirstUnicastAddress", ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS_LH)),
    ("FirstAnycastAddress", ctypes.c_void_p),
    ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p),
    ("DnsSuffix", wintypes.LPWSTR),
    ("Description", wintypes.LPWSTR),
    ("FriendlyName", wintypes.LPWSTR),
    ("PhysicalAddress", ctypes.c_ubyte * 8),
    ("PhysicalAddressLength", wintypes.DWORD),
    ("Flags", wintypes.DWORD),
    ("Mtu", wintypes.DWORD),
    ("IfType", wintypes.DWORD),
    ("OperStatus", ctypes.c_int),
]


# ---------------------------------------------------------------------------
# Win32 function prototypes
# ---------------------------------------------------------------------------

_kernel32.LockFileEx.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(_OVERLAPPED),
]
_kernel32.LockFileEx.restype = wintypes.BOOL

_kernel32.UnlockFileEx.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(_OVERLAPPED),
]
_kernel32.UnlockFileEx.restype = wintypes.BOOL

_kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
_kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL

_kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(_SYSTEM_POWER_STATUS)]
_kernel32.GetSystemPowerStatus.restype = wintypes.BOOL

_kernel32.GetDiskFreeSpaceExW.argtypes = [
    wintypes.LPCWSTR,
    ctypes.POINTER(ctypes.c_uint64),
    ctypes.POINTER(ctypes.c_uint64),
    ctypes.POINTER(ctypes.c_uint64),
]
_kernel32.GetDiskFreeSpaceExW.restype = wintypes.BOOL

_kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
_kernel32.SetThreadExecutionState.restype = wintypes.DWORD

_kernel32.PowerCreateRequest.argtypes = [ctypes.POINTER(_REASON_CONTEXT)]
_kernel32.PowerCreateRequest.restype = wintypes.HANDLE

_kernel32.PowerSetRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
_kernel32.PowerSetRequest.restype = wintypes.BOOL

_kernel32.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
_kernel32.PowerClearRequest.restype = wintypes.BOOL

_kernel32.GetTickCount.argtypes = []
_kernel32.GetTickCount.restype = wintypes.DWORD

_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE

_kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL

_kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.TerminateProcess.restype = wintypes.BOOL

_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = ctypes.c_void_p

_kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
_kernel32.GlobalFree.restype = ctypes.c_void_p

_kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalLock.restype = ctypes.c_void_p

_kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalUnlock.restype = wintypes.BOOL

_user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
_user32.GetLastInputInfo.restype = wintypes.BOOL

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL

_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = wintypes.BOOL

_user32.EmptyClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL

_user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
_user32.SetClipboardData.restype = ctypes.c_void_p

_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = ctypes.c_void_p

_user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
_user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

_iphlpapi.GetAdaptersAddresses.argtypes = [
    wintypes.ULONG,
    wintypes.ULONG,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.ULONG),
]
_iphlpapi.GetAdaptersAddresses.restype = wintypes.ULONG


# ---------------------------------------------------------------------------
# File locking & low-level I/O
# ---------------------------------------------------------------------------


def _lock_overlapped(offset: int) -> _OVERLAPPED:
    ov = _OVERLAPPED()
    ov.Offset = offset & 0xFFFFFFFF
    ov.OffsetHigh = (offset >> 32) & 0xFFFFFFFF
    return ov


def lock_file(
    fd: int,
    *,
    exclusive: bool = True,
    nonblocking: bool = False,
    advisory_offset: bool = False,
) -> None:
    """Acquire a shared or exclusive file lock via `LockFileEx`.

    By default locks byte 0 (for dedicated permanent lock sentinels like `*.lock.guard`).
    Pass `advisory_offset=True` only when the locked file itself is read/written at byte 0.
    Maps `ERROR_LOCK_VIOLATION` to `BlockingIOError(EWOULDBLOCK)`.
    """
    handle = msvcrt.get_osfhandle(fd)
    flags = _LOCKFILE_EXCLUSIVE_LOCK if exclusive else 0
    if nonblocking:
        flags |= _LOCKFILE_FAIL_IMMEDIATELY
    ov = _lock_overlapped(_ADVISORY_LOCK_OFFSET if advisory_offset else 0)
    if not _kernel32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(ov)):
        err = ctypes.get_last_error()
        if err in (_ERROR_LOCK_VIOLATION, _ERROR_SHARING_VIOLATION, _ERROR_IO_PENDING):
            raise BlockingIOError(errno.EWOULDBLOCK, os.strerror(errno.EWOULDBLOCK))
        raise ctypes.WinError(err)


def unlock_file(fd: int, *, advisory_offset: bool = False) -> None:
    """Release a lock acquired by `lock_file`."""
    handle = msvcrt.get_osfhandle(fd)
    ov = _lock_overlapped(_ADVISORY_LOCK_OFFSET if advisory_offset else 0)
    if not _kernel32.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(ov)):
        err = ctypes.get_last_error()
        if err != _ERROR_NOT_LOCKED:
            raise ctypes.WinError(err)


def fsync_barrier(fd: int) -> None:
    os.fsync(fd)


def pread(fd: int, length: int, offset: int) -> bytes:
    pos = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, offset, os.SEEK_SET)
        return os.read(fd, length)
    finally:
        with suppress(OSError):
            os.lseek(fd, pos, os.SEEK_SET)


def pwrite(fd: int, data: bytes, offset: int) -> int:
    pos = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, offset, os.SEEK_SET)
        return os.write(fd, data)
    finally:
        with suppress(OSError):
            os.lseek(fd, pos, os.SEEK_SET)


def fchmod(fd: int, mode: int) -> None:
    return None


def chmod_private(path: Path | str, mode: int = 0o600) -> None:
    target = Path(path)
    if target.exists() and not is_reparse_point(target):
        with suppress(OSError):
            apply_private_acl(target, directory=target.is_dir())


class DirHandle:
    """Windows directory handle emulating POSIX `dir_fd` operations with reparse-point checks."""

    def __init__(self, path: Path) -> None:
        self.fd: int = -1
        self.path = path
        self._closed = False

    def _child(self, name: str) -> Path:
        if not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name or ":" in name:
            raise OSError(errno.EINVAL, "Invalid directory entry name")
        return self.path / name

    def open(self, name: str, flags: int, mode: int = 0o600) -> int:
        target = self._child(name)
        if is_reparse_point(target):
            raise OSError(errno.ELOOP, "Refusing to follow symlink or reparse point", str(target))
        return os.open(target, flags | O_BINARY, mode)

    def stat(self, name: str, *, follow_symlinks: bool = False) -> os.stat_result:
        return os.stat(self._child(name), follow_symlinks=follow_symlinks)

    def unlink(self, name: str) -> None:
        os.unlink(self._child(name))

    def replace(self, src_name: str, dst_name: str, dst_dir: DirHandle | None = None) -> None:
        dst_handle = self if dst_dir is None else dst_dir
        os.replace(self._child(src_name), dst_handle._child(dst_name))

    def listdir(self) -> list[str]:
        return os.listdir(self.path)

    def fchmod(self, mode: int) -> None:
        return None

    def fsync(self) -> None:
        return None

    def close(self) -> None:
        self._closed = True

    def __enter__(self) -> DirHandle:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


@contextmanager
def open_dir(path: Path | str, *, nofollow_any: bool = False) -> Iterator[DirHandle]:
    folder = Path(path)
    if not folder.exists():
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(folder))
    if is_reparse_point(folder):
        raise OSError(errno.ELOOP, "Refusing symlink directory", str(folder))
    if nofollow_any:
        for ancestor in folder.parents:
            if ancestor != ancestor.parent and is_reparse_point(ancestor):
                raise OSError(errno.ELOOP, "Refusing symlink ancestor", str(ancestor))
    if not folder.is_dir():
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(folder))
    handle = DirHandle(folder.resolve())
    try:
        yield handle
    finally:
        handle.close()


# ---------------------------------------------------------------------------
# User / home / owner lookup
# ---------------------------------------------------------------------------


def current_uid() -> int:
    return 0


def current_user_id_str() -> str:
    raw = current_username()
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in raw)
    return safe or "0"


def user_home_dir() -> Path:
    return Path.home()


def current_username() -> str:
    if name := os.environ.get("USERNAME"):
        return name
    # `getpass` only looks at such variables, which a program may have been started without.
    room = ctypes.create_unicode_buffer(257)
    size = wintypes.DWORD(len(room))
    return room.value if ctypes.WinDLL("advapi32").GetUserNameW(room, ctypes.byref(size)) else getpass.getuser()


def is_owned_by_current_user(st: os.stat_result) -> bool:
    return True


def is_private_to_current_user(st: os.stat_result) -> bool:
    return True


# ---------------------------------------------------------------------------
# Process group & teardown
# ---------------------------------------------------------------------------


def new_session_kwargs() -> dict[str, Any]:
    return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}


def set_own_process_group() -> None:
    return None


def allow_many_open_files(count: int = 4096) -> None:
    return None


def process_start_time(pid: int) -> str | None:
    ft = query_pid_creation_time(pid)
    return f"{ft:016x}" if ft is not None else None


def is_process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
    try:
        code = wintypes.DWORD(0)
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == _STILL_ACTIVE
    finally:
        _kernel32.CloseHandle(handle)


def is_process_group_alive(pgid: int) -> bool:
    return is_process_alive(pgid)


def snapshot_processes() -> dict[int, int]:
    return snapshot_parent_pids()


def _descendant_pids(root_pid: int) -> list[int]:
    parents = snapshot_parent_pids()
    children_map: dict[int, list[int]] = {}
    for pid, ppid in parents.items():
        if pid != ppid:
            children_map.setdefault(ppid, []).append(pid)

    creation_times: dict[int, int | None] = {root_pid: query_pid_creation_time(root_pid)}
    order: list[int] = [root_pid]
    seen: set[int] = {root_pid}
    queue: deque[int] = deque([root_pid])
    while queue:
        current = queue.popleft()
        parent_ct = creation_times.get(current)
        for child in children_map.get(current, ()):
            if child in seen:
                continue
            child_ct = query_pid_creation_time(child)
            if parent_ct is not None and child_ct is not None and child_ct < parent_ct:
                continue
            seen.add(child)
            creation_times[child] = child_ct
            order.append(child)
            queue.append(child)
    return order


def _terminate_pid(pid: int) -> None:
    if pid <= 0 or pid == os.getpid():
        return
    handle = _kernel32.OpenProcess(_PROCESS_TERMINATE | _SYNCHRONIZE, False, int(pid))
    if not handle:
        return
    try:
        _kernel32.TerminateProcess(handle, 1)
    finally:
        _kernel32.CloseHandle(handle)


def kill_process_tree(pid: int, *, grace_seconds: float = 0.2) -> None:
    if pid <= 0 or pid == os.getpid():
        return
    root_sync = _kernel32.OpenProcess(_SYNCHRONIZE, False, int(pid))
    try:
        targets = _descendant_pids(pid)
        for target in targets:
            _terminate_pid(target)
        for target in _descendant_pids(pid):
            if target not in targets:
                _terminate_pid(target)
        if root_sync and grace_seconds > 0:
            _kernel32.WaitForSingleObject(root_sync, int(max(1, grace_seconds * 1000)))
    finally:
        if root_sync:
            _kernel32.CloseHandle(root_sync)


def signal_process_group(pid: int, sig: int | None = None, *, force: bool = False) -> None:
    kill_process_tree(pid, grace_seconds=0.0 if force else 0.05)


def machine_arch() -> str:
    raw = stdlib_platform.machine().lower()
    if raw in ("amd64", "x86_64"):
        return "amd64"
    if raw in ("arm64", "aarch64"):
        return "arm64"
    return raw or "amd64"


# ---------------------------------------------------------------------------
# Memory, Disk, Power, Idle & Sleep Prevention
# ---------------------------------------------------------------------------


def _memory_status() -> _MEMORYSTATUSEX:
    st = _MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not _kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        raise ctypes.WinError(ctypes.get_last_error())
    if st.ullTotalPhys == 0 or st.ullAvailPhys > st.ullTotalPhys:
        raise RuntimeError("Invalid Windows GlobalMemoryStatusEx reading.")
    return st


def get_total_memory_bytes() -> int:
    return int(_memory_status().ullTotalPhys)


def is_memory_pressure_high() -> bool | None:
    try:
        st = _memory_status()
    except OSError:
        return None
    return int(st.dwMemoryLoad) >= 90


def get_memory_telemetry() -> dict[str, float]:
    """Return real Windows RAM telemetry via `GlobalMemoryStatusEx`. Fails closed on OS error."""
    st = _memory_status()
    total_gb = st.ullTotalPhys / _GIB
    avail_gb = st.ullAvailPhys / _GIB
    used_gb = max(0.0, total_gb - avail_gb)
    return {
        "memory_total_gb": round(total_gb, 2),
        "memory_used_gb": round(used_gb, 2),
        "memory_available_gb": round(avail_gb, 2),
        "swap_used_gb": 0.0,
    }


def disk_free_gb(path: Path | str) -> float | None:
    try:
        current = Path(path).expanduser()
        while True:
            if current.is_symlink() and not current.exists():
                return None
            if current.exists():
                break
            parent = current.parent
            if parent == current:
                return None
            current = parent
        avail = ctypes.c_uint64(0)
        total = ctypes.c_uint64(0)
        free = ctypes.c_uint64(0)
        if not _kernel32.GetDiskFreeSpaceExW(
            str(current), ctypes.byref(avail), ctypes.byref(total), ctypes.byref(free)
        ):
            return None
        return avail.value / _GIB
    except OSError:
        return None


def get_power_status() -> tuple[str, int | None] | None:
    status = _SYSTEM_POWER_STATUS()
    if not _kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None
    if status.ACLineStatus == 1:
        source = "ac"
    elif status.ACLineStatus == 0:
        source = "battery"
    else:
        source = "unknown"
    percent = int(status.BatteryLifePercent) if status.BatteryLifePercent <= 100 else None
    return source, percent


def get_idle_seconds() -> float | None:
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if not _user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    now_ms = int(_kernel32.GetTickCount())
    elapsed_ms = (now_ms - int(info.dwTime)) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def prevent_sleep(enabled: bool) -> bool:
    """Set or clear Windows system sleep inhibition on the calling thread (`SetThreadExecutionState`)."""
    flags = (_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED) if enabled else _ES_CONTINUOUS
    return bool(_kernel32.SetThreadExecutionState(flags))


class KeepAwakeGuard:
    """Single-thread Windows sleep inhibitor preferring `PowerCreateRequest` with `SetThreadExecutionState` fallback.

    Never requests display wakefulness or away mode; acquires once on False->True and releases once on True->False.
    """

    def __init__(self, reason: str = "Hypergravity Night Shift running on AC power") -> None:
        self._reason = reason
        self._lock = threading.Lock()
        self._active = False
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._ok = False

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def set_enabled(self, enabled: bool) -> bool:
        with self._lock:
            want = bool(enabled)
            if want == self._active:
                return self._ok if want else True
            if want:
                stop_ev = threading.Event()
                ready_ev = threading.Event()
                result = [False]

                def _worker() -> None:
                    req_handle: int | None = None
                    used_exec_state = False
                    ctx = _REASON_CONTEXT()
                    ctx.Version = _POWER_REQUEST_CONTEXT_VERSION
                    ctx.Flags = _POWER_REQUEST_CONTEXT_SIMPLE_STRING
                    ctx.Reason.SimpleReasonString = self._reason
                    h = _kernel32.PowerCreateRequest(ctypes.byref(ctx))
                    if h and h != _INVALID_HANDLE_VALUE:
                        if _kernel32.PowerSetRequest(h, _POWER_REQUEST_SYSTEM_REQUIRED):
                            req_handle = int(h)
                            result[0] = True
                        else:
                            _kernel32.CloseHandle(h)
                    if not result[0]:
                        if prevent_sleep(True):
                            used_exec_state = True
                            result[0] = True
                    ready_ev.set()
                    if not result[0]:
                        return
                    try:
                        stop_ev.wait()
                    finally:
                        if req_handle is not None:
                            _kernel32.PowerClearRequest(req_handle, _POWER_REQUEST_SYSTEM_REQUIRED)
                            _kernel32.CloseHandle(req_handle)
                        if used_exec_state:
                            prevent_sleep(False)

                thread = threading.Thread(target=_worker, name="hg-keep-awake", daemon=True)
                thread.start()
                ready_ev.wait(timeout=2.0)
                self._stop_event = stop_ev
                self._thread = thread
                self._ok = result[0]
                self._active = result[0]
                if not result[0]:
                    stop_ev.set()
                    thread.join(timeout=1.0)
                    self._thread = None
                return self._ok
            else:
                self._stop_locked()
                return True

    def _stop_locked(self) -> None:
        stop_ev, self._stop_event = self._stop_event, None
        thread, self._thread = self._thread, None
        self._active = False
        self._ok = False
        if stop_ev is not None:
            stop_ev.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def close(self) -> None:
        with self._lock:
            self._stop_locked()

    def __enter__(self) -> KeepAwakeGuard:
        self.set_enabled(True)
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Win32 Clipboard
# ---------------------------------------------------------------------------


def _open_clipboard_retry(attempts: int = 5, delay: float = 0.01) -> bool:
    for idx in range(attempts):
        if _user32.OpenClipboard(None):
            return True
        if idx + 1 < attempts:
            time.sleep(delay)
    return False


def copy_to_clipboard(text: str) -> bool:
    encoded = text.encode("utf-16-le") + b"\x00\x00"
    if not _open_clipboard_retry():
        return False
    hmem = None
    try:
        if not _user32.EmptyClipboard():
            return False
        hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            _kernel32.GlobalUnlock(hmem)
        if not _user32.SetClipboardData(_CF_UNICODETEXT, hmem):
            return False
        hmem = None
        return True
    finally:
        if hmem:
            _kernel32.GlobalFree(hmem)
        _user32.CloseClipboard()


def read_from_clipboard() -> str | None:
    if not _user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
        return None
    if not _open_clipboard_retry():
        return None
    try:
        handle = _user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


# ---------------------------------------------------------------------------
# Network Adapter Discovery (iphlpapi)
# ---------------------------------------------------------------------------


def _enumerate_ipv4_adapters() -> list[tuple[int, str, str, str]]:
    """Return `(if_type, friendly_name, description, ipv4)` for active preferred IPv4 adapters."""
    flags = _GAA_FLAG_SKIP_ANYCAST | _GAA_FLAG_SKIP_MULTICAST | _GAA_FLAG_SKIP_DNS_SERVER
    size = wintypes.ULONG(16 * 1024)
    buf = None
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value)
        ret = _iphlpapi.GetAdaptersAddresses(_AF_INET, flags, None, buf, ctypes.byref(size))
        if ret == 0:
            break
        if ret != _ERROR_BUFFER_OVERFLOW:
            return []
    else:
        return []

    assert buf is not None
    results: list[tuple[int, str, str, str]] = []
    node_ptr = ctypes.cast(buf, ctypes.POINTER(_IP_ADAPTER_ADDRESSES_LH))
    while node_ptr:
        adapter = node_ptr.contents
        if adapter.OperStatus == _IF_OPER_STATUS_UP and adapter.IfType != _IF_TYPE_SOFTWARE_LOOPBACK:
            friendly = adapter.FriendlyName or ""
            desc = adapter.Description or ""
            uni_ptr = adapter.FirstUnicastAddress
            while uni_ptr:
                uni = uni_ptr.contents
                sock_ptr = uni.Address.lpSockaddr
                if (
                    sock_ptr
                    and uni.Address.iSockaddrLength >= ctypes.sizeof(_SOCKADDR_IN)
                    and uni.DadState == _IP_DAD_STATE_PREFERRED
                ):
                    sa = ctypes.cast(sock_ptr, ctypes.POINTER(_SOCKADDR_IN)).contents
                    if sa.sin_family == _AF_INET:
                        ip_str = socket.inet_ntoa(bytes(sa.sin_addr))
                        try:
                            addr = ipaddress.IPv4Address(ip_str)
                        except ValueError:
                            addr = None
                        if (
                            addr is not None
                            and not addr.is_loopback
                            and not addr.is_link_local
                            and not addr.is_unspecified
                            and not addr.is_multicast
                        ):
                            results.append((int(adapter.IfType), friendly, desc, ip_str))
                uni_ptr = uni.Next
        node_ptr = adapter.Next
    return results


def _is_virtual_adapter(name: str, desc: str) -> bool:
    low = f"{name} {desc}".lower()
    return any(
        token in low
        for token in (
            "vethernet", "hyper-v", "wsl", "docker", "virtualbox", "vmware",
            "tailscale", "zerotier", "loopback", "tap-", "wintun", "wireguard",
        )
    )


def discover_lan_ip() -> str | None:
    """Discover an active physical RFC1918 LAN IPv4 address (Wi-Fi/Ethernet preferred)."""
    adapters = _enumerate_ipv4_adapters()
    wifi_rfc1918: list[str] = []
    eth_rfc1918: list[str] = []
    for if_type, friendly, desc, ip_str in adapters:
        addr = ipaddress.IPv4Address(ip_str)
        if addr in _TAILSCALE_CGNAT or _is_virtual_adapter(friendly, desc):
            continue
        if any(addr in net for net in _RFC1918_NETS):
            if if_type == _IF_TYPE_IEEE80211:
                wifi_rfc1918.append(ip_str)
            elif if_type == _IF_TYPE_ETHERNET_CSMACD:
                eth_rfc1918.append(ip_str)
    if wifi_rfc1918:
        return wifi_rfc1918[0]
    if eth_rfc1918:
        return eth_rfc1918[0]
    return None


def discover_tailscale_ip() -> str | None:
    """Discover an active IPv4 address in `100.64.0.0/10` on a verified Tailscale adapter."""
    adapters = _enumerate_ipv4_adapters()
    for _if_type, friendly, desc, ip_str in adapters:
        addr = ipaddress.IPv4Address(ip_str)
        if addr not in _TAILSCALE_CGNAT:
            continue
        low = f"{friendly} {desc}".lower()
        # Require explicit Tailscale adapter identity; CGNAT IP alone is not sufficient.
        if "tailscale" in low:
            return ip_str
    return None


__all__ = [
    "CONFIG_DPAPI_FORMAT",
    "CONFIG_DPAPI_VERSION",
    "CRYPTPROTECT_UI_FORBIDDEN",
    "DPAPI_MAGIC",
    "O_BINARY",
    "O_CLOEXEC",
    "O_DIRECTORY",
    "O_NOFOLLOW",
    "O_NOFOLLOW_ANY",
    "O_NONBLOCK",
    "SIGHUP",
    "SIGKILL",
    "DirHandle",
    "DpapiError",
    "DpapiSecretStore",
    "JobManagedProcess",
    "KeepAwakeGuard",
    "ProcessIdentity",
    "SecretProtectionError",
    "WindowsCallers",
    "WindowsJobObject",
    "allow_many_open_files",
    "apply_private_acl",
    "atomic_write_private",
    "chmod_private",
    "copy_to_clipboard",
    "create_private_dir",
    "current_uid",
    "current_user_id_str",
    "current_user_sid",
    "current_username",
    "discover_lan_ip",
    "discover_tailscale_ip",
    "disk_free_gb",
    "dpapi_protect",
    "dpapi_unprotect",
    "fchmod",
    "fsync_barrier",
    "get_idle_seconds",
    "get_memory_telemetry",
    "get_owner_and_dacl_sddl",
    "get_power_status",
    "get_total_memory_bytes",
    "is_memory_pressure_high",
    "is_owned_by_current_user",
    "is_private_to_current_user",
    "is_process_alive",
    "is_process_group_alive",
    "is_reparse_point",
    "kill_process_tree",
    "lock_file",
    "machine_arch",
    "new_session_kwargs",
    "open_dir",
    "owner_of_loopback_connection",
    "pread",
    "prevent_sleep",
    "private_sddl",
    "private_security_attributes",
    "process_start_time",
    "protect",
    "pwrite",
    "query_pid_creation_time",
    "read_from_clipboard",
    "read_shared_bytes",
    "scope_entropy",
    "set_own_process_group",
    "signal_process_group",
    "snapshot_parent_pids",
    "snapshot_processes",
    "spawn_in_job",
    "tcp_connection_owners",
    "unlock_file",
    "unprotect",
    "unwrap_config_dict",
    "user_home_dir",
    "validate_windows_relative_path",
    "verify_private_acl",
    "wrap_config_dict",
]
