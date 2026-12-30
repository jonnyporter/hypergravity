"""Starts, watches and ends the program that runs a model.

Each loaded model has one program of its own. When it ends, all memory of the model is free, which
macOS guarantees and no library can. When the helper ends, for whatever reason, the program sees
its input close and ends too.
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from operator import gt
from pathlib import Path
from typing import Any

from ..conversation import estimate
from ..lmstudio import StreamEvent
from . import drives, sandbox, words
from .find import Found
from .mac import look_at, windows_is_running, windows_process_memory

# A socket's whole path may have 103 characters.
_LONGEST_FOLDER = 80
_LINE_LIMIT = 64 * 1024 * 1024

ProgressCallback = Callable[[float], Awaitable[None]]


class EngineError(RuntimeError):
    """Something went wrong with a model. The text is for people."""


class EngineStopped(EngineError):
    """The engine process exited unexpectedly."""


class LoadCancelled(EngineError):
    """A person stopped the loading."""


class InvalidCall(EngineError):
    """The model failed to write a complete call. No tool has run."""


class ConversationTooLong(EngineError):
    """It has more tokens than the model has room for."""

    def __init__(self, used: int, length: int, *, can_be_longer: bool = True) -> None:
        super().__init__(words.conversation_too_long(length, can_be_longer))
        self.used, self.length = used, length


def private_folder(base: Path) -> Path:
    """An empty folder that only this user can open."""
    base = Path(os.path.realpath(base))
    try:
        if len(str(base)) <= _LONGEST_FOLDER:
            base.mkdir(parents=True, exist_ok=True, mode=0o700)
            # The number tells later whether its owner is still running.
            folder = base / f"{os.getpid()}-{secrets.token_hex(3)}"
            folder.mkdir(mode=0o700)
            return folder
    except OSError:
        pass
    return Path(os.path.realpath(tempfile.mkdtemp(prefix=f"hg-{os.getpid()}-")))


def left_behind(base: Path) -> list[Path]:
    """The folders of engines whose helper is gone, because it crashed or was killed."""
    found = []
    for folder, before in ((base, ""), (Path(tempfile.gettempdir()), "hg-")):
        try:
            names = [entry.name for entry in os.scandir(folder) if entry.name.startswith(before)]
        except OSError:
            continue
        for name in names:
            pid = name.removeprefix(before).partition("-")[0]
            if not (pid.isdigit() and _is_running(int(pid))) and (pid.isdigit() or not before):
                found.append(folder / name)
    return found


def _is_running(pid: int) -> bool:
    if sys.platform == "win32":
        return windows_is_running(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


_WINDOWS_SAFE_ENV_KEYS = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "SYSTEMDRIVE",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
)
_WINDOWS_STRICT_ENV_KEYS = ("SYSTEMROOT", "WINDIR")


def _windows_child_env(own: Path, extra: dict[str, str], *, strict: bool = False) -> dict[str, str]:
    """Minimal scrubbed Windows environment for child engine processes.

    Never inherits bearer tokens, API keys, or arbitrary parent environment variables.
    """
    keys = _WINDOWS_STRICT_ENV_KEYS if strict else _WINDOWS_SAFE_ENV_KEYS
    env: dict[str, str] = {}
    for key in keys:
        val = os.environ.get(key)
        if val:
            env[key] = val
    sys_root = env.get("SYSTEMROOT") or os.environ.get("SYSTEMROOT") or r"C:\Windows"
    env.setdefault("SystemRoot", sys_root)
    if "SYSTEMROOT" in env and "SystemRoot" in env:
        del env["SYSTEMROOT"]
    env.setdefault("WINDIR", sys_root)
    base_path = os.path.join(sys_root, "System32")
    if not strict:
        base_path = os.pathsep.join([base_path, sys_root])
    env["TEMP"] = str(own)
    env["TMP"] = str(own)
    env["PATH"] = base_path
    # Merge caller overrides case-insensitively on Windows while keeping System32 reachable.
    key_map = {k.upper(): k for k in env}
    for k, v in extra.items():
        ku = k.upper()
        if ku == "PATH":
            combined = v
            if os.path.join(sys_root, "System32").lower() not in combined.lower():
                combined = f"{combined}{os.pathsep}{base_path}" if combined else base_path
            env[key_map.get("PATH", "PATH")] = combined
        else:
            existing = key_map.get(ku)
            if existing and existing != k:
                del env[existing]
            env[k] = v
            key_map[ku] = k
    return env


def _attach_windows_kill_job(pid: int, *, resume_suspended: bool = False) -> int:
    """Create a Windows Job Object with KILL_ON_JOB_CLOSE, assign `pid`, verify, and optionally resume.

    Raises OSError if containment fails (terminating the suspended child so it never runs uncontained).
    """
    from ctypes import wintypes

    class _BASIC_LIMIT(ctypes.Structure):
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

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class _EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BASIC_LIMIT),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _THREADENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", wintypes.LONG),
            ("tpDeltaPri", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
        ]

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.IsProcessInJob.restype = wintypes.BOOL
    kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Thread32First.restype = wintypes.BOOL
    kernel32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_THREADENTRY32)]
    kernel32.Thread32Next.restype = wintypes.BOOL
    kernel32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_THREADENTRY32)]
    kernel32.OpenThread.restype = wintypes.HANDLE
    kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError("CreateJobObjectW failed")
    info = _EXTENDED_LIMIT()
    # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (0x2000); explicitly no breakaway flags.
    info.BasicLimitInformation.LimitFlags = 0x2000
    if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        kernel32.CloseHandle(job)
        raise OSError("SetInformationJobObject failed")

    # PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION
    proc_handle = kernel32.OpenProcess(0x0100 | 0x0001 | 0x1000, False, pid)
    if not proc_handle:
        kernel32.CloseHandle(job)
        raise OSError(f"OpenProcess({pid}) failed")
    try:
        in_job = wintypes.BOOL(0)
        if not kernel32.AssignProcessToJobObject(job, proc_handle):
            kernel32.TerminateProcess(proc_handle, 1)
            kernel32.CloseHandle(job)
            raise OSError(f"AssignProcessToJobObject({pid}) failed")
        if not kernel32.IsProcessInJob(proc_handle, job, ctypes.byref(in_job)) or not in_job.value:
            kernel32.TerminateProcess(proc_handle, 1)
            kernel32.CloseHandle(job)
            raise OSError(f"IsProcessInJob({pid}) verification failed")
    finally:
        kernel32.CloseHandle(proc_handle)

    if resume_suspended:
        snap = kernel32.CreateToolhelp32Snapshot(0x00000004, 0)  # TH32CS_SNAPTHREAD
        if snap and snap != ctypes.c_void_p(-1).value:
            try:
                entry = _THREADENTRY32(dwSize=ctypes.sizeof(_THREADENTRY32))
                resumed = 0
                if kernel32.Thread32First(snap, ctypes.byref(entry)):
                    while True:
                        if entry.th32OwnerProcessID == pid:
                            thread_h = kernel32.OpenThread(0x0002, False, entry.th32ThreadID)
                            if thread_h:
                                try:
                                    kernel32.ResumeThread(thread_h)
                                    resumed += 1
                                finally:
                                    kernel32.CloseHandle(thread_h)
                        if not kernel32.Thread32Next(snap, ctypes.byref(entry)):
                            break
                if resumed == 0:
                    _terminate_windows_job(int(job))
                    kernel32.CloseHandle(job)
                    raise OSError(f"Failed to resume primary thread for pid {pid}")
            finally:
                kernel32.CloseHandle(snap)
    return int(job)


def _windows_job_active_processes(job_handle: int | None) -> int:
    if sys.platform != "win32" or not job_handle:
        return 0
    from ctypes import wintypes

    class _ACCOUNTING(ctypes.Structure):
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

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    acct = _ACCOUNTING()
    if kernel32.QueryInformationJobObject(
        ctypes.c_void_p(job_handle), 1, ctypes.byref(acct), ctypes.sizeof(acct), None
    ):
        return int(acct.ActiveProcesses)
    return 0


def _terminate_windows_job(job_handle: int | None) -> None:
    if sys.platform != "win32" or not job_handle:
        return
    from ctypes import wintypes

    with suppress(OSError, AttributeError):
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateJobObject(ctypes.c_void_p(job_handle), 1)


def _close_windows_handle(handle: int | None) -> None:
    if sys.platform == "win32" and handle:
        with suppress(OSError, AttributeError):
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))  # type: ignore[attr-defined]


class Child:
    def __init__(
        self,
        program: Path,
        arguments: Callable[[Path], list[str]],
        *,
        base: Path,
        folders: Iterable[Path] = (),
        files: Iterable[Path] = (),
        env: dict[str, str] | None = None,
        user_folders: str = "",
        line_limit: int = _LINE_LIMIT,
        max_stderr_bytes: int = 64 * 1024,
        strict_env: bool = False,
    ) -> None:
        """`user_folders` names folders of its own among the user's caches and temporary files."""
        self.program = program
        self.own = private_folder(base)
        self._arguments = arguments
        self._folders, self._files = list(folders), list(files)
        self._env = env or {}
        self._user_folders = user_folders
        self._line_limit = line_limit
        self._max_stderr_bytes = max_stderr_bytes
        self._strict_env = strict_env
        self._process: asyncio.subprocess.Process | None = None
        self._reading_errors: asyncio.Task[None] | None = None
        self._job_handle: int | None = None
        self._proc_handle: int | None = None
        self._stderr_bytes = 0
        # The last things it complained about, for finding out why it ended. Never shown.
        self.complaints: deque[str] = deque(maxlen=60)

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process else None

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.returncode is None

    @property
    def exit_code(self) -> int | None:
        return self._process.returncode if self._process else None

    async def start(self) -> None:
        if sys.platform == "win32":
            create_suspended = 0x00000004
            flags = (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | create_suspended
            )
            self._process = await asyncio.create_subprocess_exec(
                str(self.program), *self._arguments(self.own),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.own,
                env=_windows_child_env(self.own, self._env, strict=self._strict_env),
                creationflags=flags,
                limit=self._line_limit,
            )
            try:
                self._job_handle = _attach_windows_kill_job(self._process.pid, resume_suspended=True)
                # Keep a SYNCHRONIZE process handle so we detect leader exit immediately even if a
                # descendant holds inherited stdout/stderr pipes open (asyncio proc.wait waits on pipes).
                k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
                k32.OpenProcess.restype = ctypes.c_void_p
                k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
                hp = k32.OpenProcess(0x00100000 | 0x1000, False, self._process.pid)
                self._proc_handle = int(hp) if hp else None
            except BaseException:
                with suppress(ProcessLookupError, OSError):
                    self._process.kill()
                await self._process.wait()
                raise
            self._reading_errors = asyncio.create_task(self._read_errors())
            return
        if sys.platform == "darwin" and Path(sandbox.SANDBOX_EXEC).is_file():
            built = sandbox.built_by_macos(self.program, self._user_folders)
            rules = sandbox.profile(
                self.program, folders=self._folders, files=self._files, own=self.own, built=built
            )
            if self._user_folders:
                # macOS makes them itself when they are missing, but in a way that nobody can delete them.
                for folder in built:
                    with suppress(OSError):
                        folder.mkdir(mode=0o700, exist_ok=True)
            # This variable of macOS moves both folders of the user for the program, also for what macOS
            # itself does there on its behalf. A program of a signed app has to do it itself, see its start.py.
            moved = {"DIRHELPER_USER_DIR_SUFFIX": self._user_folders} if self._user_folders else {}
            self._process = await asyncio.create_subprocess_exec(
                sandbox.SANDBOX_EXEC, "-p", rules, str(self.program), *self._arguments(self.own),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.own,
                env={
                    "PATH": "/usr/bin:/bin", "TMPDIR": str(self.own), "LANG": "en_US.UTF-8", **moved, **self._env,
                },
                # Ctrl-C in a terminal goes to the helper, which then ends this in order.
                start_new_session=True,
                limit=self._line_limit,
            )
        else:
            env = {**os.environ, "TMPDIR": str(self.own), **self._env}
            kwargs: dict[str, Any] = {
                "stdin": asyncio.subprocess.PIPE,
                "stdout": asyncio.subprocess.PIPE,
                "stderr": asyncio.subprocess.PIPE,
                "cwd": self.own,
                "env": env,
                "limit": self._line_limit,
            }
            if os.name != "nt":
                kwargs["start_new_session"] = True
            self._process = await asyncio.create_subprocess_exec(
                str(self.program), *self._arguments(self.own), **kwargs
            )
        self._reading_errors = asyncio.create_task(self._read_errors())

    async def _read_errors(self) -> None:
        assert self._process and self._process.stderr
        try:
            while line := await self._process.stderr.readline():
                cleaned = "".join(
                    ch if ch.isprintable() else " "
                    for ch in line.decode("utf-8", "replace").strip()[:500]
                )
                if not cleaned:
                    continue
                if self._stderr_bytes >= self._max_stderr_bytes and self.complaints:
                    self._stderr_bytes -= len(self.complaints.popleft().encode("utf-8"))
                self.complaints.append(cleaned)
                self._stderr_bytes += len(cleaned.encode("utf-8"))
        except (ValueError, OSError):
            return

    @property
    def stdout_reader(self) -> asyncio.StreamReader | None:
        return self._process.stdout if self._process else None

    async def lines(self) -> AsyncIterator[str]:
        assert self._process and self._process.stdout
        while line := await self._process.stdout.readline():
            yield line.decode("utf-8", "replace").rstrip("\r\n")

    async def write(self, text: str) -> None:
        assert self._process and self._process.stdin
        try:
            self._process.stdin.write(text.encode())
            await self._process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError) as exc:
            raise EngineStopped(words.ENGINE_STOPPED) from exc

    async def wait(self) -> int:
        assert self._process
        return await self._process.wait()

    async def wait_leader_exit(self) -> None:
        """Wait until the leader OS process exits (independent of descendants holding pipes open)."""
        assert self._process
        if sys.platform == "win32" and self._proc_handle:
            loop = asyncio.get_running_loop()
            proactor = getattr(loop, "_proactor", None)
            if proactor is not None and hasattr(proactor, "wait_for_handle"):
                await proactor.wait_for_handle(self._proc_handle)
                return
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            k32.WaitForSingleObject.restype = ctypes.c_ulong
            await asyncio.to_thread(k32.WaitForSingleObject, ctypes.c_void_p(self._proc_handle), 0xFFFFFFFF)
            return
        if os.name == "posix":
            # asyncio's wait() can wait for pipe EOF even after the leader has
            # exited. A descendant may still have both output pipes open.
            while self._process.returncode is None:
                await asyncio.sleep(0.05)
            return
        await self._process.wait()

    def kill(self, *, descendants: bool = False) -> None:
        if descendants and os.name == "posix" and self._process is not None:
            # Both POSIX launch paths create a private session. Only signal
            # that group from the exit watcher, once, as the leader exits.
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(self._process.pid, signal.SIGKILL)
        if sys.platform == "win32" and self._job_handle:
            _terminate_windows_job(self._job_handle)
        if self.alive and self._process:
            with suppress(ProcessLookupError, OSError):
                self._process.kill()

    async def end(self, goodbye: str = "", patience: float = 4.0) -> None:
        """Asks it to end, then makes it. Its folder goes too."""
        process = self._process
        try:
            if process is not None and process.returncode is None:
                if process.stdin and not process.stdin.is_closing():
                    with suppress(BrokenPipeError, ConnectionResetError, OSError):
                        if goodbye:
                            process.stdin.write(goodbye.encode())
                            await process.stdin.drain()
                        process.stdin.close()
                if sys.platform == "win32":
                    for action in (None, process.terminate, self.kill):
                        if action is not None:
                            with suppress(ProcessLookupError, OSError):
                                action()
                        try:
                            await asyncio.wait_for(asyncio.shield(process.wait()), patience)
                            break
                        except TimeoutError:
                            continue
                else:
                    for step in (None, signal.SIGTERM, signal.SIGKILL):
                        if step is not None:
                            with suppress(ProcessLookupError):
                                process.send_signal(step)
                        try:
                            await asyncio.wait_for(asyncio.shield(process.wait()), patience)
                            break
                        except TimeoutError:
                            continue
        finally:
            if sys.platform == "win32" and self._job_handle:
                # Always ensure descendants (grandchildren) are terminated even if leader exited early.
                if _windows_job_active_processes(self._job_handle) > 0:
                    _terminate_windows_job(self._job_handle)
                    for _ in range(40):
                        if _windows_job_active_processes(self._job_handle) == 0:
                            break
                        await asyncio.sleep(0.025)
            self.kill()
            if process is not None and process.returncode is None:
                with suppress(TimeoutError, OSError):
                    await asyncio.wait_for(asyncio.shield(process.wait()), 1.0)
            _close_windows_handle(self._job_handle)
            self._job_handle = None
            _close_windows_handle(self._proc_handle)
            self._proc_handle = None
            if self._reading_errors is not None:
                self._reading_errors.cancel()
                with suppress(asyncio.CancelledError):
                    await self._reading_errors
            # Closes the pipes also when something still holds them open.
            transport = getattr(process, "_transport", None)
            if transport is not None:
                transport.close()
            for _ in range(10):
                await asyncio.to_thread(shutil.rmtree, self.own, True)
                if not self.own.exists():
                    break
                await asyncio.sleep(0.05)

    def ran_out_of_memory(self) -> bool:
        told = " ".join(self.complaints).lower()
        sigkill = getattr(signal, "SIGKILL", None)
        killed = sigkill is not None and self.exit_code == -sigkill
        return killed or any(
            sign in told for sign in (
                "insufficient memory", "outofmemory", "out of memory",
                "failed to allocate", "unable to allocate", "hiperroroutofmemory",
                "cuda error: out of memory", "vk_error_out_of_device_memory",
            )
        )


