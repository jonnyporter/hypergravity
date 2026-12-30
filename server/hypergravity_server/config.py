"""Configuration loading, persistence, network detection, and macOS memory telemetry."""

from __future__ import annotations

import asyncio
import base64
import ctypes
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import platform

DEFAULT_CONFIG_DIR = Path.home() / ".hypergravity"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8765
DEFAULT_LM_STUDIO_URL = "http://127.0.0.1:1234"
DEFAULT_MODEL = "muse-glimmer-1.5-30b-mlx"
DEFAULT_WORKSPACE = "~/Developer"
DEFAULT_WORMHOLE_URL = "https://oovra-relay.pages.dev"
DEFAULT_FALLBACK_ORDER: tuple[str, ...] = ("codex", "antigravity", "local")
DEFAULT_GUARD_SETTINGS: dict[str, int | float] = {
    "same_error_limit": 4,
    "emptied_min_lines": 200,
    "emptied_min_bytes": 8192,
    "min_free_disk_gb": 2.0,
}
_GUARD_BOUNDS: dict[str, tuple[type[int | float], int | float, int | float]] = {
    "same_error_limit": (int, 2, 20),
    "emptied_min_lines": (int, 20, 5000),
    "emptied_min_bytes": (int, 512, 1048576),
    "min_free_disk_gb": (float, 0.5, 50.0),
}


def default_worker_settings() -> dict[str, Any]:
    return {
        "hand_over_auto": False,
        "suggest_local_when_low": True,
        "fallback_order": list(DEFAULT_FALLBACK_ORDER),
        "guards": dict(DEFAULT_GUARD_SETTINGS),
    }


def normalize_worker_settings(raw: object) -> dict[str, Any]:
    """Merge saved worker settings over defaults, keeping only valid values."""
    settings = default_worker_settings()
    if not isinstance(raw, dict):
        return settings
    if isinstance(raw.get("hand_over_auto"), bool):
        settings["hand_over_auto"] = raw["hand_over_auto"]
    if isinstance(raw.get("suggest_local_when_low"), bool):
        settings["suggest_local_when_low"] = raw["suggest_local_when_low"]
    raw_order = raw.get("fallback_order")
    if isinstance(raw_order, list) and all(isinstance(item, str) for item in raw_order):
        settings["fallback_order"] = list(dict.fromkeys(raw_order))
    raw_guards = raw.get("guards")
    if isinstance(raw_guards, dict):
        guards = settings["guards"]
        for key, (kind, low, high) in _GUARD_BOUNDS.items():
            value = raw_guards.get(key)
            if isinstance(value, bool):
                continue
            if kind is int and isinstance(value, int) and low <= value <= high:
                guards[key] = value
            elif kind is float and isinstance(value, (int, float)) and low <= float(value) <= high:
                guards[key] = float(value)
    return settings
# The relay's first address. It leads to the same rooms, so phones paired with it keep working.
FORMER_RELAY_SHA256 = "5c0e2f3a80a0bc838cb200fd6b0ad7819184ea8f66398dfdaa9ec17310b919f2"

_WORMHOLE_ROOM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_WORMHOLE_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_WORMHOLE_DISABLE_VALUES = {"", "off", "false", "0", "none", "disabled"}

TAILSCALE_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")
GIB = 1024 ** 3

_CONFIG_WRITE_LOCK = threading.RLock()
_NET_CACHE_LOCK = threading.Lock()
_NET_CACHE_TTL_SECONDS = 15.0
_lan_ip_cache: tuple[float, str] | None = None
_tailscale_ip_cache: tuple[float, str | None] | None = None


class ConfigError(ValueError):
    """Raised when an existing Hypergravity configuration file is corrupt or unreadable."""


def resolve_default_workspace(configured: str | None = None) -> str:
    """Resolve an existing default workspace directory with graceful fallbacks."""
    candidates: list[Path] = []
    if configured and configured.strip():
        candidates.append(Path(configured).expanduser())
    candidates.extend(
        [
            Path(DEFAULT_WORKSPACE).expanduser(),
            Path.home(),
        ]
    )
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            if resolved.exists() and resolved.is_dir():
                return str(resolved)
        except OSError:
            continue
    return str(Path.home())


