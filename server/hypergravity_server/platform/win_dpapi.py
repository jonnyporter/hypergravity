"""Windows DPAPI secret protection via pure ctypes (`crypt32.dll`).

Encrypts secrets bound to the current Windows user with `CRYPTPROTECT_UI_FORBIDDEN`,
a `HGDP\\x01` format header, and canonical `(service, account)` additional entropy.
Never falls back silently on decryption failure or tamper.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import secrets
import threading
from contextlib import suppress
from ctypes import wintypes
from pathlib import Path
from typing import Any

CRYPTPROTECT_UI_FORBIDDEN = 0x00000001
MAGIC = b"HGDP\x01"
CONFIG_DPAPI_FORMAT = "hypergravity.windows.dpapi"
CONFIG_DPAPI_VERSION = 1
CONFIG_DPAPI_SERVICE = "net.oovra.hypergravity.config"
CONFIG_DPAPI_ACCOUNT = "settings-v1"

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.c_void_p),
    ]


_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p

_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(_DATA_BLOB),
    wintypes.LPCWSTR,
    ctypes.POINTER(_DATA_BLOB),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_DATA_BLOB),
]
_crypt32.CryptProtectData.restype = wintypes.BOOL

_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(_DATA_BLOB),
    ctypes.c_void_p,
    ctypes.POINTER(_DATA_BLOB),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_DATA_BLOB),
]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL


class SecretProtectionError(RuntimeError):
    """Raised when Windows DPAPI encryption or decryption fails. Never contains secret values."""


DpapiError = SecretProtectionError


def scope_entropy(service: str, account: str) -> bytes:
    """Canonical ASCII entropy binding ciphertext to `(service, account)`."""
    return json.dumps(
        ["Hypergravity", 1, service, account],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")


def dpapi_protect_raw(
    data: bytes,
    *,
    entropy: bytes | None = None,
    description: str | None = None,
) -> bytes:
    """Raw current-user `CryptProtectData` with `CRYPTPROTECT_UI_FORBIDDEN`."""
    in_buf = ctypes.create_string_buffer(data, len(data)) if data else ctypes.create_string_buffer(1)
    in_blob = _DATA_BLOB(len(data), ctypes.addressof(in_buf) if data else None)
    out_blob = _DATA_BLOB()

    ent_buf = None
    ent_ptr = None
    if entropy is not None:
        ent_buf = ctypes.create_string_buffer(entropy, len(entropy))
        ent_blob = _DATA_BLOB(len(entropy), ctypes.addressof(ent_buf))
        ent_ptr = ctypes.byref(ent_blob)

    ok = _crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        description,
        ent_ptr,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise SecretProtectionError(f"Windows could not protect the saved secret (error {err}).")
    try:
        if not out_blob.pbData or out_blob.cbData == 0:
            raise SecretProtectionError("Windows DPAPI returned an empty protected record.")
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            _kernel32.LocalFree(out_blob.pbData)


def dpapi_unprotect_raw(blob: bytes, *, entropy: bytes | None = None) -> bytes:
    """Raw current-user `CryptUnprotectData` with `CRYPTPROTECT_UI_FORBIDDEN`."""
    if not blob:
        raise SecretProtectionError("Empty DPAPI record.")
    in_buf = ctypes.create_string_buffer(blob, len(blob))
    in_blob = _DATA_BLOB(len(blob), ctypes.addressof(in_buf))
    out_blob = _DATA_BLOB()

    ent_buf = None
    ent_ptr = None
    if entropy is not None:
        ent_buf = ctypes.create_string_buffer(entropy, len(entropy))
        ent_blob = _DATA_BLOB(len(entropy), ctypes.addressof(ent_buf))
        ent_ptr = ctypes.byref(ent_blob)

    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ent_ptr,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise SecretProtectionError(f"Windows could not unlock the saved secret (error {err}).")
    try:
        if not out_blob.pbData or out_blob.cbData == 0:
            return b""
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            _kernel32.LocalFree(out_blob.pbData)


def protect(
    value: bytes,
    *,
    service: str,
    account: str,
) -> bytes:
    """Protect `value` with `HGDP\\x01` magic and `(service, account)` entropy."""
    return MAGIC + dpapi_protect_raw(value, entropy=scope_entropy(service, account))


def unprotect(
    blob: bytes,
    *,
    service: str,
    account: str,
) -> bytes:
    """Unprotect a `HGDP\\x01`-framed DPAPI record, failing closed on any mismatch."""
    if not isinstance(blob, (bytes, bytearray)) or not blob.startswith(MAGIC) or len(blob) <= len(MAGIC):
        raise SecretProtectionError("Invalid protected record.")
    return dpapi_unprotect_raw(bytes(blob[len(MAGIC) :]), entropy=scope_entropy(service, account))


def dpapi_protect(
    data: bytes,
    *,
    entropy: bytes | None = None,
    description: str | None = None,
) -> bytes:
    """Protect bytes with `HGDP\\x01` framing and optional custom entropy."""
    return MAGIC + dpapi_protect_raw(data, entropy=entropy, description=description)


def dpapi_unprotect(blob: bytes, *, entropy: bytes | None = None) -> bytes:
    """Unprotect `HGDP\\x01`-framed bytes with optional custom entropy."""
    if not isinstance(blob, (bytes, bytearray)) or not blob.startswith(MAGIC) or len(blob) <= len(MAGIC):
        raise SecretProtectionError("Invalid protected record.")
    return dpapi_unprotect_raw(bytes(blob[len(MAGIC) :]), entropy=entropy)


def wrap_config_dict(data: dict[str, Any]) -> str:
    """Serialize and DPAPI-protect a config dict, verifying round-trip decryption before return."""
    plaintext = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    blob = protect(plaintext, service=CONFIG_DPAPI_SERVICE, account=CONFIG_DPAPI_ACCOUNT)
    # Verify round-trip before callers replace the config file on disk.
    verified = unprotect(blob, service=CONFIG_DPAPI_SERVICE, account=CONFIG_DPAPI_ACCOUNT)
    if verified != plaintext:
        raise SecretProtectionError("DPAPI round-trip verification failed.")
    envelope = {
        "format": CONFIG_DPAPI_FORMAT,
        "version": CONFIG_DPAPI_VERSION,
        "protected": base64.b64encode(blob).decode("ascii"),
    }
    return json.dumps(envelope, indent=2) + "\n"


def unwrap_config_dict(parsed: dict[str, Any]) -> dict[str, Any]:
    """Decrypt a DPAPI config envelope. Raises `SecretProtectionError` on any tampering or mismatch."""
    if parsed.get("format") != CONFIG_DPAPI_FORMAT:
        raise SecretProtectionError("Unsupported protected config format.")
    if parsed.get("version") != CONFIG_DPAPI_VERSION:
        raise SecretProtectionError("Unsupported protected config version.")
    encoded = parsed.get("protected")
    if not isinstance(encoded, str) or not encoded:
        raise SecretProtectionError("Missing protected config payload.")
    try:
        blob = base64.b64decode(encoded.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        raise SecretProtectionError("Corrupt protected config encoding.") from None
    plaintext = unprotect(blob, service=CONFIG_DPAPI_SERVICE, account=CONFIG_DPAPI_ACCOUNT)
    try:
        unwrapped = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise SecretProtectionError("Protected config payload is not valid JSON.") from None
    if not isinstance(unwrapped, dict):
        raise SecretProtectionError("Protected config payload must be a JSON object.")
    return unwrapped


class DpapiSecretStore:
    """Per-user DPAPI-backed secret store keyed by `(service, account)` with owner-only ACLs."""

    def __init__(self, vault_dir: Path | str | None = None) -> None:
        self._explicit_dir = Path(vault_dir) if vault_dir is not None else None
        self._lock = threading.RLock()

    def _vault_dir(self) -> Path:
        if self._explicit_dir is not None:
            return self._explicit_dir
        cfg = os.environ.get("HYPERGRAVITY_CONFIG")
        if cfg:
            return Path(cfg).expanduser().parent / "dpapi-secrets"
        db = os.environ.get("HYPERGRAVITY_DB")
        if db:
            return Path(db).expanduser().parent / "dpapi-secrets"
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local) / "Hypergravity" / "dpapi-secrets"
        return Path.home() / ".hypergravity" / "dpapi-secrets"

    def _item_path(self, service: str, account: str) -> Path:
        digest = hashlib.sha256(f"{service}\0{account}".encode("utf-8")).hexdigest()
        return self._vault_dir() / f"{digest}.dpapi"

    def set(self, service: str, account: str, secret: str) -> None:
        from .win_acl import atomic_write_private, create_private_dir

        encoded = secret.encode("utf-8")
        protected = protect(encoded, service=service, account=account)
        with self._lock:
            target = self._item_path(service, account)
            create_private_dir(target.parent)
            atomic_write_private(target, protected)

    def get(self, service: str, account: str) -> str | None:
        from .win_acl import read_shared_bytes

        with self._lock:
            target = self._item_path(service, account)
            try:
                blob = read_shared_bytes(target)
            except FileNotFoundError:
                return None
            except OSError:
                raise SecretProtectionError("Couldn't read encrypted secret file.") from None
        raw = unprotect(blob, service=service, account=account)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise SecretProtectionError("Stored DPAPI secret isn't valid UTF-8.") from None

    def has(self, service: str, account: str) -> bool:
        with self._lock:
            return self._item_path(service, account).is_file()

    def delete(self, service: str, account: str) -> bool:
        with self._lock:
            target = self._item_path(service, account)
            try:
                target.unlink()
                return True
            except FileNotFoundError:
                return False
