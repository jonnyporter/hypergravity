"""Encrypted store for files with keys from before a run, with the key in the Keychain of this Mac."""

from __future__ import annotations

import base64
import errno
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION = b"\x01"
_KEY_BYTES = 32
_NONCE_BYTES = 12
_TAG_BYTES = 16
_KEPT_FOR = 30 * 24 * 60 * 60
_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)
# Hands everything written so far to the disk before anything that comes after it.
_BARRIER = 85

_SECURITY = "/usr/bin/security"
_SERVICE = "Hypergravity"
_ACCOUNT = "kept-files"
_NOT_FOUND = 44
_SECURITY_TIMEOUT = 10.0
_KEYCHAIN_LOCK = threading.Lock()
_USE_DIR_FD = os.name != "nt" and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
_O_BINARY = getattr(os, "O_BINARY", 0)


def key_of_this_mac(*, create: bool = True) -> bytes | None:
    """The key that encrypts kept files. From the environment when given, none when a helper runs in a folder of its
    own without one, and otherwise from the Keychain."""
    if given := os.environ.get("HYPERGRAVITY_KEEP_KEY"):
        return _parse_key(given)
    if os.environ.get("HYPERGRAVITY_DB") or os.environ.get("HYPERGRAVITY_CONFIG"):
        return None
    with _KEYCHAIN_LOCK:
        code, found = _find_in_keychain()
        if found is not None or code != _NOT_FOUND or not create:
            return found
        # Interactive mode reads the key from standard input so it never appears in process arguments.
        fresh = secrets.token_bytes(_KEY_BYTES)
        command = f"add-generic-password -s {_SERVICE} -a {_ACCOUNT} -w {fresh.hex()}\n"
        try:
            subprocess.run(
                [_SECURITY, "-i"],
                input=command,
                capture_output=True,
                text=True,
                timeout=_SECURITY_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        # Read back so a racing process or a silent Keychain failure never leaves an unstored key in use.
        return _find_in_keychain()[1]


_MAC_KEY = key_of_this_mac


class Keeping:
    """Keeps encrypted snapshots of files with keys on disk, each under a random id."""

    def __init__(self, folder: Path | str, key: Callable[[], bytes | None] = key_of_this_mac) -> None:
        self._folder = Path(folder)
        self._key = key

    def keep(self, files: Mapping[str, bytes]) -> str | None:
        """Encrypts all paths and bytes under a fresh nonce and writes the file aside before renaming it in."""
        key = self._key()
        if key is None:
            return None
        if len(key) != _KEY_BYTES:
            raise ValueError("Key must be 32 bytes")
        id = secrets.token_hex(16)
        nonce = os.urandom(_NONCE_BYTES)
        blob = _VERSION + nonce + AESGCM(key).encrypt(nonce, _pack(files), _aad(id))
        self._write(id, blob)
        return id

    def kept(self, id: str | None) -> dict[str, bytes]:
        """Reads and decrypts what was kept under `id`. Raises `KeyError` for anything unreadable and never
        deletes."""
        if not isinstance(id, str) or _ID.fullmatch(id) is None:
            raise KeyError
        raw = self._read(id)
        if len(raw) < len(_VERSION) + _NONCE_BYTES + _TAG_BYTES or not raw.startswith(_VERSION):
            raise KeyError
        # Reading never creates a Keychain key; a missing key cannot decrypt an existing file.
        key = _MAC_KEY(create=False) if self._key is _MAC_KEY else self._key()
        if key is None or len(key) != _KEY_BYTES:
            raise KeyError
        nonce_end = len(_VERSION) + _NONCE_BYTES
        nonce, ciphertext = raw[len(_VERSION) : nonce_end], raw[nonce_end:]
        try:
            plain = AESGCM(key).decrypt(nonce, ciphertext, _aad(id))
            return _unpack(plain)
        except (InvalidTag, UnicodeDecodeError, ValueError, TypeError):
            raise KeyError from None

    def prune(self, now: float | None = None) -> None:
        """Deletes kept files older than thirty days."""
        at = time.time() if now is None else now
        if not _USE_DIR_FD:
            if not self._folder.is_dir() or self._folder.is_symlink():
                return
            try:
                with os.scandir(self._folder) as entries:
                    for entry in entries:
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISREG(info.st_mode) and at - info.st_mtime > _KEPT_FOR:
                            try:
                                os.unlink(entry.path)
                            except OSError:
                                pass
            except OSError:
                return
            return
        try:
            place = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return
        try:
            for name in os.listdir(place):
                try:
                    info = os.stat(name, dir_fd=place, follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(info.st_mode) and at - info.st_mtime > _KEPT_FOR:
                    try:
                        os.unlink(name, dir_fd=place)
                    except OSError:
                        pass
        finally:
            os.close(place)

    def _write(self, id: str, data: bytes) -> None:
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not _USE_DIR_FD:
            if self._folder.is_symlink() or not self._folder.is_dir():
                raise OSError(errno.ENOTDIR, "Not a directory")
            aside = self._folder / f".tmp-{secrets.token_hex(8)}"
            file = os.open(aside, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
            try:
                try:
                    _fill(file, data)
                finally:
                    os.close(file)
                os.replace(aside, self._folder / id)
            except BaseException:
                try:
                    os.unlink(aside)
                except OSError:
                    pass
                raise
            return
        place = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchmod(place, 0o700)
            aside = f".tmp-{secrets.token_hex(8)}"
            file = os.open(aside, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=place)
            try:
                try:
                    os.fchmod(file, 0o600)
                    _fill(file, data)
                finally:
                    os.close(file)
                os.replace(aside, id, src_dir_fd=place, dst_dir_fd=place)
            except BaseException:
                try:
                    os.unlink(aside, dir_fd=place)
                except OSError:
                    pass
                raise
        finally:
            os.close(place)

    def _read(self, id: str) -> bytes:
        if not _USE_DIR_FD:
            target = self._folder / id
            try:
                if self._folder.is_symlink() or not self._folder.is_dir():
                    raise KeyError
                info = os.stat(target, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    raise KeyError
                return target.read_bytes()
            except OSError:
                raise KeyError from None
        try:
            place = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            raise KeyError from None
        try:
            try:
                file = os.open(id, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=place)
            except OSError:
                raise KeyError from None
            try:
                if not stat.S_ISREG(os.fstat(file).st_mode):
                    raise KeyError
                return _read_all(file)
            except OSError:
                raise KeyError from None
            finally:
                os.close(file)
        finally:
            os.close(place)


def _aad(id: str) -> bytes:
    return _VERSION + id.encode("ascii")


def _pack(files: Mapping[str, bytes]) -> bytes:
    if not all(isinstance(path, str) and isinstance(data, bytes) for path, data in files.items()):
        raise TypeError("Paths must be strings and contents must be bytes")
    encoded = {path: base64.b64encode(data).decode("ascii") for path, data in files.items()}
    return json.dumps(encoded, separators=(",", ":")).encode("utf-8")


def _unpack(raw: bytes) -> dict[str, bytes]:
    loaded = json.loads(raw.decode("utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError
    if not all(isinstance(path, str) and isinstance(value, str) for path, value in loaded.items()):
        raise ValueError
    return {path: base64.b64decode(value, validate=True) for path, value in loaded.items()}


def _fill(file: int, data: bytes) -> None:
    left = memoryview(data)
    while left:
        left = left[os.write(file, left) :]
    if fcntl is not None and sys.platform == "darwin":
        try:
            fcntl.fcntl(file, _BARRIER)
        except OSError as exc:
            if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
                raise
            os.fsync(file)
    else:
        os.fsync(file)


def _read_all(file: int) -> bytes:
    pieces: list[bytes] = []
    while piece := os.read(file, 1 << 20):
        pieces.append(piece)
    return b"".join(pieces)


def _parse_key(raw: str) -> bytes | None:
    text = raw.strip()
    if len(text) != _KEY_BYTES * 2:
        return None
    try:
        key = bytes.fromhex(text)
    except ValueError:
        return None
    return key if len(key) == _KEY_BYTES else None


def _find_in_keychain() -> tuple[int, bytes | None]:
    try:
        found = subprocess.run(
            [_SECURITY, "find-generic-password", "-s", _SERVICE, "-a", _ACCOUNT, "-w"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=_SECURITY_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return -1, None
    return found.returncode, _parse_key(found.stdout) if found.returncode == 0 else None
