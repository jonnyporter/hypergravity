"""Check a plain stop command against the live agent's descendants."""

from __future__ import annotations

import re
import subprocess


def _ids(*argv: str) -> list[int]:
    answer = subprocess.run(argv, capture_output=True, timeout=1, check=True)
    return [int(word) for word in answer.stdout.split()]


def _child(pid: int, root: int) -> bool:
    for _ in range(16):
        if pid <= 1 or pid == root:
            return False
        pid, = _ids("/bin/ps", "-p", str(pid), "-o", "ppid=")
        if pid == root:
            return True
    return False


def other_targets(command: str, root: int) -> list[int] | None:
    """None means unknown. Never read another program's arguments into the helper."""
    try:
        if match := re.fullmatch(r"kill +([1-9][0-9]{0,8})", command):
            targets = [int(match[1])]
        elif match := re.fullmatch(r"""pkill +-f +(["'])([a-zA-Z0-9_/][a-zA-Z0-9_./ -]{0,120})\1""", command):
            targets = _ids("/usr/bin/pgrep", "-f", match[2])
        else:
            return None
        if not targets or len(targets) > 16:
            return None
        return [pid for pid in targets if not _child(pid, root)]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
