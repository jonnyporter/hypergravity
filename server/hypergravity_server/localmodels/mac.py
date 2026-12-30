"""Platform helpers for file operations, memory inspection, and GPU VRAM discovery.

Uses native macOS frameworks on Darwin and Win32 / DXGI APIs on Windows.
"""

from __future__ import annotations

import ctypes
import mmap
import os
import shutil
import sys
import uuid
from ctypes import POINTER, byref, c_bool, c_char_p, c_int, c_longlong, c_size_t, c_void_p
from pathlib import Path
from typing import Any

from ..platform import desktop

_FOUNDATION = "/System/Library/Frameworks/Foundation.framework/Foundation"


class _Foundation:
    """A few calls of the Objective-C library. Everything it makes goes when the block ends."""

    def __init__(self) -> None:
        ctypes.CDLL(_FOUNDATION)
        self.lib = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for name in ("objc_getClass", "sel_registerName", "objc_autoreleasePoolPush"):
            getattr(self.lib, name).restype = c_void_p
        self.lib.objc_getClass.argtypes = self.lib.sel_registerName.argtypes = [c_char_p]
        self.lib.objc_autoreleasePoolPop.argtypes = [c_void_p]

    def __enter__(self) -> _Foundation:
        self.pool = self.lib.objc_autoreleasePoolPush()
        return self

    def __exit__(self, *_: object) -> None:
        self.lib.objc_autoreleasePoolPop(self.pool)

    def send(self, to: Any, name: str, *args: Any, takes: tuple[Any, ...] = (), gives: Any = c_void_p) -> Any:
        if isinstance(to, str):
            to = self.lib.objc_getClass(to.encode())
        kind = ctypes.CFUNCTYPE(gives, c_void_p, c_void_p, *takes)
        return kind(("objc_msgSend", self.lib))(to, self.lib.sel_registerName(name.encode()), *args)

    def text(self, value: str) -> Any:
        return self.send("NSString", "stringWithUTF8String:", value.encode(), takes=(c_char_p,))

    def url(self, path: Path) -> Any:
        return self.send("NSURL", "fileURLWithPath:", self.text(str(path)), takes=(c_void_p,))


def move_to_trash(path: Path) -> bool:
    """As the Finder, the Windows Recycle Bin or a Linux file manager does it, so that it can be put back."""
    if sys.platform != "darwin":
        return desktop.to_trash(path)
    with _Foundation() as mac:
        files = mac.send("NSFileManager", "defaultManager")
        return bool(mac.send(
            files, "trashItemAtURL:resultingItemURL:error:", mac.url(path), None, None,
            takes=(c_void_p, c_void_p, c_void_p), gives=c_bool,
        ))


def free_on_disk(path: Path) -> int:
    """Bytes that macOS gives for something a person asked for. It counts what it can clear away
    itself, as the Finder does. `path` need not exist yet."""
    while not path.exists() and path != path.parent:
        path = path.parent
    free = shutil.disk_usage(path).free
    if sys.platform != "darwin":
        return free
    try:
        with _Foundation() as mac:
            value = c_void_p()
            key = mac.text("NSURLVolumeAvailableCapacityForImportantUsageKey")
            if mac.send(
                mac.url(path), "getResourceValue:forKey:error:", byref(value), key, None,
                takes=(POINTER(c_void_p), c_void_p, c_void_p), gives=c_bool,
            ) and value:
                # Only volumes that macOS looks after itself have it.
                free = max(free, int(mac.send(value, "longLongValue", gives=c_longlong)))
    except (OSError, AttributeError):
        pass
    return free


# At so many places of a file it is looked whether they are in memory.
_LOOKS = 1000
_FAILED = 2**64 - 1


def in_memory(file: Path) -> int:
    """About how many bytes of a file are in memory, whoever has read them."""
    size, seen = look_at(file)
    return size * sum(seen) // max(1, len(seen))


