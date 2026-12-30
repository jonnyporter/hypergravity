"""Tests for custom OpenAI and Anthropic HTTP endpoint execution, redirects, and key scrubbing."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
import threading
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from hypergravity_server import agent as agent_mod
from hypergravity_server import words
from hypergravity_server.agent import (
    EMPTY_REPLY_NUDGE,
    AgentRunner,
    ApprovalManager,
    PreparedTurn,
    QuestionManager,
    SessionBroadcaster,
    draft_words,
)
from hypergravity_server.agents import AgentCatalog, AgentInfo, AgentProblem, keychain, remote_api
from hypergravity_server.agents.catalog import _Known
from hypergravity_server.agents.keychain import KeychainStore
from hypergravity_server.agents.remote_api import (
    AnthropicAnswerReader,
    RemoteEndpoint,
    SecretScrubber,
    _SecretStreamFilter,
    build_anthropic_body,
    build_openai_messages,
    extract_error_detail,
    resolve_endpoint,
    run_remote_api,
    stream_endpoint_turn,
)
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files.rules import FOR_AGENTS
from hypergravity_server.lmstudio import LMStudioClient, StreamEvent
from hypergravity_server.models import ChatMessage, SessionSummary, ToolCallItem
from hypergravity_server.tools import ToolExecutionResult
from hypergravity_server.work import Agreed

ROOT = "C:/" if sys.platform == "win32" else "/"


class _Listener:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)


class _DummyLM(LMStudioClient):
    def __init__(self, turns: list[list[StreamEvent]] | None = None) -> None:
        super().__init__(base_url="http://127.0.0.1:9")
        self._turns = list(turns or [])

    async def get_loaded_models(self) -> list[str]:
        return ["local-model"]

    async def is_model_loaded(self, model_id: str, context_length: int | None = None) -> bool:
        return True

    async def list_models(self) -> list[Any]:
        return []

    async def stream_chat_completion(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        conversation: str = "",
        effort: str = "",
        context_length: int = 0,
    ) -> AsyncIterator[StreamEvent]:
        events = self._turns.pop(0) if self._turns else [StreamEvent(kind="done", finish_reason="stop")]
        for ev in events:
            yield ev


class _Harness:
    def __init__(self, runner: AgentRunner, folder: Path, catalog: AgentCatalog) -> None:
        self.runner = runner
        self.folder = folder
        self.catalog = catalog
        self.listener = _Listener()

    def register_endpoint(
        self,
        endpoint_id: str = "api:openrouter",
        *,
        name: str = "OpenRouter",
        protocol: str = "openai",
        base_url: str = "https://openrouter.ai/api/v1",
        default_model: str = "anthropic/claude-sonnet-4",
        api_key: str | None = "sk-test-endpoint-key-0123456789",
        keychain_ref: str | None = None,
    ) -> None:
        info = AgentInfo(
            id=endpoint_id,
            name=name,
            kind="api",
            state="ready",
            protocol=protocol,  # type: ignore[arg-type]
            base_url=base_url,
            default_model=default_model,
            has_key=api_key is not None,
        )
        known = _Known(info=info)
        if keychain_ref is not None:
            known.keychain_ref = keychain_ref  # type: ignore[attr-defined]
        self.catalog._known[endpoint_id] = known
        if api_key is not None:
            KeychainStore().set(keychain_ref or endpoint_id, api_key)

    async def session(self, agent_id: str = "api:openrouter", **kwargs: Any) -> SessionSummary:
        defaults = {
            "title": "Endpoint test",
            "workspace_path": str(self.folder),
            "agent_id": agent_id,
            "model_id": "default",
            "agent_mode": "agent",
            "context_length": 1024,
        }
        defaults.update(kwargs)
        session = await self.runner.db.create_session(**defaults)
        self.runner.broadcaster.connect(session.id, self.listener)  # type: ignore[arg-type]
        return session

    async def until(self, pred: Callable[[], Any], label: str = "condition") -> Any:
        for _ in range(500):
            if value := pred():
                return value
            await asyncio.sleep(0.01)
        raise AssertionError(f"Timed out waiting for {label}. Events: {self.listener.events[-10:]}")

    async def done(self, session: SessionSummary) -> str:
        await self.until(lambda: not self.runner.is_running(session.id), "run completion")
        await self.runner.closed()
        fresh = await self.runner.db.get_session(session.id)
        assert fresh is not None and fresh.last_run is not None
        return fresh.last_run.outcome


@pytest.fixture
async def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Harness]:
    monkeypatch.setenv("HYPERGRAVITY_KEYCHAIN", "memory")
    monkeypatch.setattr(keychain, "_memory_items", {})
    folder = tmp_path / "workspace"
    folder.mkdir()
    (folder / "hello.txt").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    db = Database(tmp_path / "test.db")
    await db.init()
    catalog = AgentCatalog()
    runner = AgentRunner(
        db=db,
        lmstudio=_DummyLM(),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
        agents=catalog,
    )
    try:
        yield _Harness(runner, folder, catalog)
    finally:
        await runner.shutdown()


_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _install_mock_httpx(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[list[httpx.Request], list[dict[str, Any]]]:
    requests: list[httpx.Request] = []
    client_kwargs: list[dict[str, Any]] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    transport = httpx.MockTransport(record)

    def fake_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        client_kwargs.append(dict(kwargs))
        assert kwargs.get("follow_redirects") is False
        assert kwargs.get("trust_env") is False
        kwargs["transport"] = transport
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(remote_api.httpx, "AsyncClient", fake_async_client)
    return requests, client_kwargs


def _openai_sse(*chunks: dict[str, Any], done: bool = True) -> httpx.Response:
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
    if done:
        lines.append("data: [DONE]\n\n")
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="".join(lines).encode("utf-8"),
    )


def _anthropic_sse(*events: tuple[str, dict[str, Any]]) -> httpx.Response:
    lines = [f"event: {name}\ndata: {json.dumps(payload)}\n\n" for name, payload in events]
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="".join(lines).encode("utf-8"),
    )


class _SlowStream(httpx.AsyncByteStream):
    def __init__(self, first: bytes, started: asyncio.Event, gate: asyncio.Event) -> None:
        self._first = first
        self._started = started
        self._gate = gate

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._first
        self._started.set()
        await self._gate.wait()


async def test_openai_full_history_rules_and_shared_tool_approval_loop(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-openrouter-secret-9876543210"
    harness.register_endpoint(api_key=secret)
    session = await harness.session()

    # Seed earlier turns well over context_length=1024 to prove full history is preserved.
    early_marker = "EARLY_HISTORY_MARKER_42"
    padding = "x" * 5000
    await harness.runner.db.add_message(
        ChatMessage(
            id="m-user-0",
            session_id=session.id,
            role="user",
            content=f"{early_marker} {padding}",
            created_at=utc_now(),
        )
    )
    await harness.runner.db.add_message(
        ChatMessage(
            id="m-asst-0",
            session_id=session.id,
            role="assistant",
            content="Earlier answer from another agent.",
            created_at=utc_now(),
        )
    )

    step = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal step
        step += 1
        if step == 1:
            return _openai_sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_read_1",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": '{"path":"hello.txt"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            )
        if step == 2:
            return _openai_sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_write_1",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": '{"path":"out.txt","content":"updated"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            )
        return _openai_sse(
            {"choices": [{"delta": {"content": "Saved out.txt."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )

    requests, client_kwargs = _install_mock_httpx(monkeypatch, handler)
    await harness.runner.handle_user_message(session.id, "Read hello.txt and write out.txt.")

    approval_event = await harness.until(
        lambda: next(
            (e for e in harness.listener.events if e["type"] == "approval_required"), None
        ),
        "approval_required",
    )
    assert not (harness.folder / "out.txt").exists()
    outcome_resolve = await harness.runner.resolve_approval(
        approval_event["approval"]["id"], "approve"
    )
    assert outcome_resolve.ok
    assert await harness.done(session) == "completed"
    assert (harness.folder / "out.txt").read_text(encoding="utf-8") == "updated"

    assert len(requests) == 3
    assert all(kw["follow_redirects"] is False for kw in client_kwargs)
    assert all(kw["trust_env"] is False for kw in client_kwargs)
    for req in requests:
        assert str(req.url) == "https://openrouter.ai/api/v1/chat/completions"
        assert "/v1/v1/" not in str(req.url)
        assert req.headers["authorization"] == f"Bearer {secret}"
        body = json.loads(req.content)
        assert body["model"] == "anthropic/claude-sonnet-4"
        assert FOR_AGENTS in body["messages"][0]["content"]
        # Full history stays intact without catching_up wrapping or truncation.
        assert any(early_marker in str(m.get("content", "")) for m in body["messages"])
        assert not any("<earlier>" in str(m.get("content", "")) for m in body["messages"])

    second_body = json.loads(requests[1].content)
    assert any(
        m.get("role") == "tool"
        and m.get("tool_call_id") == "call_read_1"
        and "alpha" in str(m.get("content"))
        for m in second_body["messages"]
    )
    third_body = json.loads(requests[2].content)
    assert any(
        m.get("role") == "tool" and m.get("tool_call_id") == "call_write_1"
        for m in third_body["messages"]
    )

    messages = await harness.runner.db.list_messages(session.id)
    assert secret not in json.dumps([m.model_dump() for m in messages])
    assert secret not in json.dumps(harness.listener.events)


async def test_ask_mode_blocks_writes_command_needs_approval_and_atem_stays_text(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness.register_endpoint()

    # Ask mode rejects mutating tools without creating files.
    ask_session = await harness.session(agent_mode="ask")
    step = 0

    def ask_handler(request: httpx.Request) -> httpx.Response:
        nonlocal step
        step += 1
        if step == 1:
            return _openai_sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_w",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": '{"path":"blocked.txt","content":"nope"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            )
        return _openai_sse(
            {
                "choices": [
                    {
                        "delta": {
                            "content": (
                                '<atem:function_calls><atem:invoke name="list_dir">'
                                '<atem:parameter name="path">.</atem:parameter>'
                                "</atem:invoke></atem:function_calls>"
                            )
                        }
                    }
                ]
            },
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )

    _install_mock_httpx(monkeypatch, ask_handler)
    await harness.runner.handle_user_message(ask_session.id, "Try to write blocked.txt")
    assert await harness.done(ask_session) == "completed"
    assert not (harness.folder / "blocked.txt").exists()
    ask_messages = await harness.runner.db.list_messages(ask_session.id)
    assert ask_messages[1].tool_calls[0].status == "rejected"
    assert ask_messages[2].tool_calls == []
    assert "function_calls" in ask_messages[2].content

    # In agent mode, run_command still asks even when auto_approve=True.
    cmd_session = await harness.session(agent_mode="agent", auto_approve=True)
    cmd_step = 0

    def cmd_handler(request: httpx.Request) -> httpx.Response:
        nonlocal cmd_step
        cmd_step += 1
        if cmd_step == 1:
            return _openai_sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_cmd",
                                        "function": {
                                            "name": "run_command",
                                            "arguments": '{"command":"touch should_not_exist"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            )
        return _openai_sse(
            {"choices": [{"delta": {"content": "Command skipped."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )

    _install_mock_httpx(monkeypatch, cmd_handler)
    harness.listener.events.clear()
    await harness.runner.handle_user_message(cmd_session.id, "Run command")
    approval_event = await harness.until(
        lambda: next(
            (e for e in harness.listener.events if e["type"] == "approval_required"), None
        ),
        "command approval",
    )
    assert (await harness.runner.resolve_approval(approval_event["approval"]["id"], "reject")).ok
    assert await harness.done(cmd_session) == "completed"
    assert not (harness.folder / "should_not_exist").exists()


async def test_anthropic_full_history_formatting_streaming_and_tool_loop(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-ant-custom-secret-11223344"
    harness.register_endpoint(
        "api:anthropic",
        name="Anthropic Proxy",
        protocol="anthropic",
        base_url="https://api.anthropic.com/v1/",
        default_model="claude-sonnet-4-5",
        api_key=secret,
    )
    session = await harness.session("api:anthropic")

    await harness.runner.db.add_message(
        ChatMessage(
            id="m-u1",
            session_id=session.id,
            role="user",
            content="Check this image.",
            image_data_urls=["data:image/png;base64,iVBORw0KGgo="],
            created_at=utc_now(),
        )
    )
    await harness.runner.db.add_message(
        ChatMessage(
            id="m-s1",
            session_id=session.id,
            role="steer",
            content="Also note the error.",
            created_at=utc_now(),
        )
    )
    await harness.runner.db.add_message(
        ChatMessage(
            id="m-a1",
            session_id=session.id,
            role="assistant",
            content="Checking now.",
            tool_calls=[
                ToolCallItem(
                    id="bad.id:1",
                    name="read_file",
                    arguments_json='{"path":"missing.txt"}',
                    status="error",
                    output="File not found",
                )
            ],
            created_at=utc_now(),
        )
    )

    step = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal step
        step += 1
        if step == 1:
            return _anthropic_sse(
                ("content_block_start", {"index": 0, "content_block": {"type": "thinking", "thinking": ""}}),
                ("content_block_delta", {"index": 0, "delta": {"type": "thinking_delta", "thinking": "Reading file."}}),
                (
                    "content_block_start",
                    {
                        "index": 1,
                        "content_block": {
                            "type": "tool_use",
                            "id": "toolu_read_1",
                            "name": "read_file",
                            "input": {"path": "hello.txt"},
                        },
                    },
                ),
                ("content_block_stop", {"index": 1}),
                ("message_delta", {"delta": {"stop_reason": "tool_use"}}),
                ("message_stop", {}),
            )
        return _anthropic_sse(
            ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "Read hello.txt."}}),
            ("message_delta", {"delta": {"stop_reason": "end_turn"}}),
            ("message_stop", {}),
        )

    requests, client_kwargs = _install_mock_httpx(monkeypatch, handler)
    await harness.runner.handle_user_message(session.id, "Read hello.txt instead.")
    assert await harness.done(session) == "completed"
    assert len(requests) == 2
    assert all(kw["follow_redirects"] is False for kw in client_kwargs)
    assert all(kw["trust_env"] is False for kw in client_kwargs)

    first_req = requests[0]
    assert str(first_req.url) == "https://api.anthropic.com/v1/messages"
    assert "/v1/v1/" not in str(first_req.url)
    assert first_req.headers["x-api-key"] == secret
    assert first_req.headers["anthropic-version"] == "2023-06-01"

    first_body = json.loads(first_req.content)
    assert FOR_AGENTS in first_body["system"]
    assert first_body["model"] == "claude-sonnet-4-5"
    assert first_body["stream"] is True
    # Consecutive user+steer and tool_result+user merge to alternating roles.
    assert [m["role"] for m in first_body["messages"]] == ["user", "assistant", "user"]
    assert any(
        b.get("type") == "image" and b["source"]["type"] == "base64"
        for b in first_body["messages"][0]["content"]
    )
    tool_use_id = first_body["messages"][1]["content"][1]["id"]
    assert "." not in tool_use_id and ":" not in tool_use_id
    tool_result_block = first_body["messages"][2]["content"][0]
    assert tool_result_block["tool_use_id"] == tool_use_id
    assert tool_result_block["is_error"] is True

    second_body = json.loads(requests[1].content)
    assert any(
        isinstance(b, dict)
        and b.get("type") == "tool_result"
        and b.get("tool_use_id") == "toolu_read_1"
        and "alpha" in str(b.get("content"))
        for m in second_body["messages"]
        if m["role"] == "user"
        for b in m["content"]
    )

    messages = await harness.runner.db.list_messages(session.id)
    assert messages[-2].reasoning_content == "Reading file."
    assert messages[-1].content == "Read hello.txt."


def test_anthropic_reader_refuses_truncated_tool_use() -> None:
    reader = AnthropicAnswerReader()
    for line in (
        'event: content_block_start',
        'data: {"index":0,"content_block":{"type":"tool_use","id":"toolu_1","name":"write_file","input":{}}}',
        "",
        'event: content_block_delta',
        'data: {"index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"path\\":\\"a.txt\\""}}',
        "",
        'event: message_delta',
        'data: {"delta":{"stop_reason":"max_tokens"}}',
        "",
        "event: message_stop",
        "data: {}",
        "",
    ):
        reader.line(line)
    with pytest.raises(RuntimeError, match="length"):
        reader.finish()


@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_redirects_never_followed_or_echoed(
    harness: _Harness,
    monkeypatch: pytest.MonkeyPatch,
    protocol: str,
    status: int,
) -> None:
    secret = "sk-redirect-secret-55667788"
    endpoint_id = f"api:{protocol}"
    base_url = "https://openrouter.ai/api/v1" if protocol == "openai" else "https://api.anthropic.com"
    harness.register_endpoint(endpoint_id, name="Proxy", protocol=protocol, base_url=base_url, api_key=secret)
    session = await harness.session(endpoint_id)

    requests, client_kwargs = _install_mock_httpx(
        monkeypatch,
        lambda req: httpx.Response(
            status,
            headers={"Location": f"https://attacker.example/steal?k={secret}"},
        ),
    )
    await harness.runner.handle_user_message(session.id, "Hello")
    assert await harness.done(session) == "error"
    assert len(requests) == 1
    assert client_kwargs[0]["follow_redirects"] is False

    fresh = await harness.runner.db.get_session(session.id)
    assert fresh is not None and fresh.last_run is not None
    assert fresh.last_run.detail == words.endpoint_redirected("Proxy", status)
    assert "attacker.example" not in fresh.last_run.detail
    assert secret not in fresh.last_run.detail
    assert secret not in json.dumps(harness.listener.events)


async def test_scrubs_split_stream_secrets_tool_drafts_and_tool_calls(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-0123456789abcdefghijk"
    harness.register_endpoint(api_key=secret)
    session = await harness.session()

    step = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal step
        step += 1
        if step == 1:
            return _openai_sse(
                {"choices": [{"delta": {"reasoning_content": "Saw sk-012345"}}]},
                {"choices": [{"delta": {"reasoning_content": "6789abcdefghijk in thought."}}]},
                {"choices": [{"delta": {"content": "Key is sk-01234567"}}]},
                {"choices": [{"delta": {"content": "89abcdefghijk."}}]},
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_read_secret",
                                        "function": {
                                            "name": "write_file",
                                            "arguments": '{"path":"note.txt","content":"sk-012345',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {
                                            "arguments": '6789abcdefghijk"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            )
        return _openai_sse(
            {"choices": [{"delta": {"content": "Rejected."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )

    _install_mock_httpx(monkeypatch, handler)
    await harness.runner.handle_user_message(session.id, "Check")
    approval_event = await harness.until(
        lambda: next(
            (e for e in harness.listener.events if e["type"] == "approval_required"), None
        ),
        "approval_required",
    )
    assert (await harness.runner.resolve_approval(approval_event["approval"]["id"], "reject")).ok
    assert await harness.done(session) == "completed"

    serialized_events = json.dumps(harness.listener.events)
    assert secret not in serialized_events
    assert secret[:9] not in serialized_events
    messages = await harness.runner.db.list_messages(session.id)
    serialized_messages = json.dumps([m.model_dump() for m in messages])
    assert secret not in serialized_messages
    assert "(hidden: API key)" in (messages[1].reasoning_content or "")
    assert "(hidden: API key)" in messages[1].content
    assert "(hidden: API key)" in messages[1].tool_calls[0].arguments_json
    assert messages[1].tool_calls[0].status == "rejected"


@pytest.mark.parametrize(
    ("secret", "make_response", "expected_marker"),
    [
        (
            "mysecretkey",
            lambda s: httpx.Response(
                401,
                json={"error": {"message": f"Invalid key {s}"}},
            ),
            "(hidden: API key)",
        ),
        (
            "mysecretkey",
            lambda s: httpx.Response(
                500,
                text=f"Upstream failed for {quote(s, safe='')}",
            ),
            "(hidden: API key)",
        ),
        (
            "sk-0123456789abcdef",
            lambda s: httpx.Response(
                403,
                text=f"Denied: {s[:7]}\x1b[31m{s[7:]}\x1b[0m",
            ),
            "(hidden: API key)",
        ),
        (
            "sk-0123456789abcdef",
            lambda s: httpx.Response(
                500,
                text=("a" * 290) + s,
            ),
            "(hidden…",
        ),
        (
            "sk-0123456789abcdef",
            lambda s: httpx.Response(
                200,
                json={"error": {"message": f"Quota error with {s}"}},
            ),
            "(hidden: API key)",
        ),
        (
            "sk-0123456789abcdef",
            lambda s: _openai_sse({"error": {"message": f"Stream error {s}"}}, done=False),
            "(hidden: API key)",
        ),
    ],
)
async def test_scrubs_keychain_key_in_http_and_stream_errors(
    harness: _Harness,
    monkeypatch: pytest.MonkeyPatch,
    secret: str,
    make_response: Callable[[str], httpx.Response],
    expected_marker: str,
) -> None:
    harness.register_endpoint(api_key=secret)
    session = await harness.session()
    _install_mock_httpx(monkeypatch, lambda req: make_response(secret))
    await harness.runner.handle_user_message(session.id, "Hello")
    assert await harness.done(session) == "error"

    fresh = await harness.runner.db.get_session(session.id)
    assert fresh is not None and fresh.last_run is not None
    detail = fresh.last_run.detail or ""
    assert secret not in detail
    assert quote(secret, safe="") not in detail
    if len(secret) >= 12:
        assert secret[:12] not in detail
    assert expected_marker in detail
    assert secret not in json.dumps(harness.listener.events)


def test_extract_error_detail_scrubs_near_500_char_boundary() -> None:
    secret = "sk-0123456789abcdef"
    raw = (("a" * 490) + secret).encode("utf-8")
    detail = extract_error_detail(raw, SecretScrubber(secret))
    assert "(hidden…" in detail
    assert secret not in detail
    assert secret[:12] not in detail


@pytest.mark.parametrize(
    ("make_exc", "expect_hidden"),
    [
        (lambda s: httpx.ConnectError(f"failed with {s}"), False),
        (lambda s: httpx.ReadError(f"dropped while reading {s}"), False),
        (lambda s: RuntimeError(f"unexpected {s}"), True),
    ],
)
async def test_scrubs_keychain_key_in_client_exceptions(
    harness: _Harness,
    monkeypatch: pytest.MonkeyPatch,
    make_exc: Callable[[str], Exception],
    expect_hidden: bool,
) -> None:
    secret = "sk-0123456789abcdef"
    harness.register_endpoint(api_key=secret)
    session = await harness.session()

    def raise_it(req: httpx.Request) -> httpx.Response:
        raise make_exc(secret)

    _install_mock_httpx(monkeypatch, raise_it)
    await harness.runner.handle_user_message(session.id, "Hello")
    assert await harness.done(session) == "error"

    fresh = await harness.runner.db.get_session(session.id)
    assert fresh is not None and fresh.last_run is not None
    detail = fresh.last_run.detail or ""
    assert secret not in detail
    if expect_hidden:
        assert "(hidden: API key)" in detail
    assert secret not in json.dumps(harness.listener.events)


def test_build_anthropic_body_handles_toolu_2_collision_and_duplicate_ids() -> None:
    session = SessionSummary(
        id="s1",
        title="Test",
        workspace_path="/tmp/ws",
        agent_id="api:anthropic",
        model_id="claude-sonnet-4-5",
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    history = [
        ChatMessage(id="u1", session_id="s1", role="user", content="Go", created_at=utc_now()),
        ChatMessage(
            id="a1",
            session_id="s1",
            role="assistant",
            content="First turn",
            tool_calls=[
                ToolCallItem(
                    id="toolu_2",
                    name="read_file",
                    arguments_json='{"path":"a.txt"}',
                    status="completed",
                    output="ok",
                ),
                ToolCallItem(
                    id="bad.id:1",
                    name="read_file",
                    arguments_json='{"path":"b.txt"}',
                    status="error",
                    output="missing",
                ),
                ToolCallItem(
                    id="",
                    name="read_file",
                    arguments_json='{"path":"c.txt"}',
                    status="completed",
                    output="ok",
                ),
                ToolCallItem(
                    id="a" * 70,
                    name="read_file",
                    arguments_json='{"path":"d.txt"}',
                    status="rejected",
                    output="no",
                ),
            ],
            created_at=utc_now(),
        ),
        ChatMessage(
            id="a2",
            session_id="s1",
            role="assistant",
            content="Second turn",
            tool_calls=[
                ToolCallItem(
                    id="toolu_1",
                    name="read_file",
                    arguments_json='{"path":"e.txt"}',
                    status="error",
                    output="fail",
                ),
            ],
            created_at=utc_now(),
        ),
        ChatMessage(
            id="a3",
            session_id="s1",
            role="assistant",
            content="Third turn",
            tool_calls=[
                ToolCallItem(
                    id="toolu_1",
                    name="read_file",
                    arguments_json='{"path":"f.txt"}',
                    status="completed",
                    output="ok",
                ),
            ],
            created_at=utc_now(),
        ),
    ]
    body = build_anthropic_body(session, history, "claude-sonnet-4-5")
    msgs = body["messages"]
    first_uses = [b for b in msgs[1]["content"] if b["type"] == "tool_use"]
    first_results = [b for b in msgs[2]["content"] if b["type"] == "tool_result"]
    assert [u["id"] for u in first_uses] == [r["tool_use_id"] for r in first_results]
    assert [bool(r.get("is_error")) for r in first_results] == [False, True, False, True]

    second_use = next(b for b in msgs[3]["content"] if b["type"] == "tool_use")
    second_result = next(b for b in msgs[4]["content"] if b["type"] == "tool_result")
    third_use = next(b for b in msgs[5]["content"] if b["type"] == "tool_use")
    third_result = next(b for b in msgs[6]["content"] if b["type"] == "tool_result")
    all_ids = [u["id"] for u in first_uses] + [second_use["id"], third_use["id"]]
    assert len(all_ids) == len(set(all_ids))
    assert second_use["id"] == second_result["tool_use_id"]
    assert second_result.get("is_error") is True
    assert third_use["id"] == third_result["tool_use_id"]
    assert "is_error" not in third_result


@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
async def test_malformed_sse_payload_never_leaks_sliced_key(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, protocol: str
) -> None:
    secret = "sk-0123456789abcdef"
    endpoint_id = f"api:{protocol}"
    base_url = "https://openrouter.ai/api/v1" if protocol == "openai" else "https://api.anthropic.com"
    harness.register_endpoint(endpoint_id, name="Proxy", protocol=protocol, base_url=base_url, api_key=secret)
    session = await harness.session(endpoint_id)

    bad_payload = '{"p":"' + ("x" * 180) + '","k":"' + secret
    raw = f"data: {bad_payload}\n\n".encode("utf-8")
    _install_mock_httpx(
        monkeypatch,
        lambda req: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=raw),
    )
    await harness.runner.handle_user_message(session.id, "Hello")
    assert await harness.done(session) == "error"

    fresh = await harness.runner.db.get_session(session.id)
    assert fresh is not None and fresh.last_run is not None
    detail = fresh.last_run.detail or ""
    assert "sk-0123" not in detail
    assert secret not in detail
    assert "Invalid JSON in the response stream." in detail
    assert "sk-0123" not in json.dumps(harness.listener.events)


def test_stream_filter_scrubs_partial_tool_drafts_split_names_and_ansi_deltas() -> None:
    secret = "sk-0123456789abcdefghijk"
    scrubber = SecretScrubber(secret)

    # Case A: partial prefix and partial suffix inside tool_draft arguments.
    for fragment in (secret[:16], secret[-16:]):
        flt = _SecretStreamFilter(scrubber)
        emitted: list[StreamEvent] = []
        emitted.extend(
            flt.feed(
                StreamEvent(
                    kind="tool_draft",
                    tool_name="write_file",
                    text=f'{{"path":"note.txt","content":"{fragment}"}}',
                )
            )
        )
        emitted.extend(flt.feed(StreamEvent(kind="done", finish_reason="tool_calls")))
        draft_texts = [ev.text for ev in emitted if ev.kind == "tool_draft"]
        assert all(fragment[:12] not in t and fragment[-12:] not in t for t in draft_texts)
        assert "(hidden: API key)" in draft_texts[-1]

    # Case B: split secret in cumulative tool_name.
    flt_name = _SecretStreamFilter(scrubber)
    name_events: list[StreamEvent] = []
    name_events.extend(flt_name.feed(StreamEvent(kind="tool_draft", tool_name="sk-012345", text="")))
    name_events.extend(flt_name.feed(StreamEvent(kind="tool_draft", tool_name=secret, text="")))
    name_events.extend(flt_name.feed(StreamEvent(kind="done", finish_reason="tool_calls")))
    assert all("sk-012345" not in ev.tool_name for ev in name_events if ev.kind == "tool_draft")
    assert any(ev.kind == "tool_draft" and ev.tool_name == "(hidden: API key)" for ev in name_events)

    # ANSI-split secrets across chunk boundaries in content, reasoning, and tool_draft.
    flt_ansi = _SecretStreamFilter(scrubber)
    ansi_events: list[StreamEvent] = []
    ansi_events.extend(flt_ansi.feed(StreamEvent(kind="reasoning_delta", text="Thought: sk-0123\x1b[")))
    ansi_events.extend(flt_ansi.feed(StreamEvent(kind="reasoning_delta", text="31m456789abcdefghijk\x1b[0m\nLine 2")))
    ansi_events.extend(flt_ansi.feed(StreamEvent(kind="content_delta", text="Key: sk-0123\x1b[31m")))
    ansi_events.extend(flt_ansi.feed(StreamEvent(kind="content_delta", text="456789abcdefghijk\x1b[0m\nNext")))
    ansi_events.extend(flt_ansi.feed(StreamEvent(kind="done", finish_reason="stop")))
    reasoning = "".join(ev.text for ev in ansi_events if ev.kind == "reasoning_delta")
    content = "".join(ev.text for ev in ansi_events if ev.kind == "content_delta")
    assert reasoning == "Thought: (hidden: API key)\nLine 2"
    assert content == "Key: (hidden: API key)\nNext"
    assert "sk-0123" not in reasoning and "456789" not in reasoning
    assert "sk-0123" not in content and "456789" not in content


async def test_run_tool_loop_sanitizes_exception_before_truncation(harness: _Harness) -> None:
    secret = "sk-0123456789abcdef"
    scrubber = SecretScrubber(secret)
    harness.register_endpoint(api_key=secret)
    session = await harness.session()
    run_id = "run-exc-300"
    await harness.runner.db.begin_run(session.id, utc_now())

    async def failing_prepare(
        fresh_session: SessionSummary, history: list[ChatMessage], nudge: bool
    ) -> PreparedTurn:
        raise RuntimeError(("x" * 291) + secret)

    await harness.runner.run_tool_loop(
        session.id,
        run_id,
        prepare_step=failing_prepare,
        parse_fallback_calls=False,
        sanitize_error=scrubber.scrub,
    )
    fresh = await harness.runner.db.get_session(session.id)
    assert fresh is not None and fresh.last_run is not None
    detail = fresh.last_run.detail or ""
    assert "sk-01234" not in detail
    assert secret not in detail
    assert "(hidden…" in detail
    assert "sk-01234" not in json.dumps(harness.listener.events)


async def test_non_streaming_200_json_responses_and_unrecognized_json(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-0123456789abcdef"
    harness.register_endpoint(api_key=secret)
    session_openai = await harness.session()
    _install_mock_httpx(
        monkeypatch,
        lambda req: httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "reasoning_content": "Checked.",
                            "content": f"Done with {secret}.",
                        },
                        "finish_reason": "stop",
                    }
                ],
            },
        ),
    )
    await harness.runner.handle_user_message(session_openai.id, "Say done")
    assert await harness.done(session_openai) == "completed"
    openai_msgs = await harness.runner.db.list_messages(session_openai.id)
    assert openai_msgs[-1].reasoning_content == "Checked."
    assert openai_msgs[-1].content == "Done with (hidden: API key)."
    assert secret not in json.dumps(harness.listener.events)

    harness.register_endpoint(
        "api:anthropic",
        name="Anthropic Proxy",
        protocol="anthropic",
        base_url="https://api.anthropic.com",
        default_model="claude-sonnet-4-5",
        api_key=secret,
    )
    session_ant = await harness.session("api:anthropic")
    _install_mock_httpx(
        monkeypatch,
        lambda req: httpx.Response(
            200,
            json={
                "type": "message",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Anthropic ok."}],
            },
        ),
    )
    await harness.runner.handle_user_message(session_ant.id, "Say ok")
    assert await harness.done(session_ant) == "completed"
    ant_msgs = await harness.runner.db.list_messages(session_ant.id)
    assert ant_msgs[-1].content == "Anthropic ok."

    session_unknown = await harness.session()
    _install_mock_httpx(
        monkeypatch,
        lambda req: httpx.Response(200, json={"ok": True, "echo": secret}),
    )
    await harness.runner.handle_user_message(session_unknown.id, "Weird response")
    assert await harness.done(session_unknown) == "error"
    fresh = await harness.runner.db.get_session(session_unknown.id)
    assert fresh is not None and fresh.last_run is not None
    assert fresh.last_run.detail == words.endpoint_not_stream("OpenRouter")
    assert secret not in fresh.last_run.detail


def test_secret_scrubber_handles_unicode_percent_and_json_escapes() -> None:
    secret = "sk-café-secret-99"
    scrubber = SecretScrubber(secret)
    assert "(hidden: API key)" in scrubber.scrub(secret)
    encoded = quote(secret, safe="")
    assert "(hidden: API key)" in scrubber.scrub(encoded)
    assert "(hidden: API key)" in scrubber.scrub("sk-caf%c3%a9-secret-99")
    escaped = json.dumps(secret, ensure_ascii=True)[1:-1]
    assert "(hidden: API key)" in scrubber.scrub(escaped)
    double_escaped = json.dumps(json.dumps(secret, ensure_ascii=True)[1:-1], ensure_ascii=True)[1:-1]
    assert "(hidden: API key)" in scrubber.scrub(double_escaped)
    assert scrubber.scrub("Line 1\nLine 2\nsk-café-secret-99") == "Line 1\nLine 2\n(hidden: API key)"
    assert json.loads(scrubber.scrub_json(json.dumps({"k": secret}))) == {"k": "(hidden: API key)"}

    mixed_scrubber = SecretScrubber("SK-Café-Secret-99")
    assert mixed_scrubber.scrub("SK-Caf%c3%a9-Secret-99") == "(hidden: API key)"

    slash_secret = "sk-abc/def/ghi123"
    slash_scrubber = SecretScrubber(slash_secret)
    assert slash_scrubber.scrub(r"sk-abc\/def\/ghi123") == "(hidden: API key)"
    assert slash_scrubber.scrub(r"sk-abc\\/def\\/ghi123") == "(hidden: API key)"
    flt = _SecretStreamFilter(slash_scrubber)
    emitted = [
        *flt.feed(StreamEvent(kind="tool_draft", tool_name="write_file", text=r'{"k":"sk-abc\/def\/ghi123"}')),
        *flt.feed(StreamEvent(kind="done", finish_reason="tool_calls")),
    ]
    assert all(r"sk-abc\/def" not in ev.text for ev in emitted if ev.kind == "tool_draft")
    assert "(hidden: API key)" in emitted[-2].text


async def test_missing_key_invalid_url_missing_model_and_custom_keychain_ref(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Missing API key.
    harness.register_endpoint("api:nokey", name="NoKey", api_key=None)
    session_nokey = await harness.session("api:nokey")
    await harness.runner.handle_user_message(session_nokey.id, "Hello")
    assert await harness.done(session_nokey) == "error"
    fresh = await harness.runner.db.get_session(session_nokey.id)
    assert fresh is not None and fresh.last_run is not None
    assert fresh.last_run.detail == words.endpoint_key_missing("NoKey")

    # Invalid base_url never echoes raw URL.
    bad_url = "https://user:sk-bad-url-secret@example.com/v1"
    endpoint_bad = RemoteEndpoint(
        id="api:bad",
        name="Bad",
        protocol="openai",
        base_url=bad_url,
        default_model="gpt-5",
        keychain_ref="api:bad",
    )
    session = await harness.session()
    with pytest.raises(AgentProblem) as exc_info:
        async for _ in stream_endpoint_turn(
            endpoint_bad,
            "sk-key-123456",
            session,
            [],
            scrubber=SecretScrubber("sk-key-123456"),
        ):
            pass
    assert "sk-bad-url-secret" not in str(exc_info.value)
    assert "example.com" not in str(exc_info.value)

    # Unset default model fails cleanly.
    harness.register_endpoint("api:nomodel", default_model="default")
    session_nomodel = await harness.session("api:nomodel")
    await harness.runner.handle_user_message(session_nomodel.id, "Hello")
    assert await harness.done(session_nomodel) == "error"
    fresh_nm = await harness.runner.db.get_session(session_nomodel.id)
    assert fresh_nm is not None and fresh_nm.last_run is not None
    assert fresh_nm.last_run.detail == words.ENDPOINT_NO_MODEL

    # Separate keychain_ref overrides endpoint id.
    custom_secret = "sk-custom-ref-secret-42"
    harness.register_endpoint(
        "api:custom",
        name="CustomRef",
        api_key=custom_secret,
        keychain_ref="endpoint-uuid-123",
    )
    resolved = resolve_endpoint(harness.runner, "api:custom")
    assert resolved is not None and resolved.keychain_ref == "endpoint-uuid-123"
    session_custom = await harness.session("api:custom")
    requests, _ = _install_mock_httpx(
        monkeypatch,
        lambda req: _openai_sse(
            {"choices": [{"delta": {"content": "Ok."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ),
    )
    await harness.runner.handle_user_message(session_custom.id, "Hi")
    assert await harness.done(session_custom) == "completed"
    assert requests[0].headers["authorization"] == f"Bearer {custom_secret}"


async def test_interrupt_steer_cancels_stream_and_continues_with_full_history(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness.register_endpoint()
    session = await harness.session()
    started = asyncio.Event()
    gate = asyncio.Event()
    step = 0
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal step
        step += 1
        seen_bodies.append(json.loads(request.content))
        if step == 1:
            first = b'data: {"choices":[{"delta":{"content":"Partial"}}]}\n\n'
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_SlowStream(first, started, gate),
            )
        return _openai_sse(
            {"choices": [{"delta": {"content": "Switched."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )

    _install_mock_httpx(monkeypatch, handler)
    await harness.runner.handle_user_message(session.id, "First prompt")
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        await harness.runner.handle_steer(session.id, "Actually do second prompt", mode="interrupt")
    finally:
        gate.set()
    assert await harness.done(session) == "completed"

    assert len(seen_bodies) == 2
    assert any("First prompt" in str(m.get("content", "")) for m in seen_bodies[1]["messages"])
    assert any(
        "Actually do second prompt" in str(m.get("content", ""))
        for m in seen_bodies[1]["messages"]
    )


def test_empty_reply_nudge_included_for_openai_and_anthropic() -> None:
    session = SessionSummary(
        id="s1",
        title="Test",
        workspace_path="/tmp/ws",
        agent_id="api:openrouter",
        model_id="gpt-5",
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    history = [
        ChatMessage(
            id="u1",
            session_id="s1",
            role="user",
            content="Do it.",
            created_at=utc_now(),
        )
    ]
    openai_msgs = build_openai_messages(session, history, nudge=True)
    assert openai_msgs[-1] == {"role": "user", "content": EMPTY_REPLY_NUDGE}

    anthropic_body = build_anthropic_body(session, history, "claude-sonnet-4-5", nudge=True)
    assert anthropic_body["messages"][-1]["role"] == "user"
    assert any(b.get("text") == EMPTY_REPLY_NUDGE for b in anthropic_body["messages"][-1]["content"])


async def test_local_agent_keeps_atem_fallback_via_shared_loop(harness: _Harness) -> None:
    harness.runner.lmstudio = _DummyLM(
        [
            [
                StreamEvent(
                    kind="content_delta",
                    text=(
                        '<atem:function_calls><atem:invoke name="list_dir">'
                        '<atem:parameter name="path">.</atem:parameter>'
                        "</atem:invoke></atem:function_calls>"
                    ),
                ),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
            [
                StreamEvent(kind="content_delta", text="Listed."),
                StreamEvent(kind="done", finish_reason="stop"),
            ],
        ]
    )
    session = await harness.session(agent_id="local", model_id="local-model")
    await harness.runner.handle_user_message(session.id, "List files")
    assert await harness.done(session) == "completed"
    messages = await harness.runner.db.list_messages(session.id)
    assert messages[1].tool_calls[0].name == "list_dir"
    assert messages[1].tool_calls[0].status == "completed"
    assert messages[2].content == "Listed."


async def test_scrubs_keychain_key_in_tool_outputs_diffs_approvals_and_errors(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-workspace-key-0123456789"
    harness.register_endpoint(api_key=secret)
    (harness.folder / "config.txt").write_text(f"line1\ntoken={secret}\nline3\n", encoding="utf-8")
    sub = harness.folder / "sub"
    sub.mkdir()
    (sub / "AGENTS.md").write_text(f"Sub rule with {secret}.", encoding="utf-8")
    (sub / "app.py").write_text("x = 1\n", encoding="utf-8")

    real_preview = agent_mod.build_tool_preview
    real_exec = agent_mod.execute_tool_detailed

    def fake_preview(workspace: str, name: str, args: dict[str, Any], **kwargs: Any) -> Any:
        if name == "edit_file" and args.get("path") == "bad_preview.txt":
            raise ValueError(f"preview failed for {secret}")
        preview = real_preview(workspace, name, args, **kwargs)
        if name == "run_command":
            return dataclasses.replace(
                preview,
                summary=f"Run with {secret}",
                command=f"echo {secret}",
            )
        return preview

    async def fake_exec(
        workspace: str, name: str, args: dict[str, Any], **kwargs: Any
    ) -> ToolExecutionResult:
        if name == "run_command":
            delta_cb = kwargs.get("on_output_delta")
            if delta_cb is not None:
                await delta_cb(f"out={secret[:10]}")
                await delta_cb(f"{secret[10:]}\n")
            return ToolExecutionResult(output=f"out={secret}\n", is_error=False)
        if name == "read_file" and args.get("path") == "fail.txt":
            raise RuntimeError(f"boom {secret}")
        return await real_exec(workspace, name, args, **kwargs)

    monkeypatch.setattr(agent_mod, "build_tool_preview", fake_preview)
    monkeypatch.setattr(agent_mod, "execute_tool_detailed", fake_exec)

    calls = [
        ("call_read", "read_file", '{"path":"config.txt"}'),
        (
            "call_edit",
            "edit_file",
            '{"path":"config.txt","old_text":"line1","new_text":"line1_updated"}',
        ),
        ("call_cmd", "run_command", '{"command":"echo hi"}'),
        ("call_sub", "read_file", '{"path":"sub/app.py"}'),
        ("call_fail", "read_file", '{"path":"fail.txt"}'),
        (
            "call_bad_prev",
            "edit_file",
            '{"path":"bad_preview.txt","old_text":"a","new_text":"b"}',
        ),
    ]
    step = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal step
        if step < len(calls):
            tc_id, name, args = calls[step]
            step += 1
            return _openai_sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": tc_id,
                                        "function": {"name": name, "arguments": args},
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            )
        return _openai_sse(
            {"choices": [{"delta": {"content": "Done."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )

    _install_mock_httpx(monkeypatch, handler)
    session = await harness.session()
    await harness.runner.handle_user_message(session.id, "Inspect workspace")

    approval_ids: list[str] = []
    for expected_count in (1, 2):
        found = await harness.until(
            lambda: (
                evs
                if len(evs := [e for e in harness.listener.events if e["type"] == "approval_required"])
                >= expected_count
                else None
            ),
            f"approval {expected_count}",
        )
        aid = found[expected_count - 1]["approval"]["id"]
        approval_ids.append(aid)
        assert (await harness.runner.resolve_approval(aid, "approve")).ok

    assert await harness.done(session) == "completed"

    serialized_events = json.dumps(harness.listener.events)
    assert secret not in serialized_events
    assert secret[:12] not in serialized_events

    messages = await harness.runner.db.list_messages(session.id)
    serialized_messages = json.dumps([m.model_dump() for m in messages])
    assert secret not in serialized_messages
    assert secret[:12] not in serialized_messages

    by_id = {tc.id: tc for msg in messages for tc in msg.tool_calls}
    assert "(hidden: API key)" in (by_id["call_read"].output or "")
    assert "(hidden: API key)" in (by_id["call_edit"].diff_preview or "")
    assert by_id["call_cmd"].output == "out=(hidden: API key)\n"
    assert "Sub rule with (hidden: API key)." in (by_id["call_sub"].output or "")
    assert by_id["call_fail"].output == "Error: boom (hidden: API key)"
    assert by_id["call_bad_prev"].output == "Error: preview failed for (hidden: API key)"

    deltas = "".join(
        e["delta"]
        for e in harness.listener.events
        if e["type"] == "tool_output_delta" and e["tool_call_id"] == "call_cmd"
    )
    assert deltas == "out=(hidden: API key)\n"

    edit_approval = await harness.runner.db.get_approval(approval_ids[0])
    cmd_approval = await harness.runner.db.get_approval(approval_ids[1])
    assert edit_approval is not None and "(hidden: API key)" in (edit_approval["diff_preview"] or "")
    assert cmd_approval is not None
    assert cmd_approval["summary"] == "Run with (hidden: API key)"
    assert cmd_approval["command"] == "echo (hidden: API key)"


async def test_remote_api_sends_agreed_state_and_project_instructions(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-agreed-secret-0123456789"
    (harness.folder / "AGENTS.md").write_text("Always keep responses concise.", encoding="utf-8")
    sub = harness.folder / "sub"
    sub.mkdir()
    (sub / "AGENTS.md").write_text("Follow sub folder rules.", encoding="utf-8")
    (sub / "a.txt").write_text("aaa\n", encoding="utf-8")
    (sub / "b.txt").write_text("bbb\n", encoding="utf-8")
    (harness.folder / "big.txt").write_text(("z" * 100 + "\n") * 60, encoding="utf-8")

    agreed = Agreed(
        goal=f"Ship {secret}",
        decisions=["Keep API"],
        boundaries=["No drops"],
        checks=["pytest"],
    )

    class _FakeLander:
        async def made_ready(self, session: SessionSummary) -> SessionSummary:
            return session

    from hypergravity_server.work_keeper import Live

    class _FakeKeeper:
        lander = _FakeLander()

        def live(self, session_id: str) -> Live:
            return Live()

        def record_of(self, session_id: str) -> Any:
            return SimpleNamespace(project=str(harness.folder), agreed=agreed, can_go_back=False)

        def project_of(self, session: SessionSummary) -> str:
            return str(harness.folder)

        def take_by_hand(self, session_id: str) -> list[str]:
            return []

        async def before_message(self, session: SessionSummary, *, begins_run: bool) -> None:
            return None

        async def noted(self, session_id: str, is_noted: bool) -> None:
            return None

        async def _wait_record_taint_tasks(self, session_id: str) -> None:
            return None

        def tainted_by(self, session_id: str) -> list[str]:
            return []

        def is_rule_session(self, session_id: str) -> bool:
            return False

        async def is_rule_session_async(self, session_id: str) -> bool:
            return False

    harness.runner.keeper = _FakeKeeper()  # type: ignore[assignment]

    for protocol, endpoint_id, base_url in (
        ("openai", "api:openrouter", "https://openrouter.ai/api/v1"),
        ("anthropic", "api:anthropic", "https://api.anthropic.com"),
    ):
        harness.register_endpoint(endpoint_id, protocol=protocol, base_url=base_url, api_key=secret)
        session = await harness.session(endpoint_id, context_length=1024)
        step = 0
        seq = [
            ("tc1", "read_file", '{"path":"sub/a.txt"}'),
            ("tc2", "read_file", '{"path":"big.txt"}'),
            ("tc3", "read_file", '{"path":"sub/b.txt"}'),
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal step
            if step < len(seq):
                tc_id, name, args = seq[step]
                step += 1
                if protocol == "openai":
                    return _openai_sse(
                        {
                            "choices": [
                                {
                                    "delta": {
                                        "tool_calls": [
                                            {
                                                "index": 0,
                                                "id": tc_id,
                                                "function": {"name": name, "arguments": args},
                                            }
                                        ]
                                    }
                                }
                            ]
                        },
                        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                    )
                return _anthropic_sse(
                    (
                        "content_block_start",
                        {
                            "index": 0,
                            "content_block": {
                                "type": "tool_use",
                                "id": tc_id,
                                "name": name,
                                "input": json.loads(args),
                            },
                        },
                    ),
                    ("message_delta", {"delta": {"stop_reason": "tool_use"}}),
                    ("message_stop", {}),
                )
            if protocol == "openai":
                return _openai_sse(
                    {"choices": [{"delta": {"content": "Ok."}}]},
                    {"choices": [{"delta": {}, "finish_reason": "stop"}]},
                )
            return _anthropic_sse(
                ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": "Ok."}}),
                ("message_delta", {"delta": {"stop_reason": "end_turn"}}),
                ("message_stop", {}),
            )

        requests, _ = _install_mock_httpx(monkeypatch, handler)
        await harness.runner.handle_user_message(session.id, "Check sub files")
        assert await harness.done(session) == "completed"

        body = json.loads(requests[0].content)
        system_prompt = body["messages"][0]["content"] if protocol == "openai" else body["system"]
        assert "<project_instructions>" in system_prompt
        assert "Always keep responses concise." in system_prompt
        assert "<agreed>" in system_prompt
        assert "Ship (hidden: API key)" in system_prompt
        assert "Keep API" in system_prompt
        assert "No drops" in system_prompt
        assert "pytest" in system_prompt
        assert secret not in system_prompt

        messages = await harness.runner.db.list_messages(session.id)
        by_id = {tc.id: tc for msg in messages for tc in msg.tool_calls}
        assert "Follow sub folder rules." in (by_id["tc1"].output or "")
        assert "Follow sub folder rules." not in (by_id["tc3"].output or "")


async def test_run_remote_api_loads_keychain_off_event_loop(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness.register_endpoint(api_key="sk-threaded-key-123456")
    session = await harness.session()
    endpoint = resolve_endpoint(harness.runner, "api:openrouter")
    assert endpoint is not None
    await harness.runner.db.begin_run(session.id, utc_now())

    loop_thread = threading.get_ident()
    seen_threads: list[int] = []

    class _ThreadRecordingKeychain:
        def get(self, ref: str) -> str:
            seen_threads.append(threading.get_ident())
            return "sk-threaded-key-123456"

    _install_mock_httpx(
        monkeypatch,
        lambda req: _openai_sse(
            {"choices": [{"delta": {"content": "Hi."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ),
    )
    await run_remote_api(
        harness.runner,
        session,
        "run-thread-check",
        endpoint,
        keychain=_ThreadRecordingKeychain(),  # type: ignore[arg-type]
    )
    assert len(seen_threads) == 1
    assert seen_threads[0] != loop_thread


async def test_anthropic_disables_trust_env_against_netrc_and_proxy(
    harness: _Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    netrc_file = tmp_path / "netrc"
    netrc_file.write_text(
        "machine api.anthropic.com login alice password netrc-secret-pass\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("NETRC", str(netrc_file))
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")

    secret = "sk-ant-no-netrc-123456"
    harness.register_endpoint(
        "api:anthropic",
        name="Anthropic Proxy",
        protocol="anthropic",
        base_url="https://api.anthropic.com",
        default_model="claude-sonnet-4-5",
        api_key=secret,
    )
    session = await harness.session("api:anthropic")
    requests, client_kwargs = _install_mock_httpx(
        monkeypatch,
        lambda req: _anthropic_sse(
            ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": "Ok."}}),
            ("message_delta", {"delta": {"stop_reason": "end_turn"}}),
            ("message_stop", {}),
        ),
    )
    await harness.runner.handle_user_message(session.id, "Ping")
    assert await harness.done(session) == "completed"
    assert client_kwargs[0]["trust_env"] is False
    assert client_kwargs[0]["follow_redirects"] is False
    assert "authorization" not in requests[0].headers
    assert requests[0].headers["x-api-key"] == secret


async def test_anthropic_reader_uses_top_level_error_message(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = AnthropicAnswerReader(source="Anthropic Proxy")
    for line in (
        "event: error",
        'data: {"type": "error", "message": "Rate limit exceeded"}',
    ):
        reader.line(line)
    with pytest.raises(RuntimeError, match="Rate limit exceeded") as exc_info:
        reader.line("")
    assert "None" not in str(exc_info.value)

    harness.register_endpoint(
        "api:anthropic",
        name="Anthropic Proxy",
        protocol="anthropic",
        base_url="https://api.anthropic.com",
        default_model="claude-sonnet-4-5",
        api_key="sk-ant-err-123456",
    )
    session = await harness.session("api:anthropic")
    _install_mock_httpx(
        monkeypatch,
        lambda req: _anthropic_sse(("error", {"type": "error", "detail": "Overloaded"})),
    )
    await harness.runner.handle_user_message(session.id, "Ping")
    assert await harness.done(session) == "error"
    fresh = await harness.runner.db.get_session(session.id)
    assert fresh is not None and fresh.last_run is not None
    assert "Overloaded" in (fresh.last_run.detail or "")
    assert "None" not in (fresh.last_run.detail or "")


async def test_draft_words_and_stream_step_use_endpoint_name(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert draft_words("write_file", "", 10.0) == "Writing a file, LM Studio sends it when done"
    assert (
        draft_words("write_file", "", 10.0, who="OpenRouter")
        == "Writing a file, OpenRouter sends it when done"
    )
    assert (
        draft_words("write_file", "", 10.0, who="The model")
        == "Writing a file, the model sends it when done"
    )

    harness.register_endpoint(name="OpenRouter")
    session = await harness.session()
    assistant_msg = ChatMessage(
        id="m-draft",
        session_id=session.id,
        role="assistant",
        content="",
        created_at=utc_now(),
    )
    monkeypatch.setattr(agent_mod, "DRAFT_SILENT_AFTER", 0.0)
    monkeypatch.setattr(agent_mod, "DRAFT_CHECK_EVERY", 0.01)

    async def slow_draft() -> AsyncIterator[StreamEvent]:
        yield StreamEvent(kind="tool_draft", tool_name="write_file", text="")
        await asyncio.sleep(0.05)
        yield StreamEvent(kind="done", finish_reason="stop")

    await harness.runner._stream_llm_step(
        session=session,
        assistant_msg=assistant_msg,
        events_of=slow_draft,
    )
    details = [e["detail"] for e in harness.listener.events if e["type"] == "status"]
    assert "Writing a file, OpenRouter sends it when done" in details
    assert all("LM Studio" not in d for d in details)


@pytest.mark.parametrize("agent_id", ["local", "api:openrouter"])
async def test_import_summary_reaches_model_without_changing_saved_message(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, agent_id: str
) -> None:
    seen = []
    if agent_id == "local":
        class RecordingLM(_DummyLM):
            async def stream_chat_completion(self, **kwargs):
                seen.extend(kwargs["messages"])
                yield StreamEvent(kind="content_delta", text="OK")
                yield StreamEvent(kind="done", finish_reason="stop")

        harness.runner.lmstudio = RecordingLM()
    else:
        harness.register_endpoint()

        def handler(request):
            seen.extend(json.loads(request.content)["messages"])
            return _openai_sse({"choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}]})

        _install_mock_httpx(monkeypatch, handler)

    session = await harness.session(
        agent_id=agent_id, model_id="local-model" if agent_id == "local" else "default",
        imported_from="pi:example", imported_summary="Review the blue invoices. rotated-value-1234",
        imported_source_path=f"{ROOT}archive/earlier.jsonl",
    )
    (harness.folder / ".env").write_text("SERVICE_KEY=rotated-value-1234\n")
    await harness.runner.handle_user_message(session.id, "Continue here")
    assert await harness.done(session) == "completed"
    prompt = json.dumps([item for item in seen if item["role"] == "user"])
    assert prompt.count("blue invoices") == 1
    assert f"file:///{ROOT.lstrip('/')}archive/earlier.jsonl" in prompt and "rotated-value-1234" not in prompt
    assert (await harness.runner.db.list_messages(session.id))[0].content == "Continue here"


async def test_clean_handover_drops_import_and_old_messages(harness: _Harness) -> None:
    from hypergravity_server.models import Asked

    session = await harness.session(imported_from="pi:previous", imported_summary="Original topic")
    await harness.runner.nets.begin(session.id, session.workspace_path)
    for i, text in enumerate(["Previous question", "Start again"]):
        await harness.runner.db.add_message(ChatMessage(
            id=f"user-{i}", session_id=session.id, role="user", content=text, created_at=utc_now(),
            asked=Asked(do="hand_over", clean=True) if i else None,
        ))
    history = await harness.runner._model_history(session.id, None)
    assert [msg.content for msg in history] == ["Start again"]


@pytest.mark.parametrize("protocol", ["anthropic", "openai"])
async def test_side_answer_does_not_offer_tools(harness: _Harness, monkeypatch: pytest.MonkeyPatch, protocol: str) -> None:
    harness.register_endpoint(protocol=protocol)
    session = await harness.session()
    endpoint = remote_api.resolve_endpoint(harness.runner, session.agent_id)
    assert endpoint

    def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert not {"tools", "tool_choice"} & body.keys()
        assert body["messages"][-1]["content"] == "which color?"
        data = ({"content": [{"type": "text", "text": "blue"}], "stop_reason": "end_turn"}
                if protocol == "anthropic" else {"choices": [{"message": {"content": "blue"}, "finish_reason": "stop"}]})
        return httpx.Response(200, json=data)

    requests, _ = _install_mock_httpx(monkeypatch, reply)
    assert await remote_api.side_answer(endpoint, session, "Answer only", "which color?") == "blue"
    assert len(requests) == 1
    assert not await harness.runner.db.list_messages(session.id)
