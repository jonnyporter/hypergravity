"""Tests for Noise Initiator, MacClient, peers.json, /api/places*, remote models, and tunnels."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import shlex
import socket
import subprocess
import sys
import tarfile
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import pytest
import websockets.asyncio.server
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from hypergravity_server import __version__, words
from hypergravity_server.channel import CHUNK
from hypergravity_server.config import (
    ConfigError,
    ServerConfig,
    decode_key,
    get_peers_path,
    load_or_create_config,
    new_key,
)
from hypergravity_server.db import Database
from hypergravity_server.lifecycle import CommandRegistry
from hypergravity_server.main import create_app
from hypergravity_server.models import ModelInfo
from hypergravity_server.noise import Initiator, NoiseError, Responder, public
from hypergravity_server.places.bundle import (
    BundleSpec,
    PreflightReport,
    RemoveError,
    sha256_file,
)
from hypergravity_server.places.client import (
    MacChannelError,
    MacClient,
    PeerKeys,
    RelayLine,
    SocketLine,
    parse_pairing_uri,
)
from hypergravity_server.places.registry import (
    THIS_MAC_ID,
    PeerRecord,
    PeersStore,
    PlaceRegistry,
    SshPlacesStore,
    canonical_remote,
    match_projects_by_remote,
)
from hypergravity_server.places.ssh import SshError, SshResult
from hypergravity_server.places.tunnels import (
    MAX_TUNNELS_PER_PLACE,
    TunnelError,
    TunnelManager,
    build_ssh_tunnel_argv,
    parse_tunnel_port,
    validate_tunnel_port,
)
from hypergravity_server.platform import is_process_alive
from hypergravity_server.rights import route_scopes
from tests.phone import DoorPhone, Keys, Left
from tests.support.programs import private, shell_program
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient

VECTOR = Path(__file__).parents[2] / "tests/Channel/Tests/ChannelTests/vector.json"


@pytest.fixture(autouse=True)
def _a_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform == "win32":  # Nothing moves to a Windows computer yet, so nobody asks one for its projects.
        monkeypatch.setattr("hypergravity_server.pairing.normalize_os", lambda: "darwin")


@asynccontextmanager
async def _helper(
    tmp_path: Path,
    *,
    name: str = "db",
    lmstudio: MockLMStudioClient | None = None,
    fresh_config: bool = False,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, int]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    if fresh_config:
        config = ServerConfig(
            token=new_key(),
            server_id=str(uuid.uuid4()),
            default_workspace=str(tmp_path),
        )
    else:
        config = load_or_create_config()
        config.default_workspace = str(tmp_path)
    listener = free_socket()
    port = listener.getsockname()[1]
    models = lmstudio or MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config,
        db=Database(tmp_path / name),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=False,
        network=listener,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://mac",
            headers={"Authorization": f"Bearer {config.token}"},
        ) as mac:
            yield app, mac, port


def _make_bundle(tmp_path: Path, *, version: str = "2.0.0") -> BundleSpec:
    archive_path = tmp_path / f"bundle-{version}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        script = b"#!/bin/sh\necho ok\n"
        info = tarfile.TarInfo("bin/python")
        info.size = len(script)
        info.mode = 0o755
        archive.addfile(info, io.BytesIO(script))
    return BundleSpec(
        version=version,
        os="linux",
        arch="x86_64",
        archive_path=archive_path,
        sha256=sha256_file(archive_path),
    )


class _ThreadedEchoServer:
    """Runs TCP echo off the pytest event loop so synchronous TestClient calls cannot deadlock."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(32)
        self._sock.settimeout(0.2)
        self.port = int(self._sock.getsockname()[1])
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)

    def __enter__(self) -> _ThreadedEchoServer:
        self._accept_thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        with suppress(OSError):
            self._sock.close()
        self._accept_thread.join(timeout=2.0)
        for thread in self._threads:
            thread.join(timeout=1.0)

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            thread = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            self._threads.append(thread)
            thread.start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(2.0)
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(8192)
                except TimeoutError:
                    continue
                if not chunk:
                    return
                conn.sendall(chunk)
        except OSError:
            return
        finally:
            with suppress(OSError):
                conn.close()


def _peer_from_invite(uri: str, *, override_lan_url: str | None = None) -> PeerRecord:
    parsed = parse_pairing_uri(uri)
    return PeerRecord(
        server_id=str(parsed["server_id"]),
        name="Studio",
        own_key=new_key(),
        mac_key=str(parsed["mac"]),
        secret=str(parsed["invite"]),
        room_id=parsed["room_id"],
        client_proof=parsed["client_proof"],
        lan_url=override_lan_url or parsed["lan_url"],
        tailscale_url=parsed["tailscale_url"],
        relay_url=parsed["relay_url"],
    )


# ------------------------------------------------------------ Noise Initiator


def test_noise_initiator_matches_vector_and_keeps_state_on_failure() -> None:
    raw = json.loads(VECTOR.read_text(encoding="utf-8"))

    def decode(value: Any) -> Any:
        if isinstance(value, list):
            return [decode(item) for item in value]
        if isinstance(value, dict):
            return {k: bytes.fromhex(v) for k, v in value.items()}
        return bytes.fromhex(value)

    vec = {k: (v if k in ("source", "protocol_name") else decode(v)) for k, v in raw.items()}
    init = Initiator(
        X25519PrivateKey.from_private_bytes(vec["init_static"]),
        vec["init_remote_static"],
        vec["init_prologue"],
        vec["messages"][0]["payload"],
        ephemeral=X25519PrivateKey.from_private_bytes(vec["init_ephemeral"]),
    )
    assert init.message == vec["messages"][0]["ciphertext"]
    before_hash = init._state.hash
    with pytest.raises(NoiseError):
        init.finish(vec["init_psks"][0], b"\x00" * 10)
    assert init._state.hash == before_hash

    resp = Responder(
        X25519PrivateKey.from_private_bytes(vec["resp_static"]),
        vec["resp_prologue"],
        init.message,
    )
    answer, resp_chan = resp.answer(
        vec["resp_psks"][0],
        vec["messages"][1]["payload"],
        ephemeral=X25519PrivateKey.from_private_bytes(vec["resp_ephemeral"]),
    )
    bad_answer = bytes([answer[0] ^ 1]) + answer[1:]
    with pytest.raises(NoiseError):
        init.finish(vec["init_psks"][0], bad_answer)
    assert init._state.hash == before_hash

    payload, init_chan = init.finish(vec["init_psks"][0], answer)
    assert payload == vec["messages"][1]["payload"]
    assert init._state.hash == vec["handshake_hash"]
    assert resp.phone == public(X25519PrivateKey.from_private_bytes(vec["init_static"]))
    token = b"places"
    assert resp_chan.open(init_chan.seal(token)) == token


