"""macOS file, process and terminal operations."""

from __future__ import annotations

import errno
import fcntl
import os
import pty
import resource
import signal
import struct
import termios
import tty
from contextlib import suppress
from pathlib import Path
from typing import Any

command_problem = None
sandbox_exec = "/usr/bin/sandbox-exec"
close_on_exec = os.O_CLOEXEC
force = signal.SIGKILL
signal_tree = os.killpg
read_at = os.pread
write_at = os.pwrite
terminal_available = True
config_mode = 0o777
open_terminal = pty.openpty


def command_args(command: str, profile: str | None) -> list[str]:
    shell = ["/bin/zsh", "-lc", command]
    return [sandbox_exec, "-p", profile, *shell] if profile is not None else shell


def lock(fd: int, *, shared: bool = False, wait: bool = False) -> None:
    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    fcntl.flock(fd, mode if wait else mode | fcntl.LOCK_NB)


def unlock(fd: int) -> None:
    fcntl.flock(fd, fcntl.LOCK_UN)


def protect(path: Path, mode: int) -> None:
    with suppress(OSError):
        os.chmod(path, mode)


def barrier(fd: int) -> None:
    try:
        fcntl.fcntl(fd, 85)  # F_BARRIERFSYNC
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
            raise
        os.fsync(fd)


def probe_drive(fd: int, size: int, offset: int) -> None:
    fcntl.fcntl(fd, fcntl.F_NOCACHE, 1)
    os.pread(fd, size, offset)


def opened_path(fd: int) -> bytes:
    return fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024).rstrip(b"\0")


trampoline = (
    "import fcntl, os, sys, termios; "
    "os.setsid(); "
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "os.execve(sys.argv[1], sys.argv[1:], os.environ)"
)


def resize(fd: int, rows: int, cols: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def private_dir(path: Path, *, chmod_existing: bool = False) -> None:
    existed = path.exists()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not existed or chmod_existing:
        os.chmod(path, 0o700)


def allow_many_connections(count: int = 4096) -> None:
    """What the Dock starts may only have 256 files open, and every connection is one."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < count:
        with suppress(OSError, ValueError):
            resource.setrlimit(resource.RLIMIT_NOFILE, (count if hard < 0 else min(count, hard), hard))


permissions = os.chmod


input_mode = termios.tcgetattr
immediate = termios.TCSANOW
input_queue = termios.TCIFLUSH
single_key_mode = tty.setcbreak
raw_input_mode = tty.setraw
flush_input = termios.tcflush


def _cc_byte(cc: list[Any], index: int, fallback: int) -> int:
    raw = cc[index]
    value = raw[0] if isinstance(raw, (bytes, bytearray)) and raw else int(raw)
    return fallback if value in (0, 0xFF) else value


def secret_input(fd: int) -> tuple[list[Any], list[Any], int, int, int]:
    if os.tcgetpgrp(fd) != os.getpgrp():
        raise PermissionError
    try:
        before = termios.tcgetattr(fd)
    except termios.error as exc:
        raise OSError from exc
    hidden = list(before)
    # Use non-canonical VMIN=0/VTIME=0 input so os.read never blocks and multi-line pastes arrive whole.
    hidden[3] = hidden[3] & ~(termios.ECHO | getattr(termios, "ECHONL", 0) | termios.ICANON)
    cc = list(before[6])
    cc[termios.VMIN] = 0
    cc[termios.VTIME] = 0
    hidden[6] = cc
    eof_byte = _cc_byte(before[6], termios.VEOF, 0x04)
    erase_byte = _cc_byte(before[6], termios.VERASE, 0x7F)
    kill_byte = _cc_byte(before[6], termios.VKILL, 0x15)
    return before, hidden, eof_byte, erase_byte, kill_byte


hide_input = termios.tcsetattr


def reset_input(fd: int, before: list[Any]) -> None:
    termios.tcsetattr(fd, termios.TCSANOW, before)
    if _pending(before):
        termios.tcflush(fd, termios.TCIFLUSH)


def _pending(before: list[Any]) -> bool:
    # macOS sets PENDIN on returning to canonical mode.
    return bool(before[3] & termios.ICANON and not before[3] & getattr(termios, "PENDIN", 0))


def restore_input(fd: int, before: list[Any], *, secret: bool = False) -> None:
    if secret:
        # Flush unread bytes while echo is still off.
        with suppress(termios.error, OSError):
            termios.tcflush(fd, termios.TCIFLUSH)
    with suppress(termios.error, OSError):
        termios.tcsetattr(fd, termios.TCSANOW, before)
    if _pending(before):
        with suppress(termios.error, OSError):
            termios.tcflush(fd, termios.TCIFLUSH)
