"""Our own engine as the tests see it, used the way the app uses it: what was read is brought back
from the disk, and a new session looks for its beginning there first."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from hypergravity_server.conversation import beginnings, estimate
from hypergravity_server.localmodels import find, fit
from hypergravity_server.localmodels.mlx import MlxEngine
from hypergravity_server.localmodels.process import Helper
from hypergravity_server.localmodels.service import WORTH_SECONDS_FOR_ALL

import mac
from answer import Answer


class Ours:
    """Options: `packages=<folder>`, `helper=<folder>` and `alone`, which turns guessing off."""

    name = "Hypergravity"

    def __init__(self, model: Path, family: str, context: int, options: list[str]) -> None:
        found = find.describe_folder(model)
        assert found
        given = dict(option.partition("=")[::2] for option in options)
        self.family, self.context, self.options = family, context, given
        self._found = found
        self._packages = Path(given.get("packages") or os.environ.get("HYPERGRAVITY_ENGINES", "") + "/mlx")
        self._helper = Path(given["helper"]) if "helper" in given else None
        self._kept = Path(tempfile.mkdtemp(prefix="hypergravity-bench-"))
        # The conversations that were read since the model was loaded.
        self._read: set[str] = set()
        self.engine: MlxEngine | None = None

    def about(self) -> dict[str, Any]:
        here = Path(__file__).parent
        found = {folder.name.split("-")[0]: folder.name.split("-")[1].removesuffix(".dist") for folder in self._packages.glob("mlx*.dist-info")}
        return {
            "version": mac.said("git", "-C", str(here), "rev-parse", "--short", "HEAD"), "engine": found,
            "context": self.context, "helper": self._helper.name if self._helper else "", "guesses": "alone" not in self.options,
        }

    def pids(self) -> list[int]:
        pid = self.engine.child.pid if self.engine and self.engine.child else None
        return [pid] if pid else []

    def keeps(self) -> dict[str, float]:
        """What the conversations take that it holds, and what they may take."""
        if self.engine is None:
            return {}
        return {"kept_gb": round(sum(self.engine._held.values()) / mac.GB, 2), "room_gb": round(self.engine._room / mac.GB, 2)}

    def give_way(self) -> None:
        """`model.sh` ends us when the person loads a model."""

    async def start(self) -> float:
        began = time.monotonic()
        await self.wake()
        return time.monotonic() - began

    async def wake(self) -> None:
        async def progress(share: float) -> None:
            return

        helper = Helper(str(self._helper), "dflash2", 0) if self._helper else None
        counted = fit.together(self._found, find.describe_folder(self._helper)) if self._helper else self._found
        spare = fit.room_now().free - fit.needed(counted, self.context)
        self.engine = MlxEngine(
            self._packages, self._found, self.context, base=Path(tempfile.gettempdir()) / "hg", spare=spare, helper=helper,
        )
        self.engine.guesses = "alone" not in self.options
        try:
            await self.engine.start(progress)
        except Exception as why:
            raise RuntimeError(f"{why}\n" + "\n".join(self.engine.child.complaints if self.engine.child else [])) from why

    async def pause(self) -> None:
        assert self.engine
        for name in list(self._read):
            await self._keep(name)
        self._read.clear()
        await self.engine.stop()

    async def stop(self) -> None:
        if self.engine:
            await self.engine.stop()
        shutil.rmtree(self._kept, ignore_errors=True)

    async def _keep(self, name: str) -> None:
        assert self.engine
        if self.engine.holds(name) and (file := await self.engine.save(name)):
            os.replace(file, self._kept / name)

    async def _turn_to(self, name: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> None:
        """What the app does before each answer, see `_turn_to` and `_read_beginnings` in `service.py`."""
        engine = self.engine
        assert engine
        self._read.add(name)
        for going in engine.gives_up_for(name, estimate(messages) * 5 // 4):
            await self._keep(going)
            engine.let_go(going)
        if engine.holds(name) or (self._kept / name).exists() and await engine.restore(name, self._kept / name):
            return
        missing = []
        for beginning in reversed(beginnings(messages)):
            shared = "beginning-" + hashlib.sha256(json.dumps([beginning, tools]).encode()).hexdigest()[:16]
            if (self._kept / shared).exists():
                if not await engine.restore(shared, self._kept / shared):
                    raise RuntimeError("what was kept could not be read back")
                engine.let_go(shared)
                break
            missing.append((shared, beginning))
        for shared, beginning in reversed(missing):
            began = time.monotonic()
            async for _ in engine.read_ahead(beginning, tools, shared):
                pass
            if time.monotonic() - began > WORTH_SECONDS_FOR_ALL:
                await self._keep(shared)
            engine.let_go(shared)

    async def ask(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, longest: int, name: str) -> Answer:
        engine = self.engine
        assert engine
        engine.longest_answer = longest
        answer, began = Answer(), time.monotonic()
        await self._turn_to(name, messages, tools)
        try:
            async for event in engine.answer(messages, tools, 0.0, name):
                if event.kind in ("reasoning_delta", "content_delta", "tool_draft") and not answer.first:
                    answer.first = time.monotonic() - began
                if event.kind == "reasoning_delta":
                    answer.thinking += event.text
                elif event.kind == "content_delta":
                    answer.text += event.text
                elif event.kind == "tool_calls":
                    answer.calls = [{"id": c.id, "name": c.name, "arguments": c.arguments_json} for c in event.tool_calls]
                elif event.kind == "speed":
                    seen = event.figures
                    answer.prompt, answer.kept = seen["kept"] + seen["read"], seen["kept"]
                    answer.written, answer.guessed = seen["written"], seen["guessed"]
        except RuntimeError as why:
            # An answer that was cut in the middle of a call. The engine itself is fine.
            if not engine.alive or "Incomplete" not in str(why):
                raise RuntimeError(f"{why}\n" + "\n".join(engine.child.complaints if engine.child else [])) from why
        answer.seconds = time.monotonic() - began
        answer.first = answer.first or answer.seconds
        return answer
