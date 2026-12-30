"""A junction of Windows that may also lead to nowhere, as a link to a drive does that was pulled out."""

from __future__ import annotations

import ctypes
import os
import struct
from ctypes import wintypes
from pathlib import Path

_WRITE, _OPEN_EXISTING, _AS_FOLDER_AND_LINK, _SET_REPARSE_POINT, _MOUNT_POINT = 0x40000000, 3, 0x02200000, 0x900A4, 0xA0000003


def junction(path: Path, to: str) -> None:
    shown = os.path.abspath(to)
    real, seen = f"\\??\\{shown}".encode("utf-16-le"), shown.encode("utf-16-le")
    names = real + b"\0\0" + seen + b"\0\0"
    inside = struct.pack("<HHHH", 0, len(real), len(real) + 2, len(seen)) + names
    data = struct.pack("<IHH", _MOUNT_POINT, len(inside), 0) + inside
    os.mkdir(path)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.CreateFileW(str(path), _WRITE, 0, None, _OPEN_EXISTING, _AS_FOLDER_AND_LINK, None))
    try:
        if not kernel.DeviceIoControl(handle, _SET_REPARSE_POINT, data, len(data), None, 0, ctypes.byref(wintypes.DWORD()), None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)
