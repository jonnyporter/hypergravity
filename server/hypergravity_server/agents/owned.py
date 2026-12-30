"""Check a plain stop command against the live agent's descendants."""

from __future__ import annotations

import re
import subprocess
import sys

from .. import platform


def _ids(*argv: str) -> list[int]:
    answer = subprocess.run(argv, capture_output=True, timeout=1, check=True)
    return [int(word) for word in answer.stdout.split()]


def _parent_on_windows(pid: int) -> int:
    """Windows keeps the number of a parent that is gone, and may have given it to somebody else since."""
    parent = platform.snapshot_processes().get(pid, 0)
    began, own = platform.process_start_time(parent), platform.process_start_time(pid)
    return parent if began and own and began <= own else 0


def _child(pid: int, root: int) -> bool:
    for _ in range(16):
        if pid <= 1 or pid == root:
            return False
        if sys.platform == "win32":
            pid = _parent_on_windows(pid)
        else:
            pid, = _ids("/bin/ps", "-p", str(pid), "-o", "ppid=")
        if pid == root:
            return True
    return False


def _named_on_windows(command: str) -> list[int]:
    """`taskkill` and `Stop-Process` name the process by the number that Windows gives it."""
    one = re.fullmatch(
        r"(?:taskkill(?:\.exe)?(?: +(?:/|//)[ft])* +(?:/|//)pid +([1-9][0-9]{0,8})(?: +(?:/|//)[ft])*"
        r"|stop-process +(?:-id +)?([1-9][0-9]{0,8})(?: +-force)?)", command, re.I,
    )  # fmt: skip
    return [int(one[1] or one[2])] if one else []


def other_targets(command: str, root: int) -> list[int] | None:
    """None means unknown. Never read another program's arguments into the helper."""
    try:
        if match := re.fullmatch(r"kill +([1-9][0-9]{0,8})", command):
            # Git Bash counts its programs in its own way, so on Windows this number is not that of a process.
            targets = [int(match[1])] if sys.platform != "win32" else []
        elif sys.platform == "win32":
            targets = _named_on_windows(command)
        elif match := re.fullmatch(r"""pkill +-f +(["'])([a-zA-Z0-9_/][a-zA-Z0-9_./ -]{0,120})\1""", command):
            targets = _ids("/usr/bin/pgrep", "-f", match[2])
        else:
            return None
        if not targets or len(targets) > 16:
            return None
        return [pid for pid in targets if not _child(pid, root)]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
