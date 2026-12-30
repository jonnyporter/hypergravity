"""Cross-platform OS primitives for Hypergravity server.

Dispatches to `windows.py` on Windows (`sys.platform == "win32"`) and `posix.py`
on macOS/Linux so macOS behavior remains 100% unchanged while Windows gets native
Win32 implementations (LockFileEx, DPAPI, owner-only DACLs, Job Objects,
GlobalMemoryStatusEx, PowerCreateRequest/SetThreadExecutionState, Win32 clipboard,
IP Helper API adapter discovery, and mandatory GetExtendedTcpTable caller verification).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

if IS_WINDOWS:
    from .windows import (
        CONFIG_DPAPI_FORMAT,
        CONFIG_DPAPI_VERSION,
        CRYPTPROTECT_UI_FORBIDDEN,
        DPAPI_MAGIC,
        O_BINARY,
        O_CLOEXEC,
        O_DIRECTORY,
        O_NOFOLLOW,
        O_NOFOLLOW_ANY,
        O_NONBLOCK,
        SIGHUP,
        SIGKILL,
        DirHandle,
        DpapiError,
        DpapiSecretStore,
        JobManagedProcess,
        KeepAwakeGuard,
        ProcessIdentity,
        SecretProtectionError,
        WindowsCallers,
        WindowsJobObject,
        allow_many_open_files,
        apply_private_acl,
        atomic_write_private,
        chmod_private,
        copy_to_clipboard,
        create_private_dir,
        current_uid,
        current_user_id_str,
        current_username,
        discover_lan_ip,
        discover_tailscale_ip,
        disk_free_gb,
        dpapi_protect,
        dpapi_unprotect,
        fchmod,
        fsync_barrier,
        get_idle_seconds,
        get_memory_telemetry,
        get_power_status,
        get_total_memory_bytes,
        is_memory_pressure_high,
        is_owned_by_current_user,
        is_private_to_current_user,
        is_process_alive,
        is_process_group_alive,
        is_reparse_point,
        kill_process_tree,
        lock_file,
        machine_arch,
        new_session_kwargs,
        open_dir,
        owner_of_loopback_connection,
        pread,
        prevent_sleep,
        process_start_time,
        protect,
        pwrite,
        read_from_clipboard,
        read_shared_bytes,
        set_own_process_group,
        signal_process_group,
        snapshot_processes,
        spawn_in_job,
        tcp_connection_owners,
        unlock_file,
        unprotect,
        unwrap_config_dict,
        user_home_dir,
        validate_windows_relative_path,
        verify_private_acl,
        wrap_config_dict,
    )
else:
    from .posix import (
        CONFIG_DPAPI_FORMAT,
        CONFIG_DPAPI_VERSION,
        CRYPTPROTECT_UI_FORBIDDEN,
        DPAPI_MAGIC,
        O_BINARY,
        O_CLOEXEC,
        O_DIRECTORY,
        O_NOFOLLOW,
        O_NOFOLLOW_ANY,
        O_NONBLOCK,
        SIGHUP,
        SIGKILL,
        DirHandle,
        DpapiError,
        DpapiSecretStore,
        JobManagedProcess,
        KeepAwakeGuard,
        ProcessIdentity,
        SecretProtectionError,
        WindowsCallers,
        WindowsJobObject,
        allow_many_open_files,
        apply_private_acl,
        atomic_write_private,
        chmod_private,
        copy_to_clipboard,
        create_private_dir,
        current_uid,
        current_user_id_str,
        current_username,
        discover_lan_ip,
        discover_tailscale_ip,
        disk_free_gb,
        dpapi_protect,
        dpapi_unprotect,
        fchmod,
        fsync_barrier,
        get_idle_seconds,
        get_memory_telemetry,
        get_power_status,
        get_total_memory_bytes,
        is_memory_pressure_high,
        is_owned_by_current_user,
        is_private_to_current_user,
        is_process_alive,
        is_process_group_alive,
        is_reparse_point,
        kill_process_tree,
        lock_file,
        machine_arch,
        new_session_kwargs,
        open_dir,
        owner_of_loopback_connection,
        pread,
        prevent_sleep,
        process_start_time,
        protect,
        pwrite,
        read_from_clipboard,
        read_shared_bytes,
        set_own_process_group,
        signal_process_group,
        snapshot_processes,
        spawn_in_job,
        tcp_connection_owners,
        unlock_file,
        unprotect,
        unwrap_config_dict,
        user_home_dir,
        validate_windows_relative_path,
        verify_private_acl,
        wrap_config_dict,
    )


from . import at  # noqa: E402


def dir_open(folder: int | DirHandle, name: str, flags: int, mode: int = 0o600) -> int:
    """Open `name` inside a directory fd (POSIX) or `DirHandle` (Windows)."""
    if isinstance(folder, int):
        return at.open(name, flags, mode, dir_fd=folder)
    return folder.open(name, flags, mode)


def dir_stat(folder: int | DirHandle, name: str, *, follow_symlinks: bool = False) -> os.stat_result:
    if isinstance(folder, int):
        return at.stat(name, dir_fd=folder, follow_symlinks=follow_symlinks)
    return folder.stat(name, follow_symlinks=follow_symlinks)


def dir_unlink(folder: int | DirHandle, name: str) -> None:
    if isinstance(folder, int):
        at.unlink(name, dir_fd=folder)
    else:
        folder.unlink(name)


def dir_replace(
    src_folder: int | DirHandle,
    src_name: str,
    dst_folder: int | DirHandle,
    dst_name: str,
) -> None:
    if isinstance(src_folder, int) and isinstance(dst_folder, int):
        at.replace(src_name, dst_name, src_dir_fd=src_folder, dst_dir_fd=dst_folder)
    elif isinstance(src_folder, DirHandle) and isinstance(dst_folder, DirHandle):
        src_folder.replace(src_name, dst_name, dst_folder)
    else:
        raise TypeError("Mixed directory handle types in dir_replace")


def dir_mkdir(folder: int | DirHandle, name: str, mode: int = 0o777) -> None:
    if isinstance(folder, int):
        at.mkdir(name, mode, dir_fd=folder)
    else:
        os.mkdir(folder._child(name), mode=mode)


def dir_listdir(folder: int | DirHandle) -> list[str]:
    if isinstance(folder, int):
        return at.listdir(folder)
    return folder.listdir()


def dir_access(folder: int | DirHandle, name: str, mode: int) -> bool:
    if isinstance(folder, int):
        if IS_WINDOWS:
            return os.access(at.path_of(folder) if name == "." else os.path.join(at.path_of(folder), name), mode)
        return os.access(name, mode, dir_fd=folder, follow_symlinks=False)
    target = folder.path if name == "." else folder._child(name)
    return os.access(target, mode)


_DATALESS = 0x4000_0000  # SF_DATALESS of macOS
_RECALLED = 0x1000 | 0x4_0000 | 0x40_0000  # Offline, and the two marks of Windows for what comes on being opened or read


def is_elsewhere(about: os.stat_result) -> bool:
    """Whether a file is only in the cloud (iCloud, OneDrive). Reading it would load it down."""
    return bool(getattr(about, "st_flags", 0) & _DATALESS or getattr(about, "st_file_attributes", 0) & _RECALLED)


__all__ = [
    "CONFIG_DPAPI_FORMAT",
    "CONFIG_DPAPI_VERSION",
    "CRYPTPROTECT_UI_FORBIDDEN",
    "DPAPI_MAGIC",
    "IS_MACOS",
    "IS_WINDOWS",
    "O_BINARY",
    "O_CLOEXEC",
    "O_DIRECTORY",
    "O_NOFOLLOW",
    "O_NOFOLLOW_ANY",
    "O_NONBLOCK",
    "SIGHUP",
    "SIGKILL",
    "DirHandle",
    "DpapiError",
    "DpapiSecretStore",
    "JobManagedProcess",
    "KeepAwakeGuard",
    "ProcessIdentity",
    "SecretProtectionError",
    "WindowsCallers",
    "WindowsJobObject",
    "allow_many_open_files",
    "apply_private_acl",
    "atomic_write_private",
    "chmod_private",
    "copy_to_clipboard",
    "create_private_dir",
    "current_uid",
    "current_user_id_str",
    "current_username",
    "dir_access",
    "dir_listdir",
    "dir_mkdir",
    "dir_open",
    "dir_replace",
    "dir_stat",
    "dir_unlink",
    "discover_lan_ip",
    "discover_tailscale_ip",
    "disk_free_gb",
    "dpapi_protect",
    "dpapi_unprotect",
    "fchmod",
    "fsync_barrier",
    "get_idle_seconds",
    "get_memory_telemetry",
    "get_power_status",
    "get_total_memory_bytes",
    "is_memory_pressure_high",
    "is_owned_by_current_user",
    "is_private_to_current_user",
    "is_process_alive",
    "is_process_group_alive",
    "is_reparse_point",
    "kill_process_tree",
    "lock_file",
    "machine_arch",
    "new_session_kwargs",
    "open_dir",
    "owner_of_loopback_connection",
    "pread",
    "prevent_sleep",
    "process_start_time",
    "is_elsewhere",
    "protect",
    "pwrite",
    "read_from_clipboard",
    "read_shared_bytes",
    "set_own_process_group",
    "signal_process_group",
    "snapshot_processes",
    "spawn_in_job",
    "tcp_connection_owners",
    "unlock_file",
    "unprotect",
    "unwrap_config_dict",
    "user_home_dir",
    "validate_windows_relative_path",
    "verify_private_acl",
    "wrap_config_dict",
]
