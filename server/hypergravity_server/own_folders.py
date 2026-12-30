"""Where a person's own folders and disks are.

On the Mac, Documents is always a folder in the home folder. Windows moves it into OneDrive or wherever somebody wants
it, and Linux names it in the language of the person.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
from pathlib import Path

_IN_REGISTRY = {"Desktop": "Desktop", "Documents": "Personal", "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}
_FIXED, _IN_MEMORY = 3, 6


def is_own_home(home: Path) -> bool:
    """Whether this is the home folder of the person's account, and not one that was only set for a program."""
    if sys.platform == "win32":
        room = ctypes.create_unicode_buffer(260)
        profile = 40
        if ctypes.windll.shell32.SHGetFolderPathW(None, profile, None, 0, room):
            return False
        return os.path.normcase(os.path.abspath(home)) == os.path.normcase(room.value)
    import pwd

    try:
        return os.path.abspath(home) == pwd.getpwuid(os.getuid()).pw_dir
    except (KeyError, OSError):
        return False


def personal(name: str, home: Path | None = None) -> Path:
    """`Desktop`, `Documents` or `Downloads` of the person, wherever their system keeps it."""
    base = home or Path.home()
    if sys.platform == "win32":
        return (_in_registry(name) if is_own_home(base) else None) or base / name
    if sys.platform != "darwin":
        return _in_user_dirs(name, base) or base / name
    return base / name


def _in_registry(name: str) -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        ) as key:
            value = winreg.QueryValueEx(key, _IN_REGISTRY[name])[0]
    except OSError:
        return None
    path = os.path.expandvars(value) if isinstance(value, str) else ""
    return Path(path) if os.path.isabs(path) else None


def _in_user_dirs(name: str, home: Path) -> Path | None:
    """What `xdg-user-dirs` wrote down, such as `XDG_DOCUMENTS_DIR="$HOME/Dokumente"`."""
    wanted = {"Desktop": "DESKTOP", "Documents": "DOCUMENTS", "Downloads": "DOWNLOAD"}[name]
    try:
        text = (home / ".config" / "user-dirs.dirs").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = re.search(rf'^XDG_{wanted}_DIR="(?:\$HOME/([^"]*)|(/[^"]*))"', text, re.MULTILINE)
    if found is None:
        return None
    path = home / found[1] if found[1] is not None else Path(found[2])
    # One that is not wanted leads to the home folder itself.
    return None if path == home else path


def own_disks() -> list[Path]:
    """The tops of the disks that are built in. Asks none of them."""
    if sys.platform != "win32":
        return []
    kernel = ctypes.windll.kernel32
    letters = kernel.GetLogicalDrives()
    tops = [f"{chr(65 + number)}:\\" for number in range(26) if letters >> number & 1]
    return [Path(top) for top in tops if kernel.GetDriveTypeW(ctypes.c_wchar_p(top)) == _FIXED]


def is_own_disk(top: str) -> bool:
    """Whether a drive of Windows, such as `C:`, is built in. One that is not there, that can be pulled out or that is
    a folder of another computer is not."""
    return sys.platform != "win32" or ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(f"{top}\\")) in (_FIXED, _IN_MEMORY)
