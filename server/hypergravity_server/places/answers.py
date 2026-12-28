"""One inference on the host. Tool execution and the session loop stay on the caller."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing, suppress
from dataclasses import asdict
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field

from .. import model_wire as wire
from ..config import is_local_lm_studio_url
from ..lmstudio import AccumulatedToolCall, LMStudioClient, LMStudioError, StreamEvent
from ..localmodels.finish import finish
from ..models import ContextLength
from ..preview.store import _is_valid_image_data_url
from .client import MacChannelError, MacClient

UNAVAILABLE = "This model isn’t available. Check the computer in Places and send again."  # words: draft
LOST = "Lost the connection to the other computer. Your work is here. Send again to continue."  # words: draft
NEEDS_ALL = "Choose Everything on the other computer to use its models."  # words: draft


class Question(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, hide_input_in_errors=True)
    version: int
    model_id: str = Field(min_length=1, max_length=512)
    messages: list[dict[str, Any]] = Field(min_length=1)
    tools: list[dict[str, Any]] = Field(default_factory=list)
    effort: str = Field(default="", max_length=64)
    context_length: ContextLength = 0
    temperature: float = Field(default=0.7, ge=0, le=2)

    def check(self) -> None:
        wire.require(self.version == wire.VERSION, "version")
        for msg in self.messages:
            wire.require(msg.get("role") in ("system", "assistant", "user", "tool"), "role")
            content = msg.get("content")
            if isinstance(content, str) or (content is None and msg.get("tool_calls")):
                continue
            wire.require(isinstance(content, list), "content")
            for part in content:
                wire.require(isinstance(part, dict), "part")
                if part.get("type") == "text":
                    wire.require(isinstance(part.get("text"), str), "text")
                else:
                    image = part.get("image_url")
                    wire.require(part.get("type") == "image_url" and isinstance(image, dict)
                                 and isinstance(image.get("url"), str) and _is_valid_image_data_url(image["url"]), "image_url")
        for tool in self.tools:
            wire.require(tool.get("type") == "function" and isinstance(tool.get("function"), dict), "tools")


def _encode(event: StreamEvent) -> dict[str, Any]:
    kind = event.kind
    data: dict[str, Any] = {"kind": kind}
    if kind in ("content_delta", "reasoning_delta", "tool_draft"):
        data["text"] = event.text
        if kind == "tool_draft":
            data["tool_name"] = event.tool_name
    elif kind == "tool_calls":
        data["tool_calls"] = [asdict(call) for call in event.tool_calls]
    elif kind == "done":
        data["finish_reason"] = event.finish_reason or "stop"
    elif event.figures:
        data["figures"] = event.figures
    return data


async def _answer(ws: WebSocket, lm: LMStudioClient, request: Question) -> None:
    async def loading(progress: float, _: str) -> None:
        await ws.send_json({"kind": "loading", "figures": {"progress": progress}})

    name, length = request.model_id, request.context_length
    await lm.look_for(name)
    ours = lm.is_ours(name)
    if not ours and not is_local_lm_studio_url(lm.base_url):
        await ws.send_json({"kind": "error", "code": "unavailable"})
        return
    model = next((m for m in await lm.list_models() if m.id == name), None)
    if model is None or model.state not in ("ready", "loading", "loaded"):
        await ws.send_json({"kind": "error", "code": "unavailable"})
        return
    if not ours and (not model.loaded or (length and model.context_length != length)):
        await loading(0, "")
        await lm.load_model_streaming(name, context_length=length, progress_cb=loading)

    # Native engines load on their own turn. LM Studio takes the length at load time.
    options: dict[str, Any] = {}
    if ours:
        options.update(conversation=uuid.uuid4().hex, effort=request.effort, context_length=length)
    try:
        answer = lm.stream_chat_completion(
            model_id=name, messages=request.messages, tools=request.tools or None,
            temperature=request.temperature, **options,
        )
        async with aclosing(answer) as events:  # type: ignore[type-var]
            async for event in events:
                await ws.send_json(_encode(event))
                if event.kind == "done":
                    return
        await ws.send_json({"kind": "error", "code": "failed"})
    finally:
        # Do not keep a borrowed prompt as a restorable conversation on this computer.
        if ours:
            await finish(lm.forget(options["conversation"]))


async def lend(ws: WebSocket, lm: LMStudioClient) -> None:
    await ws.accept()
    try:
        try:
            async with asyncio.timeout(30):
                question = Question.model_validate_json(await ws.receive_text())
                question.check()
        except (KeyError, ValueError, TypeError, TimeoutError):
            await ws.send_json({"kind": "error", "code": "invalid_request"})
            return
        # X or loss of the line must interrupt even a load or a silent model.
        gone = asyncio.create_task(ws.receive())
        writing = asyncio.create_task(_answer(ws, lm, question))
        try:
            await asyncio.wait((gone, writing), return_when=asyncio.FIRST_COMPLETED)
            if writing.done() and not gone.done():
                try:
                    await writing
                except Exception:
                    await ws.send_json({"kind": "error", "code": "failed"})
        finally:
            for task in (gone, writing):
                if not task.done():
                    task.cancel()
            await asyncio.gather(gone, writing, return_exceptions=True)
    except (WebSocketDisconnect, ConnectionError):
        pass
    finally:
        with suppress(WebSocketDisconnect, ConnectionError, RuntimeError):
            await ws.close()


def _decode(data: Any) -> StreamEvent:
    kind = wire.check_event(data)
    if kind == "error":
        raise LMStudioError(UNAVAILABLE)
    if kind == "tool_calls":
        return StreamEvent(kind="tool_calls", tool_calls=[
            AccumulatedToolCall(call["id"], call["name"], call["arguments_json"])
            for call in data["tool_calls"]
        ])
    if kind in ("loading", "reading", "speed"):
        figures = {k: v for k, v in data["figures"].items() if k in (
            "progress", "tokens", "total", "kept", "read", "written", "guessed", "read_seconds", "write_seconds"
        )}
        if kind == "reading":
            left = data["figures"].get("seconds_left")
            figures["seconds_left"] = left if type(left) in (float, int) else None
        return StreamEvent(kind=kind, figures=figures)
    if kind == "done":
        return StreamEvent(kind="done", finish_reason=data["finish_reason"])
    return StreamEvent(kind=kind, text=data.get("text", ""), tool_name=data.get("tool_name", ""))


async def borrow(client: MacClient, request: dict[str, Any]) -> AsyncIterator[StreamEvent]:
    """Never retry once a request might have arrived. Leaving the context sends X."""
    try:
        async with await client.open_ws(wire.PATH) as stream:
            await stream.send_text(json.dumps(request, ensure_ascii=False, allow_nan=False))
            pending = None
            while True:
                event = _decode(await stream.receive_json())
                if event.kind == "tool_calls":
                    wire.require(pending is None, "second tool_calls")
                    pending = event
                elif event.kind == "done":
                    # Do not offer incomplete calls for approval on a broken or truncated answer.
                    if pending:
                        wire.require(event.finish_reason != "length", "finish_reason")
                        yield pending
                    yield event
                    return
                else:
                    yield event
    except MacChannelError as exc:
        if exc.code == 4403:
            raise LMStudioError(NEEDS_ALL) from None
        if exc.kind == "too_large":
            raise LMStudioError("The conversation is too long to send. Start a new session.") from None  # words: draft
        raise LMStudioError(LOST) from None
    except (ValueError, RecursionError, OverflowError, OSError):
        raise LMStudioError(LOST) from None
