"""Tests for recorded audio message plumbing, caps, and driver hand-off."""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import AsyncIterator
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import aiosqlite
import pytest
from fastapi.testclient import TestClient

import hypergravity_server.agent as agent_mod
import hypergravity_server.main as main_mod
from hypergravity_server import words
from hypergravity_server.agent import (
    MAX_AUDIO_BYTES,
    MAX_AUDIO_DURATION_SECONDS,
    MAX_WS_FRAME_BYTES,
    AudioPayload,
    check_frame_size,
    parse_audio_clip,
)
from hypergravity_server.agents.catalog import AgentCatalog, _Known
from hypergravity_server.agents.checks import AgentInfo, AgentModel
from hypergravity_server.agents.turn import Ending
from hypergravity_server.db import Database
from hypergravity_server.lmstudio import StreamEvent
from hypergravity_server.main import dispatch_ws_client_event
from hypergravity_server.models import (
    NEW_SESSION_TITLE,
    AudioClip,
    ChatMessage,
    MessageAttachment,
    ModelInfo,
    PreviewPin,
    QueuedSteer,
)
from tests.test_server import (
    MockLMStudioClient,
    _auth_headers,
    _make_test_app,
    _receive_until,
)

SAMPLE_MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isomAUDIOSECRETBYTES"
SAMPLE_B64 = base64.b64encode(SAMPLE_MP4).decode("ascii")


def _audio_dict(
    data: bytes = SAMPLE_MP4,
    *,
    clip_id: str = "clip-1",
    mime: str = "audio/mp4",
    duration_seconds: float = 2.5,
    size_bytes: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": clip_id,
        "mime": mime,
        "data": base64.b64encode(data).decode("ascii"),
        "duration_seconds": duration_seconds,
    }
    if size_bytes is not None:
        payload["size_bytes"] = size_bytes
    return payload


class _AudioMockLM(MockLMStudioClient):
    """Mock LM Studio client with explicit opt-in audio input support."""

    def __init__(
        self,
        *,
        accepts_audio: bool = True,
        supports_audio: bool = True,
        loaded_models: list[str] | None = None,
        scripted_turns: list[list[StreamEvent]] | None = None,
        turn_gates: dict[int, asyncio.Event] | None = None,
    ) -> None:
        super().__init__(
            loaded_models=loaded_models or ["audio-local"],
            scripted_turns=scripted_turns,
            turn_gates=turn_gates,
        )
        self.accepts_audio = accepts_audio
        self.supports_audio = supports_audio
        self.recorded_audio: list[list[AudioPayload] | None] = []

    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                id="audio-local",
                display_name="Audio Local",
                accepts_audio=self.accepts_audio,
                loaded="audio-local" in self.loaded_models,
            )
        ]

    async def stream_chat_completion(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        audio: list[AudioPayload] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.recorded_audio.append(list(audio) if audio is not None else None)
        async for ev in super().stream_chat_completion(
            model_id=model_id,
            messages=messages,
            tools=tools,
            temperature=temperature,
        ):
            yield ev


class _ModelClaimsAudioOnlyLM(MockLMStudioClient):
    """Model metadata sets accepts_audio=True, but client has no audio input."""

    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                id="audio-local",
                display_name="Audio Local",
                accepts_audio=True,
                loaded="audio-local" in self.loaded_models,
            )
        ]


class _FakeDriver:
    def __init__(
        self,
        *,
        supports_audio: bool,
        gate: asyncio.Event | None = None,
        turn: Any = None,
    ) -> None:
        self.supports_audio = supports_audio
        self.ref: str | None = "fake-ref"
        self.closed = False
        self.calls: list[tuple[str, list[str], list[AudioPayload] | None]] = []
        self._gate = gate
        self._turn = turn
        self._call_index = 0

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        self.closed = True

    async def prompt(
        self,
        text: str,
        images: list[str],
        audio: list[AudioPayload] | None = None,
    ) -> Ending:
        idx = self._call_index
        self._call_index += 1
        self.calls.append((text, list(images), list(audio) if audio is not None else None))
        if self._turn is not None:
            await self._turn.say(f"reply-{idx}")
        if self._gate is not None and idx == 0:
            await self._gate.wait()
        return Ending("completed")


class _NoAudioParamDriver:
    supports_audio = False
    ref: str | None = "no-audio-ref"

    def __init__(self, *, gate: asyncio.Event | None = None, turn: Any = None) -> None:
        self.closed = False
        self._gate = gate
        self._turn = turn
        self.calls: list[tuple[str, list[str]]] = []

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        self.closed = True

    async def prompt(self, text: str, images: list[str]) -> Ending:
        self.calls.append((text, list(images)))
        if self._turn is not None:
            await self._turn.say("text-reply")
        if self._gate is not None:
            await self._gate.wait()
        return Ending("completed")


class _NoOptInCatalog(AgentCatalog):
    """Overrides driver() without opting into supports_audio."""

    def __init__(self, driver_factory: Any) -> None:
        super().__init__()
        self._driver_factory = driver_factory
        self.driver_calls = 0
        self._known["fake-audio"] = _Known(
            AgentInfo(
                id="fake-audio",
                name="Fake Audio",
                state="ready",
                default_model="audio-1",
                models=[AgentModel(id="audio-1", name="Audio 1", accepts_audio=True)],
            )
        )

    async def driver(self, id: str, turn: Any, ref: str | None) -> Any:
        self.driver_calls += 1
        return self._driver_factory(turn)