def clean_lm_studio_url(url: str) -> str:
    """The address without a slash or "/v1" at the end, which LM Studio shows with it."""
    return url.strip().rstrip("/").removesuffix("/v1").rstrip("/")


def is_local_lm_studio_url(url: str) -> bool:
    """Return True only when the configured LM Studio URL targets loopback."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    return host in {"127.0.0.1", "localhost", "::1"}


def get_cors_origins() -> list[str]:
    """Return explicit CORS origins from HYPERGRAVITY_CORS_ORIGINS (empty by default)."""
    raw = os.environ.get("HYPERGRAVITY_CORS_ORIGINS", "").strip()
    if not raw:
        return []
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def generate_wormhole_room_id() -> str:
    """Generate a URL-safe 24-character random Wormhole room ID (18 random bytes)."""
    return secrets.token_urlsafe(18)


def encode_key(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).rstrip(b"=").decode("ascii")


def decode_key(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_key() -> str:
    """32 random bytes, which also are a private key for X25519."""
    return encode_key(secrets.token_bytes(32))


def derive_key(source: bytes, purpose: str, salt: bytes | None = None) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=purpose.encode()).derive(source)


def is_wormhole_disabled_by_env() -> bool:
    """Return True when HYPERGRAVITY_DISABLE_WORMHOLE explicitly disables Wormhole."""
    return os.environ.get("HYPERGRAVITY_DISABLE_WORMHOLE", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def normalize_wormhole_url(raw: object) -> str | None:
    """Normalize a Wormhole relay origin to canonical https:// (or http:// on loopback only)."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ConfigError(f"Invalid relay address: {raw!r}.")
    stripped = raw.strip()
    if stripped.lower() in _WORMHOLE_DISABLE_VALUES:
        return None

    candidate = stripped if "://" in stripped else f"https://{stripped}"
    try:
        parsed = urlparse(candidate)
    except ValueError as exc:
        raise ConfigError(f"Invalid relay address: {raw!r}.") from exc

    if parsed.username is not None or parsed.password is not None:
        raise ConfigError(f"Relay address can’t include credentials: {raw!r}.")
    if parsed.path not in ("", "/"):
        raise ConfigError(f"Relay address can’t include a path: {raw!r}.")
    if parsed.query or parsed.fragment:
        raise ConfigError(f"Relay address can’t include a query or fragment: {raw!r}.")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ConfigError(f"Relay address needs a domain or IP: {raw!r}.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ConfigError(f"Invalid port in relay address: {raw!r}.") from exc

    scheme = parsed.scheme.lower()
    is_loopback = hostname in {"127.0.0.1", "localhost", "::1"}
    if scheme in ("https", "wss"):
        norm_scheme = "https"
    elif scheme in ("http", "ws"):
        if not is_loopback:
            raise ConfigError(
                f"Relay address must use https:// unless it’s on this computer: {raw!r}."
            )
        norm_scheme = "http"
    else:
        raise ConfigError(f"Unsupported relay address scheme: {scheme!r}.")

    host_part = f"[{hostname}]" if ":" in hostname else hostname
    default_port = 443 if norm_scheme == "https" else 80
    if port is not None and port != default_port:
        return f"{norm_scheme}://{host_part}:{port}"
    return f"{norm_scheme}://{host_part}"


def resolve_effective_wormhole_url(configured_url: str | None) -> str | None:
    """Resolve the runtime Wormhole URL considering disable/override environment variables."""
    if is_wormhole_disabled_by_env():
        return None
    if "HYPERGRAVITY_WORMHOLE_URL" in os.environ:
        return normalize_wormhole_url(os.environ.get("HYPERGRAVITY_WORMHOLE_URL"))
    return normalize_wormhole_url(configured_url)


def _is_key(value: object) -> bool:
    if not isinstance(value, str) or not _WORMHOLE_B64URL_RE.match(value):
        return False
    try:
        return len(decode_key(value)) == 32
    except ValueError:
        return False


def _is_device(row: object) -> bool:
    return (
        isinstance(row, dict)
        and _is_key(row.get("key"))
        and _is_key(row.get("secret"))
        and all(isinstance(row.get(name), str) for name in ("name", "paired_at", "last_seen"))
        and ("allow_terminal" not in row or isinstance(row["allow_terminal"], bool))
    )


def name_of_old_token(token: str) -> str:
    """Shows that somebody has the key from before version 3, without the key."""
    return hashlib.sha256(b"HG3 before" + token.encode()).hexdigest()


def _from_before_version_3(data: dict[str, object]) -> None:
    """One key was for everything then. It went through the home network in the clear, and the one
    for the relay lay in this file, where every program could read it. So nothing made from them
    can tell a phone from somebody else, and phones from then scan the code once more. What is
    kept here opens nothing. It only serves to tell them so (before.py)."""
    token, key, room, host_secret = (
        data.pop(name, None) for name in ("token", "wormhole_key_b64", "wormhole_room_id", "wormhole_host_secret")
    )
    if isinstance(token, str) and token:
        data["before"] = {"token": name_of_old_token(token), "key": key, "room": room, "host_secret": host_secret}


def _kept_from_before(kept: object) -> dict[str, str] | None:
    if not isinstance(kept, dict) or not isinstance(kept.get("token"), str):
        return None
    room = kept.get("room")
    has_room = isinstance(room, str) and _WORMHOLE_ROOM_ID_RE.match(room)
    if has_room and _is_key(kept.get("key")) and _is_key(kept.get("host_secret")):
        return kept
    return {"token": kept["token"]}  # Its phones had no way through the relay.


@dataclass
class ServerConfig:
    token: str = field(repr=False)  # For programs on this Mac. No phone has it.
    port: int = DEFAULT_PORT
    lm_studio_url: str = DEFAULT_LM_STUDIO_URL
    default_model: str = DEFAULT_MODEL
    default_workspace: str = field(default_factory=resolve_default_workspace)
    server_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    host: str = DEFAULT_HOST
    wormhole_url: str | None = DEFAULT_WORMHOLE_URL
    wormhole_room_id: str = field(default_factory=generate_wormhole_room_id)
    # These two open a place in the relay's room and nothing else. Phones get the first one.
    wormhole_client_proof: str = field(default_factory=new_key, repr=False)
    wormhole_host_secret: str = field(default_factory=new_key, repr=False)
    # Who this Mac is to its phones, and the phones (devices.py).
    mac_key: str = field(default_factory=new_key, repr=False)
    devices: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    # There may be a phone from before version 3, which has to scan the code once more. Until the
    # first phone is paired (before.py).
    before: dict[str, str] | None = field(default=None, repr=False)
    workers: dict[str, Any] = field(default_factory=default_worker_settings)
    # Whether finished work is held against the request: off, when it costs nothing, or always.
    check_finished_work: str = "free"

    def lan_url(self) -> str:
        ip = get_lan_ip()
        return f"http://{ip}:{self.port}"

    def tailscale_url(self) -> str | None:
        ip = get_tailscale_ip()
        return f"http://{ip}:{self.port}" if ip else None


def get_config_path() -> Path:
    env_path = os.environ.get("HYPERGRAVITY_CONFIG")
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_CONFIG_DIR / "config.json"


def is_config_file(file: int) -> bool:
    """Also when a link or another spelling names the same file."""
    try:
        return os.path.samestat(get_config_path().stat(), os.fstat(file))
    except FileNotFoundError:
        return False


def get_db_path() -> Path:
    env_path = os.environ.get("HYPERGRAVITY_DB")
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_CONFIG_DIR / "hypergravity.db"


def homes_without_project(database: Path | None = None) -> tuple[Path, Path]:
    """Where work without a project gets its folders: in the home folder, for which macOS asks nobody for permission.
    The second place is for a person who has a project called Hypergravity in the first.

    A helper with a database elsewhere, as in tests and trials, stays beside it and out of the home of the person."""
    beside = Path(os.path.realpath((database or get_db_path()).parent))
    above = Path(os.path.realpath(Path.home())) if beside == Path(os.path.realpath(DEFAULT_CONFIG_DIR)) else beside
    return above / "Hypergravity", above / "Hypergravity Files"


def without_git_above() -> dict[str, str]:
    """For Git: a repository further up, such as one with the settings of the home folder, is not the project of such work."""
    homes = [os.environ.get("GIT_CEILING_DIRECTORIES", ""), *map(str, homes_without_project())]
    return {"GIT_CEILING_DIRECTORIES": os.pathsep.join(filter(None, homes))}


def get_peers_path(config_path: Path | None = None) -> Path:
    base = config_path if config_path is not None else get_config_path()
    return base.parent / "peers.json"


def _ensure_config_parent_dir(parent: Path) -> None:
    """Create parent directory if missing; only apply private ACL/chmod if newly created or app-owned."""
    parent_existed = parent.exists()
    is_default_app_dir = False
    if platform.IS_WINDOWS:
        if not parent_existed:
            platform.create_private_dir(parent)
            return
        try:
            is_default_app_dir = parent.resolve() == DEFAULT_CONFIG_DIR.resolve()
        except OSError:
            is_default_app_dir = False
        if is_default_app_dir:
            try:
                platform.apply_private_acl(parent, directory=True)
            except OSError:
                pass
        return
    parent.mkdir(parents=True, exist_ok=True)
    try:
        is_default_app_dir = parent.resolve() == DEFAULT_CONFIG_DIR.resolve()
    except OSError:
        is_default_app_dir = False
    if not parent_existed or is_default_app_dir:
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass


def _should_use_windows_dpapi_config() -> bool:
    return platform.IS_WINDOWS and os.environ.get("HYPERGRAVITY_CONFIG_PLAINTEXT", "").strip() != "1"


def _read_config_dict(path: Path) -> dict[str, object]:
    """Read and parse `config.json`, transparently decrypting Windows DPAPI envelopes.

    Fails closed (`ConfigError`) on corrupt JSON, tampered DPAPI ciphertext, or wrong entropy.
    """
    try:
        raw_bytes = platform.read_shared_bytes(path) if platform.IS_WINDOWS else path.read_bytes()
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        raise ConfigError(
            f"Couldn’t read settings at {path}: {exc}. "
            "Fix or delete the file to start fresh. Existing pairing keys weren’t replaced."
        ) from exc
    if not isinstance(parsed, dict):
        raise ConfigError(f"Invalid settings file at {path}: expected a JSON object.")
    if parsed.get("format") == platform.CONFIG_DPAPI_FORMAT:
        if not platform.IS_WINDOWS:
            raise ConfigError(f"Settings file at {path} is encrypted with Windows DPAPI.")
        try:
            unwrapped = platform.unwrap_config_dict(parsed)
        except platform.SecretProtectionError as exc:
            raise ConfigError(
                f"Couldn’t unlock protected settings at {path}: {exc}. "
                "Existing pairing keys weren’t replaced."
            ) from exc
        return unwrapped
    return parsed


def read_saved_config(path: Path) -> dict[str, object]:
    """What the settings file says, for `hyg`. On Windows the file is locked for everybody but this person."""
    if platform.IS_WINDOWS:
        path.stat()  # A file that is not there is no broken one.
        return _read_config_dict(path)
    return json.loads(path.read_text(encoding="utf-8"))


def _serialize_config_dict(data: dict[str, Any]) -> str:
    if _should_use_windows_dpapi_config():
        try:
            return platform.wrap_config_dict(data)
        except platform.SecretProtectionError as exc:
            raise ConfigError(f"Couldn’t protect settings with Windows DPAPI: {exc}") from exc
    return json.dumps(data, indent=2) + "\n"


def load_or_create_config(config_path: Path | None = None) -> ServerConfig:
    path = config_path or get_config_path()
    _ensure_config_parent_dir(path.parent)

    data: dict[str, object] = {}
    dirty = False
    if path.exists():
        data = _read_config_dict(path)
        if "mac_key" not in data:
            dirty = True
            _from_before_version_3(data)
    else:
        dirty = True

    token_val = data.get("token")
    if not isinstance(token_val, str) or len(token_val) < 16 or not token_val.isascii():
        if path.exists() and "token" in data:
            raise ConfigError(
                f"Invalid pairing key in {path}: expected at least 16 ASCII characters."
            )
        token = secrets.token_urlsafe(32)
        dirty = True
    else:
        token = token_val

    server_id_val = data.get("server_id")
    if not isinstance(server_id_val, str) or not server_id_val.strip():
        server_id = str(uuid.uuid4())
        dirty = True
    else:
        server_id = server_id_val.strip()

    raw_host = os.environ.get("HYPERGRAVITY_HOST") or data.get("host") or DEFAULT_HOST
    host = str(raw_host).strip() or DEFAULT_HOST

    raw_port = os.environ.get("HYPERGRAVITY_PORT")
    if raw_port is not None and raw_port.strip():
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise ConfigError(f"Invalid HYPERGRAVITY_PORT value: {raw_port!r}.") from exc
    else:
        try:
            port = int(data.get("port", DEFAULT_PORT))  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"Invalid port in settings file at {path}.") from exc
    if not (1 <= port <= 65535):
        raise ConfigError(f"Port must be between 1 and 65535, got {port}.")

    lm_studio_url = clean_lm_studio_url(
        str(
            os.environ.get(
                "HYPERGRAVITY_LM_STUDIO_URL",
                data.get("lm_studio_url", DEFAULT_LM_STUDIO_URL),
            )
        )
    )
    default_model = str(data.get("default_model") or DEFAULT_MODEL)
    configured_workspace = data.get("default_workspace")
    default_workspace = resolve_default_workspace(
        str(configured_workspace) if isinstance(configured_workspace, str) else None
    )

    if "wormhole_url" in data:
        disk_wormhole_url = normalize_wormhole_url(data.get("wormhole_url"))
        if disk_wormhole_url and hashlib.sha256(disk_wormhole_url.encode()).hexdigest() == FORMER_RELAY_SHA256:
            disk_wormhole_url = DEFAULT_WORMHOLE_URL
            dirty = True
    else:
        disk_wormhole_url = DEFAULT_WORMHOLE_URL
        dirty = True

    wormhole_url = resolve_effective_wormhole_url(disk_wormhole_url)

    room_id_val = data.get("wormhole_room_id") or None
    if room_id_val is not None and not (
        isinstance(room_id_val, str) and _WORMHOLE_ROOM_ID_RE.match(room_id_val)
    ):
        raise ConfigError(
            f"Invalid relay room ID in {path}: expected 16 to 64 URL-safe characters."
        )
    keys = {name: data.get(name) or None for name in ("wormhole_client_proof", "wormhole_host_secret", "mac_key")}
    for name, value in keys.items():
        if value is not None and not _is_key(value):
            raise ConfigError(f"Invalid {name} in {path}: expected a 32-byte base64url key.")
    mac_key = str(keys["mac_key"] or new_key())
    dirty = dirty or keys["mac_key"] is None

    if room_id_val and keys["wormhole_client_proof"] and keys["wormhole_host_secret"]:
        wormhole_room_id = str(room_id_val)
        wormhole_client_proof = str(keys["wormhole_client_proof"])
        wormhole_host_secret = str(keys["wormhole_host_secret"])
    else:
        # The relay ties a room to both proofs, so they are only ever new together.
        wormhole_room_id = generate_wormhole_room_id()
        wormhole_client_proof, wormhole_host_secret = new_key(), new_key()
        dirty = True

    raw_devices = data.get("devices", {})
    if not isinstance(raw_devices, dict) or not all(_is_device(row) for row in raw_devices.values()):
        raise ConfigError(f"Invalid list of phones in {path}.")
    # Default missing allow_terminal in memory without rewriting clean config files.
    devices = {
        name: row if "allow_terminal" in row else {**row, "allow_terminal": False}
        for name, row in raw_devices.items()
    }
    before = _kept_from_before(data.get("before"))
    workers = normalize_worker_settings(data.get("workers"))
    check_finished_work = str(data.get("check_finished_work") or "free")
    if check_finished_work not in ("off", "free", "always"):
        check_finished_work = "free"
    cfg = ServerConfig(
        token=token,
        server_id=server_id,
        host=host,
        port=port,
        lm_studio_url=lm_studio_url,
        default_model=default_model,
        default_workspace=default_workspace,
        wormhole_url=wormhole_url,
        wormhole_room_id=wormhole_room_id,
        wormhole_client_proof=wormhole_client_proof,
        wormhole_host_secret=wormhole_host_secret,
        mac_key=mac_key,
        devices=devices,
        before=before,
        workers=workers,
        check_finished_work=check_finished_work,
    )

    if dirty or not path.exists():
        # Persist stable disk values (never bake transient env overrides into disk).
        persisted = ServerConfig(
            token=token,
            server_id=server_id,
            host=str(data.get("host") or DEFAULT_HOST),
            port=int(data.get("port", DEFAULT_PORT))  # type: ignore[arg-type]
            if path.exists() and "port" in data
            else port,
            lm_studio_url=clean_lm_studio_url(
                str(data.get("lm_studio_url") or DEFAULT_LM_STUDIO_URL)
            )
            if path.exists() and "lm_studio_url" in data
            else lm_studio_url,
            default_model=default_model,
            default_workspace=default_workspace,
            wormhole_url=disk_wormhole_url,
            wormhole_room_id=wormhole_room_id,
            wormhole_client_proof=wormhole_client_proof,
            wormhole_host_secret=wormhole_host_secret,
            mac_key=mac_key,
            devices=devices,
            before=before,
            workers=workers,
            check_finished_work=check_finished_work,
        )
        save_config(persisted, path)
    else:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    return cfg


