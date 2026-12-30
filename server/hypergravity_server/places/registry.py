"""Place registry, mode-0600 `peers.json` store, canonical Git remotes, and cached remote models."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import platform
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from .. import __version__, model_wire, words
from ..config import (
    _WORMHOLE_ROOM_ID_RE,
    ConfigError,
    ServerConfig,
    _is_key,
    encode_key,
    get_config_path,
    get_peers_path,
    new_key,
    normalize_wormhole_url,
    write_private_file,
)
from ..db import Database, utc_now
from ..lmstudio import LMStudioClient, LMStudioError
from ..models import ModelInfo
from ..starting import quietly
from .answers import NEEDS_ALL, UNAVAILABLE
from .bundle import (
    BundleError,
    BundleSpec,
    PreflightReport,
    RemoveError,
    install_confirm_facts,
    install_remote_helper,
    remove_remote_helper,
    run_preflight,
)
from .client import MacChannelError, MacClient, parse_pairing_uri
from .ssh import SshError, SshStdioClient, run_ssh, validate_host

logger = logging.getLogger(__name__)

THIS_MAC_ID = "this_mac"
REFRESH_TIMEOUT_SECONDS = 3.0
_SCP_REMOTE_RE = re.compile(
    r"^(?:[A-Za-z0-9._-]+@)([A-Za-z0-9._-]+|\[[0-9A-Fa-f:]+\]):(.+)$"
)
_CANONICAL_REMOTE_RE = re.compile(
    r"^([a-z0-9](?:[a-z0-9.-]*[a-z0-9])?|\[[0-9a-f:]+\])(?::([0-9]{1,5}))?/([^\s]+)$"
)
_GIT_SCHEMES = frozenset({"http", "https", "ssh", "git", "git+ssh", "git+https"})
_SAFE_PLACE_ID_RE = re.compile(r"^[A-Za-z0-9._:%\[\]@-]{1,260}$")
_SSH_PLACE_PREFIX = "ssh:"

BundleProvider = Callable[["SshPlaceRecord", "PreflightReport | None"], BundleSpec | None]


def canonical_remote(url: str | None) -> str | None:
    """Normalize a Git remote URL to `host[:port]/path`, stripping scheme, userinfo,
    ports 22 and 443, outer slashes, and trailing `.git`."""
    if not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None

    host: str
    port: int | None = None
    path: str
    if "://" in raw:
        try:
            parsed = urlsplit(raw)
        except ValueError:
            return None
        if parsed.scheme.lower() not in _GIT_SCHEMES or not parsed.hostname:
            return None
        try:
            port = parsed.port
        except ValueError:
            return None
        raw_host = parsed.hostname.lower()
        host = f"[{raw_host}]" if ":" in raw_host else raw_host
        if port is not None and port not in (22, 443):
            host = f"{host}:{port}"
        path = parsed.path
    else:
        match = _SCP_REMOTE_RE.fullmatch(raw)
        if not match:
            return None
        host = match.group(1).lower()
        path = match.group(2)

    path = path.strip("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    path = path.strip("/")
    if not path:
        return None
    return f"{host}/{path}"


def _as_canonical_remote(value: object) -> str | None:
    """Accept an already-normalized `host[:port]/path` string or normalize a raw Git URL."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    if "://" in raw or "@" in raw:
        return canonical_remote(raw)
    match = _CANONICAL_REMOTE_RE.fullmatch(raw)
    if not match:
        return None
    host, port_str, path = match.groups()
    if "." not in host and not host.startswith("[") and port_str is None and host != "localhost":
        return None
    if port_str is not None:
        port = int(port_str)
        if not (1 <= port <= 65535) or port in (22, 443):
            return None
    if path.startswith("/") or path.endswith("/") or path.lower().endswith(".git"):
        return None
    return raw


def _resolve_entry_remote(entry: dict[str, Any]) -> str | None:
    return _as_canonical_remote(entry.get("canonical_remote")) or _as_canonical_remote(
        entry.get("remote")
    )


