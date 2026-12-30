"""Windows Job Objects and race-free suspended process spawning via pure ctypes."""

from __future__ import annotations

import ctypes
import os
import subprocess
from contextlib import suppress
from ctypes import wintypes
from pathlib import Path
from typing import Any

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_WAIT_TIMEOUT = 0x00000102
_STILL_ACTIVE = 259

_CREATE_SUSPENDED = 0x00000004
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_UNICODE_ENVIRONMENT = 0x00000400

_JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


_kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
_kernel32.CreateJobObjectW.restype = wintypes.HANDLE

_kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_kernel32.SetInformationJobObject.restype = wintypes.BOOL

_kernel32.QueryInformationJobObject.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryInformationJobObject.restype = wintypes.BOOL

_kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_kernel32.AssignProcessToJobObject.restype = wintypes.BOOL

_kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
_kernel32.IsProcessInJob.restype = wintypes.BOOL

_kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.TerminateJobObject.restype = wintypes.BOOL

_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE

_kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.TerminateProcess.restype = wintypes.BOOL

_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD

_kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
_kernel32.ResumeThread.restype = wintypes.DWORD

_kernel32.CreateProcessW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    ctypes.POINTER(_STARTUPINFOW),
    ctypes.POINTER(_PROCESS_INFORMATION),
]
_kernel32.CreateProcessW.restype = wintypes.BOOL


class WindowsJobObject:
    """Unnamed, non-inheritable Win32 Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`."""

    def __init__(self, name: str | None = None, *, kill_on_close: bool = True) -> None:
        handle = _kernel32.CreateJobObjectW(None, name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self._handle: int | None = int(handle)
        if kill_on_close:
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = _kernel32.SetInformationJobObject(
                self._handle,
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                err = ctypes.get_last_error()
                self.close()
                raise ctypes.WinError(err)

    @property
    def handle(self) -> int | None:
        return self._handle

    def assign_handle(self, proc_handle: int) -> bool:
        if self._handle is None or not proc_handle:
            return False
        return bool(_kernel32.AssignProcessToJobObject(self._handle, proc_handle))

    def assign_pid(self, pid: int) -> bool:
        if self._handle is None or pid <= 0:
            return False
        proc = _kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, int(pid))
        if not proc:
            return False
        try:
            return bool(_kernel32.AssignProcessToJobObject(self._handle, proc))
        finally:
            _kernel32.CloseHandle(proc)

    def contains_handle(self, proc_handle: int) -> bool:
        if self._handle is None or not proc_handle:
            return False
        inside = wintypes.BOOL(False)
        if not _kernel32.IsProcessInJob(proc_handle, self._handle, ctypes.byref(inside)):
            return False
        return bool(inside.value)

    def contains_pid(self, pid: int) -> bool:
        if self._handle is None or pid <= 0:
            return False
        proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not proc:
            return False
        try:
            return self.contains_handle(proc)
        finally:
            _kernel32.CloseHandle(proc)

    def active_process_count(self) -> int:
        if self._handle is None:
            return 0
        acct = _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
        ret_len = wintypes.DWORD(0)
        ok = _kernel32.QueryInformationJobObject(
            self._handle,
            _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
            ctypes.byref(acct),
            ctypes.sizeof(acct),
            ctypes.byref(ret_len),
        )
        if not ok:
            return 0
        return int(acct.ActiveProcesses)

    def terminate(self, exit_code: int = 1) -> bool:
        if self._handle is None:
            return False
        return bool(_kernel32.TerminateJobObject(self._handle, int(exit_code)))

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            _kernel32.CloseHandle(handle)

    def __enter__(self) -> WindowsJobObject:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __del__(self) -> None:
        with suppress(Exception):
            self.close()


class JobManagedProcess:
    """Process launched suspended and assigned to a `WindowsJobObject` before first instruction."""

    def __init__(self, pid: int, proc_handle: int, job: WindowsJobObject, *, owns_job: bool) -> None:
        self.pid = pid
        self._handle: int | None = proc_handle
        self.job = job
        self._owns_job = owns_job

    def is_alive(self) -> bool:
        if self._handle is None:
            return False
        return _kernel32.WaitForSingleObject(self._handle, 0) == _WAIT_TIMEOUT

    def exit_code(self) -> int | None:
        if self._handle is None:
            return None
        code = wintypes.DWORD(0)
        if not _kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)):
            return None
        return None if code.value == _STILL_ACTIVE else int(code.value)

    def wait(self, timeout: float | None = None) -> int | None:
        if self._handle is None:
            return None
        ms = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000))
        res = _kernel32.WaitForSingleObject(self._handle, ms)
        if res == _WAIT_TIMEOUT:
            return None
        return self.exit_code()

    def terminate_tree(self, *, exit_code: int = 1, wait_timeout: float = 2.0) -> None:
        self.job.terminate(exit_code)
        if self._handle is not None:
            _kernel32.WaitForSingleObject(self._handle, int(max(1, wait_timeout * 1000)))

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            _kernel32.CloseHandle(handle)
        if self._owns_job:
            self.job.close()

    def __enter__(self) -> JobManagedProcess:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def spawn_in_job(
    argv: list[str],
    *,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    job: WindowsJobObject | None = None,
) -> JobManagedProcess:
    """Create a Windows process suspended, assign it to `job`, verify membership, then resume.

    Eliminates the spawn-to-assign race so the child can never spawn escaped descendants.
    """
    if not argv:
        raise ValueError("argv cannot be empty")
    owns_job = job is None
    active_job = job if job is not None else WindowsJobObject(kill_on_close=True)

    cmdline_str = subprocess.list2cmdline(argv)
    cmdline_buf = ctypes.create_unicode_buffer(cmdline_str)

    env_buf: Any = None
    flags = _CREATE_SUSPENDED | _CREATE_NEW_PROCESS_GROUP
    if env is not None:
        pairs = [f"{k}={v}" for k, v in env.items() if k and "=" not in k and "\0" not in k and "\0" not in v]
        raw_env = ("\0".join(pairs) + "\0\0").encode("utf-16-le")
        env_buf = ctypes.create_string_buffer(raw_env, len(raw_env))
        flags |= _CREATE_UNICODE_ENVIRONMENT

    si = _STARTUPINFOW()
    si.cb = ctypes.sizeof(_STARTUPINFOW)
    pi = _PROCESS_INFORMATION()

    ok = _kernel32.CreateProcessW(
        None,
        cmdline_buf,
        None,
        None,
        False,
        flags,
        ctypes.addressof(env_buf) if env_buf is not None else None,
        os.fspath(cwd) if cwd is not None else None,
        ctypes.byref(si),
        ctypes.byref(pi),
    )
    if not ok:
        err = ctypes.get_last_error()
        if owns_job:
            active_job.close()
        raise ctypes.WinError(err)

    try:
        if not active_job.assign_handle(pi.hProcess) or not active_job.contains_handle(pi.hProcess):
            err = ctypes.get_last_error()
            _kernel32.TerminateProcess(pi.hProcess, 1)
            raise ctypes.WinError(err or 5)
        if _kernel32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
            err = ctypes.get_last_error()
            _kernel32.TerminateProcess(pi.hProcess, 1)
            raise ctypes.WinError(err)
    except BaseException:
        _kernel32.CloseHandle(pi.hThread)
        _kernel32.CloseHandle(pi.hProcess)
        if owns_job:
            active_job.close()
        raise

    _kernel32.CloseHandle(pi.hThread)
    return JobManagedProcess(int(pi.dwProcessId), int(pi.hProcess), active_job, owns_job=owns_job)
