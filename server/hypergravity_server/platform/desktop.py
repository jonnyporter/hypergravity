"""What the desktop of Windows and Linux does for us: the Recycle Bin, pages and folders that open, and a shell for commands.

The Mac has programs for all of it, and what uses them there stays as it is.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

_GIT_BASH = (
    r"C:\Program Files\Git\bin\bash.exe",
    r"C:\Program Files\Git\usr\bin\bash.exe",
    r"C:\Program Files (x86)\Git\bin\bash.exe",
)


def shell_for_scripts(command: str, *, environ: Mapping[str, str] | None = None) -> list[str]:
    """How a line from a project is run. Projects are written once for every system, so on Windows Git Bash comes first,
    which reads it as `/bin/sh` does."""
    if sys.platform != "win32":
        return ["/bin/sh", "-c", command]
    env = os.environ if environ is None else environ
    local = env.get("LOCALAPPDATA")
    places = (*_GIT_BASH, rf"{local}\Programs\Git\bin\bash.exe") if local else _GIT_BASH
    if bash := next((place for place in places if os.path.isfile(place)), None):
        return [bash, "-c", command]
    for name in ("pwsh.exe", "powershell.exe"):
        if found := shutil.which(name, path=env.get("PATH")):
            return [found, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command]
    return [env.get("COMSPEC") or r"C:\Windows\System32\cmd.exe", "/d", "/s", "/c", command]


def open_page(address: str) -> bool:
    """In the browser of the person. Only addresses, never a file or a program."""
    if not address.startswith(("https://", "http://")):
        return False
    return _open(address)


def _open(what: str) -> bool:
    if sys.platform == "win32":
        try:
            os.startfile(what)
        except OSError:
            return False
        return True
    program = "/usr/bin/open" if sys.platform == "darwin" else shutil.which("xdg-open")
    return bool(program) and _started([str(program), what])


def show_in_folder(path: str | Path) -> bool:
    """The file explorer with this file chosen in it."""
    full = os.path.abspath(path)
    if not os.path.lexists(full):
        return False
    if sys.platform == "win32":
        # It reads its line in its own way, and answers 1 also when all went well. A name cannot have a quote.
        subprocess.Popen(f'explorer.exe /select,"{full}"', close_fds=True)
        return True
    if sys.platform == "darwin":
        return _started(["/usr/bin/open", "-R", full])
    asked = shutil.which("dbus-send")
    if asked and _started([
        asked, "--session", "--print-reply", "--dest=org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
        "org.freedesktop.FileManager1.ShowItems", f"array:string:{Path(full).as_uri()}", "string:",
    ]):  # fmt: skip
        return True
    return _open(full if os.path.isdir(full) else os.path.dirname(full))


def _started(argv: list[str]) -> bool:
    try:
        return subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=20, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def to_trash(path: str | Path) -> bool:
    """Into the Recycle Bin or the Trash, where a person can take it out again. False when that cannot be done. Nothing is
    ever deleted for good instead."""
    full = os.path.abspath(path)
    if not os.path.lexists(full):
        return False
    return _to_recycle_bin(full) if sys.platform == "win32" else _to_freedesktop_trash(Path(full))


def note_of_trashed(path: str) -> str | None:
    """The file in which the system wrote down where this one was. It has no use once that was taken out again."""
    folder, name = os.path.split(path)
    if sys.platform == "win32":
        is_there = name.startswith("$R") and "$recycle.bin" in folder.lower().split("\\")
        return os.path.join(folder, f"$I{name[2:]}") if is_there else None
    above, inside = os.path.split(folder)
    return os.path.join(above, "info", f"{name}.trashinfo") if inside == "files" and "Trash" in above else None


# Linux


def _to_freedesktop_trash(source: Path) -> bool:
    """As the specification of freedesktop.org has it: in the home folder, or on a volume of its own at the top of that. A
    rename keeps the file whole and takes no time."""
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Trash"
    try:
        volume = source.parent.stat().st_dev
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        if home.stat().st_dev == volume:
            return _into(home, source, str(source))
        top = source.parent
        while top != top.parent and top.parent.stat().st_dev == volume:
            top = top.parent
        own = top / f".Trash-{os.getuid()}"  # type: ignore[attr-defined]
        own.mkdir(mode=0o700, exist_ok=True)
        info = own.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():  # type: ignore[attr-defined]
            return False
        return _into(own, source, str(source.relative_to(top)))
    except OSError:
        return False


def _into(trash: Path, source: Path, was_at: str) -> bool:
    for folder in ("files", "info"):
        (trash / folder).mkdir(mode=0o700, exist_ok=True)
    for number in range(1, 1000):
        name = source.name if number == 1 else f"{source.stem} {number}{source.suffix}"
        note = trash / "info" / f"{name}.trashinfo"
        if os.path.lexists(trash / "files" / name):
            continue
        try:
            with open(note, "x", encoding="utf-8") as there:
                there.write(f"[Trash Info]\nPath={quote(was_at)}\nDeletionDate={datetime.now():%Y-%m-%dT%H:%M:%S}\n")
        except FileExistsError:
            continue
        try:
            os.rename(source, trash / "files" / name)
        except OSError:
            note.unlink(missing_ok=True)
            return False
        return True
    return False


# Windows


def _to_recycle_bin(full: str) -> bool:
    """Windows deletes for good, without a word, what its bin has no room for or what lies on a drive without one. So that
    is looked at before."""
    if sys.platform != "win32" or not _bin_takes(full):
        return False
    from ctypes import wintypes

    class Operation(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    delete, silent, no_questions, can_undo, no_problems = 3, 0x4, 0x10, 0x40, 0x400
    asked = Operation(wFunc=delete, pFrom=full + "\0", fFlags=can_undo | no_questions | silent | no_problems)
    answer = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(asked))
    return answer == 0 and not asked.fAnyOperationsAborted and not os.path.lexists(full)


def _bin_takes(full: str) -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    kernel = ctypes.windll.kernel32
    top = ctypes.create_unicode_buffer(32768)
    fixed = 3
    if not kernel.GetVolumePathNameW(full, top, len(top)) or kernel.GetDriveTypeW(top.value) != fixed:
        return False
    volume = ctypes.create_unicode_buffer(64)
    if not kernel.GetVolumeNameForVolumeMountPointW(top.value, volume, len(volume)):
        return False
    guid = volume.value.rstrip("\\").removeprefix("\\\\?\\Volume")
    settings = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume" + "\\" + guid
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, settings) as key:
            if _number(winreg, key, "NukeOnDelete"):
                return False
            most = _number(winreg, key, "MaxCapacity")
    except OSError:
        # Nobody has opened the bin of this drive yet. It gets a twentieth of the drive then.
        most = shutil.disk_usage(top.value).total // 20 >> 20
    return most is None or _size(full, most << 20) < most << 20


def _number(winreg: object, key: object, name: str) -> int | None:
    try:
        value = winreg.QueryValueEx(key, name)[0]  # type: ignore[attr-defined]
    except OSError:
        return None
    return value if isinstance(value, int) else None


def _size(full: str, enough: int) -> int:
    info = os.lstat(full)
    if not stat.S_ISDIR(info.st_mode) or info.st_reparse_tag:  # type: ignore[attr-defined]
        return info.st_size
    size, folders = 0, [full]
    while folders and size < enough:
        with os.scandir(folders.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                    folders.append(entry.path)
                else:
                    size += entry.stat(follow_symlinks=False).st_size
    return size
