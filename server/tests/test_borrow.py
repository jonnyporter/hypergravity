"""Two encrypted doors and independent databases. Neither needs a model installed."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest

from hypergravity_server import model_wire
from hypergravity_server.config import decode_key
from hypergravity_server.lmstudio import StreamEvent
from hypergravity_server.places.registry import PlaceRegistry
from hypergravity_server.relay import Relay
from tests.fake_relay import FakeRelay
from tests.phone import DoorPhone, Keys, Left, Stream
from tests.support.scripted_model import MODEL, ScriptedModel
from tests.test_channel import _until
from tests.test_other_computer import probe
from tests.test_places_api import _helper


@asynccontextmanager
async def paired(
    root: Path, model: ScriptedModel, *, relay: bool = False, rights: str = "all"
) -> AsyncIterator[tuple[Any, Any, DoorPhone, str]]:
    async with AsyncExitStack() as stack:
        env = stack.enter_context(pytest.MonkeyPatch.context())
        env.setenv("HYPERGRAVITY_CONFIG", str(root / "mac/config.json"))
        local, mac, local_port = await stack.enter_async_context(_helper(root / "mac"))
        book = local.state.devices
        phone = await DoorPhone.connect(Keys(decode_key(book.public_key), decode_key(book.invite())), local_port)
        stack.push_async_callback(phone.leave)
        env.setenv("HYPERGRAVITY_CONFIG", str(root / "host/config.json"))
        host, remote, port = await stack.enter_async_context(_helper(root / "host", lmstudio=model))
        pair = await remote.post("/api/pairing", json={"kind": "mac", "rights": rights})
        parts = urlsplit(pair.json()["pairing_uri"])
        fields = dict(parse_qsl(parts.query))
        for field in ("lan", "tailscale", "relay", "proof", "place"):
            fields.pop(field, None)
        if relay:
            fake = await stack.enter_async_context(FakeRelay())
            cfg = host.state.config
            room = Relay(host, host.state.devices, cfg, fake.url)
            room.start()
            stack.push_async_callback(room.stop)
            await _until(lambda: room.connected)
            fields.update(relay=fake.url, place=cfg.wormhole_room_id, proof=cfg.wormhole_client_proof)
        else:
            fields["lan"] = f"http://127.0.0.1:{port}"
        link = parts._replace(query=urlencode(fields)).geturl()
        added = await mac.post("/api/places/mac", json={"uri": link})
        assert added.status_code == 200
        await mac.get("/api/places")
        await local.state.places.wait_refreshes()
        yield local, host, phone, fields["server_id"]


async def choose(phone: DoorPhone, peer: str) -> dict[str, Any]:
    places = (await phone.get("/api/places")).json()["places"]
    return next(row for row in places if row["id"] == peer)["models"][0]["borrowed"]


async def session(phone: DoorPhone, folder: Path, name: str) -> tuple[str, Stream]:
    reply = await phone.request("POST", "/api/sessions", json={
        "workspace_path": str(folder), "model_id": name, "agent_mode": "agent",
        "reasoning_effort": "high", "context_length": 8192,
    })
    assert reply.status == 200
    sid = reply.json()["id"]
    return sid, await phone.websocket(f"/ws/sessions/{sid}")


async def until(ws: Stream, kind: str = "idle") -> list[dict[str, Any]]:
    events = []
    async with asyncio.timeout(10):
        while True:
            event = await ws.receive_json()
            events.append(event)
            if event["type"] == "error" and kind != "idle":
                pytest.fail("Session reported an error before " + kind)
            if event["type"] == kind or (kind == "idle" and event["type"] == "status" and event["state"] == "idle"):
                return events


class Thinking(ScriptedModel):
    def is_ours(self, model_id: str) -> bool:
        return True

    async def forget(self, conversation: str) -> None:
        self.forgotten = conversation

    async def stream_chat_completion(self, **args: Any) -> AsyncIterator[StreamEvent]:
        self.cache_id = args["conversation"]
        self.options = (args["model_id"], args["effort"], args["context_length"])
        yield StreamEvent(kind="loading", figures={"progress": 0.5})
        yield StreamEvent(kind="reasoning_delta", text="Checking")
        yield StreamEvent(kind="speed", figures={
            "kept": 1, "read": 30, "written": 2, "read_seconds": 0.5, "write_seconds": 0.1, "guessed": 0,
        })
        async for event in super().stream_chat_completion(**args):
            yield event


@pytest.mark.parametrize("relay", [False, True])
async def test_session_stays_here(tmp_path: Path, relay: bool) -> None:
    model = Thinking(("write_file", {"path": "made.txt", "content": "here"}), "Finished.")
    folder = tmp_path / "project"
    folder.mkdir()
    secret = "only-known-in-this-project-990823"
    (folder / ".env").write_text(f"PASSWORD={secret}\n")
    async with paired(tmp_path, model, relay=relay) as (local, host, phone, peer):
        name = (await choose(phone, peer))["id"]
        assert name != MODEL and model_wire.borrowed(name)
        sid, ws = await session(phone, folder, name)
        await ws.send_json({"type": "send_message", "content": "Write a file. " + secret})
        first = await until(ws, "approval_required")
        assert first[-1]["type"] == "approval_required"
        assert not (folder / "made.txt").exists()
        await ws.send_json({"type": "approval_decision", "approval_id": first[-1]["approval"]["id"], "decision": "approve"})
        events = first + await until(ws)
        assert (folder / "made.txt").read_text() == "here"
        assert not (tmp_path / "host/made.txt").exists()
        assert not await host.state.agent.db.list_sessions()
        assert not local.state.lmstudio.recorded_requests and not local.state.lmstudio.load_calls
        assert model.options == (MODEL, "high", 8192)
        await _until(lambda: getattr(model, "forgotten", None) == model.cache_id)
        assert model.cache_id != sid
        assert len(model.requests) == 2 and model.told.results
        if secret in json.dumps(model.requests):
            pytest.fail("A project secret reached the lender")
        assert {"model_load_progress", "model_speed", "reasoning_delta", "content_delta"} <= {e["type"] for e in events}
        detail = (await phone.get(f"/api/sessions/{sid}")).json()
        assert detail["messages"][-1]["content"] == "Finished."
        assert detail["session"]["model_id"] == name


class Pausing(ScriptedModel):
    def __init__(self) -> None:
        super().__init__()
        self.count = 0
        self.cancelled = asyncio.Event()

    async def load_model_streaming(self, model_id: str, context_length: int = 0, progress_cb: Any = None) -> None:
        if progress_cb:
            await progress_cb(0.8, "Loading")

    async def stream_chat_completion(self, **args: Any) -> AsyncIterator[StreamEvent]:
        self.count += 1
        if self.count == 1:
            try:
                yield StreamEvent(kind="content_delta", text="First word")
                await asyncio.Event().wait()
            finally:
                self.cancelled.set()
        yield StreamEvent(kind="content_delta", text="New answer")
        yield StreamEvent(kind="done", finish_reason="stop")


@pytest.mark.parametrize("stop", [False, True])
async def test_stop_or_break_keeps_words_and_never_replays(tmp_path: Path, stop: bool) -> None:
    model = Pausing()
    folder = tmp_path / "project"
    folder.mkdir()
    async with paired(tmp_path, model, relay=stop) as (local, host, phone, peer):
        name = (await choose(phone, peer))["id"]
        sid, ws = await session(phone, folder, name)
        await ws.send_json({"type": "send_message", "content": "Begin"})
        await until(ws, "content_delta")
        if stop:
            await ws.send_json({"type": "stop_generation"})
        else:
            await local.state.places.client_for_peer(peer).disconnect()
        await asyncio.wait_for(model.cancelled.wait(), 2)
        events = await until(ws)
        if not stop:
            assert any(e["type"] == "error" and "connection" in e["message"] for e in events)
        detail = (await phone.get(f"/api/sessions/{sid}")).json()
        assert detail["messages"][-1]["content"] == "First word"
        await choose(phone, peer)
        await local.state.places.wait_refreshes()
        assert model.count == 1
        await ws.send_json({"type": "send_message", "content": "Continue"})
        assert any(e.get("delta") == "New answer" for e in await until(ws))
        assert model.count == 2


@pytest.mark.parametrize("rights", ["look", "answer"])
async def test_requires_everything(tmp_path: Path, rights: str) -> None:
    async with paired(tmp_path, ScriptedModel(), rights=rights) as (local, host, phone, peer):
        choice = await choose(phone, peer)
        assert choice["state"] == "unsupported" and "Everything" in choice["line"]
        book = host.state.devices
        low = await DoorPhone.connect(Keys(decode_key(book.public_key), decode_key(book.invite(rights=rights))),
                                      local.state.places.get_peer(peer).helper_port())
        try:
            with pytest.raises(Left, match="4403"):
                await low.websocket(model_wire.PATH)
        finally:
            await low.leave()


async def test_cache_and_checker(tmp_path: Path) -> None:
    async with paired(tmp_path, ScriptedModel("Hello")) as (local, host, phone, peer):
        registry = local.state.places
        choice = await choose(phone, peer)
        await registry.wait_refreshes()
        saved = registry.get_peer(peer)
        await probe(tmp_path / "link", {
            "server_id": peer, "mac": saved.mac_key, "lan": saved.lan_url,
            "invite": host.state.devices.invite(kind="mac", rights="all"),
        }, "answer passed", 0)
        other = PlaceRegistry(config=local.state.config, peers_store=registry.peers)
        await other.start()
        try:
            row = (await other.get_place(peer))["models"][0]["borrowed"]
            assert row["id"] == choice["id"] and row["line"] == "Offline" and not row["loaded"]
        finally:
            await other.close()


async def test_keeps_the_lender_awake_while_only_words_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import channel
    from hypergravity_server.places.answers import borrow

    class Steady(ScriptedModel):
        async def stream_chat_completion(self, **args: Any) -> AsyncIterator[StreamEvent]:
            for _ in range(80):
                await asyncio.sleep(0.01)
                yield StreamEvent(kind="content_delta", text="word ")
            yield StreamEvent(kind="done", finish_reason="stop")

    async with paired(tmp_path, Steady()) as (local, host, phone, peer):
        choice = await choose(phone, peer)
        await local.state.places.wait_refreshes()
        client, _ = local.state.places.model_client(choice["id"])
        await client.disconnect()
        monkeypatch.setattr(channel, "QUIET_SECONDS", 0.45)
        client._quiet_seconds = 0.12
        client._ping_timeout = 0.08
        request = {"version": 1, "model_id": MODEL, "messages": [{"role": "user", "content": "Go"}]}
        kinds = [event.kind async for event in borrow(client, request)]
        assert kinds == ["content_delta"] * 80 + ["done"]


async def test_stop_while_the_model_loads(tmp_path: Path) -> None:
    class Loading(Pausing):
        async def load_model_streaming(self, model_id: str, context_length: int = 0, progress_cb: Any = None) -> None:
            try:
                await progress_cb(0.4, "Loading")
                await asyncio.Event().wait()
            finally:
                self.cancelled.set()

    model = Loading()
    async with paired(tmp_path, model) as (_, _, phone, peer):
        _, ws = await session(phone, tmp_path, (await choose(phone, peer))["id"])
        await ws.send_json({"type": "send_message", "content": "Begin"})
        await until(ws, "model_load_progress")
        await ws.send_json({"type": "stop_generation"})
        await asyncio.wait_for(model.cancelled.wait(), 2)
        await until(ws)
        assert model.count == 0


async def test_windows_only_lends_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hypergravity_server import main
    from hypergravity_server.places.client import MacClient

    identity = main.identity
    monkeypatch.setattr(main, "identity", lambda cfg: {
        **identity(cfg), "os": "windows", "arch": "x86_64", "hostname": "Tower",
    })
    reads = []
    get = MacClient.get

    async def record(client: MacClient, path: str, **kwargs: Any) -> Any:
        reads.append(path)
        return await get(client, path, **kwargs)

    monkeypatch.setattr(MacClient, "get", record)
    model = Thinking("On the PC.")
    folder = tmp_path / "project"
    folder.mkdir()
    async with paired(tmp_path, model) as (local, host, phone, peer):
        places = (await phone.get("/api/places")).json()["places"]
        pc = next(row for row in places if row["id"] == peer)
        assert pc["os"] == "windows" and pc["name"] == "Tower"
        choice = pc["models"][0]["borrowed"]
        assert choice["place_name"] == "Tower"
        sid, ws = await session(phone, folder, choice["id"])
        await ws.send_json({"type": "send_message", "content": "Begin"})
        assert any(e.get("delta") == "On the PC." for e in await until(ws))
        refused = await phone.request("POST", f"/api/sessions/{sid}/move", json={
            "place_id": peer, "target_path": "C:/project", "confirm": True,
        })
        assert refused.status == 409 and "Windows" in str(refused.json())
        assert not await host.state.agent.db.list_sessions()
        await local.state.places.wait_refreshes()
        assert set(reads) == {"/health", "/api/devices/me", "/api/models"}


async def test_downgrade_interrupts_an_open_answer(tmp_path: Path) -> None:
    model = Pausing()
    async with paired(tmp_path, model) as (local, host, phone, peer):
        _, ws = await session(phone, tmp_path, (await choose(phone, peer))["id"])
        await ws.send_json({"type": "send_message", "content": "Begin"})
        await until(ws, "content_delta")
        device = next(iter(host.state.config.devices))
        host.state.devices.set_rights(device, "answer")
        await asyncio.wait_for(model.cancelled.wait(), 2)
        assert any(e["type"] == "error" for e in await until(ws))
        await choose(phone, peer)
        await local.state.places.wait_refreshes()
        assert (await choose(phone, peer))["line"] == "Needs Everything"
        assert model.count == 1


async def test_incomplete_call_cannot_reach_the_approval_queue(tmp_path: Path) -> None:
    class CutShort(Thinking):
        async def stream_chat_completion(self, **args: Any) -> AsyncIterator[StreamEvent]:
            async for event in super().stream_chat_completion(**args):
                if event.kind == "done":
                    yield StreamEvent(kind="done", finish_reason="length")
                else:
                    yield event

    model = CutShort(("write_file", {"path": "cut.txt", "content": "cut"}))
    async with paired(tmp_path, model) as (_, _, phone, peer):
        _, ws = await session(phone, tmp_path, (await choose(phone, peer))["id"])
        await ws.send_json({"type": "send_message", "content": "Begin"})
        events = await until(ws)
        assert any(e["type"] == "error" for e in events)
        assert not any(e["type"] == "approval_required" for e in events)
        assert len(model.requests) == 1
        assert not (tmp_path / "cut.txt").exists()

@pytest.mark.parametrize("rights, relay", [("all", False), ("look", False), ("all", True)])
async def test_session_on_the_host_is_explicit_and_lan_only(
    tmp_path: Path, rights: str, relay: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from hypergravity_server import main

    identity = main.identity
    monkeypatch.setattr(main, "identity", lambda cfg: {**identity(cfg), "os": "windows", "hostname": "Tower"})
    model = Thinking("From the host.", "Still here.")
    async with paired(tmp_path, model, rights=rights, relay=relay) as (local, host, phone, peer):
        path = f"/api/places/{peer}/sessions"
        # A phone paired with the first computer cannot use it as a gateway into the second.
        assert (await phone.get(path)).status == 403
        transport = httpx.ASGITransport(app=local, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://mac",
                                     headers={"Authorization": f"Bearer {local.state.config.token}"}) as mac:
            start = {"action": "start", "model": (await choose(phone, peer))["id"]}
            if relay or rights != "all":
                assert (await mac.post(path, json=start)).status_code in (403, 409)
                assert not await host.state.db.list_sessions()
                return
            assert (await mac.get(path)).json()["sessions"] == []
            assert (await mac.post(path, json={**start, "model": "unknown"})).status_code == 409
            assert (await mac.post(path, json={**start, "auto_approve": True})).status_code == 422
            created = await mac.post(path, json=start)
            assert created.status_code == 200, created.text
            sid = created.json()["id"]
            send = {"action": "send", "id": sid, "model": start["model"]}
            assert (await mac.post(path, json={**send, "id": "../other", "content": "no"})).status_code == 422
            assert (await mac.post(path, json={**send, "model": "other", "content": "no"})).status_code == 409
            for question in ("What is here?", "And now?"):
                reply = await mac.post(path, json={**send, "content": question})
                assert reply.status_code == 200, reply.text
                await host.state.agent.wait_run_finished(sid)
            assert not await local.state.db.list_sessions()
            [thread] = await host.state.db.list_sessions()
            usage = await host.state.agent.session_context(thread)
            assert usage and usage["used"] == 33 and not usage["estimated"]
            assert thread.model_id == MODEL and thread.agent_mode == "ask" and not thread.bypass
            assert (await mac.get(path)).json()["sessions"][0]["id"] == sid
            detail = (await mac.get(path, params={"session_id": sid})).json()
            assert [m["content"] for m in detail["messages"]] == [
                "What is here?", "From the host.", "And now?", "Still here.",
            ]
            assert "reasoning_content" not in str(detail)


async def test_host_project_and_stop_do_not_run_on_caller(tmp_path: Path) -> None:
    import httpx

    folder = tmp_path / "host-folder"
    folder.mkdir()
    model = Pausing()
    async with paired(tmp_path, model) as (local, host, phone, peer):
        await host.state.db.create_session(title="Old work", workspace_path=str(folder),
                                           agent_id="local", model_id=MODEL, agent_mode="agent")
        transport = httpx.ASGITransport(app=local, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://mac",
                                     headers={"Authorization": f"Bearer {local.state.config.token}"}) as mac:
            path = f"/api/places/{peer}/sessions"
            catalog = (await mac.get(path)).json()
            [project] = catalog["projects"]
            assert Path(project).samefile(folder)
            current = (await choose(phone, peer))["id"]
            start = {"action": "start", "model": current}
            assert (await mac.post(path, json={**start, "project": str(tmp_path)})).status_code == 409
            made = await mac.post(path, json={**start, "project": project})
            assert made.status_code == 200, made.text
            sid = made.json()["id"]
            thread = await host.state.db.get_session(sid)
            assert Path(thread.workspace_path).samefile(folder)
            assert thread.agent_mode == "agent" and not thread.auto_approve
            ids = {"id": sid, "model": current}
            send = {**ids, "action": "send", "content": "Look at the project."}
            assert (await mac.post(path, json=send)).status_code == 200
            await _until(lambda: model.count == 1)
            assert (await mac.post(path, json=send)).status_code == 409
            stopped = await mac.post(path, json={**ids, "action": "stop"})
            assert stopped.status_code == 200, stopped.text
            await asyncio.wait_for(model.cancelled.wait(), 3)
            assert not await local.state.db.list_sessions()
            assert (await mac.post(path, json=send)).status_code == 200
            await host.state.agent.wait_run_finished(sid)
            assert (await host.state.db.list_messages(sid))[-1].content == "New answer"