# ------------------------------------------------------------ MacClient


async def test_mac_client_direct_http_ws_and_bad_secret(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (app, mac, port):
        pair = await mac.post("/api/pairing", json={"kind": "mac", "rights": "all"})
        assert pair.status_code == 200
        record = _peer_from_invite(pair.json()["pairing_uri"], override_lan_url=f"http://127.0.0.1:{port}")
        async with MacClient.for_peer(
            own_key=record.own_key,
            mac_key=record.mac_key,
            secret=record.secret,
            lan_url=record.lan_url,
        ) as client:
            health = await client.get("/health")
            assert health.status == 200
            assert health.json()["server_id"] == app.state.config.server_id
            assert client.route == "lan"

            # Exercise multi-chunk upload (> CHUNK) over the Noise channel.
            # Spaces avoid pre-existing O(N^2) backtracking in files/hiding.py:_QUOTED_WITH_A_NAME.
            big_title = ("word " * ((CHUNK + 4096) // 5 + 1)).strip()
            assert len(big_title) > CHUNK
            created = await client.request(
                "POST",
                "/api/sessions",
                json_body={"workspace_path": str(tmp_path), "title": big_title},
                timeout=10.0,
            )
            assert created.status == 200
            assert created.json()["title"] == big_title
            session_id = created.json()["id"]

            # Exercise concurrent requests and WebSocket ping/pong.
            r1, r2 = await asyncio.gather(
                client.get("/api/devices/me"),
                client.get("/api/places"),
            )
            assert r1.status == 200 and r1.json()["kind"] == "mac"
            assert r2.status == 200 and r2.json()["places"][0]["id"] == THIS_MAC_ID

            async with await client.open_ws(f"/ws/sessions/{session_id}") as ws:
                await ws.send_json({"type": "ping"})
                assert await ws.receive_json() == {"type": "pong"}

        # Wrong secret must fail with not_known without retrying.
        bad = MacClient(
            PeerKeys(mac=decode_key(record.mac_key), secret=b"\x01" * 32),
            endpoints=[("lan", lambda: SocketLine(f"http://127.0.0.1:{port}"))],
        )
        with pytest.raises(MacChannelError) as exc_info:
            await bad.get("/health")
        assert exc_info.value.kind == "not_known"
        await bad.close()


async def test_relay_line_headers_control_frames_and_offline() -> None:
    seen_headers: dict[str, str] = {}
    seen_path: list[str] = []

    async def relay_handler(ws: Any) -> None:
        seen_path.append(ws.request.path)
        seen_headers["role"] = ws.request.headers.get("X-Wormhole-Role", "")
        seen_headers["auth"] = ws.request.headers.get("X-Wormhole-Auth", "")
        await ws.send(json.dumps({"type": "wormhole_peer", "online": True}))
        incoming = await ws.recv()
        await ws.send(incoming)
        await ws.send(json.dumps({"type": "wormhole_peer", "online": False}))
        with suppress(Exception):
            await asyncio.wait_for(ws.wait_closed(), timeout=2.0)

    async with websockets.asyncio.server.serve(relay_handler, "127.0.0.1", 0) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        proof = new_key()
        room = "room_0123456789abcdef"
        line = RelayLine(f"http://127.0.0.1:{port}", room, proof)
        await line.open()
        try:
            line.write(b"opaque-noise")
            await line.room()
            assert await line.read() == b"opaque-noise"
            with pytest.raises(MacChannelError) as exc_info:
                await line.read()
            assert exc_info.value.kind == "relay"
        finally:
            line.close()
    assert seen_path == [f"/v1/wormhole/{room}"]
    assert seen_headers == {"role": "client", "auth": proof}


# ------------------------------------------------------------ peers.json & canonical remotes


def test_peers_store_mode_0600_keyed_by_server_id_and_corrupt_check(tmp_path: Path) -> None:
    cfg = load_or_create_config()
    assert not cfg.devices
    store = PeersStore()
    assert store.path == get_peers_path()
    record = PeerRecord(
        server_id="peer-studio-1",
        name="Studio",
        own_key=new_key(),
        mac_key=new_key(),
        secret=new_key(),
        room_id="room_0123456789abcdef",
        client_proof=new_key(),
        lan_url="http://192.168.1.42:8765/",
        tailscale_url="http://100.64.0.12:8765",
        relay_url="https://oovra-relay.pages.dev",
    )
    store.upsert(record)
    assert private(store.path, 0o600)
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert list(raw.keys()) == ["peer-studio-1"]
    assert raw["peer-studio-1"]["lan_url"] == "http://192.168.1.42:8765"
    assert not cfg.devices

    reloaded = PeersStore(store.path)
    loaded = reloaded.load()
    assert loaded["peer-studio-1"].name == "Studio"
    assert reloaded.remove("peer-studio-1") is True
    assert reloaded.get("peer-studio-1") is None

    store.path.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ConfigError):
        PeersStore(store.path).load()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("git@github.com:Owner/Repo.git", "github.com/Owner/Repo"),
        ("https://user:pass@GitHub.com:443/Owner/Repo.git/", "github.com/Owner/Repo"),
        ("ssh://git@Example.COM:22/org/repo.git", "example.com/org/repo"),
        ("ssh://git@Example.COM:2222/org/repo.git", "example.com:2222/org/repo"),
        ("git://GitLab.com/group/sub/repo", "gitlab.com/group/sub/repo"),
        ("https://github.com/org/repo/", "github.com/org/repo"),
        ("file:///tmp/local/repo.git", None),
        ("", None),
        ("   ", None),
        ("not a remote", None),
    ],
)
def test_canonical_remote(raw: str, expected: str | None) -> None:
    assert canonical_remote(raw) == expected


