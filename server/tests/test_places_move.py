"""Tests for fenced atomic session moves, secret scrubbing, Git history blocking, and write locks."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import sqlite3
import sys
import subprocess
import tarfile
import threading
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from hypergravity_server import words
from hypergravity_server.config import ServerConfig, get_config_path, new_key, save_config
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files.asked import _Pending
from hypergravity_server.files.pages import Place, _Deleted
from hypergravity_server.files.spots import Spot
from hypergravity_server.main import create_app, dispatch_ws_client_event
from hypergravity_server.models import (
    ApprovalRequest,
    ChatMessage,
    MessageAttachment,
    PreviewPin,
    ToolCallItem,
    UserQuestion,
)
from hypergravity_server.places.client import parse_pairing_uri
from hypergravity_server.places.move import (
    MAX_BUNDLE_BYTES,
    FinalizeMoveRequest,
    MoveError,
    MoveRecord,
    MoveTransportError,
    RegistryMoveTransport,
    _scrub_tool_call,
)
from hypergravity_server.places.registry import PeerRecord
from hypergravity_server.rights import route_scopes
from hypergravity_server.work import Agreed, CheckResult, Facts, FailedTry
from hypergravity_server.work_steps import StepRefused
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient


@pytest.fixture(autouse=True)
def _isolated_git_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    if sys.platform == "win32":
        # Nothing moves to a Windows computer yet, see WINDOWS_MOVE. This looks at what it would do there.
        monkeypatch.setattr("hypergravity_server.pairing.normalize_os", lambda: "darwin")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _init_repo(path: Path, *, origin: str | None = None, commit: bool = True) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    if origin is not None:
        _git(path, "remote", "add", "origin", origin)
    if commit:
        (path / ".gitignore").write_text(".env\n.env.local\nnode_modules/\n", encoding="utf-8")
        (path / "README.md").write_text("hello\n", encoding="utf-8")
        _git(path, "add", ".gitignore", "README.md")
        _git(path, "commit", "-qm", "init")
    return path.resolve()


@asynccontextmanager
async def _helper(
    tmp_path: Path,
    *,
    db_path: Path | None = None,
    config: ServerConfig | None = None,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, int]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = config or ServerConfig(
        token=new_key(),
        server_id=str(uuid.uuid4()),
        default_workspace=str(tmp_path),
    )
    if not get_config_path().exists():
        save_config(cfg)
    listener = free_socket()
    port = listener.getsockname()[1]
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=cfg,
        db=Database(db_path or (tmp_path / "test.db")),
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
            headers={"Authorization": f"Bearer {cfg.token}"},
        ) as mac:
            yield app, mac, port


def _table_exists(db_path: Path, table: str) -> bool:
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def _peer_from_invite(uri: str, *, port: int) -> PeerRecord:
    parsed = parse_pairing_uri(uri)
    return PeerRecord(
        server_id=str(parsed["server_id"]),
        name="Studio",
        own_key=new_key(),
        mac_key=str(parsed["mac"]),
        secret=str(parsed["invite"]),
        room_id=parsed["room_id"],
        client_proof=parsed["client_proof"],
        lan_url=f"http://127.0.0.1:{port}",
    )


async def _pair_two(
    src_app: FastAPI,
    dst_app: FastAPI,
    dst_mac: httpx.AsyncClient,
    dst_port: int,
    *,
    dst_repo: Path | None = None,
) -> PeerRecord:
    if dst_repo is not None:
        await dst_app.state.db.save_project(str(dst_repo), "{}")
    pair = await dst_mac.post("/api/pairing", json={"kind": "mac", "rights": "all"})
    assert pair.status_code == 200
    peer = _peer_from_invite(pair.json()["pairing_uri"], port=dst_port)
    src_app.state.places.add_peer(peer)
    await src_app.state.places._refresh_this_mac()
    await dst_app.state.places._refresh_this_mac()
    await src_app.state.places.list_places(refresh=True)
    await src_app.state.places.wait_refreshes()
    cached = await src_app.state.places.get_place(peer.server_id, refresh=False)
    assert cached is not None and cached["state"] == "ready", cached
    return peer


# ------------------------------------------------------------ scopes & lazy table


async def test_move_routes_declare_allow_all_and_lazy_table(tmp_path: Path) -> None:
    db_path = tmp_path / "helper.db"
    async with _helper(tmp_path, db_path=db_path) as (app, mac, port):
        expected = {
            "POST /api/sessions/{session_id}/move": "all",
            "POST /api/sessions/{session_id}/move/reclaim": "all",
            "POST /api/places/move/receive": "all",
            "POST /api/places/move/finalize": "all",
            "POST /api/places/move/abort": "all",
        }
        actual: dict[str, list[str]] = {}
        for route in app.routes:
            for method in getattr(route, "methods", ["WS"]):
                actual[f"{method} {route.path}"] = route_scopes(route)
        for key, scope in expected.items():
            assert actual[key] == [scope], key

        assert not _table_exists(db_path, "session_moves")
        session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
        sid = session["id"]
        assert "move" not in session
        assert not _table_exists(db_path, "session_moves")

        for rights in ("look", "answer"):
            p = await mac.post("/api/pairing", json={"kind": "phone", "rights": rights})
            phone = await DoorPhone.connect(Keys.from_code(p.json()["pairing_uri"]), port)
            try:
                assert (
                    await phone.request("POST", f"/api/sessions/{sid}/move", json={"place_id": "studio"})
                ).status == 403
                assert (
                    await phone.request("POST", f"/api/sessions/{sid}/move/reclaim")
                ).status == 403
                assert (
                    await phone.request("POST", "/api/places/move/abort", json={"session_id": sid, "move_id": "m1", "epoch": 0})
                ).status == 403
            finally:
                await phone.leave()

        p_all = await mac.post("/api/pairing", json={"kind": "phone", "rights": "all"})
        phone_all = await DoorPhone.connect(Keys.from_code(p_all.json()["pairing_uri"]), port)
        try:
            res = await phone_all.request("POST", f"/api/sessions/{sid}/move/reclaim")
            assert res.status == 409
        finally:
            await phone_all.leave()


async def test_move_refuses_while_working_and_on_bad_target(tmp_path: Path) -> None:
    db_path = tmp_path / "helper.db"
    async with _helper(tmp_path, db_path=db_path) as (app, mac, _port):
        repo = _init_repo(tmp_path / "repo", origin="git@github.com:Acme/App.git")
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(repo)})).json()["id"]

        # Same place returns 400.
        same = await mac.post(f"/api/sessions/{sid}/move", json={"place_id": "this_mac"})
        assert same.status_code == 400
        same_id = await mac.post(
            f"/api/sessions/{sid}/move", json={"place_id": app.state.config.server_id}
        )
        assert same_id.status_code == 400

        # Active agent run refuses with 409.
        app.state.agent._rt(sid).active_run_id = "run-active"
        try:
            busy = await mac.post(f"/api/sessions/{sid}/move", json={"place_id": "missing"})
            assert busy.status_code == 409
            assert busy.json()["detail"] == words.MOVE_WHILE_WORKING
        finally:
            app.state.agent._rt(sid).active_run_id = None

        # Target offline / low disk / remote mismatch refuse with 409.
        offline = PeerRecord(
            server_id="peer-offline",
            name="Offline Mac",
            own_key=new_key(),
            mac_key=new_key(),
            secret=new_key(),
            lan_url="http://127.0.0.1:9",
        )
        app.state.places.add_peer(offline)
        not_ready = await mac.post(f"/api/sessions/{sid}/move", json={"place_id": "peer-offline"})
        assert not_ready.status_code == 409
        assert not_ready.json()["detail"] == words.MOVE_TARGET_NOT_READY
        assert not _table_exists(db_path, "session_moves")


# ------------------------------------------------------------ secret scrub & Git history


async def test_export_calls_nets_begin_and_scrubs_user_messages_and_metadata(
    tmp_path: Path,
) -> None:
    async with _helper(tmp_path) as (app, mac, _port):
        repo = _init_repo(tmp_path / "repo", origin="git@github.com:Acme/App.git")
        env_secret = "sk-proj-supersecretvalue12345"
        custom_secret = "customsecret987654321"
        local_secret = "localonlyvalue987654321"
        (repo / ".env").write_text(
            f"OPENAI_API_KEY={env_secret}\nCUSTOM_TOKEN={custom_secret}\n",
            encoding="utf-8",
        )
        (repo / ".env.local").write_text(f"LOCAL_KEY={local_secret}\n", encoding="utf-8")
        (repo / ".env.example").write_text("OPENAI_API_KEY=\n", encoding="utf-8")
        (repo / "node_modules" / "pkg").mkdir(parents=True)
        (repo / "node_modules" / "pkg" / "index.js").write_text("ignored\n", encoding="utf-8")
        (repo / "app.py").write_text("print('hi')\n", encoding="utf-8")

        created = await mac.post(
            "/api/sessions",
            json={"workspace_path": str(repo), "title": f"Debug {env_secret}"},
        )
        sid = created.json()["id"]
        db = app.state.db
        await db.add_message(
            ChatMessage(
                id="m-user",
                session_id=sid,
                role="user",
                content=f"Check {env_secret} and {custom_secret} and {local_secret}",
                created_at=utc_now(),
            )
        )
        await db.add_message(
            ChatMessage(
                id="m-asst",
                session_id=sid,
                role="assistant",
                content=f"Saw {env_secret}",
                reasoning_content=f"Thinking about {custom_secret}",
                tool_calls=[
                    ToolCallItem(
                        id="tc-env",
                        name="write_file",
                        arguments_json=json.dumps({"path": ".env", "content": f"OPENAI_API_KEY={env_secret}"}),
                        status="completed",
                        diff_preview=f"+OPENAI_API_KEY={env_secret}",
                        output=f"wrote {env_secret}",
                    )
                ],
                created_at=utc_now(),
            )
        )
        await db.add_line_comment(
            sid,
            path="app.py",
            line=1,
            excerpt=f"key = {custom_secret}",
            body=f"rotate {env_secret}",
        )
        await app.state.projects.change(
            str(repo),
            checks=[{"id": "pytest", "name": f"pytest {custom_secret}", "command": "pytest", "folder": ""}],
        )
        record = app.state.work.record_of(sid)
        assert record is not None
        record.agreed = Agreed(
            goal=f"Fix {env_secret}",
            decisions=[f"Keep {custom_secret}"],
            boundaries=[f"No {local_secret}"],
            checks=["pytest"],
        )
        record.failed_tries = [
            FailedTry(id="t1", at=utc_now(), summary=f"Failed {env_secret}", reason=f"Bad {custom_secret}")
        ]
        record.facts = Facts(
            is_repo=True,
            results=[
                CheckResult(
                    check="pytest",
                    name=f"pytest {env_secret}",
                    state="passed",
                    passed=3,
                    first_failure=f"err {custom_secret}",
                )
            ],
        )
        await app.state.work.save(sid)

        # Simulate a post-restart helper where the session net is cold.
        app.state.agent.nets.forget(sid)
        calls: list[tuple[str, tuple[str, ...]]] = []
        real_begin = app.state.agent.nets.begin

        async def spy_begin(session_id: str, *folders: str) -> None:
            calls.append((session_id, folders))
            await real_begin(session_id, *folders)

        app.state.agent.nets.begin = spy_begin
        session = await db.get_session(sid)
        assert session is not None
        pkg = await app.state.moves.export_session_package(
            session,
            move_id="m1",
            epoch=0,
            target_id="peer-target",
            target_path="/remote/repo",
            source_remote="github.com/Acme/App",
        )

        assert calls and calls[0][0] == sid
        dumped = json.dumps(pkg)
        for secret in (env_secret, custom_secret, local_secret):
            assert secret not in dumped
        assert pkg["env_key_names"] == ["CUSTOM_TOKEN", "LOCAL_KEY", "OPENAI_API_KEY"]
        assert pkg["check_results"][0]["state"] == "old"
        assert pkg["messages"][0]["role"] == "user"
        assert pkg["messages"][1]["tool_calls"][0]["diff_preview"] is None

        raw_archive = base64.b64decode(pkg["archive_b64"])
        with tarfile.open(fileobj=io.BytesIO(raw_archive), mode="r:gz") as archive:
            names = set(archive.getnames())
        assert "repo.bundle" in names
        assert "files/app.py" in names
        assert "files/.env.example" in names
        assert not any(".env.local" in name or name == "files/.env" for name in names)
        assert not any("node_modules" in name for name in names)


async def test_move_blocks_tracked_looks_secret_git_history(tmp_path: Path) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            src_repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/Secret.git")
            dst_repo = _init_repo(tmp_path / "dst" / "repo", origin="https://github.com/Acme/Secret.git")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)

            # Historical secret deleted in HEAD still blocks the move.
            (src_repo / ".env.prod").write_text("SECRET=1\n", encoding="utf-8")
            _git(src_repo, "add", ".env.prod")
            _git(src_repo, "commit", "-qm", "oops")
            _git(src_repo, "rm", "-q", ".env.prod")
            _git(src_repo, "commit", "-qm", "remove")

            # Also add a staged secret file that is not committed yet.
            (src_repo / "id_ed25519").write_text("PRIVATE\n", encoding="utf-8")
            _git(src_repo, "add", "id_ed25519")

            # .env.example is allowed and must not appear in secret_paths.
            (src_repo / ".env.example").write_text("SECRET=\n", encoding="utf-8")
            _git(src_repo, "add", ".env.example")
            _git(src_repo, "commit", "-qm", "example", "--", ".env.example")

            sid = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]
            res = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            assert res.status_code == 409
            body = res.json()
            assert body["secret_paths"] == [".env.prod", "id_ed25519"]
            assert ".env.prod" in body["detail"]
            assert "id_ed25519" in body["detail"]
            assert not src_app.state.work.is_move_locked(sid)


# ------------------------------------------------------------ two-phase move, drops, fork


async def test_fenced_two_phase_move_and_awaiting_finalize_gate(tmp_path: Path) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            src_repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/App.git")
            dst_repo = _init_repo(tmp_path / "dst" / "repo", origin="https://github.com/Acme/App.git")
            (src_repo / ".env").write_text(
                "OPENAI_API_KEY=sk-test-1234567890123456\nSHARED=sharedval123456789\n",
                encoding="utf-8",
            )
            (dst_repo / ".env").write_text("SHARED=sharedval123456789\n", encoding="utf-8")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)

            sid = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]
            await src_app.state.db.add_message(
                ChatMessage(
                    id="u1",
                    session_id=sid,
                    role="user",
                    content="Use sk-test-1234567890123456 please",
                    created_at=utc_now(),
                )
            )
            await src_app.state.projects.change(
                str(src_repo),
                checks=[{"id": "c1", "name": "pytest", "command": "pytest", "folder": ""}],
            )
            rec = src_app.state.work.record_of(sid)
            assert rec is not None
            rec.agreed = Agreed(goal="Ship places", decisions=["Keep simple"], checks=["pytest"])
            rec.facts = Facts(
                is_repo=True,
                results=[CheckResult(check="c1", name="pytest", state="passed", passed=5)],
            )
            await src_app.state.work.save(sid)

            # Pause right before finalize reaches target to prove target stays read-only.
            real_transport = RegistryMoveTransport(src_app.state.places)
            entered_finalize = asyncio.Event()
            release_finalize = asyncio.Event()

            class PausingTransport:
                async def receive(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    return await real_transport.receive(target_id, payload)

                async def finalize(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    entered_finalize.set()
                    await release_finalize.wait()
                    return await real_transport.finalize(target_id, payload)

                async def abort(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    return await real_transport.abort(target_id, payload)

            src_app.state.moves._transport = PausingTransport()
            move_task = asyncio.create_task(
                src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            )
            await asyncio.wait_for(entered_finalize.wait(), timeout=10.0)

            # Both sides are strictly read-only until finalize matches move_id and new epoch.
            assert (await src_mac.patch(f"/api/sessions/{sid}", json={"title": "Nope"})).status_code == 409
            assert (await dst_mac.patch(f"/api/sessions/{sid}", json={"title": "Too early"})).status_code == 409
            dst_move = dst_app.state.moves.record_for(sid)
            assert dst_move is not None
            assert dst_move.move_state == "awaiting_finalize"
            assert dst_move.epoch == 0

            bad_epoch = await dst_mac.post(
                "/api/places/move/finalize",
                json={"session_id": sid, "move_id": dst_move.move_id, "epoch": 0, "target_id": peer.server_id},
            )
            assert bad_epoch.status_code == 409
            bad_id = await dst_mac.post(
                "/api/places/move/finalize",
                json={"session_id": sid, "move_id": "wrong-id", "epoch": 1, "target_id": peer.server_id},
            )
            assert bad_id.status_code == 409
            assert (await dst_mac.patch(f"/api/sessions/{sid}", json={"title": "Still locked"})).status_code == 409

            release_finalize.set()
            moved = await asyncio.wait_for(move_task, timeout=10.0)
            assert moved.status_code == 200, moved.text
            body = moved.json()
            assert body["move_state"] == "committed"
            assert body["held_by"] == peer.server_id
            assert body["epoch"] == 1
            assert body["missing_env_keys"] == ["OPENAI_API_KEY"]

            # Source remains locked; target is unlocked and holds scrubbed state.
            assert (await src_mac.patch(f"/api/sessions/{sid}", json={"title": "Locked"})).status_code == 409
            assert (await dst_mac.patch(f"/api/sessions/{sid}", json={"title": "Unlocked"})).status_code == 200
            dst_msgs = await dst_app.state.db.list_messages(sid)
            assert len(dst_msgs) == 1
            assert "sk-test-1234567890123456" not in dst_msgs[0].content
            dst_rec = dst_app.state.work.record_of(sid)
            assert dst_rec is not None
            assert dst_rec.agreed is not None and dst_rec.agreed.goal == "Ship places"
            assert dst_rec.facts is not None and dst_rec.facts.results[0].state == "old"
            assert [c.id for c in dst_app.state.projects.of(str(dst_repo)).checks] == ["c1"]


async def test_drop_before_finalize_aborts_and_rolls_back_with_epoch_increment(
    tmp_path: Path,
) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            src_repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/Drop.git")
            dst_repo = _init_repo(tmp_path / "dst" / "repo", origin="https://github.com/Acme/Drop.git")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)
            sid = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]

            real_transport = RegistryMoveTransport(src_app.state.places)
            abort_calls: list[dict[str, Any]] = []
            fail_aborts = {"left": 0}

            class DropBeforeAckTransport:
                async def receive(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    # Target stages into awaiting_finalize, then connection drops before ack returns.
                    await real_transport.receive(target_id, payload)
                    raise MoveTransportError("dropped before ready_ack")

                async def finalize(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    raise AssertionError("finalize must not be called")

                async def abort(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    abort_calls.append(payload)
                    if fail_aborts["left"] > 0:
                        fail_aborts["left"] -= 1
                        raise MoveTransportError("abort temporarily unreachable")
                    return await real_transport.abort(target_id, payload)

            src_app.state.moves._transport = DropBeforeAckTransport()
            res = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            assert res.status_code == 502
            assert res.json()["status"] == "rolled_back"
            assert res.json()["move"]["epoch"] == 1
            assert res.json()["move"]["move_state"] == "idle"
            assert len(abort_calls) == 1

            # Source is writable again; target stays fenced read-only.
            assert (await src_mac.patch(f"/api/sessions/{sid}", json={"title": "Back here"})).status_code == 200
            dst_move = dst_app.state.moves.record_for(sid)
            assert dst_move is not None
            assert dst_move.move_state == "rolled_back"
            assert (await dst_mac.patch(f"/api/sessions/{sid}", json={"title": "Forbidden"})).status_code == 409
            late_fin = await dst_mac.post(
                "/api/places/move/finalize",
                json={"session_id": sid, "move_id": dst_move.move_id, "epoch": 1, "target_id": peer.server_id},
            )
            assert late_fin.status_code == 409

            # When all 3 inline abort attempts fail, pending_abort persists until retry_pending_aborts succeeds.
            abort_calls.clear()
            fail_aborts["left"] = 3
            res2 = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            assert res2.status_code == 502
            assert res2.json()["status"] == "rolled_back"
            assert len(abort_calls) == 3
            src_move2 = src_app.state.moves.record_for(sid)
            assert src_move2 is not None
            assert src_move2.pending_abort_move_id == res2.json()["move"]["move_id"]
            assert src_move2.pending_abort_target_id == peer.server_id
            dst_stuck = dst_app.state.moves.record_for(sid)
            assert dst_stuck is not None and dst_stuck.move_state == "awaiting_finalize"

            assert await src_app.state.moves.retry_pending_aborts() == 1
            src_move_after = src_app.state.moves.record_for(sid)
            assert src_move_after is not None and src_move_after.pending_abort_move_id is None
            assert src_move_after.pending_abort_target_id is None
            dst_after = dst_app.state.moves.record_for(sid)
            assert dst_after is not None and dst_after.move_state == "rolled_back"

            # A definitive 4xx refusal from receive_move must not call abort or record a pending abort.
            abort_calls.clear()

            class Refuse4xxTransport:
                async def receive(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    raise MoveError(409, words.MOVE_CONFLICT)

                async def finalize(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    raise AssertionError("finalize must not be called")

                async def abort(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    raise AssertionError("abort must not be called on 4xx refusal")

            src_app.state.moves._transport = Refuse4xxTransport()
            res3 = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            assert res3.status_code == 409
            src_move3 = src_app.state.moves.record_for(sid)
            assert src_move3 is not None and src_move3.pending_abort_move_id is None


async def test_drop_during_finalize_requires_fork_on_reclaim_new_session_id(
    tmp_path: Path,
) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            src_repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/Fork.git")
            dst_repo = _init_repo(tmp_path / "dst" / "repo", origin="https://github.com/Acme/Fork.git")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)
            sid = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]
            await src_app.state.db.add_message(
                ChatMessage(id="m1", session_id=sid, role="user", content="Keep me", created_at=utc_now())
            )

            real_transport = RegistryMoveTransport(src_app.state.places)

            class DropFinalizeTransport:
                async def receive(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    return await real_transport.receive(target_id, payload)

                async def finalize(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    raise MoveTransportError("dropped during finalize")

                async def abort(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                    raise AssertionError("must not abort after finalize_sent")

            src_app.state.moves._transport = DropFinalizeTransport()
            res = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            assert res.status_code == 502
            assert res.json()["status"] == "unacked_finalize"
            assert res.json()["can_fork"] is True
            assert (await src_mac.patch(f"/api/sessions/{sid}", json={"title": "Locked"})).status_code == 409

            reclaimed = await src_mac.post(
                f"/api/sessions/{sid}/move/reclaim", json={"title": "Forked here"}
            )
            assert reclaimed.status_code == 200, reclaimed.text
            data = reclaimed.json()
            new_sid = data["session_id"]
            assert new_sid != sid
            assert data["old_session_id"] == sid
            assert data["epoch"] == 2
            assert data["old_move_state"] == "moved"
            assert data["move_state"] == "idle"

            # Old session stays permanently fenced as moved; new session is writable with history.
            assert (await src_mac.patch(f"/api/sessions/{sid}", json={"title": "No"})).status_code == 409
            assert (await src_mac.post(f"/api/sessions/{sid}/move/reclaim")).status_code == 409
            assert (await src_mac.patch(f"/api/sessions/{new_sid}", json={"title": "Yes"})).status_code == 200
            new_msgs = await src_app.state.db.list_messages(new_sid)
            assert [m.content for m in new_msgs] == ["Keep me"]
            assert (await src_mac.post(f"/api/sessions/{new_sid}/move/reclaim")).status_code == 409

            # Replaying the old session_id back onto source is rejected because it is fenced as moved.
            replay = await src_mac.post(
                "/api/places/move/receive",
                json={
                    "session_id": sid,
                    "move_id": "replay-1",
                    "epoch": 5,
                    "source_id": peer.server_id,
                    "target_id": src_app.state.config.server_id,
                    "target_path": str(src_repo),
                    "canonical_remote": "github.com/Acme/Fork",
                    "session": {"title": "Replay"},
                    "messages": [],
                    "archive_b64": "",
                    "archive_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                },
            )
            assert replay.status_code == 409
            assert replay.json()["detail"] == words.MOVE_ALREADY_MOVED


# ------------------------------------------------------------ write locks across all entry points


@pytest.mark.parametrize(
    ("move_state", "held_by"),
    [
        ("transferring", "self"),
        ("verifying", "remote-mac"),
        ("awaiting_finalize", "remote-mac"),
        ("committed", "remote-mac"),
        ("moved", "remote-mac"),
    ],
)
async def test_every_write_route_returns_409_when_locked_and_persists_across_restart(
    tmp_path: Path,
    move_state: str,
    held_by: str,
) -> None:
    db_path = tmp_path / "lock.db"
    cfg = ServerConfig(
        token=new_key(),
        server_id="local-mac",
        default_workspace=str(tmp_path),
    )
    repo = _init_repo(tmp_path / "repo", origin="git@github.com:Acme/Lock.git")

    async with _helper(tmp_path, db_path=db_path, config=cfg) as (app, mac, _port):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(repo)})).json()["id"]
        owner = cfg.server_id if held_by == "self" else held_by
        await app.state.moves._persist(
            MoveRecord(
                session_id=sid,
                held_by=owner,
                epoch=1,
                move_id="m-lock",
                move_state=move_state,  # type: ignore[arg-type]
                target_id="remote-mac",
                source_id=cfg.server_id,
            )
        )

    # Restart helper and confirm locks reload from session_moves immediately.
    async with _helper(tmp_path, db_path=db_path, config=cfg) as (app, mac, _port):
        approval = ApprovalRequest(
            id="apr-1",
            session_id=sid,
            tool_call_id="tc-1",
            tool_name="run_command",
            summary="run ls",
            arguments_json='{"command": "ls"}',
            command="ls",
            created_at=utc_now(),
        )
        question = UserQuestion(
            id="q-1",
            session_id=sid,
            tool_call_id="tc-2",
            question="Pick one",
            options=["a"],
            created_at=utc_now(),
        )
        await app.state.db.create_approval(approval)
        await app.state.db.create_question(question)

        # Register synthetic deleted-file undo entry and secret card for session-scoped lock checks.
        session_obj = await app.state.db.get_session(sid)
        assert session_obj is not None
        app.state.files._deleted["undo-1"] = _Deleted(
            place=Place(str(repo), session_obj),
            spot=Spot(str(repo), "README.md"),
            file=None,
        )
        app.state.asked._cards["sec-1"] = _Pending(session_id=sid, name="API_KEY")

        # Read routes stay open (200).
        assert (await mac.get(f"/api/sessions/{sid}")).status_code == 200
        assert (await mac.get(f"/api/sessions/{sid}/git")).status_code == 200
        assert (await mac.get(f"/api/sessions/{sid}/changes")).status_code == 200
        assert (await mac.get("/api/files/open", params={"session": sid, "path": "README.md"})).status_code == 200

        # main.py write routes.
        assert (await mac.patch(f"/api/sessions/{sid}", json={"title": "Blocked"})).status_code == 409
        assert (await mac.delete(f"/api/sessions/{sid}")).status_code == 409
        assert (await mac.delete(f"/api/sessions/{sid}?undo=true")).status_code == 409
        assert (await mac.post(f"/api/sessions/{sid}/undo-delete")).status_code == 409
        assert (await mac.post("/api/approvals/apr-1", json={"decision": "approve"})).status_code == 409
        assert (await mac.post("/api/questions/q-1", json={"answer": "a"})).status_code == 409

        # git_api.py write routes.
        for path, body in (
            (f"/api/sessions/{sid}/git/commit", {"message": "nope"}),
            (f"/api/sessions/{sid}/git/push", {}),
            (f"/api/sessions/{sid}/git/bring-back", {}),
            (f"/api/sessions/{sid}/git/branch", {"name": "feature"}),
            (f"/api/sessions/{sid}/git/pull-request", {"title": "pr"}),
            (f"/api/sessions/{sid}/restore", {"message_id": "undo"}),
        ):
            assert (await mac.post(path, json=body)).status_code == 409, path

        # work_steps.py entry points and routes.
        assert (await mac.post(f"/api/sessions/{sid}/do", json={"do": "commit"})).status_code == 409
        assert (await mac.post(f"/api/sessions/{sid}/fix", json={"what": "checks"})).status_code == 409
        assert (await mac.post(f"/api/sessions/{sid}/land", json={})).status_code == 409
        assert (await mac.post(f"/api/sessions/{sid}/clean-up")).status_code == 409
        with pytest.raises(StepRefused):
            await app.state.steps.land_external(sid, "nope")

        # work_api.py and tools_api.py session write routes (guarded in main.py).
        assert (await mac.post(f"/api/sessions/{sid}/seen")).status_code == 409
        assert (
            await mac.patch(f"/api/sessions/{sid}/agreed", json={"goal": "Nope", "version": 0})
        ).status_code == 409
        assert (
            await mac.post(
                f"/api/sessions/{sid}/comments",
                json={"path": "README.md", "line": 1, "body": "nope"},
            )
        ).status_code == 409
        assert (
            await mac.patch(f"/api/sessions/{sid}/comments/c-1", json={"body": "nope"})
        ).status_code == 409
        assert (await mac.delete(f"/api/sessions/{sid}/comments/c-1")).status_code == 409
        assert (await mac.post(f"/api/sessions/{sid}/checks", json={})).status_code == 409
        assert (await mac.delete(f"/api/sessions/{sid}/checks")).status_code == 409
        assert (await mac.delete(f"/api/sessions/{sid}/land")).status_code == 409
        assert (
            await mac.post(
                f"/api/sessions/{sid}/parts/undo",
                json={"path": "README.md", "part_id": "p1", "expected_hash": "h1"},
            )
        ).status_code == 409
        assert (
            await mac.patch(
                f"/api/sessions/{sid}/parts/include",
                json={"path": "README.md", "part_id": "p1", "included": False},
            )
        ).status_code == 409
        assert (
            await mac.put(
                f"/api/sessions/{sid}/fine",
                json={"path": "README.md", "content_hash": "h1", "fine": True},
            )
        ).status_code == 409
        assert (await mac.post(f"/api/sessions/{sid}/review", json={})).status_code == 409
        assert (await mac.delete(f"/api/sessions/{sid}/review")).status_code == 409
        assert (await mac.post(f"/api/sessions/{sid}/reset-care")).status_code == 409

        # files/api.py write routes.
        assert (
            await mac.put("/api/files/save", params={"session": sid}, json={"path": "README.md", "text": "x"})
        ).status_code == 409
        assert (
            await mac.put("/api/files/save", params={"project": str(repo)}, json={"path": "README.md", "text": "x"})
        ).status_code == 409
        assert (
            await mac.post("/api/files/new", params={"session": sid}, json={"path": "x.txt", "text": "x"})
        ).status_code == 409
        assert (
            await mac.post("/api/files/rename", params={"session": sid}, json={"path": "README.md", "to": "R.md"})
        ).status_code == 409
        assert (
            await mac.post("/api/files/delete", params={"session": sid}, json={"path": "README.md"})
        ).status_code == 409
        assert (await mac.post("/api/files/undo", json={"undo": "undo-1"})).status_code == 409
        assert (
            await mac.post("/api/files/dropped/d1/back", params={"session": sid})
        ).status_code == 409
        assert (
            await mac.delete("/api/files/dropped/d1", params={"session": sid})
        ).status_code == 409
        assert (
            await mac.post("/api/env/save", params={"session": sid}, json={"path": ".env", "set": {"A": "1"}})
        ).status_code == 409
        assert (
            await mac.post("/api/env/paste", params={"session": sid}, json={"path": ".env", "text": "A=1"})
        ).status_code == 409
        assert (
            await mac.post("/api/env/make", params={"session": sid}, json={})
        ).status_code == 409
        assert (
            await mac.post("/api/env/kept/k1/back", params={"session": sid}, json={})
        ).status_code == 409
        assert (
            await mac.post("/api/secrets/sec-1", json={"value": "secret-val"})
        ).status_code == 409

        # agent.py direct methods and WebSocket dispatch.
        ws_events: list[dict[str, Any]] = []

        async def send_json(event: dict[str, Any]) -> None:
            ws_events.append(event)

        for payload in (
            {"type": "send_message", "content": "hi"},
            {"type": "steer", "content": "steer"},
            {"type": "cancel_steer", "steer_id": "s1"},
            {"type": "approval_decision", "approval_id": "apr-1", "decision": "approve"},
            {"type": "question_answer", "question_id": "q-1", "answer": "a"},
            {"type": "load_model", "model_id": "m1"},
        ):
            ws_events.clear()
            await dispatch_ws_client_event(
                session_id=sid,
                payload=payload,
                agent=app.state.agent,
                send_json=send_json,
                rights="mac_only",
            )
            assert ws_events and ws_events[0]["type"] == "error", payload

        ws_events.clear()
        await dispatch_ws_client_event(
            session_id=sid,
            payload={"type": "ping"},
            agent=app.state.agent,
            send_json=send_json,
            rights="mac_only",
        )
        assert ws_events == [{"type": "pong"}]
        assert await app.state.agent.cancel_steer(sid, "s1") is False
        assert (await app.state.agent.resolve_approval("apr-1", "approve")).status == "conflict"
        assert (await app.state.agent.resolve_question("q-1", "a")).status == "conflict"


# ------------------------------------------------------------ review regressions


def _make_archive(entries: dict[str, bytes]) -> tuple[bytes, str]:
    import hashlib

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))
    raw = buf.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


async def test_receive_stages_until_finalize_and_refuses_active_target_session(
    tmp_path: Path,
) -> None:
    dst_db_path = tmp_path / "dst" / "dst.db"
    async with _helper(tmp_path / "dst", db_path=dst_db_path) as (dst_app, dst_mac, _dst_port):
        src_repo = _init_repo(tmp_path / "src_repo", origin="git@github.com:Acme/Stage.git")
        dst_repo = _init_repo(tmp_path / "dst_repo", origin="https://github.com/Acme/Stage.git")
        (dst_repo / "README.md").write_text("local work\n", encoding="utf-8")
        await dst_app.state.projects.change(
            str(dst_repo),
            checks=[{"id": "c-local", "name": "local", "command": "true", "folder": ""}],
        )
        other_sid = (await dst_mac.post("/api/sessions", json={"workspace_path": str(dst_repo)})).json()["id"]

        _git(src_repo, "checkout", "-qb", "incoming-branch")
        (src_repo / "incoming.txt").write_text("from source\n", encoding="utf-8")
        _git(src_repo, "add", "incoming.txt")
        _git(src_repo, "commit", "-qm", "incoming")
        bundle_file = tmp_path / "incoming.bundle"
        _git(src_repo, "bundle", "create", str(bundle_file), "--branches", "HEAD")
        raw_archive, archive_sha = _make_archive(
            {
                "repo.bundle": bundle_file.read_bytes(),
                "files/README.md": b"overwritten\n",
                "files/new.txt": b"staged\n",
            }
        )

        sid = "staged-session-1"
        req_body = {
            "session_id": sid,
            "move_id": "m-stage-1",
            "epoch": 0,
            "source_id": "remote-src",
            "target_id": dst_app.state.config.server_id,
            "target_path": str(dst_repo),
            "canonical_remote": "github.com/Acme/Stage",
            "session": {"title": "Staged title"},
            "messages": [],
            "checks": [{"id": "c-incoming", "name": "incoming", "command": "echo hi", "folder": ""}],
            "archive_b64": base64.b64encode(raw_archive).decode("ascii"),
            "archive_sha256": archive_sha,
        }

        # Active session in the target checkout blocks receive_move.
        dst_app.state.agent._rt(other_sid).active_run_id = "run-live"
        try:
            busy = await dst_mac.post("/api/places/move/receive", json=req_body)
            assert busy.status_code == 409
            assert busy.json()["detail"] == words.MOVE_WHILE_WORKING
        finally:
            dst_app.state.agent._rt(other_sid).active_run_id = None

        # receive_move stages everything without touching live files, Git refs, DB, or checks.
        ack = await dst_mac.post("/api/places/move/receive", json=req_body)
        assert ack.status_code == 200, ack.text
        assert (dst_repo / "README.md").read_text(encoding="utf-8") == "local work\n"
        assert not (dst_repo / "new.txt").exists()
        assert _git(dst_repo, "for-each-ref", "refs/hypergravity/moved/") == ""
        assert await dst_app.state.db.get_session(sid) is None
        assert [c.id for c in dst_app.state.projects.of(str(dst_repo)).checks] == ["c-local"]
        staging_root = dst_db_path.parent / "move_staging"
        assert staging_root.is_dir() and any(staging_root.iterdir())

        # abort_move deletes staged files and keeps the live target untouched.
        aborted = await dst_mac.post(
            "/api/places/move/abort",
            json={"session_id": sid, "move_id": "m-stage-1", "epoch": 0, "source_id": "remote-src"},
        )
        assert aborted.status_code == 200
        assert not any(staging_root.iterdir())
        assert (dst_repo / "README.md").read_text(encoding="utf-8") == "local work\n"
        assert _git(dst_repo, "for-each-ref", "refs/hypergravity/moved/") == ""
        assert await dst_app.state.db.get_session(sid) is None
        assert [c.id for c in dst_app.state.projects.of(str(dst_repo)).checks] == ["c-local"]

        # A subsequent receive + finalize applies files, refs, DB rows, and checks, then removes staging.
        req_body2 = {**req_body, "move_id": "m-stage-2", "epoch": 1}
        ack2 = await dst_mac.post("/api/places/move/receive", json=req_body2)
        assert ack2.status_code == 200, ack2.text
        fin = await dst_mac.post(
            "/api/places/move/finalize",
            json={"session_id": sid, "move_id": "m-stage-2", "epoch": 2, "target_id": dst_app.state.config.server_id},
        )
        assert fin.status_code == 200, fin.text
        assert (dst_repo / "README.md").read_text(encoding="utf-8") == "overwritten\n"
        assert (dst_repo / "new.txt").read_text(encoding="utf-8") == "staged\n"
        assert "refs/hypergravity/moved/m-stage-2/" in _git(dst_repo, "for-each-ref", "refs/hypergravity/moved/")
        assert await dst_app.state.db.get_session(sid) is not None
        assert {c.id for c in dst_app.state.projects.of(str(dst_repo)).checks} == {"c-local", "c-incoming"}
        assert not any(staging_root.iterdir())


async def test_guarded_work_and_tools_routes_enforce_auth_before_409(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (app, mac, port):
        repo = _init_repo(tmp_path / "repo")
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(repo)})).json()["id"]
        await app.state.moves._persist(
            MoveRecord(
                session_id=sid,
                held_by="remote-mac",
                epoch=1,
                move_id="m-auth",
                move_state="moved",
                target_id="remote-mac",
                source_id=app.state.config.server_id,
            )
        )

        p_look = await mac.post("/api/pairing", json={"kind": "phone", "rights": "look"})
        phone_look = await DoorPhone.connect(Keys.from_code(p_look.json()["pairing_uri"]), port)
        try:
            # Insufficient rights still get 403 rather than leaking 409 lock state.
            assert (
                await phone_look.request("PATCH", f"/api/sessions/{sid}/agreed", json={"goal": "x", "version": 0})
            ).status == 403
            assert (
                await phone_look.request(
                    "POST",
                    f"/api/sessions/{sid}/parts/undo",
                    json={"path": "README.md", "part_id": "p1", "expected_hash": "h1"},
                )
            ).status == 403
            assert (
                await phone_look.request(
                    "PATCH",
                    f"/api/sessions/{sid}/parts/include",
                    json={"path": "README.md", "part_id": "p1", "included": False},
                )
            ).status == 403
            assert (
                await phone_look.request(
                    "PUT",
                    f"/api/sessions/{sid}/fine",
                    json={"path": "README.md", "content_hash": "h1", "fine": True},
                )
            ).status == 403
            assert (await phone_look.request("POST", f"/api/sessions/{sid}/review", json={})).status == 403
            assert (await phone_look.request("DELETE", f"/api/sessions/{sid}/review")).status == 403
            assert (await phone_look.request("DELETE", f"/api/sessions/{sid}/checks")).status == 403
            assert (await phone_look.request("DELETE", f"/api/sessions/{sid}/land")).status == 403
            assert (await phone_look.request("POST", f"/api/sessions/{sid}/reset-care")).status == 403
            assert (await phone_look.request("POST", f"/api/sessions/{sid}/seen")).status == 409
        finally:
            await phone_look.leave()

        # Only a phone allowed to reset care can see the move lock on that route.
        p_all = await mac.post("/api/pairing", json={"kind": "phone", "rights": "all"})
        phone_all = await DoorPhone.connect(Keys.from_code(p_all.json()["pairing_uri"]), port)
        try:
            assert (await phone_all.request("POST", f"/api/sessions/{sid}/reset-care")).status == 409
        finally:
            await phone_all.leave()


async def test_receive_rejects_equal_epoch_non_owner_and_aborted_replay(tmp_path: Path) -> None:
    empty_sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    async with _helper(tmp_path) as (app, mac, _port):
        repo = _init_repo(tmp_path / "repo", origin="git@github.com:Acme/Epoch.git")
        await app.state.db.save_project(str(repo), "{}")
        sid = "epoch-sid"
        await app.state.moves._persist(
            MoveRecord(
                session_id=sid,
                held_by="place-c",
                epoch=2,
                move_id="m-bc",
                move_state="committed",
                target_id="place-c",
                source_id=app.state.config.server_id,
            )
        )
        stale = await mac.post(
            "/api/places/move/receive",
            json={
                "session_id": sid,
                "move_id": "m-stale",
                "epoch": 2,
                "source_id": "place-a",
                "target_id": app.state.config.server_id,
                "target_path": str(repo),
                "canonical_remote": "github.com/Acme/Epoch",
                "session": {"title": "Stale"},
                "archive_b64": "",
                "archive_sha256": empty_sha,
            },
        )
        assert stale.status_code == 409
        assert stale.json()["detail"] == words.MOVE_CONFLICT
        kept = app.state.moves.record_for(sid)
        assert kept is not None and kept.held_by == "place-c" and kept.move_state == "committed"

        # Replay of an aborted (move_id, epoch) is rejected with 409.
        await app.state.moves._persist(
            MoveRecord(
                session_id=sid,
                held_by="place-a",
                epoch=3,
                move_id="m-aborted",
                move_state="rolled_back",
                target_id=app.state.config.server_id,
                source_id="place-a",
            )
        )
        replayed = await mac.post(
            "/api/places/move/receive",
            json={
                "session_id": sid,
                "move_id": "m-aborted",
                "epoch": 3,
                "source_id": "place-a",
                "target_id": app.state.config.server_id,
                "target_path": str(repo),
                "canonical_remote": "github.com/Acme/Epoch",
                "session": {"title": "Replay"},
                "archive_b64": "",
                "archive_sha256": empty_sha,
            },
        )
        assert replayed.status_code == 409
        assert replayed.json()["detail"] == words.MOVE_CONFLICT


async def test_move_locks_transferring_before_export_and_rolls_back_on_export_error(
    tmp_path: Path,
) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            src_repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/Race.git")
            dst_repo = _init_repo(tmp_path / "dst" / "repo", origin="https://github.com/Acme/Race.git")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)
            sid = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]

            entered_export = asyncio.Event()
            release_export = asyncio.Event()

            async def paused_export(*args: Any, **kwargs: Any) -> dict[str, Any]:
                entered_export.set()
                await release_export.wait()
                raise MoveError(409, "export failed")

            src_app.state.moves.export_session_package = paused_export
            move_task = asyncio.create_task(
                src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            )
            await asyncio.wait_for(entered_export.wait(), timeout=10.0)

            assert (await src_mac.patch(f"/api/sessions/{sid}", json={"title": "Race"})).status_code == 409
            assert (
                await src_mac.post(f"/api/sessions/{sid}/git/commit", json={"message": "race"})
            ).status_code == 409
            assert (
                await src_mac.put(
                    "/api/files/save", params={"session": sid}, json={"path": "README.md", "text": "race"}
                )
            ).status_code == 409

            release_export.set()
            res = await asyncio.wait_for(move_task, timeout=10.0)
            assert res.status_code == 409
            assert not src_app.state.work.is_move_locked(sid)
            assert (await src_mac.patch(f"/api/sessions/{sid}", json={"title": "Recovered"})).status_code == 200


async def test_out_of_order_abort_creates_tombstone_blocking_delayed_receive(
    tmp_path: Path,
) -> None:
    empty_sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    async with _helper(tmp_path) as (app, mac, _port):
        repo = _init_repo(tmp_path / "repo", origin="git@github.com:Acme/Ooo.git")
        await app.state.db.save_project(str(repo), "{}")
        sid = "ooo-sid"
        aborted = await mac.post(
            "/api/places/move/abort",
            json={"session_id": sid, "move_id": "m-ooo", "epoch": 0, "source_id": "place-a"},
        )
        assert aborted.status_code == 200
        assert aborted.json()["move_state"] == "rolled_back"
        assert aborted.json()["epoch"] == 1

        delayed = await mac.post(
            "/api/places/move/receive",
            json={
                "session_id": sid,
                "move_id": "m-ooo",
                "epoch": 0,
                "source_id": "place-a",
                "target_id": app.state.config.server_id,
                "target_path": str(repo),
                "canonical_remote": "github.com/Acme/Ooo",
                "session": {"title": "Late"},
                "archive_b64": "",
                "archive_sha256": empty_sha,
            },
        )
        assert delayed.status_code == 409
        assert app.state.moves.record_for(sid).move_state == "rolled_back"


async def test_receive_rejects_gzip_bomb_uncompressed_limit(tmp_path: Path) -> None:
    db_path = tmp_path / "bomb.db"
    async with _helper(tmp_path, db_path=db_path) as (_app, mac, _port):
        repo = _init_repo(tmp_path / "repo", origin="git@github.com:Acme/Bomb.git")
        await _app.state.db.save_project(str(repo), "{}")
        bomb, bomb_sha = _make_archive({"repo.bundle": b"\x00" * (MAX_BUNDLE_BYTES + 1024)})
        assert len(bomb) < 100_000
        res = await mac.post(
            "/api/places/move/receive",
            json={
                "session_id": "bomb-sid",
                "move_id": "m-bomb",
                "epoch": 0,
                "source_id": "place-a",
                "target_id": _app.state.config.server_id,
                "target_path": str(repo),
                "canonical_remote": "github.com/Acme/Bomb",
                "session": {"title": "Bomb"},
                "archive_b64": base64.b64encode(bomb).decode("ascii"),
                "archive_sha256": bomb_sha,
            },
        )
        assert res.status_code == 409
        assert res.json()["detail"] == words.MOVE_BUNDLE_TOO_LARGE
        staging_root = db_path.parent / "move_staging"
        assert not staging_root.exists() or not any(staging_root.iterdir())


def test_scrub_tool_call_normalizes_paths_and_handles_git_diff() -> None:
    secret_body = "TOP_SECRET_VALUE_WITHOUT_PREFIX"
    cases = [
        ("read_file", {"path": ".env/"}),
        ("write_file", {"path": ".env\u200b", "content": secret_body}),
        ("edit_file", {"path": "sub\\.env", "old_text": secret_body, "new_text": secret_body}),
        ("read_file", {"path": "id_rsa/"}),
        ("git_diff", {"path": ".env.prod"}),
        ("git_diff", {"path": "id_rsa"}),
    ]
    for tool_name, args in cases:
        cleaned = _scrub_tool_call(
            {
                "id": "tc1",
                "name": tool_name,
                "arguments_json": json.dumps(args),
                "status": "completed",
                "diff_preview": f"+{secret_body}",
                "output": secret_body,
            },
            lambda s: s,
        )
        assert cleaned["diff_preview"] is None, (tool_name, args)
        assert cleaned["output"] == "(hidden: secret file)", (tool_name, args)
        parsed = json.loads(cleaned["arguments_json"])
        for key in ("content", "old_text", "new_text"):
            if key in args:
                assert parsed[key] == "(hidden: secret file)", (tool_name, args)


async def test_env_spread_and_subdir_locks(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (app, mac, _port):
        repo = _init_repo(tmp_path / "repo", origin="git@github.com:Acme/Spread.git")
        subdir = repo / "sub"
        subdir.mkdir()
        (subdir / "note.txt").write_text("hi\n", encoding="utf-8")
        (repo / ".env").write_text("OPENAI_API_KEY=orig\n", encoding="utf-8")

        # Subdir overlap: locked /repo/sub blocks ?project=/repo.
        s_sub = (await mac.post("/api/sessions", json={"workspace_path": str(subdir)})).json()["id"]
        await app.state.moves._persist(
            MoveRecord(
                session_id=s_sub,
                held_by="remote-mac",
                epoch=1,
                move_id="m-sub",
                move_state="moved",
                target_id="remote-mac",
                source_id=app.state.config.server_id,
            )
        )
        assert (
            await mac.put(
                "/api/files/save", params={"project": str(repo)}, json={"path": "README.md", "text": "x"}
            )
        ).status_code == 409

        # Subdir overlap: locked /repo blocks ?project=/repo/sub.
        repo2 = _init_repo(tmp_path / "repo2", origin="git@github.com:Acme/Spread2.git")
        sub2 = repo2 / "sub"
        sub2.mkdir()
        (sub2 / "note.txt").write_text("hi\n", encoding="utf-8")
        s_root = (await mac.post("/api/sessions", json={"workspace_path": str(repo2)})).json()["id"]
        await app.state.moves._persist(
            MoveRecord(
                session_id=s_root,
                held_by="remote-mac",
                epoch=1,
                move_id="m-root",
                move_state="moved",
                target_id="remote-mac",
                source_id=app.state.config.server_id,
            )
        )
        assert (
            await mac.put(
                "/api/files/save", params={"project": str(sub2)}, json={"path": "note.txt", "text": "x"}
            )
        ).status_code == 409

        # Copy spread: locked copy s1 blocks project-level and everywhere env/save mutations.
        repo3 = _init_repo(tmp_path / "repo3", origin="git@github.com:Acme/Spread3.git")
        (repo3 / ".env").write_text("OPENAI_API_KEY=orig\n", encoding="utf-8")
        s1_data = (
            await mac.post("/api/sessions", json={"workspace_path": str(repo3), "own_copy": True})
        ).json()
        s2_data = (
            await mac.post("/api/sessions", json={"workspace_path": str(repo3), "own_copy": True})
        ).json()
        s1, s1_ws = s1_data["id"], Path(s1_data["workspace_path"])
        s2 = s2_data["id"]
        (s1_ws / ".env").write_text("OPENAI_API_KEY=orig\n", encoding="utf-8")
        (Path(s2_data["workspace_path"]) / ".env").write_text("OPENAI_API_KEY=orig\n", encoding="utf-8")
        await app.state.moves._persist(
            MoveRecord(
                session_id=s1,
                held_by="remote-mac",
                epoch=1,
                move_id="m-copy",
                move_state="moved",
                target_id="remote-mac",
                source_id=app.state.config.server_id,
            )
        )

        proj_save = await mac.post(
            "/api/env/save",
            params={"project": str(repo3)},
            json={"path": ".env", "set": {"OPENAI_API_KEY": "new1"}},
        )
        assert proj_save.status_code == 409
        assert "orig" in (s1_ws / ".env").read_text(encoding="utf-8")

        spread_save = await mac.post(
            "/api/env/save",
            params={"session": s2},
            json={"path": ".env", "set": {"OPENAI_API_KEY": "new2"}, "everywhere": ["OPENAI_API_KEY"]},
        )
        assert spread_save.status_code == 409
        assert "orig" in (s1_ws / ".env").read_text(encoding="utf-8")

        local_save = await mac.post(
            "/api/env/save",
            params={"session": s2},
            json={"path": ".env", "set": {"OPENAI_API_KEY": "local2"}},
        )
        assert local_save.status_code == 200
        assert "orig" in (s1_ws / ".env").read_text(encoding="utf-8")


async def test_export_scrubs_attachments_and_images_and_preserves_on_move_and_reclaim(
    tmp_path: Path,
) -> None:
    empty_sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            src_repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/Att.git")
            dst_repo = _init_repo(tmp_path / "dst" / "repo", origin="https://github.com/Acme/Att.git")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)
            rotated = "rotatedEnvSecret99887766"
            inline_sk = "sk-proj-attachedSecret123456"
            valid_img_url = "data:image/png;base64," + rotated
            raw_img_url = f"not-an-image {inline_sk} {rotated}"
            clean_img_url = "data:image/png;base64,iVBORw0KGgo="

            sid = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]
            await src_app.state.db.add_message(
                ChatMessage(
                    id="att-u1",
                    session_id=sid,
                    role="user",
                    content="see attached",
                    image_data_urls=[raw_img_url, valid_img_url, clean_img_url],
                    pins=[
                        PreviewPin(
                            id="p1",
                            label="box",
                            image_data_url=raw_img_url,
                        )
                    ],
                    attachments=[
                        MessageAttachment(
                            kind="window",
                            title=f"Win {rotated}",
                            source=f"App {inline_sk}",
                            text=f"Body {rotated} and {inline_sk}",
                        )
                    ],
                    created_at=utc_now(),
                )
            )
            # Rotate secret after message insert so DB holds the raw value.
            (src_repo / ".env").write_text(f"API_KEY={rotated}\n", encoding="utf-8")
            src_app.state.agent.nets.forget(sid)

            res = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            assert res.status_code == 200, res.text
            dst_msgs = await dst_app.state.db.list_messages(sid)
            assert len(dst_msgs) == 1
            dumped = dst_msgs[0].model_dump_json()
            assert rotated not in dumped
            assert inline_sk not in dumped
            assert len(dst_msgs[0].attachments) == 1
            assert dst_msgs[0].attachments[0].kind == "window"
            assert clean_img_url in dst_msgs[0].image_data_urls

            # Reclaim preserves attachments and image_data_urls on the forked session.
            sid2 = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]
            await src_app.state.db.add_message(
                ChatMessage(
                    id="att-u2",
                    session_id=sid2,
                    role="user",
                    content="keep attachment",
                    image_data_urls=[clean_img_url],
                    attachments=[
                        MessageAttachment(kind="window", title="Editor", source="Xcode", text="snippet")
                    ],
                    created_at=utc_now(),
                )
            )
            await src_app.state.moves._persist(
                MoveRecord(
                    session_id=sid2,
                    held_by=peer.server_id,
                    epoch=1,
                    move_id="m-fork-att",
                    move_state="committed",
                    target_id=peer.server_id,
                    source_id=src_app.state.config.server_id,
                    finalize_sent=True,
                )
            )
            reclaimed = await src_mac.post(f"/api/sessions/{sid2}/move/reclaim")
            assert reclaimed.status_code == 200, reclaimed.text
            fork_msgs = await src_app.state.db.list_messages(reclaimed.json()["session_id"])
            assert len(fork_msgs) == 1
            assert fork_msgs[0].image_data_urls == [clean_img_url]
            assert fork_msgs[0].attachments == [
                MessageAttachment(kind="window", title="Editor", source="Xcode", text="snippet")
            ]

            # Sanity-check unknown target path cannot bypass known project check via empty archive.
            unknown = tmp_path / "untracked"
            unknown.mkdir()
            denied = await dst_mac.post(
                "/api/places/move/receive",
                json={
                    "session_id": "s-unk",
                    "move_id": "m-unk",
                    "epoch": 0,
                    "source_id": "remote-src",
                    "target_id": dst_app.state.config.server_id,
                    "target_path": str(unknown),
                    "canonical_remote": None,
                    "session": {"title": "Bad"},
                    "archive_b64": "",
                    "archive_sha256": empty_sha,
                },
            )
            assert denied.status_code == 403


async def test_receive_blocks_remote_mismatch_non_mac_local_session_and_other_peer(
    tmp_path: Path,
) -> None:
    empty_sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    async with _helper(tmp_path) as (app, mac, port):
        repo = _init_repo(tmp_path / "repo", origin="git@github.com:Acme/Guard.git")
        await app.state.db.save_project(str(repo), "{}")

        # Passing canonical_remote=None must still reject a target folder with a Git remote.
        mismatch = await mac.post(
            "/api/places/move/receive",
            json={
                "session_id": "s-mis",
                "move_id": "m-mis",
                "epoch": 0,
                "source_id": "remote-src",
                "target_id": app.state.config.server_id,
                "target_path": str(repo),
                "canonical_remote": None,
                "session": {"title": "Mismatch"},
                "archive_b64": "",
                "archive_sha256": empty_sha,
            },
        )
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"] == words.MOVE_REMOTE_MISMATCH

        # Locally held unmoved session rejects receive_move without locking out writes.
        local_sid = (await mac.post("/api/sessions", json={"workspace_path": str(repo)})).json()["id"]
        bad_bytes = b"not-a-gzip"
        import hashlib

        bad_local = await mac.post(
            "/api/places/move/receive",
            json={
                "session_id": local_sid,
                "move_id": "m-lockout",
                "epoch": 0,
                "source_id": "other",
                "target_id": app.state.config.server_id,
                "target_path": str(repo),
                "canonical_remote": "github.com/Acme/Guard",
                "session": {"title": "Steal"},
                "archive_b64": base64.b64encode(bad_bytes).decode("ascii"),
                "archive_sha256": hashlib.sha256(bad_bytes).hexdigest(),
            },
        )
        assert bad_local.status_code == 409
        assert app.state.moves.record_for(local_sid) is None
        assert (await mac.patch(f"/api/sessions/{local_sid}", json={"title": "Still mine"})).status_code == 200

        # Idle locally owned row also rejects receive_move regardless of higher epoch.
        await app.state.moves._persist(
            MoveRecord(
                session_id=local_sid,
                held_by=app.state.config.server_id,
                epoch=1,
                move_id="m-prev",
                move_state="idle",
            )
        )
        high_epoch = await mac.post(
            "/api/places/move/receive",
            json={
                "session_id": local_sid,
                "move_id": "m-steal-2",
                "epoch": 99,
                "source_id": "other",
                "target_id": app.state.config.server_id,
                "target_path": str(repo),
                "canonical_remote": "github.com/Acme/Guard",
                "session": {"title": "Steal"},
                "archive_b64": "",
                "archive_sha256": empty_sha,
            },
        )
        assert high_epoch.status_code == 409
        kept = app.state.moves.record_for(local_sid)
        assert kept is not None and kept.held_by == app.state.config.server_id and kept.move_state == "idle"

        # Non-Mac paired phone with all rights is refused with 403 on move receiver routes.
        p_phone = await mac.post("/api/pairing", json={"kind": "phone", "rights": "all"})
        phone = await DoorPhone.connect(Keys.from_code(p_phone.json()["pairing_uri"]), port)
        try:
            assert (
                await phone.request(
                    "POST",
                    "/api/places/move/receive",
                    json={
                        "session_id": "s-phone",
                        "move_id": "m-phone",
                        "epoch": 0,
                        "source_id": "remote-src",
                        "target_id": app.state.config.server_id,
                        "target_path": str(repo),
                        "canonical_remote": "github.com/Acme/Guard",
                        "session": {"title": "Phone"},
                        "archive_b64": "",
                        "archive_sha256": empty_sha,
                    },
                )
            ).status == 403
            assert (
                await phone.request(
                    "POST",
                    "/api/places/move/finalize",
                    json={"session_id": "s-phone", "move_id": "m-phone", "epoch": 1},
                )
            ).status == 403
            assert (
                await phone.request(
                    "POST",
                    "/api/places/move/abort",
                    json={"session_id": "s-phone", "move_id": "m-phone", "epoch": 0},
                )
            ).status == 403
        finally:
            await phone.leave()

        # A second paired Mac cannot finalize or abort the first paired Mac's staged move.
        p_a = await mac.post("/api/pairing", json={"kind": "mac", "rights": "all"})
        p_b = await mac.post("/api/pairing", json={"kind": "mac", "rights": "all"})
        mac_a = await DoorPhone.connect(Keys.from_code(p_a.json()["pairing_uri"]), port)
        mac_b = await DoorPhone.connect(Keys.from_code(p_b.json()["pairing_uri"]), port)
        try:
            ack = await mac_a.request(
                "POST",
                "/api/places/move/receive",
                json={
                    "session_id": "s-peer",
                    "move_id": "m-peer",
                    "epoch": 0,
                    "source_id": "mac-a",
                    "target_id": app.state.config.server_id,
                    "target_path": str(repo),
                    "canonical_remote": "github.com/Acme/Guard",
                    "session": {"title": "Peer A"},
                    "archive_b64": "",
                    "archive_sha256": empty_sha,
                },
            )
            assert ack.status == 200
            assert (
                await mac_b.request(
                    "POST",
                    "/api/places/move/finalize",
                    json={"session_id": "s-peer", "move_id": "m-peer", "epoch": 1},
                )
            ).status == 403
            assert (
                await mac_b.request(
                    "POST",
                    "/api/places/move/abort",
                    json={"session_id": "s-peer", "move_id": "m-peer", "epoch": 0, "source_id": "mac-a"},
                )
            ).status == 403
        finally:
            await mac_a.leave()
            await mac_b.leave()


async def test_finalize_validates_before_ack_and_keeps_live_files_on_db_error(
    tmp_path: Path,
) -> None:
    empty_sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    async with _helper(tmp_path / "dst") as (dst_app, dst_mac, _dst_port):
        src_repo = _init_repo(tmp_path / "src_repo", origin="git@github.com:Acme/Fin.git")
        dst_repo = _init_repo(tmp_path / "dst_repo", origin="https://github.com/Acme/Fin.git")
        (dst_repo / "README.md").write_text("keep live\n", encoding="utf-8")
        await dst_app.state.db.save_project(str(dst_repo), "{}")

        # Invalid message payload fails before entering awaiting_finalize.
        invalid = await dst_mac.post(
            "/api/places/move/receive",
            json={
                "session_id": "s-bad-msg",
                "move_id": "m-bad-msg",
                "epoch": 0,
                "source_id": "remote-src",
                "target_id": dst_app.state.config.server_id,
                "target_path": str(dst_repo),
                "canonical_remote": "github.com/Acme/Fin",
                "session": {"title": "Bad"},
                "messages": [{"id": "m1"}],
                "archive_b64": "",
                "archive_sha256": empty_sha,
            },
        )
        assert invalid.status_code == 422
        assert dst_app.state.moves.record_for("s-bad-msg") is None

        # Simulate DB failure inside _import_session_state during finalize_move.
        bundle_file = tmp_path / "fin.bundle"
        _git(src_repo, "checkout", "-qb", "fin-branch")
        (src_repo / "x.txt").write_text("x\n", encoding="utf-8")
        _git(src_repo, "add", "x.txt")
        _git(src_repo, "commit", "-qm", "fin")
        _git(src_repo, "bundle", "create", str(bundle_file), "--branches", "HEAD")
        raw_archive, archive_sha = _make_archive(
            {"repo.bundle": bundle_file.read_bytes(), "files/README.md": b"overwritten\n"}
        )
        ack = await dst_mac.post(
            "/api/places/move/receive",
            json={
                "session_id": "s-fin-fail",
                "move_id": "m-fin-fail",
                "epoch": 0,
                "source_id": "remote-src",
                "target_id": dst_app.state.config.server_id,
                "target_path": str(dst_repo),
                "canonical_remote": "github.com/Acme/Fin",
                "session": {"title": "Fail"},
                "archive_b64": base64.b64encode(raw_archive).decode("ascii"),
                "archive_sha256": archive_sha,
            },
        )
        assert ack.status_code == 200

        async def boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("sqlite boom")

        real_import = dst_app.state.moves._import_session_state
        dst_app.state.moves._import_session_state = boom
        try:
            with pytest.raises(RuntimeError, match="sqlite boom"):
                await dst_app.state.moves.finalize_move(
                    FinalizeMoveRequest(
                        session_id="s-fin-fail",
                        move_id="m-fin-fail",
                        epoch=1,
                        target_id=dst_app.state.config.server_id,
                    )
                )
        finally:
            dst_app.state.moves._import_session_state = real_import

        assert (dst_repo / "README.md").read_text(encoding="utf-8") == "keep live\n"
        assert _git(dst_repo, "for-each-ref", "refs/hypergravity/moved/") == ""
        still_waiting = dst_app.state.moves.record_for("s-fin-fail")
        assert still_waiting is not None and still_waiting.move_state == "awaiting_finalize"


async def test_project_write_and_env_spread_serialize_with_move_session(
    tmp_path: Path,
) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/Ser.git")
            dst_repo = _init_repo(tmp_path / "dst" / "repo", origin="https://github.com/Acme/Ser.git")
            (repo / ".env").write_text("OPENAI_API_KEY=orig\n", encoding="utf-8")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)
            s1_data = (
                await src_mac.post("/api/sessions", json={"workspace_path": str(repo)})
            ).json()
            s1 = s1_data["id"]

            # Hold s1's lock to verify ?project=/repo waits until s1 enters transferring, then returns 409.
            s1_lock = src_app.state.steps.lock_for(s1)
            await s1_lock.acquire()
            write_task = asyncio.create_task(
                src_mac.put(
                    "/api/files/save",
                    params={"project": str(repo)},
                    json={"path": "README.md", "text": "raced\n"},
                )
            )
            await asyncio.sleep(0.05)
            assert not write_task.done()
            await src_app.state.moves._persist(
                MoveRecord(
                    session_id=s1,
                    held_by=src_app.state.config.server_id,
                    epoch=0,
                    move_id="m-ser",
                    move_state="transferring",
                    target_id=peer.server_id,
                    source_id=src_app.state.config.server_id,
                )
            )
            s1_lock.release()
            write_res = await asyncio.wait_for(write_task, timeout=5.0)
            assert write_res.status_code == 409
            assert (repo / "README.md").read_text(encoding="utf-8") == "hello\n"

            # Unlock s1 so the sibling-copy check below waits on c1's lock instead of failing early on s1.
            await src_app.state.moves._persist(
                MoveRecord(
                    session_id=s1,
                    held_by=src_app.state.config.server_id,
                    epoch=1,
                    move_id="m-ser",
                    move_state="idle",
                )
            )

            # Same check for everywhere env/save from a sibling copy.
            c1_data = (
                await src_mac.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})
            ).json()
            c2_data = (
                await src_mac.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True})
            ).json()
            c1, c2 = c1_data["id"], c2_data["id"]
            (Path(c1_data["workspace_path"]) / ".env").write_text("OPENAI_API_KEY=orig\n", encoding="utf-8")
            (Path(c2_data["workspace_path"]) / ".env").write_text("OPENAI_API_KEY=orig\n", encoding="utf-8")
            c1_lock = src_app.state.steps.lock_for(c1)
            await c1_lock.acquire()
            env_task = asyncio.create_task(
                src_mac.post(
                    "/api/env/save",
                    params={"session": c2},
                    json={"path": ".env", "set": {"OPENAI_API_KEY": "raced"}, "everywhere": ["OPENAI_API_KEY"]},
                )
            )
            await asyncio.sleep(0.05)
            assert not env_task.done()
            await src_app.state.moves._persist(
                MoveRecord(
                    session_id=c1,
                    held_by=src_app.state.config.server_id,
                    epoch=0,
                    move_id="m-ser-c1",
                    move_state="transferring",
                    target_id=peer.server_id,
                    source_id=src_app.state.config.server_id,
                )
            )
            c1_lock.release()
            env_res = await asyncio.wait_for(env_task, timeout=5.0)
            assert env_res.status_code == 409
            assert "orig" in (Path(c1_data["workspace_path"]) / ".env").read_text(encoding="utf-8")


async def test_move_cancels_inflight_load_model_and_blocks_update(tmp_path: Path) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            src_repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/Load.git")
            dst_repo = _init_repo(tmp_path / "dst" / "repo", origin="https://github.com/Acme/Load.git")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)
            created = (
                await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo), "model_id": "old-model"})
            ).json()
            sid = created["id"]

            started = asyncio.Event()
            release = asyncio.Event()
            was_cancelled = False

            async def slow_load(model_id: str, context_length: int = 0, progress_cb: Any = None) -> None:
                nonlocal was_cancelled
                started.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    was_cancelled = True
                    # Simulate a loader that finishes late despite cancellation.
                    return

            src_app.state.lmstudio.load_model_streaming = slow_load
            await src_app.state.agent.handle_load_model(sid, "new-model", context_length=8192)
            await asyncio.wait_for(started.wait(), timeout=5.0)

            moved = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            assert moved.status_code == 200, moved.text
            assert was_cancelled
            release.set()
            await asyncio.sleep(0.05)

            after = await src_app.state.db.get_session(sid)
            assert after is not None
            assert after.model_id == "old-model"
            assert after.context_length != 8192


async def test_pending_abort_survives_move_to_other_target_with_original_epoch(
    tmp_path: Path,
) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "b") as (b_app, b_mac, b_port):
            async with _helper(tmp_path / "c") as (c_app, c_mac, c_port):
                src_repo = _init_repo(tmp_path / "src" / "repo", origin="git@github.com:Acme/Two.git")
                b_repo = _init_repo(tmp_path / "b" / "repo", origin="https://github.com/Acme/Two.git")
                c_repo = _init_repo(tmp_path / "c" / "repo", origin="https://github.com/Acme/Two.git")
                peer_b = await _pair_two(src_app, b_app, b_mac, b_port, dst_repo=b_repo)
                peer_c = await _pair_two(src_app, c_app, c_mac, c_port, dst_repo=c_repo)
                sid = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]

                real_transport = RegistryMoveTransport(src_app.state.places)
                b_online = False
                seen_abort_epochs: list[int] = []

                class FlakyBTransport:
                    async def receive(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                        res = await real_transport.receive(target_id, payload)
                        if target_id == peer_b.server_id:
                            raise MoveTransportError("dropped from B before ack")
                        return res

                    async def finalize(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                        return await real_transport.finalize(target_id, payload)

                    async def abort(self, target_id: str, payload: dict[str, Any]) -> dict[str, Any]:
                        if target_id == peer_b.server_id:
                            if not b_online:
                                raise MoveTransportError("B offline")
                            seen_abort_epochs.append(payload["epoch"])
                        return await real_transport.abort(target_id, payload)

                src_app.state.moves._transport = FlakyBTransport()
                res_b = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer_b.server_id})
                assert res_b.status_code == 502
                m1_id = res_b.json()["move"]["move_id"]
                assert res_b.json()["move"]["epoch"] == 1

                # While B is still offline, move to C succeeds and keeps B's pending abort with epoch 0.
                res_c = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer_c.server_id})
                assert res_c.status_code == 200, res_c.text
                src_rec = src_app.state.moves.record_for(sid)
                assert src_rec is not None
                assert src_rec.held_by == peer_c.server_id
                assert src_rec.move_state == "committed"
                assert src_rec.pending_abort_move_id == m1_id
                assert src_rec.pending_abort_target_id == peer_b.server_id
                assert src_rec.pending_abort_epoch == 0

                b_online = True
                assert await src_app.state.moves.retry_pending_aborts() == 1
                assert seen_abort_epochs == [0]
                b_rec = b_app.state.moves.record_for(sid)
                assert b_rec is not None and b_rec.move_state == "rolled_back"
                src_after = src_app.state.moves.record_for(sid)
                assert src_after is not None
                assert src_after.held_by == peer_c.server_id
                assert src_after.move_state == "committed"
                assert src_after.pending_abort_move_id is None
                assert src_after.pending_abort_target_id is None
                assert src_after.pending_abort_epoch is None


async def test_move_zero_commit_git_repo(tmp_path: Path) -> None:
    async with _helper(tmp_path / "src") as (src_app, src_mac, _src_port):
        async with _helper(tmp_path / "dst") as (dst_app, dst_mac, dst_port):
            src_repo = _init_repo(
                tmp_path / "src" / "repo",
                origin="git@github.com:Acme/Empty.git",
                commit=False,
            )
            dst_repo = _init_repo(
                tmp_path / "dst" / "repo",
                origin="https://github.com/Acme/Empty.git",
                commit=False,
            )
            (src_repo / "app.py").write_text("print('new')\n", encoding="utf-8")
            peer = await _pair_two(src_app, dst_app, dst_mac, dst_port, dst_repo=dst_repo)
            sid = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]

            moved = await src_mac.post(f"/api/sessions/{sid}/move", json={"place_id": peer.server_id})
            assert moved.status_code == 200, moved.text
            assert (dst_repo / "app.py").read_text(encoding="utf-8") == "print('new')\n"

            # Staged secret files still block a zero-commit repo move.
            sid2 = (await src_mac.post("/api/sessions", json={"workspace_path": str(src_repo)})).json()["id"]
            (src_repo / ".env.prod").write_text("SECRET=1\n", encoding="utf-8")
            _git(src_repo, "add", ".env.prod")
            blocked = await src_mac.post(f"/api/sessions/{sid2}/move", json={"place_id": peer.server_id})
            assert blocked.status_code == 409
            assert blocked.json()["secret_paths"] == [".env.prod"]


async def test_move_keeps_local_edits_and_carries_deletions(tmp_path: Path) -> None:
    async with _helper(tmp_path / "src") as (src, mac, _):
        async with _helper(tmp_path / "dst") as (dst, remote, port):
            origin = "git@github.com:Acme/Dirty.git"
            here = _init_repo(tmp_path / "src/repo", origin=origin)
            there = _init_repo(tmp_path / "dst/repo", origin=origin)
            (there / "README.md").write_text("unfinished work")
            (here / "README.md").unlink()
            (here / "new.py").write_text("new")
            peer = await _pair_two(src, dst, remote, port, dst_repo=there)
            sid = (await mac.post("/api/sessions", json={"workspace_path": str(here)})).json()["id"]
            route = f"/api/sessions/{sid}/move"
            body = {"target_place_id": peer.server_id}
            assert (await mac.post(route, json={**body, "confirm": False})).status_code == 409
            result = await mac.post(route, json={**body, "confirm": True})
            assert result.status_code == 200, result.text
            moved = await dst.state.db.get_session(sid)
            assert moved.copy_of == str(there)
            folder = Path(moved.workspace_path)
            assert not (folder / "README.md").exists()
            assert (folder / "new.py").read_text() == "new"
            assert (there / "README.md").read_text() == "unfinished work"
            assert not (there / "new.py").exists()


async def test_bad_archive_and_disk_full_leave_no_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.places import move

    async with _helper(tmp_path) as (app, mac, _):
        folder = tmp_path / "plain"
        folder.mkdir()
        await app.state.db.save_project(str(folder), "{}")
        local = (await mac.post("/api/sessions", json={"workspace_path": str(folder)})).json()["id"]
        abort = await mac.post("/api/places/move/abort", json={
            "session_id": local, "move_id": "fake", "epoch": 0, "source_id": "elsewhere",
        })
        assert abort.status_code == 409
        assert app.state.moves.record_for(local) is None
        (folder / "alias").symlink_to(tmp_path)
        for name in ("../outside", ".GiT/config", ".ENV", "alias/file", "safe"):
            data, digest = _make_archive({f"files/{name}": b"text"})
            ack = await mac.post("/api/places/move/receive", json={
                "session_id": "incoming", "move_id": "transfer", "epoch": 0,
                "source_id": "elsewhere", "target_id": app.state.config.server_id,
                "target_path": str(folder), "session": {}, "snapshot": True,
                "archive_b64": base64.b64encode(data).decode(), "archive_sha256": digest,
            })
            assert ack.status_code == (200 if name == "safe" else 409), ack.text

        def disk_full(*args: Any) -> None:
            raise OSError(28, "No space left")

        monkeypatch.setattr(move, "_apply_staged_overlay", disk_full)
        with pytest.raises(OSError, match="No space"):
            await app.state.moves.finalize_move(
                FinalizeMoveRequest(session_id="incoming", move_id="transfer", epoch=1)
            )
        assert await app.state.db.get_session("incoming") is None
        assert app.state.moves.lock_reason("incoming")
        assert not (folder / "safe").exists()
        assert not (tmp_path / "file").exists()


async def test_known_value_in_old_blob_blocks_snapshot(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (app, mac, _):
        folder = _init_repo(tmp_path / "repo")
        secret = "only_in_history_745209"
        (folder / ".env").write_text(f"API_KEY={secret}\n")
        (folder / "notes").write_text(secret)
        _git(folder, "add", "notes")
        _git(folder, "commit", "-qm", "notes")
        (folder / "notes").write_text("clean")
        _git(folder, "commit", "-qam", "clean")
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(folder)})).json()["id"]
        with pytest.raises(MoveError) as blocked:
            await app.state.moves.export_session_package(
                await app.state.db.get_session(sid), move_id="safe", epoch=0,
                target_id="studio", target_path="/project", source_remote=None,
            )
        assert str(blocked.value) == words.MOVE_HISTORY_SECRET
        assert secret not in str(blocked.value)


def test_plain_move_never_replaces_an_edit_after_preflight(tmp_path: Path) -> None:
    from hypergravity_server.places import move

    stage, target = tmp_path / "stage", tmp_path / "target"
    stage.mkdir()
    target.mkdir()
    for name in ("a", "b"):
        (stage / name).write_text("from remote")
    move._check_new_files(stage, target)
    (target / "b").write_text("from here")
    with pytest.raises(move.MoveError):
        move._apply_staged_overlay(stage, str(target))
    assert (target / "b").read_text() == "from here"
    assert not (target / "a").exists()

    (stage / "b").unlink()
    installed = move._apply_staged_overlay(stage, str(target))
    (target / "a").write_text("a later edit")
    move._restore_overlay_backups(installed)
    assert (target / "a").read_text() == "a later edit"


async def test_cancel_during_overlay_waits_for_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server.places import move

    async with _helper(tmp_path) as (app, mac, _):
        folder = tmp_path / "plain"
        folder.mkdir()
        await app.state.db.save_project(str(folder), "{}")
        data, digest = _make_archive({"files/new": b"text"})
        ack = await mac.post("/api/places/move/receive", json={
            "session_id": "incoming", "move_id": "transfer", "epoch": 0,
            "source_id": "elsewhere", "target_id": app.state.config.server_id,
            "target_path": str(folder), "session": {}, "snapshot": True,
            "archive_b64": base64.b64encode(data).decode(), "archive_sha256": digest,
        })
        assert ack.status_code == 200
        entered, resume = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()
        original = move._apply_staged_overlay

        def pause(*args: Any) -> list[move._OverlayBackup]:
            loop.call_soon_threadsafe(entered.set)
            assert resume.wait(10)
            return original(*args)

        monkeypatch.setattr(move, "_apply_staged_overlay", pause)
        request = FinalizeMoveRequest(session_id="incoming", move_id="transfer", epoch=1)
        task = asyncio.create_task(app.state.moves.finalize_move(request))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            resume.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not (folder / "new").exists()
        assert await app.state.db.get_session("incoming") is None
        assert app.state.moves.lock_reason("incoming")