def save_config(cfg: ServerConfig, config_path: Path | None = None) -> None:
    path = config_path or get_config_path()
    _write_private_file(path, _serialize_config_dict(asdict(cfg)))


def _write_private_file(path: Path, payload: str) -> None:
    """Replace the file in one step, readable by its owner only."""
    _ensure_config_parent_dir(path.parent)

    with _CONFIG_WRITE_LOCK:
        if platform.IS_WINDOWS:
            platform.atomic_write_private(path, payload.encode("utf-8"))
            return
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=str(path.parent),
        )
        tmp_path = Path(tmp_name)
        try:
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise


def write_private_file(path: Path, payload: str) -> None:
    """Replace the file atomically, readable by its owner only."""
    _write_private_file(path, payload)


def update_saved_config(
    changes: dict[str, object], config_path: Path | None = None
) -> None:
    """Change single values in the settings file and leave everything else as it is."""
    path = config_path or get_config_path()
    with _CONFIG_WRITE_LOCK:
        data = dict(_read_config_dict(path))
        data.update(changes)
        _write_private_file(path, _serialize_config_dict(data))


def rotate_pairing_secrets(cfg: ServerConfig, config_path: Path | None = None) -> None:
    """Start over with the phones. Every phone paired before has to pair again.

    The identity of the Mac (`server_id`) stays, so the phone still knows which Mac it is.
    Saved first: if writing fails, everything stays as it was.
    """
    fresh: dict[str, Any] = {
        "token": secrets.token_urlsafe(32),
        "wormhole_room_id": generate_wormhole_room_id(),
        "wormhole_client_proof": new_key(),
        "wormhole_host_secret": new_key(),
        "mac_key": new_key(),
        "devices": {},
        "before": None,
    }
    update_saved_config(fresh, config_path)
    for name, value in fresh.items():
        setattr(cfg, name, value)