def look_at(file: Path) -> tuple[int, bytes]:
    """The size of a file, and for many places in it, always the same ones, 1 when they are in memory
    and 0 when they are not. That takes no longer for a large file, and reads nothing from the disk."""
    if sys.platform != "darwin":
        try:
            return os.path.getsize(file), b""
        except OSError:
            return 0, b""
    lib = ctypes.CDLL(None)
    lib.mmap.restype = c_void_p
    lib.mmap.argtypes = [c_void_p, c_size_t, c_int, c_int, c_int, c_longlong]
    lib.munmap.argtypes = [c_void_p, c_size_t]
    lib.mincore.argtypes = [c_void_p, c_size_t, c_char_p]
    with open(file, "rb") as there:
        size = os.fstat(there.fileno()).st_size
        start = lib.mmap(None, size, mmap.PROT_READ, mmap.MAP_SHARED, there.fileno(), 0) if size else None
    if start in (None, _FAILED):
        return size, b""
    pages, says, seen = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE, ctypes.create_string_buffer(1), bytearray()
    looks = min(_LOOKS, pages)
    for look in range(looks):
        page = look * pages // looks
        is_there = lib.mincore(start + page * mmap.PAGESIZE, 1, says) == 0 and says.raw[0] & 1
        seen.append(1 if is_there else 0)
    lib.munmap(start, size)
    return size, bytes(seen)


def is_beside(path: Path, other: Path) -> bool:
    """Whether both are on the same volume."""
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        return os.stat(path).st_dev == os.stat(other).st_dev
    except OSError:
        return False


# --- Linux and Windows native platform helpers (no-op / unused on macOS) ----------------------


def windows_memory_status() -> tuple[int, int, int]:
    """Return `(total_phys_bytes, avail_phys_bytes, memory_load_pct)` via GlobalMemoryStatusEx."""
    if sys.platform != "win32":
        return 0, 0, 0

    class _MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = _MEMORYSTATUSEX(dwLength=ctypes.sizeof(_MEMORYSTATUSEX))
    try:
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(byref(status))  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return 0, 0, 0
    if not ok:
        return 0, 0, 0
    return int(status.ullTotalPhys), int(status.ullAvailPhys), int(status.dwMemoryLoad)


def windows_is_plugged_in() -> bool:
    """Return True if AC power is connected or this Windows machine has no battery (desktop)."""
    if sys.platform != "win32":
        return False

    class _SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_ubyte),
            ("BatteryFlag", ctypes.c_ubyte),
            ("BatteryLifePercent", ctypes.c_ubyte),
            ("SystemStatusFlag", ctypes.c_ubyte),
            ("BatteryLifeTime", ctypes.c_ulong),
            ("BatteryFullLifeTime", ctypes.c_ulong),
        ]

    power = _SYSTEM_POWER_STATUS()
    try:
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(byref(power))  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return True
    if not ok:
        return True
    # ACLineStatus == 1 means online; BatteryFlag == 128 means no system battery (desktop).
    return bool(power.ACLineStatus == 1 or (power.BatteryFlag & 128) or power.ACLineStatus == 255)


