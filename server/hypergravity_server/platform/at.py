"""Files that are named from an open folder, so that nobody can put a link in the way.

On macOS and Linux this is the `dir_fd` of `os`. Windows has no such thing in Python, so there a folder is opened as a
real handle, which knows where it is even after it was moved, and links and junctions are refused on the open file
itself. Everything takes and gives plain file descriptors, so a module reads the same on every system.
"""

from __future__ import annotations

import ctypes
import errno
import os
import stat as stat_words
import sys
import time
from collections.abc import Iterator
from typing import Any

if sys.platform != "win32":
    O_DIRECTORY: int = getattr(os, "O_DIRECTORY", 0)
    O_NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)
    O_NONBLOCK: int = getattr(os, "O_NONBLOCK", 0)

    def open(path: str | os.PathLike[str], flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        return os.open(path, flags, mode, dir_fd=dir_fd)

    def stat(path: int | str | os.PathLike[str], *, dir_fd: int | None = None, follow_symlinks: bool = True) -> os.stat_result:
        return os.stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    def lstat(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> os.stat_result:
        return os.lstat(path, dir_fd=dir_fd)

    def listdir(path: int | str | os.PathLike[str]) -> list[str]:
        return os.listdir(path)  # type: ignore[arg-type]

    def scandir(path: int | str | os.PathLike[str]) -> Any:
        return os.scandir(path)  # type: ignore[type-var]

    def mkdir(path: str | os.PathLike[str], mode: int = 0o777, *, dir_fd: int | None = None) -> None:
        os.mkdir(path, mode, dir_fd=dir_fd)

    def rmdir(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None:
        os.rmdir(path, dir_fd=dir_fd)

    def unlink(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None:
        os.unlink(path, dir_fd=dir_fd)

    def readlink(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> str:
        return os.readlink(path, dir_fd=dir_fd)

    def replace(
        src: str | os.PathLike[str], dst: str | os.PathLike[str], *,
        src_dir_fd: int | None = None, dst_dir_fd: int | None = None,
    ) -> None:  # fmt: skip
        os.replace(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def fsync(fd: int) -> None:
        os.fsync(fd)

    def rename_new(src: str, dst: str, *, src_dir_fd: int, dst_dir_fd: int) -> None:
        """Never over something that is there already."""
        _renamed(src, dst, src_dir_fd, dst_dir_fd, 1)

    def swap(src: str, dst: str, *, src_dir_fd: int, dst_dir_fd: int) -> None:
        """The two change places in one step. ENOTSUP or EINVAL where a system or a volume cannot do that."""
        _renamed(src, dst, src_dir_fd, dst_dir_fd, 2)

    def _renamed(src: str, dst: str, src_dir_fd: int, dst_dir_fd: int, how: int) -> None:
        lib = ctypes.CDLL(None, use_errno=True)
        if not hasattr(lib, "renameat2"):
            raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))
        if lib.renameat2(src_dir_fd, os.fsencode(src), dst_dir_fd, os.fsencode(dst), ctypes.c_uint(how)):
            number = ctypes.get_errno()
            raise OSError(number, os.strerror(number), dst)

    def path_of(fd: int) -> str:
        """Where an open file or folder is now, also after it was moved."""
        if sys.platform == "darwin":
            import fcntl

            return os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024).rstrip(b"\0"))
        return os.readlink(f"/proc/self/fd/{fd}")

    def with_number(folder: str, number: int) -> str | None:
        """The file with this number, when it only got another name in the folder it was in."""
        try:
            with os.scandir(folder) as entries:
                return next((entry.path for entry in entries if entry.inode() == number), None)
        except OSError:
            return None

    def chmod(path: str | os.PathLike[str], mode: int) -> None:
        """Of a file, never of what a link leads to. Linux cannot do that by name."""
        fd = os.open(path, os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        try:
            os.fchmod(fd, mode)
        finally:
            os.close(fd)

else:
    import msvcrt
    from ctypes import wintypes

    # Bits that no flag of Windows has.
    O_DIRECTORY = 0x1000_0000
    O_NOFOLLOW = 0x2000_0000
    O_NONBLOCK = 0x0800_0000
    # Nobody can move or delete it while it is open, and so its path leads to it all that time. Only here, because only
    # here an open folder is found by its path.
    O_STAYS = 0x0400_0000
    _OURS = O_DIRECTORY | O_NOFOLLOW | O_NONBLOCK | O_STAYS

    _GENERIC_READ, _GENERIC_WRITE = 0x8000_0000, 0x4000_0000
    _SHARE_ALL, _SHARE_BUT_DELETE = 0x7, 0x3
    _CREATE_NEW, _OPEN_EXISTING, _OPEN_ALWAYS = 1, 3, 4
    _BACKUP_SEMANTICS, _OPEN_REPARSE_POINT = 0x0200_0000, 0x0020_0000
    _ATTRIBUTE_READONLY, _ATTRIBUTE_DIRECTORY, _ATTRIBUTE_REPARSE_POINT = 0x1, 0x10, 0x400
    _INVALID = ctypes.c_void_p(-1).value
    _TRIES = 25
    _LONGEST_USUAL = 240

    class _AttributeTag(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _create = _kernel.CreateFileW
    _create.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )  # fmt: skip
    _create.restype = wintypes.HANDLE
    _information = _kernel.GetFileInformationByHandleEx
    _information.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    _information.restype = wintypes.BOOL
    _final_path = _kernel.GetFinalPathNameByHandleW
    _final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    _final_path.restype = wintypes.DWORD
    _close = _kernel.CloseHandle
    _close.argtypes = (wintypes.HANDLE,)

    def _problem(code: int, name: object) -> OSError:
        return OSError(code, os.strerror(code), str(name))

    def path_of(fd: int) -> str:
        """Where an open file or folder is now, also after it was moved, in the form that takes every name as it is."""
        handle = msvcrt.get_osfhandle(fd)
        room = ctypes.create_unicode_buffer(512)
        # It says how much room it needs when there is too little.
        while (size := _final_path(handle, room, len(room), 0)) >= len(room):
            room = ctypes.create_unicode_buffer(size + 1)
        if not size:
            raise ctypes.WinError(ctypes.get_last_error())
        return room.value

    class _Number(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("kind", ctypes.c_int), ("number", ctypes.c_ulonglong), ("rest", ctypes.c_ulonglong)]

    _open_by_number = _kernel.OpenFileById
    _open_by_number.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(_Number), wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
    )  # fmt: skip
    _open_by_number.restype = wintypes.HANDLE

    def with_number(folder: str, number: int) -> str | None:
        """Where the file with this number is now on the volume of the folder."""
        while not os.path.isdir(folder) and folder != os.path.dirname(folder):
            folder = os.path.dirname(folder)
        try:
            near = open(folder, os.O_RDONLY | O_DIRECTORY)
        except OSError:
            return None
        try:
            asked = _Number(ctypes.sizeof(_Number), 0, number & (2**64 - 1), 0)
            handle = _open_by_number(msvcrt.get_osfhandle(near), ctypes.byref(asked), 0, _SHARE_ALL, None, _BACKUP_SEMANTICS)
            if handle is None or handle == _INVALID:
                return None
            room = ctypes.create_unicode_buffer(32768)
            is_known = _final_path(handle, room, len(room), 0)
            _close(handle)
            path = room.value
            if not is_known:
                return None
            return f"\\\\{path[8:]}" if path.startswith("\\\\?\\UNC\\") else path.removeprefix("\\\\?\\")
        finally:
            os.close(near)

    def _place(path: str | os.PathLike[str], dir_fd: int | None) -> str:
        name = os.fspath(path)
        if dir_fd is None or os.path.isabs(name):
            # Longer ones are only taken in the form that takes every name as it is.
            if len(name) < _LONGEST_USUAL or name.startswith("\\\\?\\"):
                return name
            whole = os.path.abspath(name)
            return f"\\\\?\\UNC\\{whole[2:]}" if whole.startswith("\\\\") else f"\\\\?\\{whole}"
        parts = [part for part in name.replace("\\", "/").split("/") if part not in ("", ".")]
        # A colon would name another stream of a file, or another drive.
        if ".." in parts or ":" in name:
            raise _problem(errno.EINVAL, name)
        return "\\".join([path_of(dir_fd), *parts])

    def open(path: str | os.PathLike[str], flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        """Every link counts for O_NOFOLLOW: symbolic ones and junctions, but not a file that a cloud drive keeps."""
        place = _place(path, dir_fd)
        kind = flags & (os.O_WRONLY | os.O_RDWR)
        access = {os.O_WRONLY: _GENERIC_WRITE, os.O_RDWR: _GENERIC_READ | _GENERIC_WRITE}.get(kind, _GENERIC_READ)
        how = _OPEN_EXISTING
        if flags & os.O_CREAT:
            how = _CREATE_NEW if flags & os.O_EXCL else _OPEN_ALWAYS
        extra = _BACKUP_SEMANTICS | (_OPEN_REPARSE_POINT if flags & O_NOFOLLOW else 0)
        share = _SHARE_BUT_DELETE if flags & O_STAYS else _SHARE_ALL
        handle = _create(place, access, share, None, how, extra, None)
        for _ in range(_TRIES if flags & O_STAYS else 0):
            if handle != _INVALID or ctypes.get_last_error() != 32:
                break
            time.sleep(0.01)  # Somebody is moving it right now.
            handle = _create(place, access, share, None, how, extra, None)
        if handle is None or handle == _INVALID:
            problem = ctypes.WinError(ctypes.get_last_error())
            problem.filename = os.fspath(path)
            raise problem
        try:
            info = _AttributeTag()
            is_told = _information(handle, 9, ctypes.byref(info), ctypes.sizeof(info))
            is_folder = bool(is_told and info.attributes & _ATTRIBUTE_DIRECTORY)
            is_link = bool(is_told and info.attributes & _ATTRIBUTE_REPARSE_POINT and info.tag & 0x2000_0000)
            if flags & O_NOFOLLOW and is_link:
                raise _problem(errno.ENOTDIR if flags & O_DIRECTORY else errno.ELOOP, path)
            if flags & O_DIRECTORY and not is_folder:
                raise _problem(errno.ENOTDIR, path)
            if is_folder and kind:
                raise _problem(errno.EISDIR, path)
            fd = msvcrt.open_osfhandle(handle, (flags & ~_OURS) | os.O_BINARY | os.O_NOINHERIT)
        except BaseException:
            _close(handle)
            raise
        if flags & os.O_TRUNC and kind:
            os.ftruncate(fd, 0)
        return fd

    # To write marks and more about a file. Whoever may change what is in it may do that too, and asking for it keeps
    # nobody else from the file, which asking to write into it would.
    _WRITE_ABOUT = 0x100 | 0x10

    def may_write(path: str) -> bool:
        """Whether the rights of a file or folder let us change it. It is not touched."""
        handle = _create(path, _WRITE_ABOUT, _SHARE_ALL, None, _OPEN_EXISTING, _BACKUP_SEMANTICS | _OPEN_REPARSE_POINT, None)
        if handle is None or handle == _INVALID:
            return ctypes.get_last_error() not in (5, 19)  # Not allowed, and a drive that cannot be written
        _close(handle)
        return True

    def _as_link(found: os.stat_result) -> os.stat_result:
        """A junction leads elsewhere as a symbolic link does, but Python calls it a folder."""
        if found.st_reparse_tag != stat_words.IO_REPARSE_TAG_MOUNT_POINT:
            return found
        more = {name: getattr(found, name) for name in dir(found) if name.startswith("st_")}
        more["st_mode"] = stat_words.S_IFLNK | stat_words.S_IMODE(found.st_mode)
        return os.stat_result((more["st_mode"], *tuple(found)[1:]), more)

    def stat(path: int | str | os.PathLike[str], *, dir_fd: int | None = None, follow_symlinks: bool = True) -> os.stat_result:
        if isinstance(path, int):
            return os.fstat(path)
        found = os.stat(_place(path, dir_fd), follow_symlinks=follow_symlinks)
        return found if follow_symlinks else _as_link(found)

    def lstat(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> os.stat_result:
        return stat(path, dir_fd=dir_fd, follow_symlinks=False)

    def listdir(path: int | str | os.PathLike[str]) -> list[str]:
        return os.listdir(path_of(path) if isinstance(path, int) else path)

    class _Entry:
        """What `os.scandir` gives for an open folder, with the numbers of the file, which Windows leaves out there."""

        def __init__(self, fd: int, entry: os.DirEntry[str]) -> None:
            self.name = self.path = entry.name
            self._fd, self._entry = fd, entry

        def __fspath__(self) -> str:
            return self.path

        def is_symlink(self) -> bool:
            return self._entry.is_symlink() or self._entry.is_junction()

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            return (follow_symlinks or not self.is_symlink()) and self._entry.is_dir()

        def is_file(self, *, follow_symlinks: bool = True) -> bool:
            return (follow_symlinks or not self.is_symlink()) and self._entry.is_file()

        def inode(self) -> int:
            return self.stat(follow_symlinks=False).st_ino

        def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
            return stat(self.name, dir_fd=self._fd, follow_symlinks=follow_symlinks)

    class _Entries:
        def __init__(self, fd: int) -> None:
            self._fd = fd
            self._found = os.scandir(path_of(fd))

        def __enter__(self) -> _Entries:
            return self

        def __exit__(self, *_exc: object) -> None:
            self.close()

        def __iter__(self) -> Iterator[_Entry]:
            return self

        def __next__(self) -> _Entry:
            return _Entry(self._fd, next(self._found))

        def close(self) -> None:
            self._found.close()

    def scandir(path: int | str | os.PathLike[str]) -> Any:
        return _Entries(path) if isinstance(path, int) else os.scandir(path)

    def mkdir(path: str | os.PathLike[str], mode: int = 0o777, *, dir_fd: int | None = None) -> None:
        os.mkdir(_place(path, dir_fd), mode)

    def _freely(do: Any, place: str) -> None:
        """What is only for reading can still be removed elsewhere, such as everything that Git keeps."""
        try:
            do(place)
        except PermissionError:
            found = os.lstat(place)
            if not found.st_file_attributes & _ATTRIBUTE_READONLY or found.st_reparse_tag:
                raise
            os.chmod(place, stat_words.S_IWRITE)
            do(place)

    def rmdir(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None:
        _freely(os.rmdir, _place(path, dir_fd))

    def unlink(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None:
        place = _place(path, dir_fd)
        # A link to a folder is a folder here, and only goes as one.
        found = os.lstat(place)
        is_link_to_folder = found.st_reparse_tag and found.st_file_attributes & _ATTRIBUTE_DIRECTORY
        _freely(os.rmdir if is_link_to_folder else os.unlink, place)

    def readlink(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> str:
        return os.readlink(_place(path, dir_fd)).removeprefix("\\\\?\\")

    def replace(
        src: str | os.PathLike[str], dst: str | os.PathLike[str], *,
        src_dir_fd: int | None = None, dst_dir_fd: int | None = None,
    ) -> None:  # fmt: skip
        new, old = _place(src, src_dir_fd), _place(dst, dst_dir_fd)
        if not _replace_open(new, old):
            os.replace(new, old)

    class _Rename(ctypes.Structure):
        _fields_ = [("flags", wintypes.DWORD), ("folder", wintypes.HANDLE), ("length", wintypes.DWORD), ("name", wintypes.WCHAR * 1)]

    _set_information = _kernel.SetFileInformationByHandle
    _set_information.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    _set_information.restype = wintypes.BOOL

    def _replace_open(new: str, old: str) -> bool:
        """As on other systems, also while somebody has the old one open. False where a volume has no such thing."""
        delete, rename_ex, over_all_that_is_there, as_others = 0x0001_0000, 22, 0x1, 0x2
        to = _full(old).encode("utf-16-le")
        start = _Rename.name.offset
        asked = ctypes.create_string_buffer(start + len(to) + 2)
        head = _Rename.from_buffer(asked)
        head.flags, head.folder, head.length = over_all_that_is_there | as_others, None, len(to)
        ctypes.memmove(ctypes.addressof(asked) + start, to, len(to))
        handle = _create(new, delete, _SHARE_ALL, None, _OPEN_EXISTING, _BACKUP_SEMANTICS | _OPEN_REPARSE_POINT, None)
        if handle is None or handle == _INVALID:
            return False
        try:
            return bool(_set_information(handle, rename_ex, asked, len(asked)))
        finally:
            _close(handle)

    def _full(path: str) -> str:
        full = os.path.abspath(path) if not path.startswith("\\\\?\\") else path
        if full.startswith("\\\\?\\"):
            return full
        return f"\\\\?\\UNC\\{full[2:]}" if full.startswith("\\\\") else f"\\\\?\\{full}"

    def rename_new(src: str, dst: str, *, src_dir_fd: int, dst_dir_fd: int) -> None:
        """Never over something that is there already."""
        os.rename(_place(src, src_dir_fd), _place(dst, dst_dir_fd))

    _swap_files = _kernel.ReplaceFileW
    _swap_files.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID)
    _swap_files.restype = wintypes.BOOL
    _IGNORE_MERGE_ERRORS, _CANNOT, _MOVED_AWAY, _IN_USE = 0x2, (1, 50), 1177, (5, 32, 1175, 1176)

    def swap(src: str, dst: str, *, src_dir_fd: int, dst_dir_fd: int) -> None:
        """The new file takes the place of the old one, with its rights and the day it was made, and the old one has the name of
        the new one then. Nobody may have the new one open. ENOTSUP where a volume cannot do that."""
        new, old = _place(src, src_dir_fd), _place(dst, dst_dir_fd)
        aside = f"{new}.old"
        for tried in range(_TRIES):
            if _swap_files(old, new, aside, _IGNORE_MERGE_ERRORS, None, None):
                break
            code = ctypes.get_last_error()
            if code in _IN_USE and tried < _TRIES - 1:
                # A virus scanner or a search index looks at every new file for a moment.
                time.sleep(0.02)
                continue
            if code == _MOVED_AWAY:
                # It stopped halfway, with the old one aside. Nobody has written there since, or this leaves it alone.
                os.rename(aside, old)
            if code in _CANNOT:
                raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP), dst)
            raise ctypes.WinError(code)
        os.rename(aside, new)

    def chmod(path: str | os.PathLike[str], mode: int) -> None:
        """Windows only knows whether a file may be written."""
        if not os.lstat(path).st_reparse_tag:
            os.chmod(path, mode)

    def fsync(fd: int) -> None:
        # The journal of Windows keeps folders by itself.
        if not stat_words.S_ISDIR(os.fstat(fd).st_mode):
            os.fsync(fd)
