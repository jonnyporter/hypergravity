"""Windows owner-only protected DACLs, atomic private replacement, and path containment via ctypes."""

from __future__ import annotations

import ctypes
import errno
import os
import secrets
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from ctypes import wintypes
from functools import cache
from pathlib import Path

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

# Token / SDDL / Security constants
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_SDDL_REVISION_1 = 1
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000

# CreateFileW constants
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_FILE_SHARE_DELETE = 0x00000004
_CREATE_NEW = 1
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x00000080
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_ERROR_ALREADY_EXISTS = 183
_ERROR_SHARING_VIOLATION = 32
_ERROR_ACCESS_DENIED = 5
_ERROR_INSUFFICIENT_BUFFER = 122

_RESERVED_DOS_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
})


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Sid", ctypes.c_void_p),
        ("Attributes", wintypes.DWORD),
    ]


class _TOKEN_USER_STRUCT(ctypes.Structure):
    _fields_ = [
        ("User", _SID_AND_ATTRIBUTES),
    ]


# Function prototypes (64-bit safe)
_kernel32.GetCurrentProcess.argtypes = []
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p

_kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetFileAttributesW.restype = wintypes.DWORD

_kernel32.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_SECURITY_ATTRIBUTES)]
_kernel32.CreateDirectoryW.restype = wintypes.BOOL

_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(_SECURITY_ATTRIBUTES),
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_kernel32.CreateFileW.restype = wintypes.HANDLE

_kernel32.WriteFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_kernel32.WriteFile.restype = wintypes.BOOL

_kernel32.ReadFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_kernel32.ReadFile.restype = wintypes.BOOL

_kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
_kernel32.FlushFileBuffers.restype = wintypes.BOOL

_advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_advapi32.OpenProcessToken.restype = wintypes.BOOL

_advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_advapi32.GetTokenInformation.restype = wintypes.BOOL

_advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

_advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.ULONG),
]
_advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL

_advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.ULONG),
]
_advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL

_advapi32.GetSecurityDescriptorDacl.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.BOOL),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.BOOL),
]
_advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL

_advapi32.SetNamedSecurityInfoW.argtypes = [
    wintypes.LPWSTR,
    ctypes.c_int,
    wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
]
_advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD

_advapi32.GetNamedSecurityInfoW.argtypes = [
    wintypes.LPCWSTR,
    ctypes.c_int,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
]
_advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD


