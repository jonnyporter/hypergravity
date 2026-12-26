"""A model that follows a script. Every turn can look at what the model was told, as the numbers in a window are not known before."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Callable
from typing import Any

from hypergravity_server.lmstudio import AccumulatedToolCall, LMStudioClient, StreamEvent
from hypergravity_server.models import ModelInfo

MODEL = "coder-30b"
Call = tuple[str, dict[str, Any]]
Turn = str | Call | list[Call]


class Told:
    """Everything that the model has read until now."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = messages
        self.results = [str(message["content"]) for message in messages if message["role"] == "tool"]

    @property
    def last(self) -> str:
        return self.results[-1] if self.results else ""

    def number(self, thing: str) -> str:
        """Its number in the newest lines that have it: `number('button "Send"')` is `e19`."""
        for result in reversed(self.results):
            if found := re.search(rf"\b(e\d+) {re.escape(thing)}", result):
                return found[1]
        raise AssertionError(f"The model was never told of {thing}: {self.last}")


class ScriptedModel(LMStudioClient):
    def __init__(self, *turns: Turn | Callable[[Told], Turn], can_see: bool = False) -> None:
        super().__init__(base_url="http://127.0.0.1:9")
        self.turns = list(turns)
        self.can_see = can_see
        self.requests: list[dict[str, Any]] = []
        self._calls = 0

    @property
    def told(self) -> Told:
        return Told(self.requests[-1]["messages"])

    async def is_online(self) -> bool:
        return True

    async def get_loaded_models(self) -> list[str]:
        return [MODEL]

    async def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(id=MODEL, display_name="Coder", loaded=True, is_vision=self.can_see)]

    async def stream_chat_completion(  # type: ignore[override]
        self, *, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, **_: Any
    ) -> AsyncIterator[StreamEvent]:
        self.requests.append({"messages": messages, "tools": [tool["function"]["name"] for tool in tools or []]})
        turn = self.turns.pop(0) if self.turns else "Done."
        if callable(turn):
            turn = turn(Told(messages))
        if isinstance(turn, str):
            yield StreamEvent(kind="content_delta", text=turn)
            yield StreamEvent(kind="done", finish_reason="stop")
            return
        calls = []
        for name, given in turn if isinstance(turn, list) else [turn]:
            self._calls += 1
            calls.append(AccumulatedToolCall(id=f"call_{self._calls}", name=name, arguments_json=json.dumps(given)))
        yield StreamEvent(kind="tool_calls", tool_calls=calls)
        yield StreamEvent(kind="done", finish_reason="tool_calls")
