"""When a file was last changed in any way. Whoever writes to a file can put its other times back, but not this one."""

from __future__ import annotations

import os
import sys


def last_change(path: str | os.PathLike[str], info: os.stat_result) -> int:
    """`info` is what `stat` said. On Windows its `st_ctime` is when the file was made, so there the disk is asked again."""
    if sys.platform != "win32":
        return info.st_ctime_ns
    return _changed(os.fspath(path)) or info.st_ctime_ns


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Basic(ctypes.Structure):
        _fields_ = [(name, ctypes.c_int64) for name in ("made", "read", "written", "changed")] + [("attributes", wintypes.DWORD)]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _open, _ask, _close = _kernel.CreateFileW, _kernel.GetFileInformationByHandleEx, _kernel.CloseHandle
    _open.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _open.restype = wintypes.HANDLE
    _ask.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    _ask.restype = wintypes.BOOL
    _close.argtypes = [wintypes.HANDLE]
    _NONE = wintypes.HANDLE(-1).value

    def _changed(path: str) -> int:
        # Only the attributes, also of a folder, never through a link, and nobody else is kept from the file.
        handle = _open(path, 0x80, 7, None, 3, 0x02000000 | 0x00200000, None)
        if handle in (None, _NONE):
            return 0
        try:
            basic = _Basic()
            return basic.changed * 100 if _ask(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)) else 0
        finally:
            _close(handle)
