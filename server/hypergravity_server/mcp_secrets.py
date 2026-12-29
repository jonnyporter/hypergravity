"""Encrypted store for web and MCP secrets, paired with a helper-wide scrubber that feeds `Nets`.

Uses `files.keeping.key_of_this_mac` so Keychain isolation under `HYPERGRAVITY_DB`,
`HYPERGRAVITY_CONFIG`, and `HYPERGRAVITY_KEEP_KEY` stays identical. Secrets are never pruned by age.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import re
import secrets
import stat
import sys
import threading
import traceback

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import get_config_path, get_db_path
from .files import env, keeping
from .files.hiding import _HAS_A_PASSWORD, Values
from .files.net import _out_of, set_global_values

WEB_SCOPE = "web"

_VERSION = b"\x01"
_KEY_BYTES = 32
_NONCE_BYTES = 12
_TAG_BYTES = 16
# Flushes written bytes to disk before rename completes on macOS.
_BARRIER = 85
_FILE_ID = re.compile(r"[0-9a-f]{64}", re.ASCII)
_LOCK_FILE = ".lock"
_MAX_SCOPE_LEN = 256
_MAX_SERVER_ID_LEN = 200
_SHORTEST = 6
_SHORTEST_LINE = 16
_AUTH_SCHEMES = ("bearer ", "basic ", "token ")
_SKIP_LITERALS = frozenset({"bearer", "digest", "negotiate"})
_OAUTH_SECRET_FIELDS = ("access_token", "refresh_token", "client_secret", "id_token")
_MAC_KEY = keeping.key_of_this_mac
_KEYCHAIN_WRITE_ERROR = (
    "Can’t save secrets because macOS Keychain isn’t available. "
    "Unlock the Keychain on this Mac and try again."
)
_KEYCHAIN_READ_ERROR = "Can’t read saved secrets because macOS Keychain isn’t available."
_DECRYPT_ERROR = "Saved secret couldn’t be decrypted."


class SecretStoreError(RuntimeError):
    """Raised when encrypted secret storage cannot read or write a secret."""


def default_secrets_dir() -> Path:
    if os.environ.get("HYPERGRAVITY_CONFIG"):
        return get_config_path().parent / "tools-secrets"
    return get_db_path().parent / "tools-secrets"


def origin_of(url: str | None) -> tuple[str, str, int] | None:
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urlparse(url.strip())
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return None
    if scheme not in ("http", "https") or not host:
        return None
    return scheme, host, port if port is not None else (443 if scheme == "https" else 80)


def same_origin(before: str | None, after: str | None) -> bool:
    return origin_of(before) == origin_of(after)


def secret_names(data: Mapping[str, Any] | None) -> list[str]:
    if not data:
        return []
    names: set[str] = set()
    if isinstance(headers := data.get("headers"), Mapping):
        names.update(str(name) for name in headers)
    if isinstance(env_map := data.get("env"), Mapping):
        names.update(str(name) for name in env_map)
    if isinstance(oauth := data.get("oauth"), Mapping) and oauth:
        names.add("oauth")
    return sorted(names)


def _variants(value: str) -> Iterator[str]:
    pieces = [line for line in value.split("\n") if len(line) >= _SHORTEST_LINE and not line.startswith("-----")]
    if "\n" not in value or len(value) >= _SHORTEST:
        pieces.append(value)
    lower = value.lower()
    for scheme in _AUTH_SCHEMES:
        if lower.startswith(scheme):
            token = value[len(scheme) :].strip()
            if len(token) >= _SHORTEST and token.lower() not in _SKIP_LITERALS:
                pieces.append(token)
            break
    for found in _HAS_A_PASSWORD.finditer(value):
        match = found[1] or found[2]
        for part in (match, unquote(match)):
            if len(part) >= _SHORTEST and part.lower() not in _SKIP_LITERALS:
                pieces.append(part)
    seen: set[str] = set()
    for piece in pieces:
        if not piece or len(piece) < _SHORTEST or piece.lower() in _SKIP_LITERALS:
            continue
        candidates = [piece, quote(piece, safe="")]
        if "%" in piece:
            decoded = unquote(piece)
            if len(decoded) >= _SHORTEST and decoded.lower() not in _SKIP_LITERALS:
                candidates.append(decoded)
        for in_ascii in (True, False):
            once = json.dumps(piece, ensure_ascii=in_ascii)
            candidates.extend((once[1:-1], json.dumps(once, ensure_ascii=in_ascii)[3:-3]))
        for candidate in candidates:
            if candidate not in seen:
                seen.add(candidate)
                yield candidate


class SecretValues(Values):
    """Thread-safe `Values` scrubber that keeps old secrets known and swaps maps atomically."""

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._version = 0

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def snapshot_with_version(self) -> tuple[int, dict[str, str]]:
        with self._lock:
            return self._version, self._names

    def learn(self, path: str, text: str) -> None:
        with self._lock:
            probe = Values()
            probe._names = dict(self._names)
            probe.learn(path, text)
            if len(probe._names) > len(self._names):
                self._names = probe._names
                self._longest_first = probe._longest_first
                self._version += 1

    def learn_secret(self, name: str, value: str, *, check_harmless: bool = True) -> None:
        """Registers an explicit secret value even when its name does not match `.env` heuristics."""
        if not isinstance(value, str) or len(value) < _SHORTEST:
            return
        if value.lower() in _SKIP_LITERALS or (check_harmless and env.is_harmless(name, value)):
            return
        with self._lock:
            updated: dict[str, str] | None = None
            for piece in _variants(value):
                if piece not in self._names:
                    if updated is None:
                        updated = dict(self._names)
                    updated[piece] = name
            if updated is not None:
                self._names = updated
                self._longest_first = sorted(updated, key=len, reverse=True)
                self._version += 1

    def learn_mapping(self, scope: str, data: Mapping[str, Any]) -> None:
        if isinstance(web_key := data.get("key"), str):
            self.learn_secret(f"{scope}:key", web_key, check_harmless=False)
        if isinstance(headers := data.get("headers"), Mapping):
            for name, value in headers.items():
                if isinstance(name, str) and isinstance(value, str):
                    self.learn_secret(name, value, check_harmless=False)
        if isinstance(env_map := data.get("env"), Mapping):
            for name, value in env_map.items():
                if isinstance(name, str) and isinstance(value, str):
                    self.learn_secret(name, value, check_harmless=True)
        if isinstance(oauth := data.get("oauth"), Mapping):
            for field in _OAUTH_SECRET_FIELDS:
                if isinstance(token := oauth.get(field), str):
                    self.learn_secret(f"{scope}:{field}", token, check_harmless=False)

    def out_of(self, text: str, *, only_whole: bool = False) -> str:
        with self._lock:
            return super().out_of(text, only_whole=only_whole)

    def begins_at(self, text: str) -> tuple[int, str]:
        with self._lock:
            return super().begins_at(text)

    def scrub(self, thing: Any, key: str = "") -> Any:
        return _out_of(self, thing, key)


_GLOBAL_SCRUBBER = SecretValues()
set_global_values(_GLOBAL_SCRUBBER)


def get_scrubber() -> SecretValues:
    return _GLOBAL_SCRUBBER


def _scrub_args(scrubber: SecretValues, value: Any) -> Any:
    if isinstance(value, str):
        return scrubber.out_of(value)
    if isinstance(value, tuple):
        return tuple(_scrub_args(scrubber, item) for item in value)
    if isinstance(value, list):
        return [_scrub_args(scrubber, item) for item in value]
    if isinstance(value, dict):
        return {key: _scrub_args(scrubber, item) for key, item in value.items()}
    return value


class RedactingFilter(logging.Filter):
    """Replaces known secrets in log records before handlers emit them."""

    def __init__(self, scrubber: SecretValues | None = None) -> None:
        super().__init__()
        self._scrubber = scrubber

    def filter(self, record: logging.LogRecord) -> bool:
        scrubber = self._scrubber if self._scrubber is not None else get_scrubber()
        try:
            message = record.getMessage()
        except Exception:
            # Formatting failed, so scrub raw msg and args rather than letting handler error dumps leak them.
            if isinstance(record.msg, str):
                record.msg = scrubber.out_of(record.msg)
            if record.args:
                record.args = _scrub_args(scrubber, record.args)
        else:
            clean = scrubber.out_of(message)
            if clean != message:
                record.msg = clean
                record.args = None
        if record.exc_text:
            record.exc_text = scrubber.out_of(record.exc_text)
        elif record.exc_info:
            formatted = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
            scrubbed = scrubber.out_of(formatted)
            if scrubbed != formatted:
                record.exc_text = scrubbed
                record.exc_info = None
        return True


def _file_id(scope: str) -> str:
    if not isinstance(scope, str) or not (1 <= len(scope) <= _MAX_SCOPE_LEN) or "\0" in scope:
        raise ValueError("Invalid secret scope.")
    return hashlib.sha256(f"mcp-secrets-v1:{scope}".encode("utf-8")).hexdigest()


def _server_scope(server_id: str) -> str:
    if (
        not isinstance(server_id, str)
        or not (1 <= len(server_id) <= _MAX_SERVER_ID_LEN)
        or "\0" in server_id
        or "/" in server_id
        or "\\" in server_id
        or server_id in (".", "..")
    ):
        raise ValueError("Invalid server ID.")
    return f"server:{server_id}"


def _aad(file_id: str) -> bytes:
    return _VERSION + file_id.encode("ascii")


def _encode(scope: str, data: Mapping[str, Any]) -> bytes:
    return json.dumps({"scope": scope, "data": dict(data)}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _fill(fd: int, data: bytes) -> None:
    left = memoryview(data)
    while left:
        written = os.write(fd, left)
        if written <= 0:
            raise OSError(errno.EIO, "Short write")
        left = left[written:]
    if fcntl is not None and sys.platform == "darwin":
        try:
            fcntl.fcntl(fd, _BARRIER)
        except OSError as exc:
            if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
                raise
            os.fsync(fd)
    else:
        os.fsync(fd)


_USE_DIR_FD = os.name != "nt" and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


def _is_regular_path(path: Path) -> bool:
    try:
        info = os.stat(path, follow_symlinks=False)
        return stat.S_ISREG(info.st_mode)
    except OSError:
        return False


def _read_all(fd: int) -> bytes:
    pieces: list[bytes] = []
    while piece := os.read(fd, 1 << 20):
        pieces.append(piece)
    return b"".join(pieces)


class McpSecrets:
    """AES-GCM store for web keys, server headers, env vars, and OAuth tokens without age pruning."""

    def __init__(
        self,
        folder: Path | str | None = None,
        *,
        key: Callable[..., bytes | None] = keeping.key_of_this_mac,
        scrubber: SecretValues | None = None,
    ) -> None:
        self._folder = Path(folder) if folder is not None else default_secrets_dir()
        self._key = key
        self._scrubber = scrubber if scrubber is not None else get_scrubber()
        self._lock = threading.RLock()

    @property
    def folder(self) -> Path:
        return self._folder

    @property
    def scrubber(self) -> SecretValues:
        return self._scrubber

    def has(self, scope: str) -> bool:
        file_id = _file_id(scope)
        if not _USE_DIR_FD:
            if not self._folder.is_dir() or self._folder.is_symlink():
                return False
            return _is_regular_path(self._folder / file_id)
        try:
            place = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return False
        try:
            info = os.stat(file_id, dir_fd=place, follow_symlinks=False)
            return stat.S_ISREG(info.st_mode)
        except OSError:
            return False
        finally:
            os.close(place)

    def get(self, scope: str) -> dict[str, Any] | None:
        file_id = _file_id(scope)
        with self._lock:
            return self._get_locked(scope, file_id)

    def _get_locked(self, scope: str, file_id: str) -> dict[str, Any] | None:
        raw = self._read_file(file_id)
        if raw is None:
            return None
        key = self._read_key()
        if key is None:
            raise SecretStoreError(_KEYCHAIN_READ_ERROR)
        stored_scope, data = self._decrypt(file_id, raw, key)
        if stored_scope != scope:
            raise SecretStoreError(_DECRYPT_ERROR)
        self._scrubber.learn_mapping(scope, data)
        return data

    def put(self, scope: str, data: Mapping[str, Any]) -> None:
        file_id = _file_id(scope)
        if not isinstance(data, Mapping):
            raise TypeError("Secret data must be a mapping.")
        payload = _encode(scope, data)
        with self._lock:
            key = self._write_key()
            with self._file_lock(create=True):
                self._put_locked(scope, file_id, data, payload, key)

    def _put_locked(self, scope: str, file_id: str, data: Mapping[str, Any], payload: bytes, key: bytes) -> None:
        nonce = os.urandom(_NONCE_BYTES)
        blob = _VERSION + nonce + AESGCM(key).encrypt(nonce, payload, _aad(file_id))
        self._write_file(file_id, blob)
        # Teach the scrubber only after the encrypted write succeeds.
        self._scrubber.learn_mapping(scope, data)

    def update(
        self,
        scope: str,
        mutate: Callable[[dict[str, Any]], Mapping[str, Any] | None],
        *,
        create: bool = True,
    ) -> dict[str, Any] | None:
        file_id = _file_id(scope)
        with self._lock:
            if create:
                # Check key availability before creating the secrets folder.
                self._write_key()
            with self._file_lock(create=create):
                current = self._get_locked(scope, file_id) or {}
                next_data = mutate(dict(current))
                if not next_data:
                    self._delete_locked(file_id)
                    return None
                payload = _encode(scope, next_data)
                key = self._write_key()
                self._put_locked(scope, file_id, next_data, payload, key)
                return dict(next_data)

    def delete(self, scope: str) -> bool:
        file_id = _file_id(scope)
        with self._lock, self._file_lock(create=False):
            return self._delete_locked(file_id)

    def _delete_locked(self, file_id: str) -> bool:
        if not _USE_DIR_FD:
            if not self._folder.exists():
                return False
            if self._folder.is_symlink() or not self._folder.is_dir():
                raise SecretStoreError("Couldn’t open the secrets folder.")
            try:
                os.unlink(self._folder / file_id)
                return True
            except FileNotFoundError:
                return False
            except OSError as exc:
                raise SecretStoreError("Couldn’t delete the saved secret.") from exc
        try:
            place = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise SecretStoreError("Couldn’t open the secrets folder.") from exc
        try:
            os.unlink(file_id, dir_fd=place)
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise SecretStoreError("Couldn’t delete the saved secret.") from exc
        finally:
            os.close(place)

    def clear_on_origin_change(self, scope: str, before_url: str | None, after_url: str | None) -> bool:
        if origin_of(before_url) is None or same_origin(before_url, after_url):
            return False
        return self.delete(scope)

    def load_scrubber(self) -> int:
        """Decrypts existing secret files into the scrubber, skipping unreadable files without deleting them."""
        with self._lock:
            if not _USE_DIR_FD:
                if not self._folder.is_dir() or self._folder.is_symlink():
                    return 0
                try:
                    ids = [name for name in os.listdir(self._folder) if _FILE_ID.fullmatch(name)]
                except OSError:
                    return 0
                if not ids:
                    return 0
                key = self._read_key()
                if key is None:
                    return 0
                loaded = 0
                for file_id in ids:
                    try:
                        raw = self._read_file(file_id)
                        if raw is None:
                            continue
                        scope, data = self._decrypt(file_id, raw, key)
                        if _file_id(scope) != file_id:
                            continue
                        self._scrubber.learn_mapping(scope, data)
                        loaded += 1
                    except (SecretStoreError, ValueError, OSError):
                        continue
                return loaded
            try:
                place = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            except OSError:
                return 0
            try:
                ids = [name for name in os.listdir(place) if _FILE_ID.fullmatch(name)]
                if not ids:
                    return 0
                key = self._read_key()
                if key is None:
                    return 0
                loaded = 0
                for file_id in ids:
                    try:
                        raw = self._read_fd(place, file_id)
                        if raw is None:
                            continue
                        scope, data = self._decrypt(file_id, raw, key)
                        if _file_id(scope) != file_id:
                            continue
                        self._scrubber.learn_mapping(scope, data)
                        loaded += 1
                    except (SecretStoreError, ValueError, OSError):
                        continue
                return loaded
            finally:
                os.close(place)

    def set_web_key(self, value: str) -> None:
        if not isinstance(value, str) or not value:
            raise ValueError("API key can’t be empty.")
        self.put(WEB_SCOPE, {"key": value})

    def get_web_key(self) -> str | None:
        data = self.get(WEB_SCOPE)
        key = data.get("key") if data else None
        return key if isinstance(key, str) else None

    def has_web_key(self) -> bool:
        return self.has(WEB_SCOPE)

    def clear_web_key(self) -> bool:
        return self.delete(WEB_SCOPE)

    def set_server_header(self, server_id: str, header_name: str, value: str) -> list[str]:
        clean_name = header_name.strip() if isinstance(header_name, str) else ""
        if not clean_name or not isinstance(value, str) or not value:
            raise ValueError("Header name and value can’t be empty.")

        def _apply(current: dict[str, Any]) -> dict[str, Any]:
            headers = {
                name: existing
                for name, existing in (current.get("headers") or {}).items()
                if name.lower() != clean_name.lower()
            }
            headers[clean_name] = value
            current["headers"] = headers
            return current

        return secret_names(self.update(_server_scope(server_id), _apply))

    def set_server_env(self, server_id: str, env_values: Mapping[str, str]) -> list[str]:
        if not isinstance(env_values, Mapping):
            raise TypeError("Environment values must be a mapping.")
        cleaned: dict[str, str] = {}
        for name, value in env_values.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(value, str):
                raise ValueError("Environment names and values must be text.")
            cleaned[name.strip()] = value
        if not cleaned:
            return secret_names(self.get(_server_scope(server_id)))

        def _apply(current: dict[str, Any]) -> dict[str, Any]:
            existing = dict(current.get("env") or {})
            existing.update(cleaned)
            current["env"] = existing
            return current

        return secret_names(self.update(_server_scope(server_id), _apply))

    def set_server_oauth(self, server_id: str, tokens: Mapping[str, Any]) -> list[str]:
        if not isinstance(tokens, Mapping):
            raise TypeError("OAuth tokens must be a mapping.")

        def _apply(current: dict[str, Any]) -> dict[str, Any]:
            if tokens:
                current["oauth"] = dict(tokens)
            else:
                current.pop("oauth", None)
            return current

        return secret_names(self.update(_server_scope(server_id), _apply, create=bool(tokens)))

    def get_server_secrets(self, server_id: str) -> dict[str, Any] | None:
        return self.get(_server_scope(server_id))

    def get_server_oauth(self, server_id: str) -> dict[str, Any] | None:
        data = self.get(_server_scope(server_id))
        oauth = data.get("oauth") if data else None
        return dict(oauth) if isinstance(oauth, Mapping) else None

    def has_server_secret(self, server_id: str) -> bool:
        return self.has(_server_scope(server_id))

    def delete_server_secrets(self, server_id: str) -> bool:
        return self.delete(_server_scope(server_id))

    @contextmanager
    def _file_lock(self, *, create: bool) -> Iterator[None]:
        # Keep the lock file in place so flock serializes instances and processes on the same inode.
        if create:
            self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not _USE_DIR_FD:
            if not self._folder.exists():
                yield
                return
            if self._folder.is_symlink() or not self._folder.is_dir():
                raise SecretStoreError("Couldn’t open the secrets folder.")
            yield
            return
        try:
            place = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            yield
            return
        except OSError as exc:
            raise SecretStoreError("Couldn’t open the secrets folder.") from exc
        fd = -1
        try:
            if create:
                os.fchmod(place, 0o700)
            try:
                fd = os.open(_LOCK_FILE, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=place)
            except OSError as exc:
                if not create and exc.errno in (errno.EACCES, errno.EROFS):
                    yield
                    return
                raise SecretStoreError("Couldn’t open the secrets folder.") from exc
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o600:
                os.fchmod(fd, 0o600)
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            if fd >= 0:
                os.close(fd)
            os.close(place)

    def _read_key(self) -> bytes | None:
        # Reading never creates a Keychain key; a missing key cannot decrypt an existing file.
        key = _MAC_KEY(create=False) if self._key is _MAC_KEY else self._key()
        if key is None:
            return None
        if len(key) != _KEY_BYTES:
            raise SecretStoreError("Can’t read saved secrets because the encryption key isn’t valid.")
        return key

    def _write_key(self) -> bytes:
        key = self._key()
        if key is None:
            raise SecretStoreError(_KEYCHAIN_WRITE_ERROR)
        if len(key) != _KEY_BYTES:
            raise SecretStoreError("Can’t save secrets because the encryption key isn’t valid.")
        return key

    def _decrypt(self, file_id: str, raw: bytes, key: bytes) -> tuple[str, dict[str, Any]]:
        if len(raw) < len(_VERSION) + _NONCE_BYTES + _TAG_BYTES or not raw.startswith(_VERSION):
            raise SecretStoreError(_DECRYPT_ERROR)
        nonce_end = len(_VERSION) + _NONCE_BYTES
        nonce, ciphertext = raw[len(_VERSION) : nonce_end], raw[nonce_end:]
        try:
            plain = AESGCM(key).decrypt(nonce, ciphertext, _aad(file_id))
            envelope = json.loads(plain.decode("utf-8"))
        except (InvalidTag, UnicodeDecodeError, ValueError, TypeError) as exc:
            raise SecretStoreError(_DECRYPT_ERROR) from exc
        if (
            not isinstance(envelope, dict)
            or not isinstance(envelope.get("scope"), str)
            or not isinstance(envelope.get("data"), dict)
        ):
            raise SecretStoreError(_DECRYPT_ERROR)
        return envelope["scope"], envelope["data"]

    def _write_file(self, file_id: str, data: bytes) -> None:
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not _USE_DIR_FD:
            if self._folder.is_symlink() or not self._folder.is_dir():
                raise SecretStoreError("Couldn’t open the secrets folder.")
            aside = self._folder / f".tmp-{secrets.token_hex(8)}"
            fd = os.open(aside, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
            try:
                try:
                    _fill(fd, data)
                finally:
                    os.close(fd)
                os.replace(aside, self._folder / file_id)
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
            fd = os.open(aside, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=place)
            try:
                try:
                    os.fchmod(fd, 0o600)
                    _fill(fd, data)
                finally:
                    os.close(fd)
                os.replace(aside, file_id, src_dir_fd=place, dst_dir_fd=place)
            except BaseException:
                try:
                    os.unlink(aside, dir_fd=place)
                except OSError:
                    pass
                raise
        finally:
            os.close(place)

    def _read_file(self, file_id: str) -> bytes | None:
        if not _USE_DIR_FD:
            if not self._folder.exists():
                return None
            if self._folder.is_symlink() or not self._folder.is_dir():
                raise SecretStoreError("Couldn’t open the secrets folder.")
            target = self._folder / file_id
            if not target.exists():
                return None
            if target.is_symlink() or not _is_regular_path(target):
                raise SecretStoreError("Couldn’t read the saved secret.")
            try:
                return target.read_bytes()
            except FileNotFoundError:
                return None
            except OSError as exc:
                raise SecretStoreError("Couldn’t read the saved secret.") from exc
        try:
            place = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise SecretStoreError("Couldn’t open the secrets folder.") from exc
        try:
            return self._read_fd(place, file_id)
        finally:
            os.close(place)

    def _read_fd(self, place: int, file_id: str) -> bytes | None:
        try:
            fd = os.open(file_id, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=place)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise SecretStoreError("Couldn’t read the saved secret.") from exc
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise SecretStoreError("Couldn’t read the saved secret.")
            return _read_all(fd)
        finally:
            os.close(fd)