def test_match_projects_by_remote_skips_no_remote_folders() -> None:
    local = [
        {"path": "/a/app", "remote": "git@github.com:Acme/App.git"},
        {"path": "/a/canon", "remote": "github.com/Acme/Canon", "canonical_remote": "github.com/Acme/Canon"},
        {"path": "/a/bad", "remote": "foo/bar"},
        {"path": "/a/port22", "remote": "github.com:22/Acme/Port"},
        {"path": "/a/local-only", "remote": None},
    ]
    remote = [
        {"path": "/b/app", "remote": "https://user@GITHUB.COM:443/Acme/App.git/"},
        {"path": "/b/canon", "remote": "github.com/Acme/Canon", "canonical_remote": "github.com/Acme/Canon"},
        {"path": "/b/bad", "remote": "foo/bar"},
        {"path": "/b/port22", "remote": "github.com:22/Acme/Port"},
        {"path": "/b/local-only", "remote": None},
    ]
    assert match_projects_by_remote(local, remote) == [
        {
            "canonical_remote": "github.com/Acme/App",
            "local_path": "/a/app",
            "remote_path": "/b/app",
        },
        {
            "canonical_remote": "github.com/Acme/Canon",
            "local_path": "/a/canon",
            "remote_path": "/b/canon",
        },
    ]


def _init_git_repo(path: Path, origin_url: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(path), "remote", "add", "origin", origin_url], check=True)
    return path.resolve()


# ------------------------------------------------------------ /api/places*, models, scopes