def match_projects_by_remote(
    local_projects: list[dict[str, Any]],
    remote_projects: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Pair local and remote projects sharing a non-empty canonical Git remote."""
    local_by_remote: dict[str, str] = {}
    for entry in local_projects:
        remote = _resolve_entry_remote(entry)
        path = entry.get("path")
        if remote and isinstance(path, str) and path and remote not in local_by_remote:
            local_by_remote[remote] = path

    matches: list[dict[str, str]] = []
    for entry in remote_projects:
        remote = _resolve_entry_remote(entry)
        remote_path = entry.get("path")
        if remote and isinstance(remote_path, str) and remote_path and remote in local_by_remote:
            matches.append(
                {
                    "canonical_remote": remote,
                    "local_path": local_by_remote[remote],
                    "remote_path": remote_path,
                }
            )
    return matches


def tag_models(
    models: list[dict[str, Any]],
    *,
    place_id: str,
    place_name: str,
    remote: bool,
) -> list[dict[str, Any]]:
    """Attach `place_id`, `place_name`, and display label to model records."""
    tagged: list[dict[str, Any]] = []
    for model in models:
        if not isinstance(model, dict):
            continue
        display_name = str(model.get("display_name") or model.get("id") or "").strip()
        if not display_name:
            continue
        tagged.append(
            {
                **model,
                "place_id": place_id,
                "place_name": place_name,
                "label": f"{display_name}, {place_name}" if remote else display_name,
            }
        )
    return tagged


def _validate_peer_http_url(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ConfigError("Invalid peer address.")
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        parsed = urlsplit(stripped)
        port = parsed.port
    except ValueError:
        raise ConfigError("Invalid peer address.") from None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ConfigError("Invalid peer address.")
    if parsed.username is not None or parsed.password is not None:
        raise ConfigError("Peer address can’t include credentials.")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ConfigError("Peer address can’t include a path, query, or fragment.")
    host = parsed.hostname.lower()
    host_part = f"[{host}]" if ":" in host else host
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    if port is not None and port != default_port:
        return f"{parsed.scheme.lower()}://{host_part}:{port}"
    return f"{parsed.scheme.lower()}://{host_part}"


def _port_of_url(url: str | None) -> int | None:
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        return parsed.port
    except ValueError:
        return None


def _local_os_arch() -> tuple[str, str]:
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    arch = {"aarch64": "arm64", "amd64": "x86_64"}.get(machine, machine)
    return sys_name or "unknown", arch or "unknown"


def _listed(raw: Any) -> list[dict[str, Any]]:
    """Only model facts needed by the chooser. Never relay a second computer's offers."""
    keys = {"id", "display_name", "loaded", "state", "size_bytes", "is_vision", "efforts",
            "context_max", "context_auto", "context_length", "uses_tools", "thinks", "fits_in_memory", "fit"}
    seen: set[str] = set()
    result = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        name = row.get("id")
        if not isinstance(name, str) or not 0 < len(name) <= 512 or name in seen:
            continue
        try:
            model = ModelInfo.model_validate({k: row[k] for k in keys if k in row}, strict=True)
        except ValueError:
            continue
        seen.add(name)
        result.append(model.model_dump(include=keys))
    return result


@dataclass
class PeerRecord:
    """Outbound credentials and addresses for one paired computer, stored in `peers.json`."""

    server_id: str
    name: str
    own_key: str = field(repr=False)
    mac_key: str = field(repr=False)
    secret: str = field(repr=False)
    room_id: str | None = field(default=None, repr=False)
    client_proof: str | None = field(default=None, repr=False)
    lan_url: str | None = None
    tailscale_url: str | None = None
    relay_url: str | None = None
    paired_at: str = field(default_factory=utc_now)
    last_seen: str | None = None
    os: str | None = None
    offers: list[dict[str, Any]] = field(default_factory=list)

    def borrowed_id(self, model_id: str) -> str:
        # Bind saved sessions to the pinned computer even if a server id is reused.
        host = hashlib.sha256(json.dumps([self.server_id, self.mac_key]).encode()).digest()
        model = hashlib.sha256(model_id.encode()).digest()
        return f"far:{encode_key(host)}:{encode_key(model)}"

    def to_disk_dict(self) -> dict[str, Any]:
        return asdict(self)

    def helper_port(self) -> int | None:
        return _port_of_url(self.lan_url) or _port_of_url(self.tailscale_url)

    @classmethod
    def from_disk_dict(cls, server_id: str, raw: object) -> PeerRecord:
        if not isinstance(raw, dict):
            raise ConfigError(f"Invalid peer entry for {server_id!r}.")
        own_key = raw.get("own_key")
        mac_key = raw.get("mac_key")
        secret = raw.get("secret")
        if not (_is_key(own_key) and _is_key(mac_key) and _is_key(secret)):
            raise ConfigError(f"Invalid Noise keys in peer entry for {server_id!r}.")
        room_id = raw.get("room_id")
        if room_id is not None and not (
            isinstance(room_id, str) and _WORMHOLE_ROOM_ID_RE.match(room_id)
        ):
            raise ConfigError(f"Invalid room ID in peer entry for {server_id!r}.")
        client_proof = raw.get("client_proof")
        if client_proof is not None and not _is_key(client_proof):
            raise ConfigError(f"Invalid client proof in peer entry for {server_id!r}.")
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            name = "Computer"  # words: draft
        paired_at = raw.get("paired_at")
        if not isinstance(paired_at, str) or not paired_at:
            paired_at = utc_now()
        last_seen = raw.get("last_seen")
        if last_seen is not None and not isinstance(last_seen, str):
            last_seen = None
        return cls(
            server_id=server_id,
            name=name.strip(),
            own_key=str(own_key),
            mac_key=str(mac_key),
            secret=str(secret),
            room_id=room_id,
            client_proof=client_proof,
            lan_url=_validate_peer_http_url(raw.get("lan_url")),
            tailscale_url=_validate_peer_http_url(raw.get("tailscale_url")),
            relay_url=normalize_wormhole_url(raw.get("relay_url")),
            paired_at=paired_at,
            last_seen=last_seen,
            os=raw.get("os") if isinstance(raw.get("os"), str) else None,
            offers=_listed(raw.get("offers")),
        )


@dataclass
class SshPlaceRecord:
    """Saved SSH computer configuration, stored in `ssh_places.json` (mode 0600)."""

    id: str
    name: str
    host: str
    added_at: str = field(default_factory=utc_now)
    helper_version: str | None = None
    needs_removal: bool = False
    os: str | None = None
    arch: str | None = None
    missing: list[str] = field(default_factory=list)
    last_preflight: dict[str, Any] | None = None

    def to_disk_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_disk_dict(cls, place_id: str, raw: object) -> SshPlaceRecord:
        if not isinstance(raw, dict):
            raise ConfigError(f"Invalid SSH place entry for {place_id!r}.")
        host = raw.get("host")
        if not isinstance(host, str):
            raise ConfigError(f"Missing host in SSH place entry for {place_id!r}.")
        try:
            checked_host = validate_host(host)
        except SshError as exc:
            raise ConfigError(f"Invalid host in SSH place entry for {place_id!r}.") from exc
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            name = checked_host
        missing = raw.get("missing")
        clean_missing = [str(item) for item in missing] if isinstance(missing, list) else []
        preflight = raw.get("last_preflight")
        return cls(
            id=place_id,
            name=name.strip(),
            host=checked_host,
            added_at=str(raw.get("added_at") or utc_now()),
            helper_version=str(raw["helper_version"]) if raw.get("helper_version") else None,
            needs_removal=bool(raw.get("needs_removal", False)),
            os=str(raw["os"]) if raw.get("os") else None,
            arch=str(raw["arch"]) if raw.get("arch") else None,
            missing=clean_missing,
            last_preflight=preflight if isinstance(preflight, dict) else None,
        )


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class PeersStore:
    """Mode-0600 `<config_dir>/peers.json` keyed directly by remote `server_id`."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else get_peers_path()
        self._peers: dict[str, PeerRecord] = {}

    def load(self) -> dict[str, PeerRecord]:
        if not self.path.exists():
            self._peers = {}
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(
                f"Couldn’t read paired computers at {self.path}. "  # words: draft
                "Fix or delete the file to start fresh. Existing keys weren’t replaced."
            ) from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"Invalid peers file at {self.path}: expected a JSON object.")
        loaded: dict[str, PeerRecord] = {}
        for server_id, entry in raw.items():
            if not isinstance(server_id, str) or not server_id.strip():
                raise ConfigError(f"Invalid server ID in {self.path}.")
            loaded[server_id] = PeerRecord.from_disk_dict(server_id, entry)
        _chmod_private(self.path)
        self._peers = loaded
        return dict(loaded)

    def _save(self) -> None:
        payload = {sid: record.to_disk_dict() for sid, record in self._peers.items()}
        write_private_file(self.path, json.dumps(payload, indent=2) + "\n")

    def all(self) -> dict[str, PeerRecord]:
        return dict(self._peers)

    def get(self, server_id: str) -> PeerRecord | None:
        return self._peers.get(server_id)

    def upsert(self, record: PeerRecord) -> PeerRecord:
        validated = PeerRecord.from_disk_dict(record.server_id, record.to_disk_dict())
        self._peers[validated.server_id] = validated
        self._save()
        return validated

    def remove(self, server_id: str) -> bool:
        if server_id not in self._peers:
            return False
        del self._peers[server_id]
        self._save()
        return True


class SshPlacesStore:
    """Mode-0600 `<config_dir>/ssh_places.json` storing added SSH computers."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else get_config_path().parent / "ssh_places.json"
        self._places: dict[str, SshPlaceRecord] = {}

    def load(self) -> dict[str, SshPlaceRecord]:
        if not self.path.exists():
            self._places = {}
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(
                f"Couldn’t read SSH places at {self.path}: {exc}. "
                "Fix or delete the file to start fresh."
            ) from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"Invalid SSH places file at {self.path}: expected a JSON object.")
        loaded: dict[str, SshPlaceRecord] = {}
        for place_id, entry in raw.items():
            if not isinstance(place_id, str) or not _SAFE_PLACE_ID_RE.fullmatch(place_id):
                raise ConfigError(f"Invalid SSH place ID in {self.path}.")
            loaded[place_id] = SshPlaceRecord.from_disk_dict(place_id, entry)
        _chmod_private(self.path)
        self._places = loaded
        return dict(loaded)

    def _save(self) -> None:
        payload = {pid: record.to_disk_dict() for pid, record in self._places.items()}
        write_private_file(self.path, json.dumps(payload, indent=2) + "\n")

    def all(self) -> dict[str, SshPlaceRecord]:
        return dict(self._places)

    def get(self, place_id: str) -> SshPlaceRecord | None:
        return self._places.get(place_id)

    def upsert(self, record: SshPlaceRecord) -> SshPlaceRecord:
        validated = SshPlaceRecord.from_disk_dict(record.id, record.to_disk_dict())
        self._places[validated.id] = validated
        self._save()
        return validated

    def remove(self, place_id: str) -> bool:
        if place_id not in self._places:
            return False
        del self._places[place_id]
        self._save()
        return True