def windows_process_memory(pid: int) -> int:
    """Return a Windows process's resident memory (WorkingSetSize) in bytes, or 0."""
    if sys.platform != "win32" or pid <= 0:
        return 0
    from ctypes import wintypes

    class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", c_size_t),
            ("WorkingSetSize", c_size_t),
            ("QuotaPeakPagedPoolUsage", c_size_t),
            ("QuotaPagedPoolUsage", c_size_t),
            ("QuotaPeakNonPagedPoolUsage", c_size_t),
            ("QuotaNonPagedPoolUsage", c_size_t),
            ("PagefileUsage", c_size_t),
            ("PeakPagefileUsage", c_size_t),
        ]

    process_query_limited = 0x1000
    process_vm_read = 0x0010
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(process_query_limited | process_vm_read, False, pid)
    if not handle:
        handle = kernel32.OpenProcess(process_query_limited, False, pid)
    if not handle:
        return 0
    try:
        counters = _PROCESS_MEMORY_COUNTERS(cb=ctypes.sizeof(_PROCESS_MEMORY_COUNTERS))
        get_mem = getattr(kernel32, "K32GetProcessMemoryInfo", None)
        if get_mem is None:
            get_mem = ctypes.windll.psapi.GetProcessMemoryInfo  # type: ignore[attr-defined]
        get_mem.argtypes = [wintypes.HANDLE, POINTER(_PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        get_mem.restype = wintypes.BOOL
        if get_mem(handle, byref(counters), counters.cb):
            return int(counters.WorkingSetSize)
        return 0
    except (OSError, AttributeError):
        return 0
    finally:
        kernel32.CloseHandle(handle)


def windows_is_running(pid: int) -> bool:
    """Return True if a Windows process with `pid` is still active."""
    if sys.platform != "win32" or pid <= 0:
        return False
    from ctypes import wintypes

    process_query_limited = 0x1000
    still_active = 259
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(process_query_limited, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        return bool(kernel32.GetExitCodeProcess(handle, byref(code)) and code.value == still_active)
    finally:
        kernel32.CloseHandle(handle)


def windows_gpu_memory() -> tuple[int, int | None]:
    """Return `(dedicated_vram_bytes, free_vram_budget_bytes)` for the largest discrete Windows GPU.

    Uses DXGI (`CreateDXGIFactory1` + `IDXGIAdapter3::QueryVideoMemoryInfo`) with zero GPU device
    or compute context allocation in the parent process. Cap the per-process budget at the
    physical memory still free on this adapter. A missing budget is None. Zero means full.
    The display adapter registry entry provides a fallback for capacity alone.
    """
    if sys.platform != "win32":
        return 0, 0
    total, budget = _dxgi_gpu_memory()
    if total > 0:
        return total, budget
    reg_total = _registry_gpu_memory()
    return reg_total, None


def _dedicated_usage(high: int, low: int) -> int | None:
    """Read the adapter-wide byte count. Process-level reservations can overlap."""
    class Value(ctypes.Structure):
        _fields_ = [("status", ctypes.c_uint32), ("bytes", ctypes.c_longlong)]

    # Match the adapter selected by DXGI, including machines with an iGPU.
    instance = f"luid_0x{high & 0xffffffff:08x}_0x{low:08x}_phys_0"
    path = rf"\GPU Adapter Memory({instance})\Dedicated Usage"
    query, handle = c_void_p(), c_void_p()
    try:
        api = ctypes.WinDLL("pdh.dll")
        if api.PdhOpenQueryW(None, 0, byref(query)):
            return None
        try:
            if api.PdhAddEnglishCounterW(query, path, 0, byref(handle)) or api.PdhCollectQueryData(query):
                return None
            value = Value()
            # PDH_FMT_LARGE. An instantaneous byte count needs just one collection.
            if api.PdhGetFormattedCounterValue(handle, 0x400, None, byref(value)):
                return None
            return value.bytes if value.status in (0, 1) and value.bytes >= 0 else None
        finally:
            api.PdhCloseQuery(query)
    except (AttributeError, OSError):
        # Some Windows installations and restricted environments lack GPU counters.
        return None


def _available_vram(total: int, budget: int | None, usage: int | None) -> int | None:
    if usage is None:
        return budget
    free = max(0, total - usage)
    return min(free, budget) if budget is not None else free


def _dxgi_gpu_memory(*, perigee: bool = False) -> tuple[int, int | None]:
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class _DXGI_ADAPTER_DESC1(ctypes.Structure):
        _fields_ = [
            ("Description", wintypes.WCHAR * 128),
            ("VendorId", wintypes.UINT),
            ("DeviceId", wintypes.UINT),
            ("SubSysId", wintypes.UINT),
            ("Revision", wintypes.UINT),
            ("DedicatedVideoMemory", c_size_t),
            ("DedicatedSystemMemory", c_size_t),
            ("SharedSystemMemory", c_size_t),
            ("AdapterLuid", _LUID),
            ("Flags", wintypes.UINT),
        ]

    class _DXGI_QUERY_VIDEO_MEMORY_INFO(ctypes.Structure):
        _fields_ = [
            ("Budget", ctypes.c_uint64),
            ("CurrentUsage", ctypes.c_uint64),
            ("AvailableForReservation", ctypes.c_uint64),
            ("CurrentReservation", ctypes.c_uint64),
        ]

    def _guid(text: str) -> _GUID:
        return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)

    def _com(obj: c_void_p, index: int, restype: Any, *argtypes: Any) -> Any:
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[index])

    try:
        dxgi = ctypes.windll.dxgi  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return 0, 0

    iid_factory1 = _guid("770aae78-f26f-4dba-a829-253c83d1b387")
    iid_adapter3 = _guid("645967A4-1392-4310-A798-8053CE3E93FD")
    factory = c_void_p()
    try:
        hr = dxgi.CreateDXGIFactory1(byref(iid_factory1), byref(factory))
    except (OSError, AttributeError):
        return 0, 0
    if hr != 0 or not factory:
        return 0, 0

    best_total = 0
    best_budget: int | None = None
    best_luid = None
    try:
        enum_adapters = _com(factory, 12, ctypes.c_long, wintypes.UINT, POINTER(c_void_p))
        idx = 0
        while True:
            adapter = c_void_p()
            if enum_adapters(factory, idx, byref(adapter)) != 0 or not adapter:
                break
            idx += 1
            try:
                desc = _DXGI_ADAPTER_DESC1()
                get_desc = _com(adapter, 10, ctypes.c_long, POINTER(_DXGI_ADAPTER_DESC1))
                if get_desc(adapter, byref(desc)) != 0:
                    continue
                # Skip DXGI_ADAPTER_FLAG_SOFTWARE (2)
                if desc.Flags & 2:
                    continue
                dedicated = int(desc.DedicatedVideoMemory)
                if perigee:
                    # The downloadable Windows engine is built for gfx1100.
                    # Avoid querying memory pressure during startup discovery.
                    if desc.VendorId == 0x1002 and "RX 7900" in desc.Description.upper() and dedicated:
                        return dedicated, None
                    continue
                if dedicated <= best_total:
                    continue
                budget = None
                adapter3 = c_void_p()
                qi = _com(adapter, 0, ctypes.c_long, POINTER(_GUID), POINTER(c_void_p))
                if qi(adapter, byref(iid_adapter3), byref(adapter3)) == 0 and adapter3:
                    try:
                        info = _DXGI_QUERY_VIDEO_MEMORY_INFO()
                        qvmi = _com(
                            adapter3, 14, ctypes.c_long,
                            wintypes.UINT, wintypes.UINT, POINTER(_DXGI_QUERY_VIDEO_MEMORY_INFO),
                        )
                        # NodeIndex=0, DXGI_MEMORY_SEGMENT_GROUP_LOCAL=0
                        if qvmi(adapter3, 0, 0, byref(info)) == 0 and info.Budget:
                            budget = max(0, int(info.Budget) - int(info.CurrentUsage))
                    finally:
                        _com(adapter3, 2, wintypes.ULONG)(adapter3)
                best_total, best_budget = dedicated, budget
                best_luid = (int(desc.AdapterLuid.HighPart), int(desc.AdapterLuid.LowPart))
            finally:
                _com(adapter, 2, wintypes.ULONG)(adapter)
    except (OSError, ValueError):
        return 0, 0
    finally:
        _com(factory, 2, wintypes.ULONG)(factory)
    used = _dedicated_usage(*best_luid) if best_luid and best_total >= 2 * 1024**3 else None
    return best_total, _available_vram(best_total, best_budget, used)


def _registry_gpu_memory() -> int:
    try:
        import winreg
    except ImportError:
        return 0
    best = 0
    key_path = r"SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, idx)
                    idx += 1
                except OSError:
                    break
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(key, sub) as subkey:
                        raw, _ = winreg.QueryValueEx(subkey, "HardwareInformation.qwMemorySize")
                        val = int.from_bytes(raw, "little") if isinstance(raw, bytes) else int(raw)
                        if val > best:
                            best = val
                except (OSError, ValueError, TypeError):
                    continue
    except OSError:
        return 0
    return best
