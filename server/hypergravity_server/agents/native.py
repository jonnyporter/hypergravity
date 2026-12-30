"""Text turns in Pi RPC and Muse MSP. Each turn receives the helper's recap."""
from __future__ import annotations

import asyncio
import time
from typing import Any
from uuid import UUID, uuid4

from .. import update_paths
from ..files.rules import for_agent
from ..models import SessionSummary
from ..starting import as_agent_runs_it
from ..words import UPDATE_PRIVATE
from . import inventory
from .process import AgentProblem, AgentProcess
from .turn import AgentTurn, Ending


def _command_id() -> str:
    # MSP uses UUIDv7. Python before 3.14 has no uuid7().
    low = uuid4().int & ((1 << 76) - 1)
    return str(UUID(int=(time.time_ns() // 1_000_000 << 80) | (7 << 76) | low))


class Native:
    ref = None

    def __init__(
        self, program: str, env: dict[str, str], turn: AgentTurn, *, muse: bool, profiles: bool = True,
    ) -> None:
        self.program, self.env, self.turn, self.muse = program, env, turn, muse
        self.profiles = profiles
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
        session = await self.turn.session_now()
        actions = self.muse and session.agent_mode == "auto" and (
            session.bypass or session.sandbox_policy != "read_only"
        )
        self.child = await inventory.start(self.program, self.env, self.turn.folder, self.muse, actions=actions)
        try:
            await self.turn.status("thinking", "Thinking")
            text = for_agent(session) + "\n\n" + text
            if self.muse:
                await self._muse(text, session, actions)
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
        if isinstance(self.turn, AgentTurn) and self.turn.timeline:
            self.turn.timeline.mark("prompt")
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

    async def _muse(self, text: str, session: SessionSummary, actions: bool) -> None:
        assert self.child
        sid = _command_id()
        auto = self.profiles and actions and not session.bypass

        async def request(method: str, **params: Any) -> None:
            assert self.child
            params.update(sessionId=sid, commandId=_command_id())
            await self.child.send({"jsonrpc": "2.0", "id": method, "method": method, "params": params})

        async with asyncio.timeout(30):
            await inventory.initialize(self.child)
            model = session.model_id
            choice = {"modelId": model} if model and model != "default" else {}
            if self.profiles and not session.bypass:
                choice["permissionProfile"] = ":auto-review" if auto else ":ask-me"
            await request("session/start", workspaceRoot=self.turn.folder, providerId="meta", **choice,
                          approvalMode="allowAll" if session.bypass else "promptUnmatched")
            while True:
                reply = await self._read()
                if reply.get("id") == "session/start":
                    if auto and reply.get("error") and "profile" in str(reply["error"]).casefold():
                        auto = False
                        sid = _command_id()
                        choice["permissionProfile"] = ":ask-me"
                        await request("session/start", workspaceRoot=self.turn.folder, providerId="meta", **choice,
                                      approvalMode="promptUnmatched")
                        continue
                    if reply.get("result", {}).get("session", {}).get("sessionId") != sid:
                        raise AgentProblem("Muse Code could not open this session.")  # words: draft
                    break
        if isinstance(self.turn, AgentTurn) and self.turn.timeline:
            self.turn.timeline.mark("prompt")
        await request("turn/start", input=[dict(type="text", text=text)], displayText=text)
        answered = False
        while True:
            event = await self._read()
            method, data = event.get("method"), event.get("params", {})
            if event.get("error") or (method and method.startswith("userInput/")):
                raise AgentProblem("Muse Code could not finish the request.")  # words: draft
            if method == "approval/requested":
                if not actions or data.get("sessionId") != sid:
                    raise AgentProblem("Muse Code asked for access outside this session.")  # words: draft
                choice_id = await self._decide(data, auto)
                await request("approval/decide", approvalId=data["approvalId"],
                              requirementId=data["currentRequirementId"], choiceId=choice_id)
            if method == "item/completed":
                item = data["item"]
                if item.get("kind") == "agentMessage" and item.get("text"):
                    await self.turn.say(item["text"])
                    answered = True
            if method == "turn/completed":
                if data.get("terminal") != "completed" or not answered:
                    raise AgentProblem("Muse Code did not answer.")  # words: draft
                return

    async def _decide(self, data: dict[str, Any], native: bool) -> str:
        subject = data["subject"]
        step = str(uuid4())
        command = str(subject.get("command") or "") or None
        if command:
            name, args = "run_command", {"command": command}
        elif subject.get("kind") == "fileAccess":
            name = "write_file" if subject.get("access") == "write" else "read_file"
            args = {"path": str(subject.get("path") or "")}
        else:
            name, args = "other_tool", {"tool": str(data.get("toolName") or subject["kind"]), "subject": subject}
        await self.turn.step(step, name, args)
        if update_paths.mentions(str(data.get("rawArgs") or ""), self.turn.folder):
            await self.turn.refuse_step(step, UPDATE_PRIVATE)
            allowed = False
        else:
            allowed = await self.turn.may(
                step, command=command and as_agent_runs_it(command), why=str(data.get("reviewerReason") or ""),
                review="person" if native else "helper",
            )
        decision = "approved" if allowed else "denied"
        for choice in data["availableChoices"]:
            if choice["decision"] == decision and choice["scope"] == "once":
                if allowed:
                    await self.turn.end_step(step, output="Approved.")
                return str(choice["choiceId"])
        raise AgentProblem("Muse Code did not offer a one-time decision.")  # words: draft