class _ErroringAudioMockLM(_AudioMockLM):
    def __init__(self, *, fail_list_after: int | None = None, fail_turn: int | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fail_list_after = fail_list_after
        self.fail_turn = fail_turn
        self.list_calls = 0
        self._stream_calls = 0

    async def list_models(self) -> list[ModelInfo]:
        self.list_calls += 1
        if self.fail_list_after is not None and self.list_calls > self.fail_list_after:
            raise RuntimeError("listing failed")
        return await super().list_models()

    async def stream_chat_completion(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        audio: list[AudioPayload] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        idx = self._stream_calls
        self._stream_calls += 1
        if self.fail_turn is not None and idx == self.fail_turn:
            if (gate := self.turn_gates.get(idx)) is not None:
                yield StreamEvent(kind="content_delta", text="working")
                await gate.wait()
            raise RuntimeError("boom")
        async for ev in super().stream_chat_completion(
            model_id=model_id,
            messages=messages,
            tools=tools,
            temperature=temperature,
            audio=audio,
        ):
            yield ev


class _FakeAudioCatalog(AgentCatalog):
    def __init__(
        self,
        *,
        driver_factory: Any,
        supports_audio: bool = True,
        model_accepts_audio: bool = True,
        kind: str = "builtin",
    ) -> None:
        super().__init__()
        self._driver_factory = driver_factory
        self.supports_audio = supports_audio
        self.driver_calls = 0
        self._known["fake-audio"] = _Known(
            AgentInfo(
                id="fake-audio",
                name="Fake Audio",
                state="ready",
                kind=kind,  # type: ignore[arg-type]
                default_model="audio-1",
                models=[
                    AgentModel(
                        id="audio-1",
                        name="Audio 1",
                        accepts_audio=model_accepts_audio,
                    ),
                    AgentModel(id="text-1", name="Text 1", accepts_audio=False),
                ],
            )
        )

    async def driver(self, id: str, turn: Any, ref: str | None) -> Any:
        self.driver_calls += 1
        return self._driver_factory(turn)


def _create_session(
    client: TestClient,
    workspace: Path,
    *,
    agent_id: str = "local",
    model_id: str = "audio-local",
) -> str:
    resp = client.post(
        "/api/sessions",
        headers=_auth_headers(),
        json={
            "workspace_path": str(workspace),
            "agent_id": agent_id,
            "model_id": model_id,
        },
    )
    assert resp.status_code == 200, resp.text
    return str(resp.json()["id"])


def test_model_defaults_and_backward_compatibility() -> None:
    assert ModelInfo(id="m1", display_name="M1").accepts_audio is False
    assert AgentModel(id="m1", name="M1").accepts_audio is False

    msg = ChatMessage(
        id="m-1",
        session_id="s-1",
        role="user",
        content="hi",
        created_at="2026-12-26T00:00:00Z",
    )
    assert msg.audio_clips == []

    steer = QueuedSteer(id="st-1", content="hi", created_at="2026-12-26T00:00:00Z")
    assert steer.audio_clips == []

    clip = AudioClip(id="c-1", mime="audio/mp4", duration_seconds=4.5, size_bytes=123)
    assert AudioClip.model_validate(clip.model_dump()) == clip


async def test_db_schema_migration_and_metadata_only_roundtrip(tmp_path: Path) -> None:
    legacy_path = tmp_path / "legacy.db"
    async with aiosqlite.connect(str(legacy_path)) as conn:
        await conn.execute(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_path TEXT NOT NULL,
                model_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        await conn.execute(
            """
            CREATE TABLE messages (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                reasoning_content TEXT,
                image_data_urls_json TEXT NOT NULL DEFAULT '[]',
                tool_calls_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                seq INTEGER NOT NULL
            )
            """
        )
        await conn.execute(
            "INSERT INTO sessions VALUES ('s1', 'Old', ?, 'm1', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            (str(tmp_path),),
        )
        await conn.execute(
            "INSERT INTO messages VALUES ('m1', 's1', 'user', 'hello', NULL, '[]', '[]', '2026-01-01T00:00:00Z', 1)"
        )
        await conn.commit()

    db = Database(legacy_path)
    await db.init()

    clip = AudioClip(id="clip-db", mime="audio/mp4", duration_seconds=12.2, size_bytes=len(SAMPLE_MP4))
    await db.add_message(
        ChatMessage(
            id="m2",
            session_id="s1",
            role="user",
            content="listen",
            audio_clips=[clip],
            created_at="2026-12-26T00:00:00Z",
        )
    )

    messages = await db.list_messages("s1")
    assert [m.id for m in messages] == ["m1", "m2"]
    assert messages[0].audio_clips == []
    assert messages[1].audio_clips == [clip]

    async with aiosqlite.connect(str(legacy_path)) as conn:
        async with conn.execute("SELECT audio_clips_json FROM messages WHERE id = 'm2'") as cur:
            raw_json = str((await cur.fetchone())[0])
    assert json.loads(raw_json) == [clip.model_dump()]
    assert SAMPLE_B64 not in raw_json


def test_parse_audio_clip_validation_and_caps() -> None:
    parsed = parse_audio_clip(_audio_dict(size_bytes=1))
    assert parsed.data == SAMPLE_MP4
    assert parsed.clip.size_bytes == len(SAMPLE_MP4)
    assert parsed.clip.mime == "audio/mp4"
    assert "AUDIOSECRETBYTES" not in repr(parsed)

    wrapped_b64 = "\n".join([SAMPLE_B64[:12], SAMPLE_B64[12:]])
    wrapped = parse_audio_clip(
        {"mime": "audio/mp4; codecs=mp4a.40.2", "data": wrapped_b64}
    )
    assert wrapped.data == SAMPLE_MP4
    assert wrapped.clip.mime == "audio/mp4"

    data_url = parse_audio_clip({"data": f"data:audio/mp4;base64,{SAMPLE_B64}"})
    assert data_url.data == SAMPLE_MP4
    assert data_url.clip.mime == "audio/mp4"

    exact_4mb = b"a" * MAX_AUDIO_BYTES
    assert parse_audio_clip(_audio_dict(exact_4mb, duration_seconds=MAX_AUDIO_DURATION_SECONDS)).clip.size_bytes == MAX_AUDIO_BYTES

    with pytest.raises(ValueError, match=re.escape(words.AUDIO_CLIP_TOO_LARGE)):
        parse_audio_clip(_audio_dict(b"a" * (MAX_AUDIO_BYTES + 1)))

    with pytest.raises(ValueError, match=re.escape(words.AUDIO_CLIP_TOO_LARGE)):
        parse_audio_clip(_audio_dict(size_bytes=MAX_AUDIO_BYTES + 1))

    with pytest.raises(ValueError, match=re.escape(words.AUDIO_CLIP_TOO_LONG)):
        parse_audio_clip(_audio_dict(duration_seconds=MAX_AUDIO_DURATION_SECONDS + 0.1))

    with pytest.raises(ValueError, match=re.escape(words.AUDIO_CLIP_TOO_LONG)):
        parse_audio_clip(_audio_dict(duration_seconds=10**400))

    for bad_mime in (
        {"mime": "audio/wav", "data": SAMPLE_B64},
        {"mime": "audio/mpeg", "data": SAMPLE_B64},
        {"data": SAMPLE_B64},
        {"mime": "audio/mp4", "data": f"data:audio/wav;base64,{SAMPLE_B64}"},
    ):
        with pytest.raises(ValueError, match=re.escape(words.AUDIO_BAD_FORMAT)):
            parse_audio_clip(bad_mime)

    for bad_payload in (
        "not-a-dict",
        {},
        {"mime": "audio/mp4", "data": ""},
        {"mime": "audio/mp4", "data": "not!base64"},
        {"id": "", "mime": "audio/mp4", "data": SAMPLE_B64},
        {"id": "bad\nid", "mime": "audio/mp4", "data": SAMPLE_B64},
        {"id": "bad id", "mime": "audio/mp4", "data": SAMPLE_B64},
        {"id": "secret=value", "mime": "audio/mp4", "data": SAMPLE_B64},
        {"id": "a.b", "mime": "audio/mp4", "data": SAMPLE_B64},
        {"id": "clip\u00e9", "mime": "audio/mp4", "data": SAMPLE_B64},
        {"id": "clip1\n", "mime": "audio/mp4", "data": SAMPLE_B64},
        {"id": "x" * 129, "mime": "audio/mp4", "data": SAMPLE_B64},
        {"mime": "audio/mp4", "data": SAMPLE_B64, "duration_seconds": -1},
        {"mime": "audio/mp4", "data": SAMPLE_B64, "duration_seconds": -(10**400)},
        {"mime": "audio/mp4", "data": SAMPLE_B64, "duration_seconds": float("nan")},
        {"mime": "audio/mp4", "data": SAMPLE_B64, "duration_seconds": float("inf")},
        {"mime": "audio/mp4", "data": SAMPLE_B64, "duration_seconds": True},
        {"mime": "audio/mp4", "data": SAMPLE_B64, "size_bytes": True},
    ):
        with pytest.raises(ValueError, match=re.escape(words.AUDIO_INVALID)):
            parse_audio_clip(bad_payload)


@pytest.mark.parametrize("event", ["send_message", "steer"])
async def test_move_lock_blocks_audio_before_dispatch(event: str) -> None:
    agent = AsyncMock()
    agent.keeper = Mock()
    agent.keeper.move_lock_reason.return_value = "moving"
    sent: list[dict[str, Any]] = []
    await dispatch_ws_client_event(
        session_id="s-1",
        payload={"type": event, "content": "listen", "audio": _audio_dict()},
        agent=agent,
        send_json=_append_async(sent),
        rights="all",
    )
    assert sent == [{"type": "error", "message": "moving"}]
    agent.handle_user_message.assert_not_awaited()
    agent.handle_steer.assert_not_awaited()


async def test_dispatch_ws_enforces_12mb_cap_and_audio_validation() -> None:
    agent = AsyncMock()
    agent.keeper = None  # Match a new AgentRunner. The lock check is synchronous.
    sent: list[dict[str, Any]] = []

    oversized_cases = [
        {"type": "send_message", "content": "a" * (MAX_WS_FRAME_BYTES + 1)},
        {"type": "send_message", "content": "", "pins": ["p" * MAX_WS_FRAME_BYTES]},
        {
            "type": "send_message",
            "content": "a" * (4 * 1024 * 1024),
            "images": ["i" * (4 * 1024 * 1024)],
            "audio": _audio_dict(b"x" * (2 * 1024 * 1024)),
            "pins": ["p" * (1 * 1024 * 1024)],
            "attachments": [{"data": "t" * (1 * 1024 * 1024)}],
        },
        {"type": "send_message", "images": "i" * (MAX_WS_FRAME_BYTES + 1)},
        {"type": "steer", "mode": "queue", "attachments": ["t" * MAX_WS_FRAME_BYTES]},
    ]
    for payload in oversized_cases:
        sent.clear()
        await dispatch_ws_client_event(
            session_id="s-1",
            payload=payload,
            agent=agent,
            send_json=_append_async(sent),
            rights="all",
        )
        assert sent == [{"type": "error", "message": words.MESSAGE_TOO_LARGE}]
    agent.handle_user_message.assert_not_awaited()
    agent.handle_steer.assert_not_awaited()

    sent.clear()
    await dispatch_ws_client_event(
        session_id="s-1",
        payload={"type": "send_message", "content": "hi", "audio": {"mime": "audio/wav", "data": SAMPLE_B64}},
        agent=agent,
        send_json=_append_async(sent),
        rights="all",
    )
    assert sent == [{"type": "error", "message": words.AUDIO_BAD_FORMAT}]
    agent.handle_user_message.assert_not_awaited()

    for invalid_payload in (
        {"type": "send_message", "content": "hi", "audio": _audio_dict(duration_seconds=float("nan"))},
        {"type": "send_message", "content": "hi", "pins": [float("nan")]},
        {"type": "send_message", "content": "hi", "attachments": [object()]},
        {"type": "send_message", "content": "\ud800"},
    ):
        sent.clear()
        await dispatch_ws_client_event(
            session_id="s-1",
            payload=invalid_payload,
            agent=agent,
            send_json=_append_async(sent),
            rights="all",
        )
        assert sent == [{"type": "error", "message": words.MESSAGE_INVALID}]

    sent.clear()
    await dispatch_ws_client_event(
        session_id="s-1",
        payload={"type": "send_message", "content": "hi", "audio": _audio_dict(duration_seconds=10**400)},
        agent=agent,
        send_json=_append_async(sent),
        rights="all",
    )
    assert sent == [{"type": "error", "message": words.AUDIO_CLIP_TOO_LONG}]

    valid_audio = _audio_dict()
    await dispatch_ws_client_event(
        session_id="s-1",
        payload={"type": "send_message", "content": "hi"},
        agent=agent,
        send_json=_append_async(sent),
        rights="all",
    )
    agent.handle_user_message.assert_awaited_once_with("s-1", "hi", [])

    agent.handle_user_message.reset_mock()
    await dispatch_ws_client_event(
        session_id="s-1",
        payload={"type": "send_message", "content": "listen", "audio": valid_audio},
        agent=agent,
        send_json=_append_async(sent),
        rights="all",
    )
    agent.handle_user_message.assert_awaited_once_with("s-1", "listen", [], audio=valid_audio)

    sample_pins = [{"id": "pin-1", "label": "Button"}]
    sample_attachments = [{"kind": "window", "title": "Editor", "source": "Xcode", "text": "err"}]
    agent.handle_user_message.reset_mock()
    await dispatch_ws_client_event(
        session_id="s-1",
        payload={
            "type": "send_message",
            "content": "listen",
            "audio": valid_audio,
            "pins": sample_pins,
            "attachments": sample_attachments,
        },
        agent=agent,
        send_json=_append_async(sent),
        rights="all",
    )
    agent.handle_user_message.assert_awaited_once_with(
        "s-1",
        "listen",
        [],
        audio=valid_audio,
        pins=sample_pins,
        attachments=sample_attachments,
    )

    await dispatch_ws_client_event(
        session_id="s-1",
        payload={"type": "steer", "content": "pivot", "mode": "interrupt", "audio": valid_audio},
        agent=agent,
        send_json=_append_async(sent),
        rights="all",
    )
    agent.handle_steer.assert_awaited_once_with(
        "s-1", "pivot", mode="interrupt", images=[], audio=valid_audio
    )

    agent.handle_steer.reset_mock()
    await dispatch_ws_client_event(
        session_id="s-1",
        payload={
            "type": "steer",
            "content": "pivot",
            "mode": "queue",
            "audio": valid_audio,
            "pins": sample_pins,
            "attachments": sample_attachments,
        },
        agent=agent,
        send_json=_append_async(sent),
        rights="all",
    )
    agent.handle_steer.assert_awaited_once_with(
        "s-1",
        "pivot",
        mode="queue",
        images=[],
        audio=valid_audio,
        pins=sample_pins,
        attachments=sample_attachments,
    )

    with pytest.raises(ValueError, match=words.MESSAGE_TOO_LARGE):
        check_frame_size({"content": "x" * MAX_WS_FRAME_BYTES})


def _append_async(items: list[dict[str, Any]]):
    async def _send(event: dict[str, Any]) -> None:
        items.append(event)

    return _send


def test_ws_rejects_unsupported_local_model_and_driver_without_saving(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    for lm in (
        _AudioMockLM(accepts_audio=False, supports_audio=True),
        _ModelClaimsAudioOnlyLM(loaded_models=["audio-local"]),
    ):
        app, _, _ = _make_test_app(tmp_path / f"db-{type(lm).__name__}", ws_dir, lm)
        with TestClient(app) as client:
            sid = _create_session(client, ws_dir)
            with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
                ws.send_json({"type": "send_message", "content": "listen", "audio": _audio_dict()})
                err = ws.receive_json()
                assert err == {"type": "error", "message": words.AUDIO_UNSUPPORTED}

            detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
            assert detail["messages"] == []
            assert detail["session"]["last_run"] is None
            assert detail["is_active"] is False


def test_ws_local_audio_roundtrip_and_frame_cap_keeps_socket_open(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    lm = _AudioMockLM(
        accepts_audio=True,
        supports_audio=True,
        scripted_turns=[
            [StreamEvent(kind="content_delta", text="Heard it."), StreamEvent(kind="done", finish_reason="stop")],
            [StreamEvent(kind="content_delta", text="Audio only."), StreamEvent(kind="done", finish_reason="stop")],
            [StreamEvent(kind="content_delta", text="Text only."), StreamEvent(kind="done", finish_reason="stop")],
        ],
    )
    app, _, db = _make_test_app(tmp_path, ws_dir, lm)
    with TestClient(app) as client:
        sid = _create_session(client, ws_dir)
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            # Combined audio + image > 12 MB is rejected without closing the socket.
            ws.send_json(
                {
                    "type": "send_message",
                    "content": "too big",
                    "images": ["a" * (8 * 1024 * 1024)],
                    "audio": _audio_dict(b"b" * (4 * 1024 * 1024)),
                }
            )
            assert ws.receive_json() == {"type": "error", "message": words.MESSAGE_TOO_LARGE}

            # Audio-only message works and preserves the default session title.
            ws.send_json({"type": "send_message", "content": "", "audio": _audio_dict(clip_id="c-only")})
            events = _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            created = next(ev for ev in events if ev.get("type") == "message_created")
            assert created["message"]["audio_clips"] == [
                {"id": "c-only", "mime": "audio/mp4", "duration_seconds": 2.5, "size_bytes": len(SAMPLE_MP4)}
            ]
            assert SAMPLE_B64 not in json.dumps(created)
            assert "AUDIOSECRETBYTES" not in json.dumps(created)
            mid_detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
            assert mid_detail["session"]["title"] == NEW_SESSION_TITLE

            # Follow-up text-only message passes no audio bytes.
            ws.send_json({"type": "send_message", "content": "and now text"})
            _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")

            # Normal audio + text message also passes decoded bytes.
            ws.send_json({"type": "send_message", "content": "with text", "audio": _audio_dict(clip_id="c-text")})
            _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")

        assert len(lm.recorded_audio) == 3
        assert lm.recorded_audio[0] is not None and lm.recorded_audio[0][0].data == SAMPLE_MP4
        assert lm.recorded_audio[0][0].clip.id == "c-only"
        assert lm.recorded_audio[1] is None
        assert lm.recorded_audio[2] is not None and lm.recorded_audio[2][0].data == SAMPLE_MP4
        assert lm.recorded_audio[2][0].clip.id == "c-text"

        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail["session"]["title"] == "and now text"
        assert detail["messages"][0]["audio_clips"][0]["id"] == "c-only"
        assert SAMPLE_B64 not in json.dumps(detail)

        assert client.portal is not None
        messages = client.portal.call(db.list_messages, sid)
        assert messages[0].audio_clips[0].size_bytes == len(SAMPLE_MP4)
        assert not app.state.agent._runtimes[sid].pending_audio


def test_direct_handle_user_message_and_steer_audio_lifecycle(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    gate = asyncio.Event()
    lm = _AudioMockLM(
        accepts_audio=True,
        supports_audio=True,
        scripted_turns=[
            [StreamEvent(kind="content_delta", text="First"), StreamEvent(kind="done", finish_reason="stop")],
            [StreamEvent(kind="content_delta", text="Steered"), StreamEvent(kind="done", finish_reason="stop")],
        ],
        turn_gates={0: gate},
    )
    app, _, _ = _make_test_app(tmp_path, ws_dir, lm)
    with TestClient(app) as client:
        assert client.portal is not None
        sid = _create_session(client, ws_dir)
        agent = app.state.agent
        seen: list[dict[str, Any]] = []
        prior_on_event = agent.broadcaster.on_event
        agent.broadcaster.on_event = lambda s, ev: (prior_on_event(s, ev), seen.append(ev) if s == sid else None)

        # Direct handle_user_message and handle_steer enforce frame cap across all five fields.
        client.portal.call(
            partial(
                agent.handle_user_message,
                sid,
                "a" * (5 * 1024 * 1024),
                ["b" * (4 * 1024 * 1024)],
                audio=_audio_dict(b"c" * (1 * 1024 * 1024)),
                pins=["d" * (1 * 1024 * 1024)],
                attachments=["e" * (1 * 1024 * 1024)],
            )
        )
        assert seen[-1] == {"type": "error", "message": words.MESSAGE_TOO_LARGE}

        client.portal.call(
            partial(agent.handle_steer, sid, "a", "queue", ["b"], pins=["p" * MAX_WS_FRAME_BYTES])
        )
        assert seen[-1] == {"type": "error", "message": words.MESSAGE_TOO_LARGE}

        # Direct handle_steer on an idle session starts a run with audio.
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            client.portal.call(
                partial(agent.handle_steer, sid, "", "queue", audio=_audio_dict(clip_id="c-start"))
            )
            _receive_until(ws, lambda ev: ev.get("type") == "content_delta")
            # Queue an audio steer while busy, verify metadata-only event, then cancel one and deliver another.
            client.portal.call(
                partial(agent.handle_steer, sid, "", "queue", audio=_audio_dict(clip_id="c-cancel"))
            )
            cancel_ev = _receive_until(ws, lambda ev: ev.get("type") == "steer_queued")[-1]
            cancel_id = cancel_ev["steer"]["id"]
            assert cancel_ev["steer"]["audio_clips"][0]["id"] == "c-cancel"
            assert SAMPLE_B64 not in json.dumps(cancel_ev)
            assert client.portal.call(agent.cancel_steer, sid, cancel_id) is True
            assert cancel_id not in agent._runtimes[sid].pending_steer_audio

            steer_bytes = b"\x00\x00\x00\x18ftypmp42STEERCLIP"
            client.portal.call(
                partial(
                    agent.handle_steer,
                    sid,
                    "pivot",
                    "queue",
                    audio=_audio_dict(steer_bytes, clip_id="c-steer"),
                )
            )
            _receive_until(ws, lambda ev: ev.get("type") == "steer_queued")
            client.portal.call(gate.set)
            events = _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            applied = next(ev for ev in events if ev.get("type") == "steer_applied")
            assert applied["message"]["audio_clips"][0]["id"] == "c-steer"
            assert SAMPLE_B64 not in json.dumps(applied)

        assert len(lm.recorded_audio) == 2
        assert lm.recorded_audio[0] is not None and lm.recorded_audio[0][0].clip.id == "c-start"
        assert lm.recorded_audio[1] is not None
        assert [item.clip.id for item in lm.recorded_audio[1]] == ["c-start", "c-steer"]
        assert lm.recorded_audio[1][1].data == steer_bytes
        rt = agent._runtimes[sid]
        assert not rt.pending_audio and not rt.pending_steer_audio and not rt.active_turn_audio


def test_nonlocal_audio_rejection_and_supporting_driver_delivery(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    app, _, _ = _make_test_app(tmp_path, ws_dir)
    with TestClient(app) as client:
        # Built-in AgentCatalog rejects audio without spawning a driver.
        builtin_catalog = _FakeAudioCatalog(
            driver_factory=lambda turn: _FakeDriver(supports_audio=True, turn=turn),
            supports_audio=False,
        )
        app.state.agent.agents = builtin_catalog
        sid_no_driver = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        with client.websocket_connect(f"/ws/sessions/{sid_no_driver}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "hi", "audio": _audio_dict()})
            assert ws.receive_json() == {"type": "error", "message": words.AUDIO_UNSUPPORTED}
        assert builtin_catalog.driver_calls == 0

        # Non-local driver returning a driver without audio input closes it and broadcasts error.
        bad_driver_holder: list[_NoAudioParamDriver] = []

        def _make_bad_driver(_turn: Any) -> _NoAudioParamDriver:
            drv = _NoAudioParamDriver()
            bad_driver_holder.append(drv)
            return drv

        bad_catalog = _FakeAudioCatalog(driver_factory=_make_bad_driver, supports_audio=True)
        app.state.agent.agents = bad_catalog
        sid_bad_drv = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        with client.websocket_connect(f"/ws/sessions/{sid_bad_drv}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "hi", "audio": _audio_dict()})
            events = _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            assert any(ev.get("type") == "error" and ev.get("message") == words.AUDIO_UNSUPPORTED for ev in events)
        assert bad_driver_holder and bad_driver_holder[0].closed is True

        # Supporting non-local driver receives audio bytes on initial turn and audio steer,
        # and no audio on a text-only follow-up steer.
        gate = asyncio.Event()
        good_drivers: list[_FakeDriver] = []

        def _make_good_driver(turn: Any) -> _FakeDriver:
            drv = _FakeDriver(supports_audio=True, gate=gate, turn=turn)
            good_drivers.append(drv)
            return drv

        good_catalog = _FakeAudioCatalog(driver_factory=_make_good_driver, supports_audio=True)
        app.state.agent.agents = good_catalog
        sid_ok = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        assert client.portal is not None
        with client.websocket_connect(f"/ws/sessions/{sid_ok}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "first", "audio": _audio_dict(clip_id="n-1")})
            _receive_until(ws, lambda ev: ev.get("type") == "content_delta")

            # Audio steer on a running session with a non-audio model is rejected without interrupting.
            text_gate = asyncio.Event()
            text_drivers: list[_FakeDriver] = []

            def _make_text_driver(turn: Any) -> _FakeDriver:
                drv = _FakeDriver(supports_audio=True, gate=text_gate, turn=turn)
                text_drivers.append(drv)
                return drv

            text_catalog = _FakeAudioCatalog(driver_factory=_make_text_driver, supports_audio=True)
            app.state.agent.agents = text_catalog
            sid_text = _create_session(client, ws_dir, agent_id="fake-audio", model_id="text-1")
            with client.websocket_connect(f"/ws/sessions/{sid_text}", headers=_auth_headers()) as text_ws:
                text_ws.send_json({"type": "send_message", "content": "text turn"})
                _receive_until(text_ws, lambda ev: ev.get("type") == "content_delta")
                for steer_mode in ("queue", "interrupt"):
                    text_ws.send_json(
                        {
                            "type": "steer",
                            "content": "bad audio steer",
                            "mode": steer_mode,
                            "audio": _audio_dict(clip_id=f"bad-{steer_mode}"),
                        }
                    )
                    events = _receive_until(text_ws, lambda ev: ev.get("type") == "error")
                    assert all(ev.get("type") == "work_updated" for ev in events[:-1])
                    assert events[-1] == {"type": "error", "message": words.AUDIO_UNSUPPORTED}
                assert app.state.agent._runtimes[sid_text].steer_queue == []
                client.portal.call(text_gate.set)
                _receive_until(text_ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            detail_text = client.get(f"/api/sessions/{sid_text}", headers=_auth_headers()).json()
            assert [m["role"] for m in detail_text["messages"]] == ["user", "assistant"]
            assert len(text_drivers[0].calls) == 1
            assert text_drivers[0].calls[0][2] is None

            app.state.agent.agents = good_catalog
            steer_bytes = b"\x00\x00\x00\x18ftypmp42NONLOCALSTEER"
            ws.send_json(
                {
                    "type": "steer",
                    "content": "second",
                    "mode": "queue",
                    "audio": _audio_dict(steer_bytes, clip_id="n-2"),
                }
            )
            _receive_until(ws, lambda ev: ev.get("type") == "steer_queued")
            client.portal.call(gate.set)
            _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")

            ws.send_json({"type": "send_message", "content": "text only"})
            _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")

        assert len(good_drivers) == 2
        first_run_calls = good_drivers[0].calls
        second_run_calls = good_drivers[1].calls
        assert len(first_run_calls) == 2
        assert first_run_calls[0][2] is not None and first_run_calls[0][2][0].data == SAMPLE_MP4
        assert first_run_calls[1][2] is not None and first_run_calls[1][2][0].data == steer_bytes
        assert len(second_run_calls) == 1
        assert second_run_calls[0][2] is None


def test_nonlocal_audio_steer_after_text_turn_and_mid_run_switch(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    app, _, _ = _make_test_app(tmp_path, ws_dir)
    with TestClient(app) as client:
        assert client.portal is not None

        # Text-only turn on a driver without audio input rejects a subsequent audio steer.
        gate1 = asyncio.Event()
        no_audio_drivers: list[_NoAudioParamDriver] = []

        def _make_no_audio(turn: Any) -> _NoAudioParamDriver:
            drv = _NoAudioParamDriver(gate=gate1, turn=turn)
            no_audio_drivers.append(drv)
            return drv

        app.state.agent.agents = _FakeAudioCatalog(driver_factory=_make_no_audio, supports_audio=True)
        sid1 = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        with client.websocket_connect(f"/ws/sessions/{sid1}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "text first"})
            _receive_until(ws, lambda ev: ev.get("type") == "content_delta")
            ws.send_json({"type": "steer", "content": "audio steer", "mode": "interrupt", "audio": _audio_dict()})
            events = _receive_until(ws, lambda ev: ev.get("type") == "error")
            assert all(ev.get("type") == "work_updated" for ev in events[:-1])
            assert events[-1] == {"type": "error", "message": words.AUDIO_UNSUPPORTED}
            assert app.state.agent._runtimes[sid1].steer_queue == []
            client.portal.call(gate1.set)
            _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
        detail1 = client.get(f"/api/sessions/{sid1}", headers=_auth_headers()).json()
        assert [m["role"] for m in detail1["messages"]] == ["user", "assistant"]
        assert len(no_audio_drivers[0].calls) == 1

        # Text-only turn starts on text-1, switches to audio-1 mid-run, and delivers audio steer bytes.
        gate2 = asyncio.Event()
        switch_drivers: list[_FakeDriver] = []

        def _make_switch_driver(turn: Any) -> _FakeDriver:
            drv = _FakeDriver(supports_audio=True, gate=gate2, turn=turn)
            switch_drivers.append(drv)
            return drv

        app.state.agent.agents = _FakeAudioCatalog(driver_factory=_make_switch_driver, supports_audio=True)
        sid2 = _create_session(client, ws_dir, agent_id="fake-audio", model_id="text-1")
        steer_bytes = b"\x00\x00\x00\x18ftypmp42MIDRUNSWITCH"
        with client.websocket_connect(f"/ws/sessions/{sid2}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "start on text"})
            _receive_until(ws, lambda ev: ev.get("type") == "content_delta")
            patch = client.patch(f"/api/sessions/{sid2}", headers=_auth_headers(), json={"model_id": "audio-1"})
            assert patch.status_code == 200
            ws.send_json({"type": "steer", "content": "now audio", "mode": "queue", "audio": _audio_dict(steer_bytes)})
            _receive_until(ws, lambda ev: ev.get("type") == "steer_queued")
            client.portal.call(gate2.set)
            _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
        assert len(switch_drivers) == 1
        assert switch_drivers[0].calls[0][2] is None
        assert switch_drivers[0].calls[1][2] is not None
        assert switch_drivers[0].calls[1][2][0].data == steer_bytes


def test_queued_audio_steer_cancelled_on_model_or_agent_switch_and_db_drift(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    gate = asyncio.Event()
    lm = _ErroringAudioMockLM(accepts_audio=True, supports_audio=True, fail_turn=0, turn_gates={0: gate})
    app, _, db = _make_test_app(tmp_path, ws_dir, lm)
    with TestClient(app) as client:
        assert client.portal is not None
        sid = _create_session(client, ws_dir, agent_id="local", model_id="audio-local")
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "start"})
            _receive_until(ws, lambda ev: ev.get("type") == "content_delta")
            ws.send_json({"type": "steer", "content": "queued audio", "mode": "queue", "audio": _audio_dict(clip_id="leftover")})
            queued = _receive_until(ws, lambda ev: ev.get("type") == "steer_queued")[-1]
            leftover_id = queued["steer"]["id"]
            client.portal.call(gate.set)
            _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            assert leftover_id in app.state.agent._runtimes[sid].pending_steer_audio

            # Switching to a non-audio agent via PATCH cancels the queued audio steer.
            patch = client.patch(f"/api/sessions/{sid}", headers=_auth_headers(), json={"agent_id": "claude"})
            assert patch.status_code == 200
            events = _receive_until(ws, lambda ev: ev.get("type") == "error")
            assert any(ev.get("type") == "steer_cancelled" and ev.get("steer_id") == leftover_id for ev in events)
            assert any(ev.get("type") == "error" and ev.get("message") == words.AUDIO_UNSUPPORTED for ev in events)
            assert not app.state.agent._runtimes[sid].steer_queue
            assert not app.state.agent._runtimes[sid].pending_steer_audio

        # If model_id drifts to a non-audio model bypassing PATCH, _drain_steers rejects without saving.
        gate2 = asyncio.Event()
        lm2 = _ErroringAudioMockLM(accepts_audio=True, supports_audio=True, fail_turn=0, turn_gates={0: gate2})
        app2, _, db2 = _make_test_app(tmp_path / "drift", ws_dir, lm2)
        with TestClient(app2) as client2:
            assert client2.portal is not None
            sid2 = _create_session(client2, ws_dir, agent_id="local", model_id="audio-local")
            with client2.websocket_connect(f"/ws/sessions/{sid2}", headers=_auth_headers()) as ws2:
                ws2.send_json({"type": "send_message", "content": "start"})
                _receive_until(ws2, lambda ev: ev.get("type") == "content_delta")
                ws2.send_json({"type": "steer", "content": "queued audio", "mode": "queue", "audio": _audio_dict(clip_id="drift")})
                queued2 = _receive_until(ws2, lambda ev: ev.get("type") == "steer_queued")[-1]
                drift_id = queued2["steer"]["id"]
                client2.portal.call(gate2.set)
                _receive_until(ws2, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")

                client2.portal.call(partial(db2.update_session, sid2, model_id="text-only"))
                ws2.send_json({"type": "send_message", "content": "after drift"})
                events2 = _receive_until(ws2, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
                assert any(ev.get("type") == "steer_cancelled" and ev.get("steer_id") == drift_id for ev in events2)
                assert any(ev.get("type") == "error" and ev.get("message") == words.AUDIO_UNSUPPORTED for ev in events2)
                assert lm2.recorded_audio == []
            msgs = client2.portal.call(db2.list_messages, sid2)
            assert all(m.role != "steer" for m in msgs)


def test_local_turn_fails_instead_of_dropping_audio_when_listing_breaks(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    lm = _ErroringAudioMockLM(accepts_audio=True, supports_audio=True, fail_list_after=1)
    app, _, _ = _make_test_app(tmp_path, ws_dir, lm)
    with TestClient(app) as client:
        sid = _create_session(client, ws_dir)
        # PlaceRegistry.start() calls list_models() during startup; reset so the
        # pre-save check succeeds and the in-turn check fails.
        lm.list_calls = 0
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "listen", "audio": _audio_dict()})
            events = _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            assert any(ev.get("type") == "error" and ev.get("message") == words.AUDIO_UNSUPPORTED for ev in events)
        assert lm.recorded_audio == []


def test_nonlocal_no_opt_in_and_api_kind_fail_closed(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    app, _, _ = _make_test_app(tmp_path, ws_dir)
    with TestClient(app) as client:
        no_opt_in = _NoOptInCatalog(lambda turn: _FakeDriver(supports_audio=True, turn=turn))
        app.state.agent.agents = no_opt_in
        sid1 = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        with client.websocket_connect(f"/ws/sessions/{sid1}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "hi", "audio": _audio_dict()})
            assert ws.receive_json() == {"type": "error", "message": words.AUDIO_UNSUPPORTED}
        assert no_opt_in.driver_calls == 0
        assert client.get(f"/api/sessions/{sid1}", headers=_auth_headers()).json()["messages"] == []

        api_catalog = _FakeAudioCatalog(
            driver_factory=lambda turn: _FakeDriver(supports_audio=True, turn=turn),
            supports_audio=True,
            kind="api",
        )
        app.state.agent.agents = api_catalog
        sid2 = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        with client.websocket_connect(f"/ws/sessions/{sid2}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "hi", "audio": _audio_dict()})
            assert ws.receive_json() == {"type": "error", "message": words.AUDIO_UNSUPPORTED}
        assert api_catalog.driver_calls == 0
        assert client.get(f"/api/sessions/{sid2}", headers=_auth_headers()).json()["messages"] == []


async def test_audio_state_races_with_stop_and_mid_batch_delete(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    lm = _AudioMockLM(accepts_audio=True, supports_audio=True)
    app, _, db = _make_test_app(tmp_path, ws_dir, lm)
    async with app.router.lifespan_context(app):
        session = await db.create_session(
            title="Race",
            workspace_path=str(ws_dir),
            agent_id="local",
            model_id="audio-local",
        )
        sid = session.id
        agent = app.state.agent

        orig_add = db.add_message
        run1_in_add = asyncio.Event()
        release_run1 = asyncio.Event()
        add_calls = 0

        async def _gated_add(msg: ChatMessage, **kwargs: Any) -> ChatMessage | None:
            nonlocal add_calls
            add_calls += 1
            if add_calls == 1:
                run1_in_add.set()
                await release_run1.wait()
            return await orig_add(msg, **kwargs)

        db.add_message = _gated_add  # type: ignore[method-assign]
        audio1 = b"\x00\x00\x00\x18ftypmp42RUN1"
        audio2 = b"\x00\x00\x00\x18ftypmp42RUN2"
        gate = asyncio.Event()
        lm.turn_gates[0] = gate

        run1 = asyncio.create_task(
            agent.handle_user_message(sid, "r1", audio=_audio_dict(audio1, clip_id="a1"))
        )
        await run1_in_add.wait()
        await agent.stop(sid)
        run2 = asyncio.create_task(
            agent.handle_user_message(sid, "r2", audio=_audio_dict(audio2, clip_id="a2"))
        )
        for _ in range(1000):
            if lm.recorded_audio:
                break
            await asyncio.sleep(0.01)
        assert lm.recorded_audio and lm.recorded_audio[0] is not None
        assert lm.recorded_audio[0][0].data == audio2

        release_run1.set()
        await run1
        rt = agent._runtimes[sid]
        assert [item.data for item in rt.active_turn_audio] == [audio2]
        assert [item.data for vals in rt.pending_audio.values() for item in vals] == [audio2]
        gate.set()
        await run2
        if (task := rt.active_task) is not None:
            await task

        # Mid-batch session deletion clears all decoded bytes instead of assigning active_turn_audio.
        db.add_message = orig_add  # type: ignore[method-assign]
        drain_calls = 0

        async def _delete_second(msg: ChatMessage, **kwargs: Any) -> ChatMessage | None:
            nonlocal drain_calls
            drain_calls += 1
            if drain_calls == 2:
                return None
            return await orig_add(msg, **kwargs)

        db.add_message = _delete_second  # type: ignore[method-assign]
        rt.active_run_id = "drain-run"
        rt.steer_queue = [
            QueuedSteer(
                id="s1",
                content="one",
                audio_clips=[AudioClip(id="c1", mime="audio/mp4", duration_seconds=1.0, size_bytes=len(SAMPLE_MP4))],
                created_at="2026-12-26T00:00:00Z",
            ),
            QueuedSteer(
                id="s2",
                content="two",
                created_at="2026-12-26T00:00:00Z",
            ),
        ]
        rt.pending_steer_audio["s1"] = [parse_audio_clip(_audio_dict(SAMPLE_MP4, clip_id="c1"))]
        assert await agent._drain_steers(sid, run_id="drain-run") == []
        assert not rt.pending_audio and not rt.active_turn_audio and not rt.pending_steer_audio


async def test_single_frame_check_and_decode_per_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    lm = _AudioMockLM(accepts_audio=True, supports_audio=True)
    app, _, db = _make_test_app(tmp_path, ws_dir, lm)

    counts = {"main_frame": 0, "agent_frame": 0, "main_parse": 0, "agent_parse": 0, "accepts": 0}
    orig_frame = agent_mod.check_frame_size
    orig_parse = agent_mod.parse_audio_clip

    def _main_frame(payload: dict[str, Any]) -> int:
        counts["main_frame"] += 1
        return orig_frame(payload)

    def _agent_frame(payload: dict[str, Any]) -> int:
        counts["agent_frame"] += 1
        return orig_frame(payload)

    def _main_parse(raw: Any) -> AudioPayload:
        counts["main_parse"] += 1
        return orig_parse(raw)

    def _agent_parse(raw: Any) -> AudioPayload:
        counts["agent_parse"] += 1
        return orig_parse(raw)

    monkeypatch.setattr(main_mod, "check_frame_size", _main_frame)
    monkeypatch.setattr(agent_mod, "check_frame_size", _agent_frame)
    monkeypatch.setattr(main_mod, "parse_audio_clip", _main_parse)
    monkeypatch.setattr(agent_mod, "parse_audio_clip", _agent_parse)

    async with app.router.lifespan_context(app):
        session = await db.create_session(
            title="Once",
            workspace_path=str(ws_dir),
            agent_id="local",
            model_id="audio-local",
        )
        sid = session.id
        agent = app.state.agent
        orig_accepts = agent._session_accepts_audio

        async def _spy_accepts(s: Any) -> bool:
            counts["accepts"] += 1
            return await orig_accepts(s)

        async def _noop_run(session_id: str, run_id: str) -> None:
            return None

        monkeypatch.setattr(agent, "_session_accepts_audio", _spy_accepts)
        monkeypatch.setattr(agent, "_run_loop", _noop_run)

        sent: list[dict[str, Any]] = []
        await dispatch_ws_client_event(
            session_id=sid,
            payload={"type": "send_message", "content": "hi", "audio": _audio_dict(clip_id="once-1")},
            agent=agent,
            send_json=_append_async(sent),
            rights="all",
        )
        assert counts == {"main_frame": 1, "agent_frame": 0, "main_parse": 1, "agent_parse": 0, "accepts": 1}
        await agent.stop(sid)

        for key in counts:
            counts[key] = 0
        await dispatch_ws_client_event(
            session_id=sid,
            payload={"type": "steer", "content": "hi", "mode": "queue", "audio": _audio_dict(clip_id="once-2")},
            agent=agent,
            send_json=_append_async(sent),
            rights="all",
        )
        assert counts == {"main_frame": 1, "agent_frame": 0, "main_parse": 1, "agent_parse": 0, "accepts": 1}
        await agent.stop(sid)


def test_ws_rejects_huge_integer_duration_without_dropping_socket(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    lm = _AudioMockLM(accepts_audio=True, supports_audio=True)
    app, _, _ = _make_test_app(tmp_path, ws_dir, lm)
    with TestClient(app) as client:
        sid = _create_session(client, ws_dir)
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            ws.send_json(
                {
                    "type": "send_message",
                    "content": "huge",
                    "audio": _audio_dict(duration_seconds=10**400),
                }
            )
            assert ws.receive_json() == {"type": "error", "message": words.AUDIO_CLIP_TOO_LONG}
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}


def test_real_catalog_with_audio_model_fails_closed(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    app, _, _ = _make_test_app(tmp_path, ws_dir)
    with TestClient(app) as client:
        catalog = app.state.agent.agents
        catalog._known["claude"].info = AgentInfo(
            id="claude",
            name="Claude Code",
            state="ready",
            default_model="sonnet",
            models=[AgentModel(id="sonnet", name="Sonnet", accepts_audio=True)],
        )
        sid = _create_session(client, ws_dir, agent_id="claude", model_id="sonnet")
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "hi", "audio": _audio_dict()})
            assert ws.receive_json() == {"type": "error", "message": words.AUDIO_UNSUPPORTED}
        detail = client.get(f"/api/sessions/{sid}", headers=_auth_headers()).json()
        assert detail["messages"] == []


async def test_db_audio_clip_id_scrubbing_and_resilient_decoding(tmp_path: Path) -> None:
    db = Database(tmp_path / "scrub.db")
    await db.init()
    env_secret = "SUPERSECRETVALUE99"
    db.without_values = lambda _sid, text: (
        text.replace(env_secret, "(hidden: API_KEY)") if isinstance(text, str) else text
    )
    session = await db.create_session(
        title="Scrub",
        workspace_path=str(tmp_path),
        agent_id="local",
        model_id="audio-local",
    )
    saved = await db.add_message(
        ChatMessage(
            id="m-scrub",
            session_id=session.id,
            role="user",
            content="hi",
            audio_clips=[
                AudioClip(id=env_secret, mime="audio/mp4", duration_seconds=1.0, size_bytes=10),
                AudioClip(
                    id="sk-live1234567890abcdef",
                    mime="audio/mp4",
                    duration_seconds=2.0,
                    size_bytes=20,
                ),
            ],
            created_at="2026-12-26T00:00:00Z",
        )
    )
    assert saved is not None
    assert saved.audio_clips[0].id == "(hidden: API_KEY)"
    assert "sk-live1234567890abcdef" not in saved.audio_clips[1].id

    valid_entry = {"id": "good-1", "mime": "audio/mp4", "duration_seconds": 3.0, "size_bytes": 30}
    async with aiosqlite.connect(str(tmp_path / "scrub.db")) as conn:
        await conn.execute(
            "INSERT INTO messages (id, session_id, role, content, audio_clips_json, created_at, seq) "
            "VALUES ('m-bad-json', ?, 'user', 'bad json', '{not-json', '2026-12-26T00:00:01Z', 2)",
            (session.id,),
        )
        await conn.execute(
            "INSERT INTO messages (id, session_id, role, content, audio_clips_json, created_at, seq) "
            "VALUES ('m-non-list', ?, 'user', 'non list', '{\"id\":\"x\"}', '2026-12-26T00:00:02Z', 3)",
            (session.id,),
        )
        await conn.execute(
            "INSERT INTO messages (id, session_id, role, content, audio_clips_json, created_at, seq) "
            "VALUES ('m-mixed', ?, 'user', 'mixed', ?, '2026-12-26T00:00:03Z', 4)",
            (
                session.id,
                json.dumps(
                    [
                        valid_entry,
                        {"mime": "audio/mp4"},
                        {"id": "neg", "mime": "audio/mp4", "duration_seconds": -1, "size_bytes": 1},
                        42,
                    ]
                ),
            ),
        )
        await conn.commit()

    messages = await db.list_messages(session.id)
    by_id = {m.id: m for m in messages}
    assert env_secret not in json.dumps([c.model_dump() for c in by_id["m-scrub"].audio_clips])
    assert "sk-live1234567890abcdef" not in json.dumps([c.model_dump() for c in by_id["m-scrub"].audio_clips])
    assert by_id["m-bad-json"].audio_clips == []
    assert by_id["m-non-list"].audio_clips == []
    assert by_id["m-mixed"].audio_clips == [AudioClip.model_validate(valid_entry)]


async def test_message_frame_accepts_pydantic_pins_and_attachments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    lm = _AudioMockLM(accepts_audio=True, supports_audio=True)
    app, _, db = _make_test_app(tmp_path, ws_dir, lm)
    async with app.router.lifespan_context(app):
        session = await db.create_session(
            title="Models",
            workspace_path=str(ws_dir),
            agent_id="local",
            model_id="audio-local",
        )
        agent = app.state.agent
        seen: list[dict[str, Any]] = []
        prior = agent.broadcaster.on_event
        agent.broadcaster.on_event = lambda s, ev: (prior(s, ev), seen.append(ev) if s == session.id else None)
        monkeypatch.setattr(agent, "_run_loop", AsyncMock(return_value=None))

        await agent.handle_user_message(
            session.id,
            "hi",
            pins=[PreviewPin(id="p1", label="Button")],
            attachments=[MessageAttachment(title="Editor", source="Xcode", text="err")],
        )
        assert not any(ev.get("type") == "error" for ev in seen)
        await agent.stop(session.id)

        seen.clear()
        await agent.handle_steer(
            session.id,
            "steer",
            pins=[PreviewPin(id="p2", label="Link")],
            attachments=[MessageAttachment(title="Log", source="App", text="warn")],
        )
        assert not any(ev.get("type") == "error" for ev in seen)
        await agent.stop(session.id)

        seen.clear()
        await agent.handle_user_message(
            session.id,
            "big",
            pins=[PreviewPin(id="p3", label="x" * MAX_WS_FRAME_BYTES)],
        )
        assert seen[-1] == {"type": "error", "message": words.MESSAGE_TOO_LARGE}

        seen.clear()
        await agent.handle_user_message(session.id, "bad", pins=[object()])  # type: ignore[list-item]
        assert seen[-1] == {"type": "error", "message": words.MESSAGE_INVALID}


def test_ws_wire_size_cap_rejects_whitespace_padded_frame(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    lm = _AudioMockLM(accepts_audio=True, supports_audio=True)
    app, _, _ = _make_test_app(tmp_path, ws_dir, lm)
    with TestClient(app) as client:
        sid = _create_session(client, ws_dir)
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=_auth_headers()) as ws:
            compact = json.dumps({"type": "send_message", "content": "small"})
            padded = compact + (" " * (MAX_WS_FRAME_BYTES + 1024 - len(compact)))
            ws.send_text(padded)
            assert ws.receive_json() == {"type": "error", "message": words.MESSAGE_TOO_LARGE}

            ws.send_text("{not-json")
            assert ws.receive_json() == {"type": "error", "message": words.MESSAGE_INVALID}

            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}


def test_nonlocal_audio_rechecks_session_after_awaits_and_skips_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    app, _, db = _make_test_app(tmp_path, ws_dir)
    with TestClient(app) as client:
        assert client.portal is not None
        agent = app.state.agent

        # Case A: model switches to text-1 while send_message is suspended in _note_files.
        rechecks_a: list[str] = []
        drivers_a: list[_FakeDriver] = []
        catalog_a = _FakeAudioCatalog(
            driver_factory=lambda turn: (d := _FakeDriver(supports_audio=True, turn=turn), drivers_a.append(d))[0],
            supports_audio=True,
        )
        monkeypatch.setattr(catalog_a, "recheck", rechecks_a.append)
        agent.agents = catalog_a
        sid_a = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        orig_note_files = agent._note_files

        async def _switch_during_note(session: Any, *args: Any, **kwargs: Any) -> None:
            if session.id == sid_a:
                await db.update_session(sid_a, model_id="text-1")
            await orig_note_files(session, *args, **kwargs)

        monkeypatch.setattr(agent, "_note_files", _switch_during_note)
        with client.websocket_connect(f"/ws/sessions/{sid_a}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "hi", "audio": _audio_dict(clip_id="a-race")})
            events = _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            assert any(ev.get("type") == "error" and ev.get("message") == words.AUDIO_UNSUPPORTED for ev in events)
        assert all(d.calls == [] for d in drivers_a)
        assert all(d.closed for d in drivers_a)
        assert rechecks_a == []
        monkeypatch.setattr(agent, "_note_files", orig_note_files)

        # Case B: model switches during _drain_steers key scan; audio steer is rejected without recheck.
        rechecks_b: list[str] = []
        gate_b = asyncio.Event()
        drivers_b: list[_FakeDriver] = []
        catalog_b = _FakeAudioCatalog(
            driver_factory=lambda turn: (d := _FakeDriver(supports_audio=True, gate=gate_b, turn=turn), drivers_b.append(d))[0],
            supports_audio=True,
        )
        monkeypatch.setattr(catalog_b, "recheck", rechecks_b.append)
        agent.agents = catalog_b
        sid_b = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        orig_learn = agent._learn_keys
        switched_b = False

        async def _switch_during_scan(session: Any) -> bool:
            nonlocal switched_b
            if session.id == sid_b and not switched_b and agent._runtimes[sid_b].steer_queue:
                switched_b = True
                await db.update_session(sid_b, model_id="text-1")
            return await orig_learn(session)

        monkeypatch.setattr(agent, "_learn_keys", _switch_during_scan)
        with client.websocket_connect(f"/ws/sessions/{sid_b}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "start"})
            _receive_until(ws, lambda ev: ev.get("type") == "content_delta")
            ws.send_json(
                {
                    "type": "steer",
                    "content": "audio with pin",
                    "mode": "queue",
                    "audio": _audio_dict(clip_id="b-race"),
                    "pins": [{"id": "pin-1", "label": "Btn"}],
                }
            )
            _receive_until(ws, lambda ev: ev.get("type") == "steer_queued")
            client.portal.call(gate_b.set)
            events = _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            assert any(ev.get("type") == "steer_cancelled" for ev in events)
            assert any(ev.get("type") == "error" and ev.get("message") == words.AUDIO_UNSUPPORTED for ev in events)
        assert len(drivers_b[0].calls) == 1
        assert drivers_b[0].calls[0][2] is None
        assert rechecks_b == []
        monkeypatch.setattr(agent, "_learn_keys", orig_learn)

        # Case C: queued [text_steer, audio_steer] after DB drift cancels audio steer and still delivers text steer.
        rechecks_c: list[str] = []
        gate_c = asyncio.Event()
        drivers_c: list[_FakeDriver] = []
        catalog_c = _FakeAudioCatalog(
            driver_factory=lambda turn: (d := _FakeDriver(supports_audio=True, gate=gate_c, turn=turn), drivers_c.append(d))[0],
            supports_audio=True,
        )
        monkeypatch.setattr(catalog_c, "recheck", rechecks_c.append)
        agent.agents = catalog_c
        sid_c = _create_session(client, ws_dir, agent_id="fake-audio", model_id="audio-1")
        with client.websocket_connect(f"/ws/sessions/{sid_c}", headers=_auth_headers()) as ws:
            ws.send_json({"type": "send_message", "content": "start"})
            _receive_until(ws, lambda ev: ev.get("type") == "content_delta")
            ws.send_json({"type": "steer", "content": "keep this text", "mode": "queue"})
            _receive_until(ws, lambda ev: ev.get("type") == "steer_queued")
            ws.send_json(
                {
                    "type": "steer",
                    "content": "drop this audio",
                    "mode": "queue",
                    "audio": _audio_dict(clip_id="c-drop"),
                }
            )
            audio_q = _receive_until(ws, lambda ev: ev.get("type") == "steer_queued")[-1]
            client.portal.call(partial(db.update_session, sid_c, model_id="text-1"))
            client.portal.call(gate_c.set)
            events = _receive_until(ws, lambda ev: ev.get("type") == "status" and ev.get("state") == "idle")
            assert any(
                ev.get("type") == "steer_cancelled" and ev.get("steer_id") == audio_q["steer"]["id"]
                for ev in events
            )
            assert any(ev.get("type") == "error" and ev.get("message") == words.AUDIO_UNSUPPORTED for ev in events)
        assert not agent._runtimes[sid_c].steer_queue
        assert len(drivers_c[0].calls) == 2
        assert "keep this text" in drivers_c[0].calls[1][0]
        assert drivers_c[0].calls[1][2] is None
        assert rechecks_c == []


async def test_handle_steer_audio_invalidated_by_model_switch_keeps_turn_and_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    app, _, db = _make_test_app(tmp_path, ws_dir)
    async with app.router.lifespan_context(app):
        agent = app.state.agent
        agent.agents = _FakeAudioCatalog(
            driver_factory=lambda turn: _FakeDriver(supports_audio=True, turn=turn),
            supports_audio=True,
        )
        session = await db.create_session(
            title="Race",
            workspace_path=str(ws_dir),
            agent_id="fake-audio",
            model_id="audio-1",
        )
        sid = session.id
        rt = agent._rt(sid)
        rt.active_run_id = "run-1"
        rt.active_driver_supports_audio = True
        step_task = asyncio.create_task(asyncio.sleep(10))
        rt.active_step_task = step_task

        from hypergravity_server.models import ApprovalRequest, UserQuestion

        app_fut = agent.approvals.register(
            ApprovalRequest(
                id="a-1",
                session_id=sid,
                tool_call_id="t-1",
                tool_name="run_command",
                summary="cmd",
                arguments_json="{}",
                created_at="2026-12-26T00:00:00Z",
            ),
            run_id="run-1",
        )
        q_fut = agent.questions.register(
            UserQuestion(
                id="q-1",
                session_id=sid,
                tool_call_id="t-2",
                question="which?",
                options=["a", "b"],
                created_at="2026-12-26T00:00:00Z",
            ),
            run_id="run-1",
        )

        in_check = asyncio.Event()
        release_check = asyncio.Event()

        async def _slow_accepts(_session: Any) -> bool:
            in_check.set()
            await release_check.wait()
            return True

        monkeypatch.setattr(agent, "_session_accepts_audio", _slow_accepts)
        seen: list[dict[str, Any]] = []
        prior = agent.broadcaster.on_event
        agent.broadcaster.on_event = lambda s, ev: (prior(s, ev), seen.append(ev) if s == sid else None)

        steer_task = asyncio.create_task(
            agent.handle_steer(sid, "interrupt", mode="interrupt", audio=_audio_dict(clip_id="r-1"))
        )
        await in_check.wait()
        await db.update_session(sid, model_id="text-1")
        await agent.notify_session_updated(sid, model_or_agent_changed=True)
        release_check.set()
        await steer_task

        assert seen[-1] == {"type": "error", "message": words.AUDIO_UNSUPPORTED}
        assert rt.steer_queue == []
        assert rt.pending_steer_audio == {}
        assert rt.pending_interrupt is False
        assert not step_task.cancelled()
        assert not app_fut.cancelled()
        assert not q_fut.cancelled()
        step_task.cancel()
        await asyncio.gather(step_task, return_exceptions=True)


async def test_slow_model_check_cannot_remove_audio_after_switching_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    app, _, db = _make_test_app(tmp_path, ws_dir, _AudioMockLM())
    async with app.router.lifespan_context(app):
        agent = app.state.agent
        session = await db.create_session(
            title="Switch", workspace_path=str(ws_dir), agent_id="local", model_id="text-local"
        )
        rt = agent._rt(session.id)
        queued = QueuedSteer(id="waiting", content="listen", created_at="2026-12-26T00:00:00Z")
        rt.steer_queue.append(queued)
        audio = parse_audio_clip(_audio_dict())
        rt.pending_steer_audio[queued.id] = [audio]

        async def switches_back(current: Any) -> bool:
            if current.model_id == "audio-local":
                return True
            await db.update_session(session.id, model_id="audio-local")
            await agent.notify_session_updated(session.id, model_or_agent_changed=True)
            return False

        monkeypatch.setattr(agent, "_session_accepts_audio", switches_back)
        await agent.notify_session_updated(session.id, model_or_agent_changed=True)
        assert rt.steer_queue == [queued]
        assert rt.pending_steer_audio == {queued.id: [audio]}


async def test_handle_load_model_drops_unsupported_queued_audio_steers(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    lm = _AudioMockLM(accepts_audio=True, supports_audio=True)
    app, _, db = _make_test_app(tmp_path, ws_dir, lm)
    async with app.router.lifespan_context(app):
        session = await db.create_session(
            title="Load",
            workspace_path=str(ws_dir),
            agent_id="local",
            model_id="audio-local",
        )
        sid = session.id
        agent = app.state.agent
        rt = agent._rt(sid)
        clip = AudioClip(id="load-drop", mime="audio/mp4", duration_seconds=1.0, size_bytes=len(SAMPLE_MP4))
        rt.steer_queue = [
            QueuedSteer(
                id="st-load",
                content="queued",
                audio_clips=[clip],
                created_at="2026-12-26T00:00:00Z",
            )
        ]
        rt.pending_steer_audio["st-load"] = [parse_audio_clip(_audio_dict(clip_id="load-drop"))]
        seen: list[dict[str, Any]] = []
        prior = agent.broadcaster.on_event
        agent.broadcaster.on_event = lambda s, ev: (prior(s, ev), seen.append(ev) if s == sid else None)

        await agent.handle_load_model(sid, "text-local")
        task = agent._load_tasks.get(sid)
        if task is not None:
            await task

        assert rt.model_revision == 1
        changed = await db.get_session(sid)
        assert changed is not None and changed.model_id == "text-local"
        assert any(ev.get("type") == "steer_cancelled" and ev.get("steer_id") == "st-load" for ev in seen)
        assert any(ev.get("type") == "error" and ev.get("message") == words.AUDIO_UNSUPPORTED for ev in seen)
        assert rt.steer_queue == []
        assert rt.pending_steer_audio == {}