@cache
def current_user_sid() -> str:
    """Return the SDDL string SID of the current Windows user (e.g. `S-1-5-21-...`)."""
    token = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        needed = wintypes.DWORD(0)
        _advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(needed))
        if needed.value == 0:
            raise ctypes.WinError(ctypes.get_last_error())
        buf = ctypes.create_string_buffer(needed.value)
        if not _advapi32.GetTokenInformation(token, _TOKEN_USER, buf, needed.value, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        user = ctypes.cast(buf, ctypes.POINTER(_TOKEN_USER_STRUCT)).contents
        str_ptr = ctypes.c_void_p()
        if not _advapi32.ConvertSidToStringSidW(user.User.Sid, ctypes.byref(str_ptr)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(str_ptr.value)
        finally:
            _kernel32.LocalFree(str_ptr.value)
    finally:
        _kernel32.CloseHandle(token)


def private_sddl(*, directory: bool) -> str:
    """Owner-only protected DACL SDDL string for a private directory or file."""
    sid = current_user_sid()
    inheritance = "OICI" if directory else ""
    return f"O:{sid}D:P(A;{inheritance};FA;;;{sid})"


@contextmanager
def private_security_attributes(*, directory: bool) -> Iterator[_SECURITY_ATTRIBUTES]:
    """Yield a non-inheritable `SECURITY_ATTRIBUTES` with an owner-only protected DACL."""
    sddl = private_sddl(directory=directory)
    sd_ptr = ctypes.c_void_p()
    sd_size = wintypes.ULONG(0)
    if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, _SDDL_REVISION_1, ctypes.byref(sd_ptr), ctypes.byref(sd_size)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        sa = _SECURITY_ATTRIBUTES()
        sa.nLength = ctypes.sizeof(_SECURITY_ATTRIBUTES)
        sa.lpSecurityDescriptor = sd_ptr.value
        sa.bInheritHandle = False
        yield sa
    finally:
        if sd_ptr.value:
            _kernel32.LocalFree(sd_ptr.value)


def apply_private_acl(path: Path | str, *, directory: bool) -> None:
    """Apply an owner-only protected DACL (`PROTECTED_DACL_SECURITY_INFORMATION`) to `path`."""
    sddl = private_sddl(directory=directory)
    sd_ptr = ctypes.c_void_p()
    sd_size = wintypes.ULONG(0)
    if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, _SDDL_REVISION_1, ctypes.byref(sd_ptr), ctypes.byref(sd_size)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        dacl_present = wintypes.BOOL(False)
        dacl_defaulted = wintypes.BOOL(False)
        dacl_ptr = ctypes.c_void_p()
        if not _advapi32.GetSecurityDescriptorDacl(
            sd_ptr.value, ctypes.byref(dacl_present), ctypes.byref(dacl_ptr), ctypes.byref(dacl_defaulted)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        err = _advapi32.SetNamedSecurityInfoW(
            os.fspath(path),
            _SE_FILE_OBJECT,
            _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            dacl_ptr.value,
            None,
        )
        if err != 0:
            raise ctypes.WinError(err)
    finally:
        if sd_ptr.value:
            _kernel32.LocalFree(sd_ptr.value)


def get_owner_and_dacl_sddl(path: Path | str) -> str:
    """Query the live NTFS owner + DACL of `path` as an SDDL string."""
    sd_ptr = ctypes.c_void_p()
    sec_info = _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION
    err = _advapi32.GetNamedSecurityInfoW(
        os.fspath(path),
        _SE_FILE_OBJECT,
        sec_info,
        None,
        None,
        None,
        None,
        ctypes.byref(sd_ptr),
    )
    if err != 0:
        raise ctypes.WinError(err)
    try:
        sddl_ptr = ctypes.c_void_p()
        sddl_len = wintypes.ULONG(0)
        if not _advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            sd_ptr.value, _SDDL_REVISION_1, sec_info, ctypes.byref(sddl_ptr), ctypes.byref(sddl_len)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(sddl_ptr.value)
        finally:
            _kernel32.LocalFree(sddl_ptr.value)
    finally:
        if sd_ptr.value:
            _kernel32.LocalFree(sd_ptr.value)


def verify_private_acl(path: Path | str, *, directory: bool | None = None) -> bool:
    """Return True iff `path` is owned by the current user and has a protected owner-only DACL."""
    try:
        sddl = get_owner_and_dacl_sddl(path)
    except OSError:
        return False
    sid = current_user_sid()
    # Owner must match current user SID, DACL must be protected (D:P or D:PAI), and only allow current user SID.
    if not sddl.startswith(f"O:{sid}"):
        return False
    _, _, dacl = sddl.partition("D:")
    if not dacl.startswith("P"):
        return False
    # Extract ACE entries inside (...)
    aces: list[str] = []
    idx = 0
    while (start := dacl.find("(", idx)) != -1:
        end = dacl.find(")", start)
        if end == -1:
            return False
        aces.append(dacl[start + 1 : end])
        idx = end + 1
    if not aces:
        return False
    for ace in aces:
        parts = ace.split(";")
        if len(parts) != 6:
            return False
        ace_type, _flags, _rights, _obj, _inh, trustee = parts
        if ace_type != "A" or trustee != sid:
            return False
    return True


def is_reparse_point(path: Path | str) -> bool:
    attrs = _kernel32.GetFileAttributesW(os.fspath(path))
    return attrs != _INVALID_FILE_ATTRIBUTES and bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def create_private_dir(path: Path | str, *, apply_existing: bool = False) -> Path:
    """Create `path` (and missing parents) with an owner-only protected DACL on newly created dirs."""
    target = Path(path)
    if target.exists():
        if is_reparse_point(target):
            raise OSError(errno.ELOOP, "Refusing symlink/reparse directory", str(target))
        if not target.is_dir():
            raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(target))
        if apply_existing:
            apply_private_acl(target, directory=True)
        return target

    # Create missing ancestor chain bottom-up using owner-only ACLs for newly created leaf directories.
    missing: list[Path] = []
    cur = target
    while not cur.exists():
        missing.append(cur)
        parent = cur.parent
        if parent == cur:
            break
        cur = parent

    with private_security_attributes(directory=True) as sa:
        for folder in reversed(missing):
            if not _kernel32.CreateDirectoryW(str(folder), ctypes.byref(sa)):
                err = ctypes.get_last_error()
                if err != _ERROR_ALREADY_EXISTS:
                    raise ctypes.WinError(err)
    return target


def read_shared_bytes(path: Path | str, *, max_bytes: int | None = None) -> bytes:
    """Read a regular non-reparse file with `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE`.

    Sharing DELETE prevents concurrent readers from blocking atomic `os.replace()` writers on Windows.
    """
    target = Path(path)
    if is_reparse_point(target):
        raise OSError(errno.ELOOP, "Refusing to read symlink or reparse point", str(target))
    handle = _kernel32.CreateFileW(
        str(target),
        _GENERIC_READ,
        _FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE,
        None,
        _OPEN_EXISTING,
        _FILE_ATTRIBUTE_NORMAL | _FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    if handle == _INVALID_HANDLE_VALUE or not handle:
        err = ctypes.get_last_error()
        if err in (2, 3):  # ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(target))
        raise ctypes.WinError(err)
    try:
        chunks: list[bytes] = []
        total = 0
        chunk_size = 65536
        buf = ctypes.create_string_buffer(chunk_size)
        read_count = wintypes.DWORD(0)
        while True:
            to_read = chunk_size if max_bytes is None else min(chunk_size, max(0, max_bytes - total))
            if to_read == 0:
                break
            if not _kernel32.ReadFile(handle, buf, to_read, ctypes.byref(read_count), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if read_count.value == 0:
                break
            chunks.append(buf.raw[: read_count.value])
            total += read_count.value
        return b"".join(chunks)
    finally:
        _kernel32.CloseHandle(handle)


def atomic_write_private(
    path: Path | str,
    data: bytes,
    *,
    replace_retries: int = 16,
    base_delay: float = 0.005,
) -> None:
    """Atomically write `data` to `path` with an owner-only protected DACL from creation.

    1. Verifies parent directory is not a reparse point (creates private parent if missing).
    2. Creates a unique sibling temp file with `CREATE_NEW` and owner-only `SECURITY_ATTRIBUTES`.
    3. Writes all bytes and calls `FlushFileBuffers`.
    4. Closes the temp handle and runs `os.replace(tmp, target)` with bounded retry on sharing violation.
    5. Removes only the temp file on failure, preserving any existing destination file.
    """
    target = Path(path)
    parent = target.parent
    if not parent.exists():
        create_private_dir(parent)
    elif is_reparse_point(parent):
        raise OSError(errno.ELOOP, "Refusing symlink/reparse parent directory", str(parent))
    if target.exists() and is_reparse_point(target):
        raise OSError(errno.ELOOP, "Refusing to overwrite symlink/reparse file", str(target))

    tmp = parent / f".{target.name}.{secrets.token_hex(8)}.tmp"
    handle = _INVALID_HANDLE_VALUE
    try:
        with private_security_attributes(directory=False) as sa:
            handle = _kernel32.CreateFileW(
                str(tmp),
                _GENERIC_WRITE,
                _FILE_SHARE_READ | _FILE_SHARE_DELETE,
                ctypes.byref(sa),
                _CREATE_NEW,
                _FILE_ATTRIBUTE_NORMAL,
                None,
            )
        if handle == _INVALID_HANDLE_VALUE or not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            view = memoryview(data)
            offset = 0
            written = wintypes.DWORD(0)
            while offset < len(view):
                chunk = bytes(view[offset : offset + 1048576])
                if not _kernel32.WriteFile(handle, chunk, len(chunk), ctypes.byref(written), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                if written.value == 0:
                    raise OSError(errno.EIO, "Short WriteFile")
                offset += written.value
            if not _kernel32.FlushFileBuffers(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _kernel32.CloseHandle(handle)
            handle = _INVALID_HANDLE_VALUE

        last_exc: OSError | None = None
        for attempt in range(max(1, replace_retries)):
            try:
                os.replace(tmp, target)
                return
            except PermissionError as exc:
                last_exc = exc
                winerr = getattr(exc, "winerror", None)
                if winerr not in (_ERROR_SHARING_VIOLATION, _ERROR_ACCESS_DENIED, 33, None):
                    raise
                if attempt + 1 < replace_retries:
                    time.sleep(min(0.08, base_delay * (1.5**min(attempt, 8))))
        assert last_exc is not None
        raise last_exc
    except BaseException:
        if handle != _INVALID_HANDLE_VALUE and handle:
            with suppress(OSError):
                _kernel32.CloseHandle(handle)
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


def validate_windows_relative_path(
    root: Path | str,
    rel_path: str,
    *,
    reject_hardlinks: bool = True,
) -> Path:
    """Validate and resolve `rel_path` strictly beneath `root`, rejecting Windows path hazards.

    Rejects:
    - Empty or NUL-containing paths
    - UNC (`\\\\server\\share`) and Win32 device namespace (`\\\\?\\`, `\\\\.\\`) paths
    - Drive-relative paths (`C:foo`) and absolute paths escaping `root`
    - NTFS Alternate Data Streams (`:`)
    - Reserved DOS device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`-`COM9`, `LPT1`-`LPT9`)
    - Trailing spaces or periods in path components
    - Traversal (`..`)
    - Symlinks, junctions, and any other reparse points along the chain
    - Unexpected multi-link files (`st_nlink > 1`) when `reject_hardlinks=True`
    """
    if not isinstance(rel_path, str) or not rel_path or "\0" in rel_path:
        raise ValueError("Invalid path.")
    if rel_path.startswith(("\\\\", "//")):
        raise ValueError("UNC and Windows device namespace paths are rejected.")

    root_path = Path(root)
    if is_reparse_point(root_path):
        raise ValueError("Root directory cannot be a reparse point.")
    resolved_root = root_path.resolve()

    # Check for drive-relative or ADS syntax before splitting.
    norm = rel_path.replace("\\", "/")
    if len(norm) >= 2 and norm[1] == ":":
        if len(norm) == 2 or norm[2] != "/":
            raise ValueError("Drive-relative paths are rejected.")
        # Absolute drive path: only allowed if strictly inside resolved_root.
        root_norm = str(resolved_root).replace("\\", "/").rstrip("/")
        if norm.casefold() == root_norm.casefold():
            return resolved_root
        if not norm.casefold().startswith(root_norm.casefold() + "/"):
            raise ValueError("Path escapes authorized root.")
        norm = norm[len(root_norm) + 1 :]
    elif norm.startswith("/"):
        raise ValueError("Root-relative paths are rejected.")

    if ":" in norm:
        raise ValueError("Alternate Data Streams (':') are rejected.")

    parts = [p for p in norm.split("/") if p != ""]
    cur = resolved_root
    for part in parts:
        if part in (".", ".."):
            raise ValueError("Path traversal components are rejected.")
        if part.endswith((" ", ".")):
            raise ValueError("Trailing spaces or periods in path components are rejected.")
        stem = part.split(".", 1)[0].upper()
        if stem in _RESERVED_DOS_NAMES:
            raise ValueError(f"Reserved Windows device name rejected: {part!r}")
        cur = cur / part
        if is_reparse_point(cur):
            raise ValueError("Symlinks, junctions, and reparse points are rejected.")

    resolved = cur.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError("Resolved path escapes authorized root.") from exc

    if reject_hardlinks and cur.exists():
        try:
            st = os.lstat(cur)
        except OSError as exc:
            raise ValueError("Cannot inspect target file.") from exc
        if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
            raise ValueError("Multi-link (hardlink) files are rejected.")

    return cur