@dataclass
class _PlaceCache:
    state: str = "checking"
    route: str | None = None
    os: str | None = None
    arch: str | None = None
    helper_version: str | None = None
    missing: list[str] = field(default_factory=list)
    models: list[dict[str, Any]] = field(default_factory=list)
    can_borrow: bool = False
    projects: list[dict[str, Any]] = field(default_factory=list)
    preflight: dict[str, Any] | None = None
    error: str | None = None
    checked_at: str | None = None


async def _git_remote_origin(path: str) -> str | None:
    if not path or not Path(path).is_dir():
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            "-C",
            path,
            "remote",
            "get-url",
            "origin",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            **quietly(),
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
    except (OSError, TimeoutError):
        return None
    if proc.returncode != 0:
        return None
    return canonical_remote(stdout.decode("utf-8", errors="replace").strip())


def _normalize_remote_projects(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        path = entry.get("path")
        if not isinstance(path, str) or not path:
            continue
        remote = _resolve_entry_remote(entry)
        out.append(
            {
                "path": path,
                "name": str(entry.get("name") or Path(path).name or path),
                "remote": remote,
                "canonical_remote": remote,
            }
        )
    return out


class PlaceRegistry:
    """Tracks this Mac, outbound paired computers, and SSH computers with non-blocking caching."""

    def __init__(
        self,
        *,
        config: ServerConfig,
        lmstudio: LMStudioClient | None = None,
        database: Database | None = None,
        peers_store: PeersStore | None = None,
        ssh_store: SshPlacesStore | None = None,
        client_factory: Callable[[PeerRecord], MacClient] | None = None,
        stdio_factory: Callable[[SshPlaceRecord], SshStdioClient] | None = None,
        preflight_runner: Callable[..., Awaitable[PreflightReport]] = run_preflight,
        ssh_runner: Callable[..., Awaitable[Any]] = run_ssh,
        bundle_provider: BundleProvider | None = None,
        refresh_timeout: float = REFRESH_TIMEOUT_SECONDS,
    ) -> None:
        self._config = config
        self._lmstudio = lmstudio
        self._database = database
        self.peers = peers_store or PeersStore()
        self.ssh_places = ssh_store or SshPlacesStore()
        self._client_factory = client_factory
        self._stdio_factory = stdio_factory
        self._preflight_runner = preflight_runner
        self._ssh_runner = ssh_runner
        self._bundle_provider = bundle_provider
        self._refresh_timeout = refresh_timeout

        self._cache: dict[str, _PlaceCache] = {}
        self._initial: asyncio.Task[None] | None = None
        self._refresh_tasks: dict[str, asyncio.Task[None]] = {}
        self._place_gen: dict[str, int] = {}
        self._peer_clients: dict[str, MacClient] = {}
        self._stdio_clients: dict[str, SshStdioClient] = {}
        self._stdio_started: set[str] = set()
        self._local_models: list[dict[str, Any]] = []
        self._local_projects: list[dict[str, Any]] = []
        self._closed = False

    async def start(self) -> None:
        self._closed = False
        for peer in self.peers.load().values():
            self._cache[peer.server_id] = _PlaceCache(
                os=peer.os, models=tag_models(peer.offers, place_id=peer.server_id, place_name=peer.name, remote=True)
            )
        self.ssh_places.load()
        for record in self.ssh_places.all().values():
            state = "needs_removal" if record.needs_removal else (
                "ready" if record.helper_version else "helper_missing"
            )
            self._cache[record.id] = _PlaceCache(
                state=state,
                route="ssh",
                os=record.os,
                arch=record.arch,
                helper_version=record.helper_version,
                missing=list(record.missing),
                preflight=record.last_preflight,
            )
        self._schedule_refresh(THIS_MAC_ID, lambda _: self._refresh_this_mac(), outer_timeout=1.5)
        self._initial = self._refresh_tasks[THIS_MAC_ID]

    async def _wait_for_local(self) -> None:
        if self._initial and not self._initial.done():
            await asyncio.shield(self._initial)

    async def close(self) -> None:
        self._closed = True
        tasks = list(self._refresh_tasks.values())
        self._refresh_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        clients = list(self._peer_clients.values())
        self._peer_clients.clear()
        for client in clients:
            with suppress(Exception):
                await client.close()
        stdio_clients = list(self._stdio_clients.values())
        self._stdio_clients.clear()
        self._stdio_started.clear()
        for client in stdio_clients:
            with suppress(Exception):
                await client.close()

    async def wait_refreshes(self) -> None:
        tasks = list(self._refresh_tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # ------------------------------------------------------------ peers / ssh

    def add_peer(self, record: PeerRecord) -> PeerRecord:
        saved = self.peers.upsert(record)
        self._cache.setdefault(saved.server_id, _PlaceCache(state="checking"))
        return saved

    def add_peer_from_uri(self, uri: str, *, own_key: str | None = None) -> PeerRecord:
        parsed = parse_pairing_uri(uri)
        if own_key is None:
            own_key = new_key()
        record = PeerRecord(
            server_id=str(parsed["server_id"]),
            name=str(parsed["name"]),
            own_key=own_key,
            mac_key=str(parsed["mac"]),
            secret=str(parsed["invite"]),
            room_id=parsed["room_id"],
            client_proof=parsed["client_proof"],
            lan_url=parsed["lan_url"],
            tailscale_url=parsed["tailscale_url"],
            relay_url=parsed["relay_url"],
        )
        return self.add_peer(record)

    def model_source(self, model_id: str) -> tuple[PeerRecord, dict[str, Any]] | None:
        for record in self.peers.all().values():
            for model in record.offers:
                if record.borrowed_id(model["id"]) == model_id:
                    return record, model
        return None

    def model_client(self, model_id: str) -> tuple[MacClient, dict[str, Any]]:
        source = self.model_source(model_id)
        if source is None:
            raise LMStudioError(UNAVAILABLE)
        record, model = source
        cache = self._cache.get(record.server_id)
        if cache and cache.state == "ready" and not cache.can_borrow:
            raise LMStudioError(NEEDS_ALL)
        return self.client_for_peer(record.server_id), model

    def get_peer(self, place_id: str) -> PeerRecord | None:
        return self.peers.get(place_id)

    def get_ssh_place(self, place_id: str) -> SshPlaceRecord | None:
        return self.ssh_places.get(place_id)

    def place_kind(self, place_id: str) -> str | None:
        if place_id == THIS_MAC_ID:
            return "this_mac"
        if self.peers.get(place_id) is not None:
            return "mac"
        if self.ssh_places.get(place_id) is not None:
            return "ssh"
        return None

    def place_name(self, place_id: str) -> str | None:
        if place_id == THIS_MAC_ID:
            return words.THIS_MAC
        if (peer := self.peers.get(place_id)) is not None:
            return peer.name
        if (ssh := self.ssh_places.get(place_id)) is not None:
            return ssh.name
        return None

    def helper_port_of(self, place_id: str) -> int | None:
        peer = self.peers.get(place_id)
        return peer.helper_port() if peer is not None else None

    def client_for_peer(self, place_id: str) -> MacClient:
        peer = self.peers.get(place_id)
        if peer is None:
            raise KeyError(place_id)
        existing = self._peer_clients.get(place_id)
        if existing is not None:
            return existing
        if self._client_factory is not None:
            client = self._client_factory(peer)
        else:
            client = MacClient.for_peer(
                own_key=peer.own_key,
                mac_key=peer.mac_key,
                secret=peer.secret,
                lan_url=peer.lan_url,
                tailscale_url=peer.tailscale_url,
                relay_url=peer.relay_url,
                room_id=peer.room_id,
                client_proof=peer.client_proof,
            )
        self._peer_clients[place_id] = client
        return client

    async def _cancel_refresh(self, place_id: str) -> int:
        gen = self._place_gen.get(place_id, 0) + 1
        self._place_gen[place_id] = gen
        task = self._refresh_tasks.pop(place_id, None)
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        return gen

    def _is_stale_gen(self, place_id: str, gen: int) -> bool:
        return self._closed or self._place_gen.get(place_id, 0) != gen

    async def _drop_stdio(self, place_id: str) -> None:
        self._stdio_started.discard(place_id)
        old_stdio = self._stdio_clients.pop(place_id, None)
        if old_stdio is not None:
            with suppress(Exception):
                await old_stdio.close()

    async def _stdio_for(self, place: SshPlaceRecord) -> SshStdioClient:
        existing = self._stdio_clients.get(place.id)
        if existing is not None:
            if place.id not in self._stdio_started or getattr(existing, "is_running", False):
                return existing
            await self._drop_stdio(place.id)
        if self._stdio_factory is not None:
            client = self._stdio_factory(place)
        else:
            client = SshStdioClient(place.host, version=place.helper_version or __version__)
        self._stdio_clients[place.id] = client
        return client

    async def add_ssh_place(self, host: str, *, name: str | None = None) -> dict[str, Any]:
        checked_host = validate_host(host)
        place_id = f"{_SSH_PLACE_PREFIX}{checked_host}"
        report = await self._preflight_runner(checked_host, runner=self._ssh_runner)
        if report.os == "windows":
            raise SshError(str(words.WINDOWS_SSH), kind="unsupported")
        label = (name or "").strip() or checked_host
        record = SshPlaceRecord(
            id=place_id,
            name=label,
            host=checked_host,
            helper_version=report.helper_version,
            needs_removal=False,
            os=report.os,
            arch=report.arch,
            missing=list(report.missing),
            last_preflight=report.to_dict(),
        )
        self.ssh_places.upsert(record)
        state = "ready" if report.helper_version else "helper_missing"
        self._cache[place_id] = _PlaceCache(
            state=state,
            route="ssh",
            os=report.os,
            arch=report.arch,
            helper_version=report.helper_version,
            missing=list(report.missing),
            preflight=report.to_dict(),
            error=None,
            checked_at=utc_now(),
        )
        return self._ssh_dict(record, include_detail=True)

    async def install_helper(
        self,
        place_id: str,
        *,
        bundle: BundleSpec | None = None,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        place = self.ssh_places.get(place_id)
        if place is None:
            raise LookupError(words.PLACE_NOT_FOUND)
        if place.os == "windows":
            raise BundleError(words.WINDOWS_SSH)
        if not confirmed:
            raise BundleError(words.INSTALL_CONFIRM_REQUIRED)
        chosen = bundle
        if chosen is None and self._bundle_provider is not None:
            report = None
            cache = self._cache.get(place_id)
            if cache is not None and cache.preflight:
                with suppress(Exception):
                    report = PreflightReport(
                        os=str(cache.preflight.get("os") or place.os or "unknown"),
                        arch=str(cache.preflight.get("arch") or place.arch or "unknown"),
                    )
            chosen = self._bundle_provider(place, report)
        if chosen is None:
            raise BundleError(words.INSTALL_BUNDLE_MISSING)
        await self._cancel_refresh(place_id)
        await install_remote_helper(
            place.host,
            chosen,
            confirmed=True,
            runner=self._ssh_runner,
        )
        await self._cancel_refresh(place_id)
        place.helper_version = chosen.version
        place.needs_removal = False
        self.ssh_places.upsert(place)
        cache = self._cache.setdefault(place_id, _PlaceCache(route="ssh"))
        cache.helper_version = chosen.version
        cache.state = "ready"
        cache.error = None
        cache.checked_at = utc_now()
        await self._drop_stdio(place_id)
        return self._ssh_dict(place, include_detail=True)

    async def remove_helper(self, place_id: str, *, confirmed: bool = False) -> dict[str, Any]:
        place = self.ssh_places.get(place_id)
        if place is None:
            raise LookupError(words.PLACE_NOT_FOUND)
        if not confirmed:
            raise BundleError(words.REMOVE_CONFIRM_REQUIRED)
        await self._cancel_refresh(place_id)
        await self._drop_stdio(place_id)
        try:
            await remove_remote_helper(
                place.host,
                confirmed=True,
                runner=self._ssh_runner,
            )
        except RemoveError:
            await self._cancel_refresh(place_id)
            place.needs_removal = True
            self.ssh_places.upsert(place)
            cache = self._cache.setdefault(place_id, _PlaceCache(route="ssh"))
            cache.state = "needs_removal"
            cache.checked_at = utc_now()
            raise
        await self._cancel_refresh(place_id)
        place.helper_version = None
        place.needs_removal = False
        self.ssh_places.upsert(place)
        cache = self._cache.setdefault(place_id, _PlaceCache(route="ssh"))
        cache.helper_version = None
        cache.state = "helper_missing"
        cache.models = []
        cache.error = None
        cache.checked_at = utc_now()
        return self._ssh_dict(place, include_detail=True)

    async def forget_place(self, place_id: str) -> bool:
        if place_id == THIS_MAC_ID:
            raise ValueError(words.CANNOT_FORGET_THIS_MAC)
        await self._cancel_refresh(place_id)
        self._cache.pop(place_id, None)
        peer_client = self._peer_clients.pop(place_id, None)
        if peer_client is not None:
            with suppress(Exception):
                await peer_client.close()
        await self._drop_stdio(place_id)
        if self.peers.remove(place_id):
            return True
        if self.ssh_places.remove(place_id):
            return True
        return False

    # ------------------------------------------------------------ reading

    async def list_places(self, *, refresh: bool = True) -> list[dict[str, Any]]:
        await self._wait_for_local()
        if refresh and not self._closed:
            self._schedule_refresh(THIS_MAC_ID, lambda _gen: self._refresh_this_mac())
            for peer_id in self.peers.all():
                self._schedule_refresh(peer_id, lambda gen, pid=peer_id: self._refresh_peer(pid, gen))
            for ssh_id in self.ssh_places.all():
                self._schedule_refresh(ssh_id, lambda gen, sid=ssh_id: self._refresh_ssh(sid, gen))
        places = [self._this_mac_dict(include_detail=False)]
        for record in self.peers.all().values():
            places.append(self._peer_dict(record, include_detail=False))
        for record in self.ssh_places.all().values():
            places.append(self._ssh_dict(record, include_detail=False))
        return places

    async def get_place(self, place_id: str, *, refresh: bool = False) -> dict[str, Any] | None:
        await self._wait_for_local()
        if place_id == THIS_MAC_ID:
            if refresh and not self._closed:
                self._schedule_refresh(THIS_MAC_ID, lambda _gen: self._refresh_this_mac())
            return self._this_mac_dict(include_detail=True)
        if (peer := self.peers.get(place_id)) is not None:
            if refresh and not self._closed:
                self._schedule_refresh(place_id, lambda gen, pid=place_id: self._refresh_peer(pid, gen))
            return self._peer_dict(peer, include_detail=True)
        if (ssh := self.ssh_places.get(place_id)) is not None:
            if refresh and not self._closed:
                self._schedule_refresh(place_id, lambda gen, sid=place_id: self._refresh_ssh(sid, gen))
            return self._ssh_dict(ssh, include_detail=True)
        return None

    def _this_mac_dict(self, *, include_detail: bool) -> dict[str, Any]:
        os_name, arch = _local_os_arch()
        row: dict[str, Any] = {
            "id": THIS_MAC_ID,
            "name": words.THIS_MAC,
            "kind": "this_mac",
            "state": "ready",
            "route": "here",
            "os": os_name,
            "arch": arch,
            "helper_version": __version__,
            "missing": [],
            "models": list(self._local_models),
        }
        if include_detail:
            row["projects"] = list(self._local_projects)
        return row

    def _peer_dict(self, record: PeerRecord, *, include_detail: bool) -> dict[str, Any]:
        cache = self._cache.get(record.server_id) or _PlaceCache(state="checking")
        offers = {m["id"] for m in record.offers}
        models = []
        for original in cache.models:
            model = dict(original)
            if model.get("id") in offers:
                choice = {**model, "id": record.borrowed_id(model["id"])}
                if cache.state != "ready" or not cache.can_borrow:
                    problem = "Offline" if cache.state != "ready" else "Needs Everything"  # words: draft
                    choice.update(loaded=False, state="unsupported", fits_in_memory=False, line=problem)
                model["borrowed"] = choice
            models.append(model)
        row: dict[str, Any] = {
            "id": record.server_id,
            "name": record.name,
            "kind": "mac",
            "state": cache.state,
            "route": cache.route,
            "os": cache.os,
            "arch": cache.arch,
            "helper_version": cache.helper_version,
            "missing": list(cache.missing),
            "models": models,
            "last_seen": record.last_seen,
            "error": cache.error,
            "checked_at": cache.checked_at,
        }
        if include_detail:
            row["lan_url"] = record.lan_url
            row["tailscale_url"] = record.tailscale_url
            row["relay_url"] = record.relay_url
            row["projects"] = list(cache.projects)
            row["matched_projects"] = match_projects_by_remote(self._local_projects, cache.projects)
        return row

    def _ssh_dict(self, record: SshPlaceRecord, *, include_detail: bool) -> dict[str, Any]:
        default_state = "needs_removal" if record.needs_removal else (
            "ready" if record.helper_version else "helper_missing"
        )
        cache = self._cache.get(record.id) or _PlaceCache(
            state=default_state,
            route="ssh",
            os=record.os,
            arch=record.arch,
            helper_version=record.helper_version,
            missing=list(record.missing),
            preflight=record.last_preflight,
        )
        state = "needs_removal" if record.needs_removal else cache.state
        row: dict[str, Any] = {
            "id": record.id,
            "name": record.name,
            "kind": "ssh",
            "state": state,
            "route": cache.route or "ssh",
            "os": cache.os or record.os,
            "arch": cache.arch or record.arch,
            "helper_version": cache.helper_version or record.helper_version,
            "missing": list(cache.missing if cache.checked_at else record.missing),
            "models": list(cache.models),
            "needs_removal": record.needs_removal,
            "error": cache.error,
            "checked_at": cache.checked_at,
        }
        if include_detail:
            row["host"] = record.host
            row["preflight"] = cache.preflight or record.last_preflight
            row["install_facts"] = install_confirm_facts(record.host)
            row["projects"] = list(cache.projects)
            row["matched_projects"] = match_projects_by_remote(self._local_projects, cache.projects)
        return row

    # ------------------------------------------------------------ background refresh

    def _schedule_refresh(
        self,
        place_id: str,
        work: Callable[[int], Awaitable[None]],
        *,
        outer_timeout: float | None = None,
    ) -> None:
        existing = self._refresh_tasks.get(place_id)
        if existing is not None and not existing.done():
            return
        gen = self._place_gen.get(place_id, 0)
        budget = outer_timeout if outer_timeout is not None else (
            self._refresh_timeout * 2.5 if place_id in self.ssh_places.all() else self._refresh_timeout
        )

        async def runner() -> None:
            try:
                await asyncio.wait_for(work(gen), timeout=budget)
            except asyncio.CancelledError:
                raise
            except TimeoutError:
                if place_id != THIS_MAC_ID and not self._is_stale_gen(place_id, gen):
                    cache = self._cache.setdefault(place_id, _PlaceCache())
                    cache.state = "offline"
                    cache.error = f"Timed out checking {self.place_name(place_id) or place_id}."  # words: draft
                    cache.checked_at = utc_now()
            except Exception as exc:
                logger.debug("Place refresh failed for %s: %s", place_id, type(exc).__name__)
            finally:
                if self._refresh_tasks.get(place_id) is asyncio.current_task():
                    self._refresh_tasks.pop(place_id, None)

        self._refresh_tasks[place_id] = asyncio.get_running_loop().create_task(
            runner(), name=f"hg-place-refresh-{place_id}"
        )

    async def _refresh_this_mac(self) -> None:
        if self._lmstudio is not None:
            try:
                models = await self._lmstudio.list_models()
                self._local_models = tag_models(
                    [m.model_dump() for m in models],
                    place_id=THIS_MAC_ID,
                    place_name=words.THIS_MAC,
                    remote=False,
                )
            except Exception:
                pass
        if self._database is not None:
            paths: set[str] = set()
            with suppress(Exception):
                for session in await self._database.list_sessions():
                    paths.add(session.copy_of or session.workspace_path)
            with suppress(Exception):
                saved = await self._database.load_projects()
                paths.update(saved.keys())
            projects: list[dict[str, Any]] = []
            for path in sorted(paths):
                remote = await _git_remote_origin(path)
                projects.append(
                    {
                        "path": path,
                        "name": Path(path).name or path,
                        "remote": remote,
                        "canonical_remote": remote,
                    }
                )
            self._local_projects = projects

    async def _refresh_peer(self, place_id: str, gen: int) -> None:
        record = self.peers.get(place_id)
        if record is None or self._is_stale_gen(place_id, gen):
            return
        cache = self._cache.setdefault(place_id, _PlaceCache(state="checking"))
        client = self.client_for_peer(place_id)
        connect_budget = max(0.2, self._refresh_timeout * 0.75)
        try:
            health_reply = await client.get("/health", timeout=connect_budget)
            if health_reply.status != 200:
                raise ValueError
            health = health_reply.json()
            if not isinstance(health, dict) or health.get("server_id", place_id) != place_id:
                raise ValueError
            version = health.get("model_stream")
            streams = type(version) is int and version == model_wire.VERSION and health.get("server_id") == place_id
            allowed = False
            if streams:
                me = await client.get("/api/devices/me", timeout=self._refresh_timeout)
                allowed = me.status == 200 and me.json().get("rights") == "all"
            models_reply = await client.get("/api/models", timeout=self._refresh_timeout)
            body = models_reply.json() if models_reply.status == 200 else {}
            raw_models = body.get("models") if isinstance(body, dict) else None
            if streams and not isinstance(raw_models, list):
                raise ValueError
            projects = []
            if health.get("os") != "windows" and (not streams or health.get("os") == "darwin"):
                reply = await client.get(f"/api/places/{THIS_MAC_ID}", timeout=self._refresh_timeout)
                if reply.status == 404:
                    reply = await client.get("/api/projects", timeout=self._refresh_timeout)
                if reply.status == 200:
                    projects = _normalize_remote_projects(reply.json().get("projects"))
        except (MacChannelError, OSError, ValueError, TypeError, AttributeError):
            if not self._is_stale_gen(place_id, gen):
                cache.state = "offline"
                cache.route = None
                cache.error = "Couldn’t reach this computer."  # words: draft
                cache.checked_at = utc_now()
            return
        if self.peers.get(place_id) is None or self._is_stale_gen(place_id, gen):
            return
        if isinstance(health.get("version"), str):
            cache.helper_version = health["version"]
        if isinstance(health.get("hostname"), str) and health["hostname"].strip():
            record.name = health["hostname"].strip()
        if health.get("os") in ("darwin", "linux", "windows"):
            record.os = cache.os = health["os"]
        if isinstance(health.get("arch"), str):
            cache.arch = health["arch"]
        if streams:
            models = _listed(raw_models)
            record.offers = models
        else:
            models = raw_models if isinstance(raw_models, list) else []
            record.offers = []
        cache.can_borrow = allowed
        cache.models = tag_models(models, place_id=place_id, place_name=record.name, remote=True)
        cache.projects = projects
        cache.state = "ready"
        cache.route = client.route
        cache.error = None
        cache.checked_at = utc_now()
        record.last_seen = cache.checked_at
        with suppress(ConfigError, OSError):
            self.peers.upsert(record)

    async def _refresh_ssh(self, place_id: str, gen: int) -> None:
        record = self.ssh_places.get(place_id)
        if record is None or self._is_stale_gen(place_id, gen):
            return
        cache = self._cache.setdefault(place_id, _PlaceCache(route="ssh"))
        try:
            report = await asyncio.wait_for(
                self._preflight_runner(
                    record.host,
                    timeout=self._refresh_timeout,
                    runner=self._ssh_runner,
                ),
                timeout=self._refresh_timeout,
            )
        except TimeoutError:
            if self.ssh_places.get(place_id) is None or self._is_stale_gen(place_id, gen):
                return
            cache.state = "needs_removal" if record.needs_removal else "offline"
            cache.error = f"Timed out checking {record.name}."  # words: draft
            cache.checked_at = utc_now()
            return
        except SshError as exc:
            if self.ssh_places.get(place_id) is None or self._is_stale_gen(place_id, gen):
                return
            cache.state = "needs_removal" if record.needs_removal else "offline"
            cache.error = words.clean_said(str(exc))
            cache.checked_at = utc_now()
            return
        if self.ssh_places.get(place_id) is None or self._is_stale_gen(place_id, gen):
            return
        record.os = report.os
        record.arch = report.arch
        record.helper_version = report.helper_version
        record.missing = list(report.missing)
        record.last_preflight = report.to_dict()
        with suppress(ConfigError, OSError):
            self.ssh_places.upsert(record)

        cache.route = "ssh"
        cache.os = report.os
        cache.arch = report.arch
        cache.helper_version = report.helper_version
        cache.missing = list(report.missing)
        cache.preflight = report.to_dict()
        cache.error = None
        cache.state = "needs_removal" if record.needs_removal else (
            "ready" if report.helper_version else "helper_missing"
        )
        cache.checked_at = utc_now()

        if (
            report.helper_version
            and not record.needs_removal
            and (self._stdio_factory is not None or self._ssh_runner is run_ssh)
        ):
            await self._refresh_ssh_metadata(place_id, record, cache, gen)

    async def _refresh_ssh_metadata(
        self,
        place_id: str,
        record: SshPlaceRecord,
        cache: _PlaceCache,
        gen: int,
    ) -> None:
        """Fetch models and projects over SSH stdio on a separate timeout budget from preflight."""
        stdio = await self._stdio_for(record)
        try:
            async with asyncio.timeout(self._refresh_timeout):
                await stdio.start()
                self._stdio_started.add(place_id)
                status, _, body = await stdio.request(
                    "GET", "/api/models", timeout=self._refresh_timeout
                )
                if self._is_stale_gen(place_id, gen):
                    return
                if status == 200:
                    parsed = json.loads(body)
                    raw_models = parsed.get("models") if isinstance(parsed, dict) else None
                    if isinstance(raw_models, list):
                        cache.models = tag_models(
                            raw_models,
                            place_id=place_id,
                            place_name=record.name,
                            remote=True,
                        )
                status, _, body = await stdio.request(
                    "GET", f"/api/places/{THIS_MAC_ID}", timeout=self._refresh_timeout
                )
                if status == 404:
                    status, _, body = await stdio.request(
                        "GET", "/api/projects", timeout=self._refresh_timeout
                    )
                if self._is_stale_gen(place_id, gen):
                    return
                if status == 200:
                    parsed = json.loads(body)
                    raw_projects = parsed.get("projects") if isinstance(parsed, dict) else None
                    cache.projects = _normalize_remote_projects(raw_projects)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("SSH metadata refresh failed for %s: %s", place_id, type(exc).__name__)
            await self._drop_stdio(place_id)