def get_hostname() -> str:
    name = socket.gethostname().strip()
    if name.endswith(".local"):
        name = name[: -len(".local")]
    return name or "Computer"


def _run_short_cmd(args: list[str], timeout: float = 1.5) -> str | None:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode == 0:
            out = proc.stdout.strip()
            return out if out else None
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _is_valid_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
        return True
    except ValueError:
        return False


def clear_network_cache() -> None:
    global _lan_ip_cache, _tailscale_ip_cache
    with _NET_CACHE_LOCK:
        _lan_ip_cache = None
        _tailscale_ip_cache = None


def _discover_lan_ip() -> str:
    if platform.IS_WINDOWS:
        win_ip = platform.discover_lan_ip()
        if win_ip and _is_valid_ipv4(win_ip) and not win_ip.startswith("127."):
            return win_ip
    elif sys.platform == "darwin" and shutil.which("ipconfig"):
        for iface in ("en0", "en1"):
            out = _run_short_cmd(["ipconfig", "getifaddr", iface])
            if out and _is_valid_ipv4(out) and not out.startswith("127."):
                return out

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and _is_valid_ipv4(ip) and not ip.startswith("127."):
                return ip
    except OSError:
        pass

    return "127.0.0.1"


def get_lan_ip(*, use_cache: bool = True) -> str:
    global _lan_ip_cache
    now = time.monotonic()
    if use_cache:
        with _NET_CACHE_LOCK:
            if _lan_ip_cache is not None and (now - _lan_ip_cache[0]) < _NET_CACHE_TTL_SECONDS:
                return _lan_ip_cache[1]
    ip = _discover_lan_ip()
    with _NET_CACHE_LOCK:
        _lan_ip_cache = (time.monotonic(), ip)
    return ip


