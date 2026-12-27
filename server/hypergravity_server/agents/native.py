"""Text turns in Pi RPC and Muse MSP. Each turn receives the helper's recap."""
from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

from ..files.rules import FOR_AGENTS
from . import inventory
from .process import AgentProblem, AgentProcess
from .turn import AgentTurn, Ending


class Native:
    ref = None

    def __init__(self, program: str, env: dict[str, str], turn: AgentTurn, *, muse: bool) -> None:
        self.program, self.env, self.turn, self.muse = program, env, turn, muse
        self.child: AgentProcess | None = None

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        if child := self.child:
            await child.stop()
            self.child = None

    async def prompt(self, text: str, images: list[str]) -> Ending:
        if images:
            raise AgentProblem("This agent accepts text only.")  # words: draft
        self.child = await inventory.start(self.program, self.env, self.turn.folder, self.muse)
        try:
            await self.turn.status("thinking", "Thinking")
            text = FOR_AGENTS + "\n\n" + text
            if self.muse:
                await self._muse(text)
            else:
                await self._pi(text)
            return Ending()
        finally:
            await self.close()

    async def _read(self) -> dict[str, Any]:
        assert self.child
        event = await self.child.read()
        if not event:
            raise AgentProblem("The agent stopped before answering.")  # words: draft
        return event

    async def _pi(self, text: str) -> None:
        assert self.child
        model = self.turn.session.model_id
        if model and model != "default":
            provider, _, name = model.partition("/")
            async with asyncio.timeout(15):
                await inventory.pi_request(self.child, "set_model", provider=provider, modelId=name)
        await self.child.send(dict(type="prompt", id=str(uuid4()), message=text))
        answered = False
        while True:
            event = await self._read()
            kind = event.get("type")
            if kind == "response" and event.get("success") is False:
                raise AgentProblem("Pi refused the message. Check your sign-in.")  # words: draft
            if kind == "extension_ui_request":
                await self.child.send(dict(type="extension_ui_response", id=event["id"], cancelled=True))
            if kind == "message_end":
                message = event["message"]
                if message.get("role") == "assistant" and message.get("stopReason") != "error":
                    for block in message.get("content", []):
                        if block.get("type") == "text" and block.get("text"):
                            await self.turn.say(block["text"])
                            answered = True
            if kind == "agent_end" and not event.get("willRetry"):
                if not answered:
                    raise AgentProblem("Pi did not answer. Check your sign-in.")  # words: draft
                return

    async def _muse(self, text: str) -> None:
        assert self.child
        sid = str(uuid4())

        async def request(method: str, **params: Any) -> None:
            assert self.child
            params.update(sessionId=sid, commandId=str(uuid4()))
            await self.child.send({"jsonrpc": "2.0", "id": method, "method": method, "params": params})

        async with asyncio.timeout(30):
            await inventory.initialize(self.child)
            model = self.turn.session.model_id
            choice = {"modelId": model} if model and model != "default" else {}
            await request("session/start", workspaceRoot=self.turn.folder, providerId="meta", **choice,
                          approvalMode="promptUnmatched", permissionProfile=":ask-me")
            while True:
                reply = await self._read()
                if reply.get("id") == "session/start":
                    if reply.get("result", {}).get("session", {}).get("sessionId") != sid:
                        raise AgentProblem("Muse Code could not open this session.")  # words: draft
                    break
        await request("turn/start", input=[dict(type="text", text=text)], displayText=text)
        answered = False
        while True:
            event = await self._read()
            method, data = event.get("method"), event.get("params", {})
            if event.get("error") or (method and method.startswith(("approval/", "userInput/"))):
                raise AgentProblem("Muse Code could not finish in read-only mode.")  # words: draft
            if method == "item/completed":
                item = data["item"]
                if item.get("kind") == "agentMessage" and item.get("text"):
                    await self.turn.say(item["text"])
                    answered = True
            if method == "turn/completed":
                if data.get("terminal") != "completed" or not answered:
                    raise AgentProblem("Muse Code did not answer.")  # words: draft
                return
