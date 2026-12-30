"""What the owner and others may do with a file, where a file has bits for that, and how to take it away on Windows."""

from __future__ import annotations

import getpass
import re
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path


def has_rights(file: Path, mode: int) -> bool:
    """On Windows a file has no such bits, but it can be seen whether it is only for the person."""
    if sys.platform == "win32":
        return is_private(file) or bool(mode & 0o077)
    return stat.S_IMODE(file.stat().st_mode) == mode


def is_private(file: Path) -> bool:
    """Nobody else may do anything with it. The system and an administrator always can, as root can elsewhere."""
    if sys.platform != "win32":
        return not file.stat().st_mode & 0o077
    from hypergravity_server.platform.win_acl import current_user_sid, get_owner_and_dacl_sddl

    rights = get_owner_and_dacl_sddl(file).partition("D:")[2]
    who = set(re.findall(r"\(A;[^()]*;([^;()]+)\)", rights))
    return bool(who) and who <= {current_user_sid(), "OW", "SY", "BA"}


def open_to_others(folder: Path) -> None:
    """Everybody may read what comes into this folder, unless the app says otherwise. pytest makes its folders private."""
    if sys.platform == "win32":
        subprocess.run(["icacls", str(folder), "/grant", "*S-1-5-32-545:(OI)(CI)RX"], check=True, capture_output=True)
        (probe := folder / "probe").touch()
        assert not is_private(probe)
        probe.unlink()
    else:
        folder.chmod(0o755)


@contextmanager
def without(path: Path, rights: str) -> Iterator[None]:
    """On Windows: takes these rights of a file or folder from us, in the words of icacls."""
    who = getpass.getuser()
    subprocess.run(["icacls", str(path), "/deny", f"{who}:{rights}"], check=True, capture_output=True)
    try:
        yield
    finally:
        subprocess.run(["icacls", str(path), "/remove:d", who], check=True, capture_output=True)


def closed(folder: Path) -> AbstractContextManager[None]:
    """Nobody can see what is in this folder."""
    return _without(folder, "(RD)", 0)


def not_writable(folder: Path) -> AbstractContextManager[None]:
    """Nobody can put anything into this folder."""
    return _without(folder, "(WD,AD)", 0o500)


@contextmanager
def _without(folder: Path, rights: str, mode: int) -> Iterator[None]:
    if sys.platform == "win32":
        with without(folder, rights):
            yield
        return
    before = stat.S_IMODE(folder.stat().st_mode)
    folder.chmod(mode)
    try:
        yield
    finally:
        folder.chmod(before)
