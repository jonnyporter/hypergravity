"""LM Studio as the tests see it: over its server, as the app has used it so far."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from typing import Any

import httpx

import mac
from answer import Answer

URL = "http://127.0.0.1:1234"
OURS = "hypergravity-bench"


class SomebodyWorks(RuntimeError):
    """The person uses LM Studio now, so the tests wait for another time."""


class LMStudio:
    """Loads the model under a name of its own and only ever unloads that one."""

    name = "LM Studio"

    def __init__(self, key: str, family: str, context: int, options: list[str]) -> None:
        self.key, self.family, self.context, self.options = key, family, context, options

    def about(self) -> dict[str, Any]:
        return mac.lmstudio_versions() | {"context": self.context, "options": self.options}

    def pids(self) -> list[int]:
        return mac.lmstudio_pids()

    def _models(self) -> list[dict[str, Any]]:
        return json.loads(mac.said(mac.LMS, "ps", "--json") or "[]")

    def keeps(self) -> dict[str, float]:
        """It does not say what its conversations take."""
        return {}

    def give_way(self) -> None:
        """Another model there, or ours at work when we did not ask for anything, is the person's."""
        for model in self._models():
            if model.get("identifier") != OURS or model.get("status") not in ("idle", "loading", None):
                raise SomebodyWorks("LM Studio is in use")

    async def start(self) -> float:
        self.give_way()
        began = time.monotonic()
        await self.wake()
        return time.monotonic() - began

    async def wake(self) -> None:
        command = [mac.LMS, "load", self.key, "--context-length", str(self.context), "--identifier", OURS, *self.options, "-y"]
        loading, began = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True), time.monotonic()
        while loading.poll() is None:
            await asyncio.sleep(0.05)
            # Once the command did not come back, though the model was there. Then the list counts.
            if time.monotonic() - began > 60 and any(m.get("identifier") == OURS and m.get("status") == "idle" for m in self._models()):
                loading.kill()
                loading.wait()
                return
        if loading.returncode:
            raise RuntimeError(f"LM Studio could not load it: {loading.communicate()[0][-300:]}")

    async def pause(self) -> None:
        if any(model.get("identifier") == OURS for model in self._models()):
            subprocess.run([mac.LMS, "unload", OURS], capture_output=True, check=False)

    stop = pause

    async def ask(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, longest: int, name: str) -> Answer:
        body: dict[str, Any] = {
            "model": OURS, "messages": messages, "temperature": 0, "max_tokens": longest,
            "stream": True, "stream_options": {"include_usage": True},
        }
        if tools:
            body |= {"tools": tools, "tool_choice": "auto"}
        answer, calls = Answer(), {}
        began = time.monotonic()
        async with (
            httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=None)) as client,
            client.stream("POST", f"{URL}/v1/chat/completions", json=body) as response,
        ):
            if response.status_code != 200:
                raise RuntimeError(f"LM Studio refused: {(await response.aread())[:300]!r}")
            async for line in response.aiter_lines():
                if not line.startswith("data: {"):
                    continue
                piece = json.loads(line[6:])
                if piece.get("error"):
                    raise RuntimeError(f"LM Studio: {piece['error']}")
                if used := piece.get("usage"):
                    answer.prompt, answer.written = used["prompt_tokens"], used["completion_tokens"]
                    answer.kept = (used.get("prompt_tokens_details") or {}).get("cached_tokens")
                delta = (piece.get("choices") or [{}])[0].get("delta") or {}
                thinking = delta.get("reasoning_content") or delta.get("reasoning") or ""
                if (thinking or delta.get("content") or delta.get("tool_calls")) and not answer.first:
                    answer.first = time.monotonic() - began
                answer.thinking += thinking
                answer.text += delta.get("content") or ""
                for part in delta.get("tool_calls") or []:
                    call = calls.setdefault(part.get("index", 0), {"id": "", "name": "", "arguments": ""})
                    call["id"] = part.get("id") or call["id"]
                    call["name"] += (part.get("function") or {}).get("name") or ""
                    call["arguments"] += (part.get("function") or {}).get("arguments") or ""
        answer.seconds = time.monotonic() - began
        answer.first = answer.first or answer.seconds
        answer.calls = list(calls.values())
        return answer