async def test_places_api_scopes_rights_caching_and_tagged_models(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (app, mac, port):
        expected = {
            "GET /api/places": "look",
            "GET /api/places/{place_id}": "look",
            "POST /api/places/mac": "mac_only",
            "POST /api/places/ssh": "mac_only",
            "POST /api/places/{place_id}/install": "mac_only",
            "DELETE /api/places/{place_id}/helper": "mac_only",
            "DELETE /api/places/{place_id}": "mac_only",
            "POST /api/places/{place_id}/ports": "all",
            "DELETE /api/places/{place_id}/ports/{tunnel_id}": "all",
            "WS /ws/places/tunnel/{port}": "all",
        }
        actual: dict[str, list[str]] = {}
        for route in app.routes:
            for method in getattr(route, "methods", ["WS"]):
                actual[f"{method} {route.path}"] = route_scopes(route)
        for key, scope in expected.items():
            assert actual[key] == [scope], key

        # Configure a second paired helper with one model, plus a slow hanging peer.
        remote_lm = MockLMStudioClient()

        async def _remote_models() -> list[ModelInfo]:
            return [ModelInfo(id="qwen3-32b", display_name="Qwen3 32B", loaded=True, state="loaded")]

        remote_lm.list_models = _remote_models  # type: ignore[method-assign]
        async with _helper(
            tmp_path / "remote", name="remote.db", lmstudio=remote_lm, fresh_config=True
        ) as (
            remote_app,
            remote_mac,
            remote_port,
        ):
            pair = await remote_mac.post("/api/pairing", json={"kind": "mac", "rights": "all"})
            studio = _peer_from_invite(
                pair.json()["pairing_uri"],
                override_lan_url=f"http://127.0.0.1:{remote_port}",
            )
            local_repo = _init_git_repo(tmp_path / "app-local", "git@github.com:Acme/App.git")
            remote_repo = _init_git_repo(
                tmp_path / "remote" / "app-remote",
                "https://github.com/Acme/App.git",
            )
            assert (
                await mac.post("/api/sessions", json={"workspace_path": str(local_repo)})
            ).status_code == 200
            assert (
                await remote_mac.post("/api/sessions", json={"workspace_path": str(remote_repo)})
            ).status_code == 200
            await app.state.places._refresh_this_mac()
            await remote_app.state.places._refresh_this_mac()
            app.state.places.add_peer(studio)

            class HangingClient:
                route = None

                async def get(self, _path: str, *, timeout: float = 3.0) -> Any:
                    await asyncio.sleep(5.0)

                async def close(self) -> None:
                    pass

            slow_peer = PeerRecord(
                server_id="slow-peer",
                name="Sleepy",
                own_key=new_key(),
                mac_key=new_key(),
                secret=new_key(),
                lan_url="http://127.0.0.1:9",
            )
            app.state.places._refresh_timeout = 1.0
            app.state.places.add_peer(slow_peer)
            app.state.places._peer_clients["slow-peer"] = HangingClient()  # type: ignore[assignment]

            # GET /api/places returns immediately without blocking on Sleepy.
            res = await asyncio.wait_for(mac.get("/api/places"), timeout=0.5)
            assert res.status_code == 200
            body = res.json()["places"]
            assert body[0]["id"] == THIS_MAC_ID
            assert {item["id"] for item in body} == {THIS_MAC_ID, studio.server_id, "slow-peer"}
            # Ensure secrets never appear in API responses.
            serialized = json.dumps(body)
            for secret_val in (studio.own_key, studio.mac_key, studio.secret, slow_peer.own_key):
                assert secret_val not in serialized

            await app.state.places.wait_refreshes()
            after = {item["id"]: item for item in (await mac.get("/api/places")).json()["places"]}
            assert after[studio.server_id]["state"] == "ready"
            assert after[studio.server_id]["route"] == "lan"
            assert after[studio.server_id]["models"][0]["place_id"] == studio.server_id
            assert after[studio.server_id]["models"][0]["place_name"] == after[studio.server_id]["name"]
            assert after[studio.server_id]["models"][0]["label"].startswith("Qwen3 32B, ")
            assert after["slow-peer"]["state"] == "offline"
            assert after[studio.server_id]["helper_version"] == remote_app.version
            studio_detail = (await mac.get(f"/api/places/{studio.server_id}")).json()
            assert studio_detail["matched_projects"] == [
                {
                    "canonical_remote": "github.com/Acme/App",
                    "local_path": str(local_repo),
                    "remote_path": str(remote_repo),
                }
            ]

            # Rights enforcement on paired phones.
            for rights in ("look", "answer", "all"):
                p = await mac.post("/api/pairing", json={"kind": "phone", "rights": rights})
                phone = await DoorPhone.connect(Keys.from_code(p.json()["pairing_uri"]), port)
                try:
                    assert (await phone.get("/api/places")).status == 200
                    assert (await phone.get(f"/api/places/{studio.server_id}")).status == 200
                    assert (await phone.request("POST", "/api/places/ssh", json={"host": "box"})).status == 403
                    assert (await phone.request("POST", f"/api/places/{studio.server_id}/install", json={"confirmed": True})).status == 403
                    assert (await phone.request("DELETE", f"/api/places/{studio.server_id}/helper?confirmed=true")).status == 403
                    assert (await phone.request("DELETE", f"/api/places/{studio.server_id}")).status == 403
                    tunnel_status = (await phone.request("POST", f"/api/places/{studio.server_id}/ports", json={"port": 5173})).status
                    if rights in ("look", "answer"):
                        assert tunnel_status == 403
                        assert (await phone.request("DELETE", f"/api/places/{studio.server_id}/ports/t1")).status == 403
                    else:
                        assert tunnel_status != 403
                finally:
                    await phone.leave()

            # Cannot forget this_mac; forgetting studio removes it from peers.json.
            assert (await mac.delete(f"/api/places/{THIS_MAC_ID}")).status_code == 400
            assert (await mac.delete(f"/api/places/{studio.server_id}")).status_code == 200
            assert (await mac.get(f"/api/places/{studio.server_id}")).status_code == 404
            assert PeersStore().load().get(studio.server_id) is None


async def test_ssh_places_add_install_remove_and_host_key_refusal(tmp_path: Path) -> None:
    bundle = _make_bundle(tmp_path)
    async with _helper(tmp_path) as (app, mac, _port):
        remove_mode = {"fail": False}

        async def fake_preflight(host: str, *, timeout: float = 20.0, runner: Any = None) -> PreflightReport:
            if host == "unknown-host":
                raise SshError(
                    "Host key for unknown-host wasn’t accepted.",
                    kind="host_key",
                    returncode=255,
                )
            return PreflightReport(
                os="linux",
                arch="x86_64",
                python_version="3.12.4",
                git_version="2.45.0",
                free_disk_gb=20.0,
                helper_version=None,
                missing=["Codex"],
                supported=True,
            )

        async def fake_ssh(
            host: str,
            command: str,
            *,
            stdin_data: bytes | None = None,
            timeout: float = 30.0,
        ) -> SshResult:
            if remove_mode["fail"]:
                return SshResult(returncode=255, stdout=b"", stderr="connection lost")
            return SshResult(returncode=0, stdout=b"", stderr="")

        app.state.places._preflight_runner = fake_preflight
        app.state.places._ssh_runner = fake_ssh

        # Unknown host key is refused and not persisted.
        bad = await mac.post("/api/places/ssh", json={"host": "unknown-host"})
        assert bad.status_code == 403
        assert app.state.places.ssh_places.all() == {}

        # Invalid host fails validation.
        assert (await mac.post("/api/places/ssh", json={"host": "-oProxyCommand=bad"})).status_code == 400

        # Valid SSH host saves with mode 0600.
        added = await mac.post("/api/places/ssh", json={"host": "build-box", "name": "Build Box"})
        assert added.status_code == 200
        place_id = added.json()["id"]
        assert added.json()["state"] == "helper_missing"
        assert private(app.state.places.ssh_places.path, 0o600)

        # Install requires confirmed=true and returns confirm facts.
        unconfirmed = await mac.post(f"/api/places/{place_id}/install", json={"confirmed": False})
        assert unconfirmed.status_code == 409
        assert unconfirmed.json()["confirm"]["opens_ports"] is False

        installed = await mac.post(
            f"/api/places/{place_id}/install",
            json={
                "confirmed": True,
                "bundle_path": str(bundle.archive_path),
                "sha256": bundle.sha256,
                "version": bundle.version,
                "os": bundle.os,
                "arch": bundle.arch,
            },
        )
        assert installed.status_code == 200
        assert installed.json()["state"] == "ready"
        assert installed.json()["helper_version"] == "2.0.0"

        # Failed remove marks needs_removal.
        assert (await mac.delete(f"/api/places/{place_id}/helper")).status_code == 409
        remove_mode["fail"] = True
        failed_rm = await mac.delete(f"/api/places/{place_id}/helper?confirmed=true")
        assert failed_rm.status_code == 502
        detail = (await mac.get(f"/api/places/{place_id}")).json()
        assert detail["state"] == "needs_removal"
        assert detail["needs_removal"] is True

        # Successful remove clears helper_version and needs_removal.
        remove_mode["fail"] = False
        ok_rm = await mac.delete(f"/api/places/{place_id}/helper?confirmed=true")
        assert ok_rm.status_code == 200
        assert ok_rm.json()["state"] == "helper_missing"
        assert ok_rm.json()["needs_removal"] is False
        assert ok_rm.json()["helper_version"] is None


# ------------------------------------------------------------ tunnels


def test_ssh_tunnel_argv_and_port_validation() -> None:
    argv = build_ssh_tunnel_argv("build-box", 55000, 5173)
    assert argv[1] == "-N"
    assert "-o" in argv
    pairs = set(zip(argv, argv[1:]))
    assert ("-o", "BatchMode=yes") in pairs
    assert ("-o", "StrictHostKeyChecking=yes") in pairs
    assert ("-o", "ExitOnForwardFailure=yes") in pairs
    assert ("-L", "127.0.0.1:55000:127.0.0.1:5173") in pairs
    assert argv[-2:] == ["--", "build-box"]

    for bad_port in (True, False, 0, -1, 22, 1023, 65536, "5173"):
        with pytest.raises(TunnelError):
            validate_tunnel_port(bad_port)
    with pytest.raises(TunnelError) as blocked:
        validate_tunnel_port(8765, blocked_port=8765)
    assert blocked.value.status_code == 403

    for bad_raw in ("0", "80", "5173 ", "+5173", "5_173", "missing", "70000"):
        with pytest.raises(TunnelError):
            parse_tunnel_port(bad_raw)
    assert parse_tunnel_port("5173") == 5173


async def test_tunnel_ws_blocks_cfg_port_and_forwards_binary(tmp_path: Path) -> None:
    with _ThreadedEchoServer() as echo:
        echo_port = echo.port
        async with _helper(tmp_path) as (app, mac, port):
            cfg_port = app.state.config.port
            headers = {"Authorization": f"Bearer {app.state.config.token}"}
            local = ("127.0.0.1", 50000)

            # cfg.port is strictly blocked on WS /ws/places/tunnel/{port}.
            client = TestClient(app, client=local)
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with client.websocket_connect(f"/ws/places/tunnel/{cfg_port}", headers=headers):
                    pass
            assert exc_info.value.code == 4403

            # Non-numeric and privileged ports are blocked.
            with pytest.raises(WebSocketDisconnect) as bad_info:
                with client.websocket_connect("/ws/places/tunnel/80", headers=headers):
                    pass
            assert bad_info.value.code == 4400

            # Arbitrary non-UTF-8 binary payload round-trips cleanly as base64 text.
            raw_bytes = b"\x00\xff\xfe\x01hello-preview\x80\x81"
            with client.websocket_connect(f"/ws/places/tunnel/{echo_port}", headers=headers) as ws:
                ws.send_text(base64.b64encode(raw_bytes).decode("ascii"))
                echoed = base64.b64decode(ws.receive_text().encode("ascii"), validate=True)
                assert echoed == raw_bytes

            # look and answer rights are rejected on WS /ws/places/tunnel/{port}.
            for denied_rights in ("look", "answer"):
                p = await mac.post("/api/pairing", json={"kind": "phone", "rights": denied_rights})
                phone = await DoorPhone.connect(Keys.from_code(p.json()["pairing_uri"]), port)
                try:
                    with pytest.raises(Left, match="4403"):
                        await phone.websocket(f"/ws/places/tunnel/{echo_port}")
                finally:
                    await phone.leave()


async def test_paired_mac_tunnel_end_to_end_limits_and_cleanup(tmp_path: Path) -> None:
    with _ThreadedEchoServer() as echo:
        echo_port = echo.port
        async with _helper(tmp_path) as (app, mac, _port):
            async with _helper(tmp_path / "remote", name="remote.db", fresh_config=True) as (
                remote_app,
                remote_mac,
                remote_port,
            ):
                remote_app.state.config.port = 9876
                pair = await remote_mac.post("/api/pairing", json={"kind": "mac", "rights": "all"})
                studio = _peer_from_invite(
                    pair.json()["pairing_uri"],
                    override_lan_url=f"http://127.0.0.1:{remote_port}",
                )
                app.state.places.add_peer(studio)

                # Reject bool, privileged, wildcard, and remote helper's own port.
                for payload, status in (
                    ({"port": True}, 422),
                    ({"port": 0}, 400),
                    ({"port": 22}, 400),
                    ({"port": 65536}, 400),
                    ({"port": remote_port}, 403),
                ):
                    res = await mac.post(f"/api/places/{studio.server_id}/ports", json=payload)
                    assert res.status_code == status, payload

                # Remote cfg.port (9876) is also blocked by the remote WS route even if different from door port.
                blocked_remote = await mac.post(f"/api/places/{studio.server_id}/ports", json={"port": 9876})
                assert blocked_remote.status_code == 403

                created_session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
                opened = await mac.post(
                    f"/api/places/{studio.server_id}/ports",
                    json={"port": echo_port, "session_id": created_session},
                )
                assert opened.status_code == 200, opened.text
                tunnel = opened.json()
                assert tunnel["local_url"].startswith("http://127.0.0.1:")

                # Round-trip non-UTF-8 binary data through the Noise-backed tunnel.
                payload = b"\x00\x01\xfe\xfftunnel-bytes" * 300
                reader, writer = await asyncio.open_connection("127.0.0.1", tunnel["local_port"])
                writer.write(payload)
                await writer.drain()
                writer.write_eof()
                received = await asyncio.wait_for(reader.readexactly(len(payload)), timeout=5.0)
                assert received == payload
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()

                # Enforce max 4 open tunnels per place.
                extra_ids: list[str] = []
                for _ in range(MAX_TUNNELS_PER_PLACE - 1):
                    r = await mac.post(f"/api/places/{studio.server_id}/ports", json={"port": echo_port})
                    assert r.status_code == 200
                    extra_ids.append(r.json()["id"])
                fifth = await mac.post(f"/api/places/{studio.server_id}/ports", json={"port": echo_port})
                assert fifth.status_code == 409

                # Deleting the session closes the session-bound tunnel.
                assert (await mac.delete(f"/api/sessions/{created_session}")).status_code == 200
                assert (
                    await mac.delete(f"/api/places/{studio.server_id}/ports/{tunnel['id']}")
                ).status_code == 404

                # Close remaining tunnels via DELETE.
                for tid in extra_ids:
                    assert (
                        await mac.delete(f"/api/places/{studio.server_id}/ports/{tid}")
                    ).status_code == 200


async def test_ssh_tunnel_process_flags_and_cleanup(tmp_path: Path) -> None:
    patience = 20.0 if sys.platform == "win32" else 2.0
    # Git Bash counts its programs in its own way.
    own_number = "cat /proc/$$/winpid" if sys.platform == "win32" else "echo $$"
    record_file = tmp_path / "argv.txt"
    fake_ssh = shell_program(
        tmp_path / "fake-ssh",
        f"printf '%s\\n' \"$@\" > {shlex.quote(record_file.as_posix())}\n"
        "sleep 0.35\n"
        "echo 'debug1: Local forwarding listening on 127.0.0.1 port 55000.' >&2\n"
        "trap 'exit 0' TERM INT\n"
        "sleep 30\n",
    )

    failing_ssh = shell_program(
        tmp_path / "fail-ssh",
        "sleep 0.35\n"
        "echo 'Host key verification failed.' >&2\n"
        "exit 255\n",
    )

    short_lived_ssh = shell_program(
        tmp_path / "short-ssh",
        "echo 'debug1: Local forwarding listening on 127.0.0.1 port 55001.' >&2\n"
        "sleep 0.4\n"
        "exit 1\n",
    )

    pid_file = tmp_path / "slow.pid"
    slow_ssh = shell_program(
        tmp_path / "slow-ssh",
        f"{own_number} > {shlex.quote(pid_file.as_posix())}\n"
        "sleep 30\n",
    )

    async def fake_preflight(host: str, *, timeout: float = 20.0, runner: Any = None) -> PreflightReport:
        return PreflightReport(os="linux", arch="x86_64", python_version="3.12.0", git_version="2.44.0", supported=True)

    cmd_registry = CommandRegistry.shared()
    old_cmd_path = cmd_registry.path
    cmd_registry.use_file_for(tmp_path / "commands.db")

    cfg = ServerConfig(token=new_key(), port=8765)
    registry = PlaceRegistry(config=cfg, preflight_runner=fake_preflight)
    await registry.add_ssh_place("build-box")
    place_id = "ssh:build-box"

    try:
        manager = TunnelManager(
            registry, own_port=8765, ssh_binary=str(fake_ssh), start_grace_seconds=patience
        )
        tunnel = await manager.open_tunnel(place_id, 5173)
        try:
            args = record_file.read_text(encoding="utf-8").splitlines()
            assert args[0] == "-N"
            assert "-v" in args
            assert "BatchMode=yes" in args
            assert "StrictHostKeyChecking=yes" in args
            assert "ExitOnForwardFailure=yes" in args
            assert f"127.0.0.1:{tunnel['local_port']}:127.0.0.1:5173" in args
            assert args[-2:] == ["--", "build-box"]
            active_proc = manager._tunnels[tunnel["id"]].process
            assert active_proc is not None
            assert active_proc.pid in cmd_registry._running
        finally:
            assert await manager.close_tunnel(place_id, tunnel["id"]) is True
        deadline = time.monotonic() + patience
        while active_proc.pid in cmd_registry._running and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert active_proc.pid not in cmd_registry._running

        # Delayed host-key failure (> old 0.25 s grace) still returns 403 and frees slot.
        fail_manager = TunnelManager(
            registry, own_port=8765, ssh_binary=str(failing_ssh), start_grace_seconds=patience
        )
        with pytest.raises(TunnelError) as exc_info:
            await fail_manager.open_tunnel(place_id, 5173)
        assert exc_info.value.status_code == 403
        assert fail_manager._tunnels == {}
        assert fail_manager._pending_by_place == {}

        # Exiting after reporting ready evicts the dead tunnel from _tunnels.
        evict_manager = TunnelManager(
            registry, own_port=8765, ssh_binary=str(short_lived_ssh), start_grace_seconds=patience
        )
        evicted = await evict_manager.open_tunnel(place_id, 5173)
        deadline = time.monotonic() + patience
        while evicted["id"] in evict_manager._tunnels and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert evicted["id"] not in evict_manager._tunnels

        # Cancelling while opening kills the subprocess and clears CommandRegistry.
        cancel_manager = TunnelManager(
            registry, own_port=8765, ssh_binary=str(slow_ssh), start_grace_seconds=patience + 3
        )
        open_task = asyncio.create_task(cancel_manager.open_tunnel(place_id, 5173))
        deadline = time.monotonic() + patience
        while not (pid_file.exists() and pid_file.read_text()) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert pid_file.exists()
        slow_pid = int(pid_file.read_text(encoding="utf-8").strip())
        open_task.cancel()
        with suppress(asyncio.CancelledError):
            await open_task
        deadline = time.monotonic() + patience
        while time.monotonic() < deadline:
            if not is_process_alive(slow_pid):
                break
            await asyncio.sleep(0.02)
        assert not is_process_alive(slow_pid)
        assert cancel_manager._pending_by_place == {}
        deadline = time.monotonic() + patience
        while slow_pid in cmd_registry._running and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert slow_pid not in cmd_registry._running
    finally:
        cmd_registry.path = old_cmd_path
        await registry.close()


async def test_paired_mac_tunnel_closes_with_active_client_socket(tmp_path: Path) -> None:
    with _ThreadedEchoServer() as echo:
        async with _helper(tmp_path) as (app, mac, _port):
            async with _helper(tmp_path / "remote", name="remote.db", fresh_config=True) as (
                _remote_app,
                remote_mac,
                remote_port,
            ):
                pair = await remote_mac.post("/api/pairing", json={"kind": "mac", "rights": "all"})
                studio = _peer_from_invite(
                    pair.json()["pairing_uri"],
                    override_lan_url=f"http://127.0.0.1:{remote_port}",
                )
                app.state.places.add_peer(studio)

                opened = await mac.post(
                    f"/api/places/{studio.server_id}/ports",
                    json={"port": echo.port},
                )
                assert opened.status_code == 200
                tunnel = opened.json()

                # Keep the client socket open with no EOF before deleting the tunnel.
                reader, writer = await asyncio.open_connection("127.0.0.1", tunnel["local_port"])
                try:
                    writer.write(b"keep-open")
                    await writer.drain()
                    assert await asyncio.wait_for(reader.readexactly(9), timeout=2.0) == b"keep-open"
                    deleted = await asyncio.wait_for(
                        mac.delete(f"/api/places/{studio.server_id}/ports/{tunnel['id']}"),
                        timeout=2.0,
                    )
                    assert deleted.status_code == 200
                    with suppress(ConnectionResetError, OSError):
                        assert await asyncio.wait_for(reader.read(64), timeout=2.0) == b""
                finally:
                    writer.close()
                    with suppress(OSError):
                        await writer.wait_closed()


async def test_mac_client_open_any_splits_timeout_for_fallback(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (_app, mac, port):
        pair = await mac.post("/api/pairing", json={"kind": "mac", "rights": "all"})
        record = _peer_from_invite(
            pair.json()["pairing_uri"],
            override_lan_url=f"http://127.0.0.1:{port}",
        )

        class HangingLine:
            def __init__(self) -> None:
                self.closed = False

            async def open(self) -> None:
                await asyncio.sleep(5.0)

            def write(self, data: bytes) -> None:
                pass

            async def room(self) -> None:
                pass

            async def read(self) -> bytes:
                await asyncio.sleep(5.0)
                return b""

            def close(self) -> None:
                self.closed = True

        lan_line = HangingLine()
        ts_line = HangingLine()
        client = MacClient(
            PeerKeys(mac=decode_key(record.mac_key), secret=decode_key(record.secret)),
            endpoints=[
                ("lan", lambda: lan_line),
                ("tailscale", lambda: ts_line),
                ("relay", lambda: SocketLine(f"http://127.0.0.1:{port}")),
            ],
        )
        try:
            await asyncio.wait_for(client.connect(timeout=1.2), timeout=2.5)
            assert client.route == "relay"
            assert lan_line.closed is True
            assert ts_line.closed is True
        finally:
            await client.close()


async def test_mac_client_cancellation_closes_line_and_ws_stream() -> None:
    entered_read = asyncio.Event()

    class BlockingReadLine:
        def __init__(self) -> None:
            self.closed = False

        async def open(self) -> None:
            pass

        def write(self, data: bytes) -> None:
            pass

        async def room(self) -> None:
            pass

        async def read(self) -> bytes:
            entered_read.set()
            await asyncio.Event().wait()
            return b""

        def close(self) -> None:
            self.closed = True

    line = BlockingReadLine()
    client = MacClient(
        PeerKeys(mac=decode_key(new_key()), secret=decode_key(new_key())),
        endpoints=[("lan", lambda: line)],
    )
    connect_task = asyncio.create_task(client.connect(timeout=5.0))
    await asyncio.wait_for(entered_read.wait(), timeout=2.0)
    await client.disconnect()
    with suppress(asyncio.CancelledError, MacChannelError):
        await connect_task
    assert line.closed is True

    # Simulate cancelling open_ws while waiting for the W ack frame.
    sent: list[tuple[bytes, int, bytes]] = []
    client._line = line  # type: ignore[assignment]
    client._noise = object()  # type: ignore[assignment]

    def fake_put(kind: bytes, number: int, data: bytes = b"") -> None:
        sent.append((kind, number, data))

    client._put = fake_put  # type: ignore[method-assign]
    ws_task = asyncio.create_task(client.open_ws("/ws/sessions/test", timeout=5.0))
    await asyncio.sleep(0.05)
    assert len(client._streams) == 1
    assert sent[0][0] == b"W"
    ws_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await ws_task
    assert client._streams == {}
    assert sent[-1][0] == b"X"


async def test_refresh_peer_falls_back_to_api_projects_on_404(tmp_path: Path) -> None:
    cfg = ServerConfig(token=new_key(), port=8765)
    record = PeerRecord(
        server_id="peer-old",
        name="Older",
        own_key=new_key(),
        mac_key=new_key(),
        secret=new_key(),
        lan_url="http://127.0.0.1:9",
    )

    class Reply:
        def __init__(self, status: int, data: dict[str, Any]) -> None:
            self.status = status
            self._data = data

        def json(self) -> dict[str, Any]:
            return self._data

    class OldPeerClient:
        route = "lan"

        async def get(self, path: str, *, timeout: float = 3.0) -> Reply:
            if path == "/health":
                return Reply(200, {"version": "1.0.0", "hostname": "Older"})
            if path == "/api/models":
                return Reply(200, {"models": []})
            if path == f"/api/places/{THIS_MAC_ID}":
                return Reply(404, {})
            if path == "/api/projects":
                return Reply(200, {"projects": [{"path": "/remote/app", "name": "app"}]})
            raise AssertionError(path)

        async def close(self) -> None:
            pass

    registry = PlaceRegistry(
        config=cfg,
        peers_store=PeersStore(tmp_path / "peers.json"),
        client_factory=lambda _rec: OldPeerClient(),  # type: ignore[arg-type,return-value]
    )
    registry.add_peer(record)
    await registry.list_places(refresh=True)
    await registry.wait_refreshes()
    detail = await registry.get_place("peer-old")
    assert detail is not None
    assert detail["state"] == "ready"
    assert detail["projects"] == [
        {"path": "/remote/app", "name": "app", "remote": None, "canonical_remote": None}
    ]
    await registry.close()


async def test_ssh_registry_replaces_dead_stdio_and_splits_timeout(tmp_path: Path) -> None:
    created: list[Any] = []
    timing = {"preflight_delay": 0.0, "stdio_delay": 0.0}

    class FakeStdio:
        def __init__(self, version_tag: str) -> None:
            self.version_tag = version_tag
            self.is_running = False
            self.closed = False

        async def start(self) -> None:
            self.is_running = True

        async def request(
            self,
            method: str,
            path: str,
            *,
            timeout: float = 3.0,
        ) -> tuple[int, dict[str, str], bytes]:
            if timing["stdio_delay"]:
                await asyncio.sleep(timing["stdio_delay"])
            if path == "/api/models":
                body = json.dumps({"models": [{"id": self.version_tag, "display_name": self.version_tag}]})
                return 200, {}, body.encode("utf-8")
            if path == f"/api/places/{THIS_MAC_ID}":
                return 200, {}, json.dumps({"projects": []}).encode("utf-8")
            return 404, {}, b"{}"

        async def close(self) -> None:
            self.is_running = False
            self.closed = True

    def make_stdio(_place: Any) -> Any:
        client = FakeStdio(f"m{len(created) + 1}")
        created.append(client)
        return client

    async def fake_preflight(host: str, *, timeout: float = 20.0, runner: Any = None) -> PreflightReport:
        if timing["preflight_delay"]:
            await asyncio.sleep(timing["preflight_delay"])
        return PreflightReport(
            os="linux",
            arch="x86_64",
            python_version="3.12.0",
            git_version="2.44.0",
            helper_version="2.0.0",
            supported=True,
        )

    cfg = ServerConfig(token=new_key(), port=8765)
    registry = PlaceRegistry(
        config=cfg,
        ssh_store=SshPlacesStore(tmp_path / "ssh_places.json"),
        stdio_factory=make_stdio,
        preflight_runner=fake_preflight,
        refresh_timeout=0.6,
    )
    added = await registry.add_ssh_place("build-box")
    place_id = added["id"]

    await registry.list_places(refresh=True)
    await registry.wait_refreshes()
    assert len(created) == 1
    first = await registry.get_place(place_id)
    assert first is not None and first["models"][0]["id"] == "m1"

    # Simulate dead stdio process; next refresh must close and replace it.
    created[0].is_running = False
    await registry.list_places(refresh=True)
    await registry.wait_refreshes()
    assert len(created) == 2
    assert created[0].closed is True
    second = await registry.get_place(place_id)
    assert second is not None and second["models"][0]["id"] == "m2"

    # Preflight (0.4 s) + stdio (0.4 s) exceeds 0.6 s shared budget, yet stays ready.
    timing["preflight_delay"] = 0.4
    timing["stdio_delay"] = 0.4
    await registry.list_places(refresh=True)
    await registry.wait_refreshes()
    third = await registry.get_place(place_id)
    assert third is not None and third["state"] == "ready"
    assert third["models"][0]["id"] == "m2"

    # Stdio timing out alone does not mark a passing preflight offline.
    timing["preflight_delay"] = 0.0
    timing["stdio_delay"] = 1.2
    await registry.list_places(refresh=True)
    await registry.wait_refreshes()
    fourth = await registry.get_place(place_id)
    assert fourth is not None and fourth["state"] == "ready"
    await registry.close()


async def test_tunnel_manager_does_not_block_unrelated_places_or_sessions() -> None:
    cfg = ServerConfig(token=new_key(), port=8765)
    registry = PlaceRegistry(config=cfg)
    for pid in ("slow", "fast"):
        registry.add_peer(
            PeerRecord(
                server_id=pid,
                name=pid,
                own_key=new_key(),
                mac_key=new_key(),
                secret=new_key(),
                lan_url="http://127.0.0.1:9",
            )
        )

    entered = asyncio.Event()
    release = asyncio.Event()

    class DummyWs:
        async def close(self) -> None:
            pass

    class SlowClient:
        async def open_ws(self, _path: str, *, timeout: float = 5.0) -> DummyWs:
            entered.set()
            await release.wait()
            return DummyWs()

        async def close(self) -> None:
            pass

    class FastClient:
        async def open_ws(self, _path: str, *, timeout: float = 5.0) -> DummyWs:
            return DummyWs()

        async def close(self) -> None:
            pass

    registry._peer_clients["slow"] = SlowClient()  # type: ignore[assignment]
    registry._peer_clients["fast"] = FastClient()  # type: ignore[assignment]
    manager = TunnelManager(registry, own_port=8765)
    try:
        open_slow = asyncio.create_task(manager.open_tunnel("slow", 5173, session_id="s-slow"))
        await asyncio.wait_for(entered.wait(), timeout=2.0)

        fast_tunnel = await asyncio.wait_for(
            manager.open_tunnel("fast", 5173, session_id="s-fast"), timeout=1.0
        )
        assert fast_tunnel["place_id"] == "fast"
        assert await asyncio.wait_for(manager.close_for_session("s-fast"), timeout=1.0) == 1
        assert await asyncio.wait_for(manager.close_for_place("slow"), timeout=1.0) == 0

        release.set()
        with pytest.raises(TunnelError) as exc_info:
            await open_slow
        assert exc_info.value.status_code == 409
        assert manager._tunnels == {}
        assert manager._pending_by_place == {}
    finally:
        await manager.close_all()
        await registry.close()


async def test_ssh_install_and_remove_cancel_in_flight_refresh(tmp_path: Path) -> None:
    bundle = _make_bundle(tmp_path)
    state: dict[str, Any] = {
        "helper_version": None,
        "block_next": False,
        "entered": asyncio.Event(),
        "release": asyncio.Event(),
    }

    async def fake_preflight(host: str, *, timeout: float = 20.0, runner: Any = None) -> PreflightReport:
        reported_version = state["helper_version"]
        if state["block_next"]:
            state["entered"].set()
            await state["release"].wait()
        return PreflightReport(
            os="linux",
            arch="x86_64",
            python_version="3.12.0",
            git_version="2.44.0",
            helper_version=reported_version,
            supported=True,
        )

    async def fake_ssh(
        host: str,
        command: str,
        *,
        stdin_data: bytes | None = None,
        timeout: float = 30.0,
    ) -> SshResult:
        return SshResult(returncode=0, stdout=b"", stderr="")

    store_path = tmp_path / "ssh_places.json"
    cfg = ServerConfig(token=new_key(), port=8765)
    registry = PlaceRegistry(
        config=cfg,
        ssh_store=SshPlacesStore(store_path),
        preflight_runner=fake_preflight,
        ssh_runner=fake_ssh,
        refresh_timeout=5.0,
    )
    added = await registry.add_ssh_place("build-box")
    place_id = added["id"]
    assert added["state"] == "helper_missing"

    # Start stale preflight (helper_version=None), install 2.0.0 mid-flight, release stale preflight.
    state["block_next"] = True
    await registry.list_places(refresh=True)
    await asyncio.wait_for(state["entered"].wait(), timeout=2.0)
    installed = await registry.install_helper(place_id, bundle=bundle, confirmed=True)
    assert installed["helper_version"] == "2.0.0"
    state["release"].set()
    await registry.wait_refreshes()
    await asyncio.sleep(0)
    detail = await registry.get_place(place_id)
    assert detail is not None
    assert detail["helper_version"] == "2.0.0"
    assert detail["state"] == "ready"
    reloaded = SshPlacesStore(store_path)
    reloaded.load()
    assert reloaded.get(place_id).helper_version == "2.0.0"  # type: ignore[union-attr]

    # Start stale preflight (helper_version="2.0.0"), remove mid-flight, release stale preflight.
    state["helper_version"] = "2.0.0"
    state["entered"] = asyncio.Event()
    state["release"] = asyncio.Event()
    await registry.list_places(refresh=True)
    await asyncio.wait_for(state["entered"].wait(), timeout=2.0)
    removed = await registry.remove_helper(place_id, confirmed=True)
    assert removed["helper_version"] is None
    state["release"].set()
    await registry.wait_refreshes()
    await asyncio.sleep(0)
    detail_after = await registry.get_place(place_id)
    assert detail_after is not None
    assert detail_after["helper_version"] is None
    assert detail_after["state"] == "helper_missing"
    reloaded.load()
    assert reloaded.get(place_id).helper_version is None  # type: ignore[union-attr]
    await registry.close()

async def test_mac_invitation_is_never_echoed(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (app, mac, _):
        async with _helper(tmp_path / "other", name="other.db", fresh_config=True) as (_, other, _):
            invite = await other.post("/api/pairing", json={"kind": "mac", "rights": "look"})
            uri = invite.json()["pairing_uri"]
            parsed = parse_pairing_uri(uri)
            for link, expected in [(uri, 200), (uri, 400), ("invalid", 400)]:
                result = await mac.post("/api/places/mac", json={"uri": link})
                assert result.status_code == expected
                assert parsed["invite"] not in result.text
            assert app.state.places.get_peer(parsed["server_id"]) is not None


async def test_windows_preflight_never_installs_or_adds_ssh(tmp_path: Path) -> None:
    from hypergravity_server.places.bundle import parse_preflight

    report = parse_preflight("os=MINGW64_NT-10.0\narch=x86_64\n")
    assert report.os == "windows" and not report.supported

    async def preflight(host: str, **kwargs: Any) -> PreflightReport:
        return report

    async with _helper(tmp_path) as (app, mac, _):
        registry = app.state.places
        registry._preflight_runner = preflight
        reply = await mac.post("/api/places/ssh", json={"host": "tower"})
        assert reply.status_code == 400 and "pairing link" in reply.text
        assert not registry.ssh_places.all()
