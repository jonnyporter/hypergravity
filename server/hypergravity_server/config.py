"""Configuration loading, persistence, network detection, and macOS memory telemetry."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DEFAULT_CONFIG_DIR = Path.home() / ".hypergravity"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8765
DEFAULT_LM_STUDIO_URL = "http://127.0.0.1:1234"
DEFAULT_MODEL = "muse-glimmer-1.5-30b-mlx"
DEFAULT_WORKSPACE = "~/Developer"
DEFAULT_WORMHOLE_URL = "https://oovra-relay.pages.dev"
# The relay's first address. It leads to the same rooms, so phones paired with it keep working.
FORMER_WORMHOLE_URLS = frozenset({"https://hypergravity-wormhole.example.workers.dev"})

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


def generate_wormhole_key_b64() -> str:
    """Generate a 32-byte random Wormhole E2EE master key encoded as base64url without padding."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")


def generate_wormhole_host_secret() -> str:
    """Generate a 32-byte random Wormhole host-only secret encoded as base64url without padding."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")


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
        raise ConfigError(f"Invalid wormhole_url value: {raw!r}")
    stripped = raw.strip()
    if stripped.lower() in _WORMHOLE_DISABLE_VALUES:
        return None

    candidate = stripped if "://" in stripped else f"https://{stripped}"
    try:
        parsed = urlparse(candidate)
    except ValueError as exc:
        raise ConfigError(f"Invalid wormhole_url value: {raw!r}") from exc

    if parsed.username is not None or parsed.password is not None:
        raise ConfigError(f"wormhole_url must not contain userinfo: {raw!r}")
    if parsed.path not in ("", "/"):
        raise ConfigError(f"wormhole_url must be an origin without a path: {raw!r}")
    if parsed.query or parsed.fragment:
        raise ConfigError(f"wormhole_url must not contain query or fragment: {raw!r}")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ConfigError(f"wormhole_url is missing a hostname: {raw!r}")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ConfigError(f"Invalid port in wormhole_url: {raw!r}") from exc

    scheme = parsed.scheme.lower()
    is_loopback = hostname in {"127.0.0.1", "localhost", "::1"}
    if scheme in ("https", "wss"):
        norm_scheme = "https"
    elif scheme in ("http", "ws"):
        if not is_loopback:
            raise ConfigError(
                f"Cleartext Wormhole relay URL is only permitted on loopback: {raw!r}"
            )
        norm_scheme = "http"
    else:
        raise ConfigError(f"Unsupported wormhole_url scheme: {scheme!r}")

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


def _is_valid_wormhole_key_b64(value: object) -> bool:
    if not isinstance(value, str) or not _WORMHOLE_B64URL_RE.match(value):
        return False
    pad_len = (-len(value)) % 4
    try:
        decoded = base64.urlsafe_b64decode(value + ("=" * pad_len))
    except Exception:
        return False
    return len(decoded) == 32


@dataclass
class ServerConfig:
    token: str = field(repr=False)
    devices: dict[str, dict[str, str]] = field(default_factory=dict, repr=False, kw_only=True)
    port: int = DEFAULT_PORT
    lm_studio_url: str = DEFAULT_LM_STUDIO_URL
    default_model: str = DEFAULT_MODEL
    default_workspace: str = field(default_factory=resolve_default_workspace)
    server_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    host: str = DEFAULT_HOST
    wormhole_url: str | None = DEFAULT_WORMHOLE_URL
    wormhole_room_id: str = field(default_factory=generate_wormhole_room_id)
    wormhole_key_b64: str = field(default_factory=generate_wormhole_key_b64, repr=False)
    wormhole_host_secret: str = field(default_factory=generate_wormhole_host_secret, repr=False)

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


def get_db_path() -> Path:
    env_path = os.environ.get("HYPERGRAVITY_DB")
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_CONFIG_DIR / "hypergravity.db"


def _ensure_config_parent_dir(parent: Path) -> None:
    """Create parent directory if missing; only chmod if newly created or app-owned."""
    parent_existed = parent.exists()
    parent.mkdir(parents=True, exist_ok=True)
    is_default_app_dir = False
    try:
        is_default_app_dir = parent.resolve() == DEFAULT_CONFIG_DIR.resolve()
    except OSError:
        is_default_app_dir = False
    if not parent_existed or is_default_app_dir:
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass


# The bundled app supplies a Keychain key through the inherited pipe before startup.
_owner: AESGCM | None = None
_PRIVATE = ("token", "wormhole_key_b64", "wormhole_host_secret", "devices")


def set_owner_key(key: bytes) -> None:
    global _owner
    if len(key) != 32:
        raise ConfigError("Missing helper key.")
    _owner = AESGCM(key)


def _unlock(data: dict[str, object]) -> None:
    if "sealed" not in data:
        return
    if _owner is None:
        raise ConfigError("Open the Mac app to use these settings.")
    try:
        sealed = base64.b64decode(str(data.pop("sealed")), validate=True)
        payload = _owner.decrypt(sealed[:12], sealed[12:], str(data["server_id"]).encode())
        contents = json.loads(payload)
        if set(contents) != set(_PRIVATE):
            raise ValueError
        data.update(contents)
    except (KeyError, TypeError, ValueError, InvalidTag) as exc:
        raise ConfigError("Cannot open the saved helper keys.") from exc


def _save_values(path: Path, data: dict[str, object]) -> None:
    if _owner is not None:
        private = {name: data.pop(name) for name in _PRIVATE}
        nonce = secrets.token_bytes(12)
        payload = json.dumps(private).encode()
        box = _owner.encrypt(nonce, payload, str(data["server_id"]).encode())
        data["sealed"] = base64.b64encode(nonce + box).decode("ascii")
    _write_private_file(path, json.dumps(data, indent=2) + "\n")


def load_or_create_config(config_path: Path | None = None) -> ServerConfig:
    path = config_path or get_config_path()
    _ensure_config_parent_dir(path.parent)

    data: dict[str, object] = {}
    dirty = False
    if path.exists():
        try:
            raw_text = path.read_text(encoding="utf-8")
            parsed = json.loads(raw_text)
        except (json.JSONDecodeError, OSError) as exc:
            raise ConfigError(
                f"Corrupt or unreadable config file at {path}: {exc}. "
                "Fix or remove the file rather than letting credentials rotate silently."
            ) from exc
        if not isinstance(parsed, dict):
            raise ConfigError(
                f"Invalid config file at {path}: top-level JSON value must be an object."
            )
        data = parsed
        if _owner is not None and "sealed" not in data:
            # Retire the bearer that older phones could have sent over Wi-Fi.
            data["token"] = secrets.token_urlsafe(32)
            dirty = True
        _unlock(data)
    else:
        dirty = True

    token_val = data.get("token")
    if not isinstance(token_val, str) or len(token_val) < 16 or not token_val.isascii():
        if path.exists() and "token" in data:
            raise ConfigError(
                f"Invalid token in config file at {path}: expected an ASCII string of at least 16 chars."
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
            raise ConfigError(f"Invalid HYPERGRAVITY_PORT value: {raw_port!r}") from exc
    else:
        try:
            port = int(data.get("port", DEFAULT_PORT))  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"Invalid port in config file at {path}") from exc
    if not (1 <= port <= 65535):
        raise ConfigError(f"Port must be between 1 and 65535, got {port}")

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
        if disk_wormhole_url in FORMER_WORMHOLE_URLS:
            disk_wormhole_url = DEFAULT_WORMHOLE_URL
            dirty = True
    else:
        disk_wormhole_url = DEFAULT_WORMHOLE_URL
        dirty = True

    wormhole_url = resolve_effective_wormhole_url(disk_wormhole_url)

    room_id_val = data.get("wormhole_room_id")
    key_val = data.get("wormhole_key_b64")
    host_secret_val = data.get("wormhole_host_secret")

    room_present = room_id_val not in (None, "")
    key_present = key_val not in (None, "")
    host_secret_present = host_secret_val not in (None, "")

    if room_present and not (
        isinstance(room_id_val, str) and _WORMHOLE_ROOM_ID_RE.match(room_id_val)
    ):
        raise ConfigError(
            f"Invalid wormhole_room_id in config file at {path}: expected 16-64 URL-safe characters."
        )
    if key_present and not _is_valid_wormhole_key_b64(key_val):
        raise ConfigError(
            f"Invalid wormhole_key_b64 in config file at {path}: expected 32-byte base64url key."
        )
    if host_secret_present and not _is_valid_wormhole_key_b64(host_secret_val):
        raise ConfigError(
            f"Invalid wormhole_host_secret in config file at {path}: expected 32-byte base64url secret."
        )

    if room_present and key_present and host_secret_present:
        assert isinstance(room_id_val, str)
        assert isinstance(key_val, str)
        assert isinstance(host_secret_val, str)
        wormhole_room_id = room_id_val
        wormhole_key_b64 = key_val
        wormhole_host_secret = host_secret_val
    else:
        # Missing or partially populated Wormhole credentials: rotate all three atomically
        # so the host never binds an existing room ID to a mismatched key or host secret.
        wormhole_room_id = generate_wormhole_room_id()
        wormhole_key_b64 = generate_wormhole_key_b64()
        wormhole_host_secret = generate_wormhole_host_secret()
        dirty = True

    devices = data.get("devices", {})
    if not isinstance(devices, dict):
        raise ConfigError("Invalid device list.")
    cfg = ServerConfig(
        devices=devices,
        token=token,
        server_id=server_id,
        host=host,
        port=port,
        lm_studio_url=lm_studio_url,
        default_model=default_model,
        default_workspace=default_workspace,
        wormhole_url=wormhole_url,
        wormhole_room_id=wormhole_room_id,
        wormhole_key_b64=wormhole_key_b64,
        wormhole_host_secret=wormhole_host_secret,
    )

    if dirty or not path.exists():
        # Persist stable disk values (never bake transient env overrides into disk).
        persisted = ServerConfig(
            devices=devices,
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
            wormhole_key_b64=wormhole_key_b64,
            wormhole_host_secret=wormhole_host_secret,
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
    _save_values(path, asdict(cfg))


def _write_private_file(path: Path, payload: str) -> None:
    """Replace the file in one step, readable by its owner only."""
    _ensure_config_parent_dir(path.parent)

    with _CONFIG_WRITE_LOCK:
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


def update_saved_config(
    changes: dict[str, object], config_path: Path | None = None
) -> None:
    """Change single values in the settings file and leave everything else as it is."""
    path = config_path or get_config_path()
    with _CONFIG_WRITE_LOCK:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigError(f"Could not read the settings file at {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"The settings file at {path} is not a JSON object.")
        _unlock(data)
        data.update(changes)
        _save_values(path, data)


def rotate_pairing_secrets(cfg: ServerConfig, config_path: Path | None = None) -> None:
    """Give this Mac a new pairing code. Every phone paired before has to pair again.

    The identity of the Mac (`server_id`) stays, so the phone still knows which Mac it is.
    Saved first: if writing fails, the old code keeps working.
    """
    fresh = {
        "token": secrets.token_urlsafe(32),
        "wormhole_room_id": generate_wormhole_room_id(),
        "wormhole_key_b64": generate_wormhole_key_b64(),
        "wormhole_host_secret": generate_wormhole_host_secret(),
    }
    update_saved_config({**fresh, "devices": {}}, config_path)
    cfg.devices.clear()
    cfg.token = fresh["token"]
    cfg.wormhole_room_id = fresh["wormhole_room_id"]
    cfg.wormhole_key_b64 = fresh["wormhole_key_b64"]
    cfg.wormhole_host_secret = fresh["wormhole_host_secret"]


def get_hostname() -> str:
    name = socket.gethostname().strip()
    if name.endswith(".local"):
        name = name[: -len(".local")]
    return name or "Mac"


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
    if shutil.which("ipconfig"):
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
    candidates = [
        shutil.which("tailscale"),
        "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
        "/opt/homebrew/bin/tailscale",
    ]
    for binary in candidates:
        if binary and Path(binary).exists():
            out = _run_short_cmd([binary, "ip", "-4"])
            if out:
                first_line = out.splitlines()[0].strip()
                if _is_valid_ipv4(first_line):
                    return first_line

    if shutil.which("ifconfig"):
        out = _run_short_cmd(["ifconfig"], timeout=2.0)
        if out:
            in_utun = False
            for line in out.splitlines():
                if not line.startswith((" ", "\t")):
                    in_utun = line.startswith("utun")
                    continue
                if in_utun:
                    match = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)\b", line)
                    if match:
                        candidate = match.group(1)
                        try:
                            addr = ipaddress.IPv4Address(candidate)
                            if addr in TAILSCALE_CGNAT:
                                return candidate
                        except ValueError:
                            continue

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


def get_total_memory_bytes() -> int:
    """Return total physical memory in bytes via `sysctl hw.memsize` (fallback 36 GiB)."""
    if shutil.which("sysctl"):
        out = _run_short_cmd(["sysctl", "-n", "hw.memsize"])
        if out and out.isdigit():
            return int(out)
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            return int(pages * page_size)
    except (AttributeError, OSError, ValueError):
        pass
    return 36 * GIB


def is_memory_short(pressure_level: str | None) -> bool:
    """What macOS says itself: 1 is normal, 2 is a warning, 4 is critical."""
    return pressure_level in {"2", "4"}


def get_memory_telemetry() -> dict[str, float]:
    """Return macOS memory usage telemetry in GiB with clean fallbacks.

    `swap_used_gb` is only told while macOS itself calls memory short. What was moved to the disk
    in a busy hour stays there for days, and the apps take the figure as a sign of trouble now.
    """
    total_bytes = get_total_memory_bytes()
    total_gb = total_bytes / float(GIB)
    used_gb = 0.0
    swap_used_gb = 0.0

    if shutil.which("vm_stat"):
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

    used_gb = min(total_gb, max(0.0, used_gb))
    available_gb = max(0.0, total_gb - used_gb)

    if shutil.which("sysctl"):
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