def _discover_tailscale_ip() -> str | None:
    """The address Tailscale gave this computer, read from network interfaces.

    Tailscale's own program is never started for this. On a Mac it is the app itself, so every question opened the app.
    """
    if platform.IS_WINDOWS:
        win_ts = platform.discover_tailscale_ip()
        if win_ts:
            return win_ts
    if shutil.which("ifconfig"):
        out = _run_short_cmd(["ifconfig"], timeout=2.0)
        if out:
            in_tunnel = False
            for line in out.splitlines():
                if not line.startswith((" ", "\t")):
                    in_tunnel = line.startswith(("utun", "tailscale"))
                    continue
                if in_tunnel:
                    match = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)\b", line)
                    if match:
                        candidate = match.group(1)
                        try:
                            addr = ipaddress.IPv4Address(candidate)
                            if addr in TAILSCALE_CGNAT:
                                return candidate
                        except ValueError:
                            continue

    if sys.platform.startswith("linux") and shutil.which("ip"):
        out = _run_short_cmd(["ip", "-4", "-o", "addr", "show"], timeout=2.0)
        if out:
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[1].startswith(("tailscale", "utun")):
                    candidate = parts[3].split("/", 1)[0]
                    try:
                        if ipaddress.IPv4Address(candidate) in TAILSCALE_CGNAT:
                            return candidate
                    except ValueError:
                        continue

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidate = str(info[4][0])
            try:
                if ipaddress.IPv4Address(candidate) in TAILSCALE_CGNAT:
                    return candidate
            except ValueError:
                continue
    except OSError:
        pass

    return None