@dataclass(frozen=True)
class Helper:
    """A small model that guesses the next words of a large one, which then only checks them."""

    # A file for llama.cpp, a folder for MLX. Empty when the large model brings it along.
    path: str
    # How it guesses, in the words of llama.cpp: `draft-dflash`, `draft-mtp` and so on.
    kind: str
    size: int
    # The most words it guesses at once.
    ahead: int = 0
    found: Found | None = None


class Engine:
    """A loaded model. `LlamaEngine` and `MlxEngine` do the work."""

    kind = ""
    # A new number makes files useless that `save` has written.
    version = ""

    def __init__(self, found: Found, context_length: int, helper: Helper | None = None) -> None:
        self.found = found
        self.context_length = context_length
        self.helper = helper
        self.child: Child | None = None
        # How much of the files that it uses from where they are is in memory, and how much of them was
        # when it was looked the last time and is not any more. See `look`.
        self._from_files = 0
        self.pushed_out = 0
        self._seen: dict[str, tuple[int, bytes]] = {}
        self._gave_up = ""
        # Everything that has to be the same for a file of `save` to be of use later. Noted now,
        # since the file of the model may be another one by the time something is saved.
        self.identity = self._describe()

    @property
    def alive(self) -> bool:
        return self.child is not None and self.child.alive

    async def start(self, progress: ProgressCallback) -> None:
        raise NotImplementedError

    def answer(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        conversation: str,
        effort: str = "",
    ) -> AsyncIterator[StreamEvent]:
        """`conversation` names the session, so that what was read for it can be told apart.

        `effort` is how hard it should think: see `thinking.py`.
        """
        raise NotImplementedError

    def hint(self, conversation: str, path: str, text: str) -> None:
        """The model is about to rewrite this file, so guesses about its next words can come from it."""

    def set_project(self, conversation: str, project: str, files: list[tuple[str, str]]) -> None:
        """Project files for speculative lookup during answers in `conversation`."""

    def read_ahead(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        conversation: str, effort: str = "",
    ) -> AsyncGenerator[StreamEvent, None]:
        """Reads a conversation without answering, and says how far it is. Closing it stops the
        reading at once."""
        raise NotImplementedError

    def _describe(self) -> str:
        parts = [self.kind, self.version, self._layout()]
        if self.found.shape.get("by_length"):
            parts.append(str(self.context_length))
        for path in self.found.files:
            try:
                stat = os.stat(path)
            except OSError:
                continue
            parts += [path, str(stat.st_size), str(stat.st_mtime_ns)]
        return "\n".join(parts)

    def _layout(self) -> str:
        """What decides how a kept conversation looks, beside the model itself. A helper does not:
        without what it knew, only its first guesses are worse."""
        return ""

    # --- What was read already ---

    # An engine can hold several conversations at once. The caller asks what has to go before
    # another one is read, saves it where that is worth it, and lets it go.

    def holds(self, conversation: str) -> bool:
        """Whether what it has read for this conversation is still in memory."""
        return False

    def gives_up_for(self, coming: str, tokens: int = 0) -> list[str]:
        """The conversations that have to go before this one, of about so many tokens, is read."""
        return []

    def let_go(self, conversation: str) -> None:
        """Nobody needs it any more. It stays until its room is needed, because another one that
        begins with the same words can go on from there."""

    async def erase(self, conversation: str) -> None:
        """Its session was deleted, so nothing of it may stay, not even for another one."""
        self.let_go(conversation)

    def knows_beginning(self, coming: str) -> bool:
        """Whether a new conversation finds something that begins like it."""
        return True

    async def save(self, conversation: str) -> Path | None:
        """Writes what was read into a new file in the engine's own folder. The caller takes it."""
        return None

    async def restore(self, conversation: str, file: Path) -> bool:
        """Reads such a file back. The file stays where it is."""
        return False

    def _used_in_place(self) -> list[str]:
        """The files that are not copied into the program's own memory."""
        return []

    def look(self) -> None:
        """Finds out how much of these files is in memory. macOS does not count it as the program's
        own, and tells its size differently each time, depending on who has read the file."""
        self.pushed_out = 0
        # A file that was moved away meanwhile stays in memory as long as the program uses it.
        with suppress(OSError):
            seen = {file: drives.ask(file, look_at, Path(file)) for file in self._used_in_place()}
            before, self._seen = self._seen, seen
            self._from_files = sum(size * sum(now) // max(1, len(now)) for size, now in seen.values())
            self.pushed_out = sum(
                size * sum(map(gt, before[file][1], now)) // max(1, len(now))
                for file, (size, now) in seen.items() if file in before
            )

    def memory_bytes(self) -> int:
        """What the model takes now, all of it in memory. 0 when it is not running."""
        if not self.alive or self.child is None or self.child.pid is None:
            return 0
        return own_memory(self.child.pid) + self._from_files

    async def stop(self) -> None:
        if self.child is not None:
            await self.child.end()

    def cancel(self) -> None:
        """Ends it at once, in the middle of whatever it does."""
        if self.child is not None:
            self.child.kill()

    def give_up(self, why: str) -> None:
        """The same, for a reason that a person is told."""
        self._gave_up = why
        self.cancel()

    async def _settle(self) -> None:
        """After its last word or a broken connection: waits a moment for its end, which tells the reason."""
        if self.child is not None:
            with suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self.child.wait()), 2.0)

    def why_ended(self) -> EngineError:
        if self._gave_up:
            return EngineError(self._gave_up)
        out = self.child is not None and self.child.ran_out_of_memory()
        return EngineError(words.OUT_OF_MEMORY) if out else EngineStopped(words.ENGINE_STOPPED)


def reading(kept: int, done: int, total: int, seconds: float) -> StreamEvent:
    """How far it is with reading what is new. `kept` was read earlier."""
    new, read = max(1, total - kept), max(0, done - kept)
    left = seconds / read * (total - done) if read and seconds else None
    return StreamEvent(kind="reading", figures={
        "progress": min(1.0, read / new), "tokens": read, "total": new, "seconds_left": left,
    })


def tokens_about(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> int:
    """How many tokens a conversation has, rather too many than too few."""
    return (estimate(messages) + (len(json.dumps(tools)) // 4 if tools else 0)) * 5 // 4


_LIBC = ctypes.CDLL(None) if os.name != "nt" else None


def copy_file(file: Path, here: Path) -> None:
    """On the same volume macOS makes a copy in no time that takes no room."""
    if (
        sys.platform == "darwin"
        and _LIBC is not None
        and hasattr(_LIBC, "clonefile")
        and _LIBC.clonefile(os.fsencode(file), os.fsencode(here), 0) == 0
    ):
        return
    shutil.copyfile(file, here)


class _Usage(ctypes.Structure):
    """rusage_info_v4 from <sys/resource.h>, as far as it is needed."""

    _fields_ = [("uuid", ctypes.c_uint8 * 16), ("numbers", ctypes.c_uint64 * 35)]


_FOOTPRINT = 7


def own_memory(pid: int) -> int:
    """What the system counts as a program's own memory, in bytes. The Activity Monitor or Task Manager shows the same."""
    if sys.platform == "win32":
        return windows_process_memory(pid)
    if sys.platform.startswith("linux"):
        with suppress(OSError, ValueError, IndexError):
            said = Path(f"/proc/{pid}/status").read_text(encoding="ascii", errors="replace")
            return sum(int(line.split()[1]) for line in said.splitlines() if line.startswith(("VmRSS:", "VmSwap:"))) * 1024
        return 0
    if sys.platform != "darwin" or _LIBC is None:
        return 0
    usage = _Usage()
    try:
        failed = _LIBC.proc_pid_rusage(pid, 4, ctypes.byref(usage))
    except (OSError, AttributeError, TypeError):
        return 0
    return 0 if failed else int(usage.numbers[_FOOTPRINT])