def get_tailscale_ip(*, use_cache: bool = True) -> str | None:
    global _tailscale_ip_cache
    now = time.monotonic()
    if use_cache:
        with _NET_CACHE_LOCK:
            if (
                _tailscale_ip_cache is not None
                and (now - _tailscale_ip_cache[0]) < _NET_CACHE_TTL_SECONDS
            ):
                return _tailscale_ip_cache[1]
    ip = _discover_tailscale_ip()
    with _NET_CACHE_LOCK:
        _tailscale_ip_cache = (time.monotonic(), ip)
    return ip


async def async_get_network_urls(
    port: int, *, timeout: float = 3.0
) -> tuple[str, str | None]:
    """Resolve LAN and Tailscale URLs off the event loop with a short TTL cache."""
    try:
        lan_ip, ts_ip = await asyncio.wait_for(
            asyncio.gather(
                asyncio.to_thread(get_lan_ip),
                asyncio.to_thread(get_tailscale_ip),
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        lan_ip = "127.0.0.1"
        ts_ip = None
    lan_url = f"http://{lan_ip}:{port}"
    ts_url = f"http://{ts_ip}:{port}" if ts_ip else None
    return lan_url, ts_url


def parse_vm_stat(output: str) -> tuple[int, dict[str, int]]:
    """Parse macOS `vm_stat` output into (page_size_bytes, page_counts)."""
    page_size = 16384
    counts: dict[str, int] = {}

    for line in output.splitlines():
        if "page size of" in line:
            m = re.search(r"page size of\s+(\d+)\s+bytes", line)
            if m:
                page_size = int(m.group(1))
            continue
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        val_str = raw_val.strip().rstrip(".")
        if val_str.isdigit():
            counts[key.strip().strip('"').lower()] = int(val_str)

    return page_size, counts


def parse_swapusage(output: str) -> float:
    """Parse `sysctl vm.swapusage` output and return used swap in GiB."""
    match = re.search(
        r"used\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGTP]?)", output, re.IGNORECASE
    )
    if not match:
        return 0.0
    value = float(match.group(1))
    unit = match.group(2).upper()
    if unit == "K":
        return value / (1024.0 ** 2)
    if unit == "M":
        return value / 1024.0
    if unit == "G":
        return value
    if unit == "T":
        return value * 1024.0
    return value / float(GIB)


def _windows_memory_status() -> tuple[int, int] | None:
    if os.name != "nt":
        return None
    try:
        class _MemoryStatusEx(ctypes.Structure):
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

        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
            return int(status.ullTotalPhys), int(status.ullAvailPhys)
    except (AttributeError, OSError):
        return None
    return None


def _linux_meminfo_bytes() -> tuple[int, int, int] | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        values: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            parts = rest.split()
            if parts and parts[0].isdigit():
                values[key] = int(parts[0]) * 1024
        total = values.get("MemTotal", 0)
        avail = values.get("MemAvailable", values.get("MemFree", 0))
        swap_total = values.get("SwapTotal", 0)
        swap_free = values.get("SwapFree", 0)
        if total > 0:
            return total, avail, max(0, swap_total - swap_free)
    except OSError:
        return None
    return None


_TOTAL_MEMORY_CACHE: int | None = None


def get_total_memory_bytes() -> int:
    """Return total physical memory in bytes across macOS, Linux, and Windows (cached).

    On Windows this fails closed when `GlobalMemoryStatusEx` fails, rather than assuming a size.
    """
    global _TOTAL_MEMORY_CACHE
    if _TOTAL_MEMORY_CACHE is not None:
        return _TOTAL_MEMORY_CACHE
    total: int | None = None
    if sys.platform == "darwin" and shutil.which("sysctl"):
        out = _run_short_cmd(["sysctl", "-n", "hw.memsize"])
        if out and out.isdigit():
            total = int(out)
    if total is None and platform.IS_WINDOWS:
        total = platform.get_total_memory_bytes()
        if total is None or total <= 0:
            raise RuntimeError("Windows memory telemetry unavailable.")
    if total is None and (linux_mem := _linux_meminfo_bytes()):
        if linux_mem[0] > 0:
            total = linux_mem[0]
    if total is None:
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and page_size > 0:
                total = int(pages * page_size)
        except (AttributeError, OSError, ValueError):
            pass
    if total is not None and total > 0:
        _TOTAL_MEMORY_CACHE = total
        return total
    return 36 * GIB


def is_memory_short(pressure_level: str | None) -> bool:
    """What macOS says itself: 1 is normal, 2 is a warning, 4 is critical."""
    return pressure_level in {"2", "4"}


def get_memory_telemetry() -> dict[str, float]:
    """Return memory usage telemetry in GiB across macOS, Linux, and Windows.

    On Windows this fails closed on an OS error (it never makes up a size).
    """
    if platform.IS_WINDOWS:
        win_mem = platform.get_memory_telemetry()
        if win_mem is None:
            raise RuntimeError("Windows memory telemetry unavailable.")
        return win_mem

    total_bytes = get_total_memory_bytes()
    total_gb = total_bytes / float(GIB)
    used_gb = 0.0
    swap_used_gb = 0.0

    if sys.platform == "darwin" and shutil.which("vm_stat"):
        vm_out = _run_short_cmd(["vm_stat"])
        if vm_out:
            page_size, counts = parse_vm_stat(vm_out)
            wired = counts.get("pages wired down", 0)
            compressed = counts.get("pages occupied by compressor", 0)
            if "anonymous pages" in counts:
                anonymous = counts.get("anonymous pages", 0)
                purgeable = counts.get("pages purgeable", 0)
                app_pages = max(0, anonymous - purgeable)
                used_pages = app_pages + wired + compressed
            else:
                active = counts.get("pages active", 0)
                used_pages = active + wired + compressed
            used_gb = (used_pages * page_size) / float(GIB)
    elif win_mem := _windows_memory_status():
        used_gb = max(0, win_mem[0] - win_mem[1]) / float(GIB)
    elif linux_mem := _linux_meminfo_bytes():
        used_gb = max(0, linux_mem[0] - linux_mem[1]) / float(GIB)
        from .on_linux import is_memory_short as is_short_on_linux

        # As on the Mac, swap only counts while memory is short.
        short = is_short_on_linux()
        if short or short is None and linux_mem[1] < linux_mem[0] / 10:
            swap_used_gb = linux_mem[2] / float(GIB)

    used_gb = min(total_gb, max(0.0, used_gb))
    available_gb = max(0.0, total_gb - used_gb)

    if sys.platform == "darwin" and shutil.which("sysctl"):
        level = _run_short_cmd(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"])
        if is_memory_short(level):
            swap_out = _run_short_cmd(["sysctl", "-n", "vm.swapusage"])
            swap_used_gb = max(0.0, parse_swapusage(swap_out or ""))

    return {
        "memory_total_gb": round(total_gb, 2),
        "memory_used_gb": round(used_gb, 2),
        "memory_available_gb": round(available_gb, 2),
        "swap_used_gb": round(swap_used_gb, 2),
    }
