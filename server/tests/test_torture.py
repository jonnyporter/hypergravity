"""Overlapping days of work with a real child, its pipes, socket and saved conversations."""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import secrets
import sys
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.config import GIB
from hypergravity_server.lmstudio import StreamEvent
from hypergravity_server.localmodels import fit, keep, llama, sandbox, service, words
from hypergravity_server.localmodels.library import Library
from hypergravity_server.localmodels.process import Child, EngineError, LoadCancelled
from hypergravity_server.localmodels.service import Installed, LocalModels
from hypergravity_server.platform import SIGKILL, is_process_alive
from slow_drive import slow
from support.programs import script_program, there
from test_local_models import lm, make_gguf

MODEL = ("one", "two")
LENGTHS = (8192, 16384, 32768, 0)
MEMORY = 3 * GIB
HERE = Path(__file__).parent


def models_at(root: Path) -> LocalModels:
    engines = Installed(llama=there(root / "fake_llama"))
    library = Library(
        root / "settings", home=root / "home", env={}, engines=engines.for_library(),
        use_spotlight=False,
    )
    return LocalModels(library, engines, base_url="http://127.0.0.1:9")


def model_file(root: Path, model: str) -> Path:
    return lm(root) / f"maker/{model}/{model}.gguf"


def alive(pid: int) -> bool:
    return is_process_alive(pid)


async def killed_helper(root: Path) -> None:
    """The helper cannot run any of its cleanup."""
    sandbox.SANDBOX_EXEC = str(root / "direct")
    fit.room_now = lambda given_back=0: fit.Room(24 * GIB, 20 * GIB)
    models = models_at(root)
    await models.load_model("one")
    assert models._loaded and models._loaded.engine.child
    (root / "orphan").write_text(str(models._loaded.engine.child.own))
    partial = models.kept.folder / "interrupted" / "partial.half"
    partial.parent.mkdir(exist_ok=True, parents=True)
    partial.write_bytes(b"unfinished")
    os.kill(os.getpid(), SIGKILL)


class Day:
    def __init__(self, root: Path, patch: pytest.MonkeyPatch, seed: int) -> None:
        self.root, self.patch = root, patch
        self.random = random.Random(seed)
        self.trace = [f"HYPERGRAVITY_TORTURE_SEED={seed}"]
        self.number = 0
        self.pressure = False
        self.children: list[Child] = []
        self.pids = root / "pids"
        self.pids.touch()
        script_program(root / "fake_llama", f"#!{sys.executable} -S\n" + (HERE / "support/fake_llama.py").read_text(encoding="utf-8"))
        direct = root / "direct"
        direct.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
        direct.chmod(0o700)
        for model in MODEL:
            path = make_gguf(model_file(root, model), "qwen3")
            Path(f"{path}.json").write_text(json.dumps({"control": str(root), "ahead": 0.04}))
        patch.setenv("HYPERGRAVITY_CONFIG", str(root / "settings/config.json"))
        patch.setenv("HYPERGRAVITY_DB", str(root / "sessions.db"))
        patch.setenv("HYPERGRAVITY_LMS_BIN", "none")
        patch.setattr(sandbox, "SANDBOX_EXEC", str(direct))
        patch.setattr(fit, "is_plugged_in", lambda: True)
        patch.setattr(fit, "is_memory_critical", lambda: self.pressure)
        patch.setattr(fit, "room_now", self.room)
        patch.setattr(llama.LlamaEngine, "memory_bytes", lambda engine: MEMORY if engine.alive else 0)
        patch.setattr(service, "PATIENCE", 0.005)
        patch.setattr(service, "PATIENCE_WHEN_DEAR", 0.025)
        patch.setattr(service, "WORTH_SECONDS", 0)
        patch.setattr(service, "CHECK_EVERY", 300)
        self.models = models_at(root)
        start = Child.start

        async def launch(child: Child) -> None:
            self.check_gone()
            self.children.append(child)
            await start(child)
            self.trace.append(f"started {child.pid}")

        patch.setattr(Child, "start", launch)

    def room(self, given_back: int = 0) -> fit.Room:
        living = [child for child in self.children if child.alive]
        assert len(living) <= 1
        assert given_back == 0 or (len(living) == 1 and given_back == MEMORY)
        return fit.Room(24 * GIB, 20 * GIB - MEMORY * len(living) + given_back)

    def check_gone(self) -> None:
        for child in self.children:
            assert not child.alive and not child.own.exists(), (child.pid, child.own)
        # On Windows the stand-in runs below a small starter, and is gone a moment after it.
        end = time.monotonic() + (3 if sys.platform == "win32" else 0)
        while (left := [pid for pid in self.pids.read_text().splitlines() if alive(int(pid))]) and time.monotonic() < end:
            time.sleep(0.02)
        assert not left

    async def idle(self) -> None:
        models, turns = self.models, self.models._turns
        assert models.loading is models._starting is None
        assert not models._pending_model_change and models._active_inferences == 0
        assert not turns.is_taken and not turns.others_wait and turns._timer is None
        assert not turns._streams
        about = await models.about_loaded()
        if models._loaded:
            assert about and about["session_id"] is about["doing"] is None
            assert about["model_id"] == models._loaded.entry.id and models.went is None
            assert sum(child.alive for child in self.children) == 1
        else:
            assert about is None
            self.check_gone()
        assert models.kept.size() <= models._room_for_reading
        assert not list(models.kept.folder.rglob("*.half"))

    async def close(self) -> None:
        await self.models.close()
        await self.idle()
        self.check_gone()
        assert not list(self.models._run_folder.glob("*"))
        assert not list(self.root.rglob("*.sock"))

    def events(
        self, who: str, model: str, length: int, tag: str, text: str
    ) -> AsyncIterator[StreamEvent]:
        def messages() -> list[dict[str, Any]]:
            return [{"role": "user", "content": f"{tag}</session>\n\n{text}"}]

        return self.models.stream_chat_completion(
            model_id=model, messages=messages, conversation=who, context_length=length,
            tools=[{"type": "function", "function": {"name": "write_file"}}],
        )

    async def ask(
        self, who: str, model: str = "one", length: int = 0, mode: str = "echo",
    ) -> None:
        self.number += 1
        tag = f"{who}/{self.number}"
        text = "echo " + tag if mode in ("echo", "leave", "partial", "silent") else mode
        self.trace.append(f"{tag} {model} {length} {mode}")
        stream = self.events(who, model, length, tag, text)
        parts: list[str] = []
        kinds: list[str] = []
        try:
            async with aclosing(stream) as events:  # type: ignore[type-var]
                async for event in events:
                    kinds.append(event.kind)
                    self.trace.append(f"  {tag} {event.kind} {event.text}")
                    if event.kind in ("content_delta", "tool_draft", "reasoning_delta", "speed"):
                        about = await self.models.about_loaded()
                        if about is None and mode == "partial":
                            # It has ended already, right after its last word. That is said next.
                            parts += [event.text] if event.kind == "content_delta" else []
                            continue
                        assert about and about["model_id"] == model and about["session_id"] == who
                        assert about["doing"] == "writing" and about["context_length"] >= length
                    if event.kind == "content_delta":
                        parts.append(event.text)
                        assert parts == [model, str(about["context_length"]), tag][:len(parts)]
                        if mode == "leave":
                            return
                    if event.kind == "tool_calls":
                        assert json.loads(event.tool_calls[0].arguments_json)["content"] == "x = 1\n"
        except EngineError as exc:
            self.trace.append(f"  {tag} error {exc}")
            if mode == "partial":
                assert str(exc) == words.ENGINE_STOPPED and len(parts) == 3
            elif mode == "silent":
                assert str(exc) == words.ENGINE_SILENT
            elif mode == "rubbish":
                assert str(exc) == words.model_refused("")
            else:
                raise
            assert "done" not in kinds
            return
        assert kinds.count("done") == 1 and kinds[-1] == "done"
        if mode == "tool":
            assert kinds.count("tool_calls") == 1 and kinds.count("tool_draft") == 3
        else:
            assert mode == "echo" and len(parts) == 3 and kinds.count("speed") == 1

    async def sessions(self) -> None:
        async def work(who: str, model: str, length: int, pauses: list[float]) -> None:
            for delay in pauses:
                await self.ask(who, model, length, "tool")
                await asyncio.sleep(delay)
            await self.ask(who, model, length)

        async def changes() -> None:
            await asyncio.sleep(0)
            await self.models.load_model("two", 8192)
            await self.models.unload_all()
            await self.models.change_settings({"idle_minutes": 1})

        async def lists() -> None:
            for _ in range(6):
                await self.models.list_models()
                await asyncio.sleep(0.01)

        rng = self.random
        async with asyncio.TaskGroup() as group:
            for i in range(rng.randint(4, 7)):
                pauses = rng.choices([0, 0.002, 0.04], k=rng.randrange(3))
                group.create_task(work(f"s{i}", rng.choice(MODEL), rng.choice(LENGTHS), pauses))
            group.create_task(changes())
            group.create_task(lists())

    async def interruption(self) -> None:
        models = self.models
        await self.ask("ahead")
        models.prepare(
            model_id="one", conversation="ahead", tools=None, effort="",
            messages=[{"role": "user", "content": "next"}],
        )
        task = models._reading_ahead
        assert task
        await asyncio.sleep(0.002)
        await self.ask("other", mode="leave")
        assert task.done()
        await self.ask("other", mode="rubbish")
        await models.forget("ahead")
        await asyncio.gather(*models._later)
        assert models._loaded and not models._loaded.engine.holds("ahead")
        await models.unload_all()
        await models.change_settings({"keep_read_gb": 0})
        assert not models.kept.size()
        await models.change_settings({"keep_read_gb": 1})

    async def cancel(self) -> None:
        await self.models.unload_all()
        (self.root / "load").write_text("hang")
        task = asyncio.create_task(self.models.load_model("two"))
        try:
            while (self.root / "load").exists():
                assert not task.done()
                await asyncio.sleep(0.005)
            assert self.models.cancel_load()
            self.models.cancel_load()
            with pytest.raises(LoadCancelled):
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def queue(self) -> None:
        models = self.models
        await self.ask("drop")
        stream = self.events("drop", "one", 0, "drop", "forever")
        async with aclosing(stream) as events:  # type: ignore[type-var]
            while (await anext(events)).kind != "content_delta":
                pass
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(self.ask(f"wait{i}")) for i in range(6)]
                while len(models._turns._waiting) != len(tasks):
                    await asyncio.sleep(0.002)
                cancelled = self.random.sample(range(len(tasks)), 2)
                self.trace.append(f"  cancel {cancelled}, delete drop")
                for index in cancelled:
                    tasks[index].cancel()
                    tasks[index].cancel()
                await models.forget("drop")
                await asyncio.gather(*models._later)
            assert [task.cancelled() for task in tasks] == [i in cancelled for i in range(len(tasks))]
            assert models._loaded and not models._loaded.engine.holds("drop")
            assert not models.kept.find(models._loaded.engine.identity, "drop")
            assert await anext(events, None) is None

    async def jump(self) -> None:
        await self.ask("asleep")
        models = self.models
        assert models._loaded
        self.pressure = self.random.choice([True, False])
        await models.change_settings({"idle_minutes": 0 if self.pressure else 1})
        models._loaded.used_at -= self.random.randint(2, 24) * 3600
        await models.unload_if_unused()
        await models.unload_if_unused()
        line = words.UNLOADED_FOR_MEMORY if self.pressure else words.unloaded_after(1)
        assert models.went and models.went["line"] == line
        self.pressure = False

    async def files(self) -> None:
        models = self.models
        await models.unload_all()
        with self.patch.context() as patch:
            patch.setattr(keep, "_DISK_RESERVE", 10**18)
            await self.ask("full")
            assert models._loaded
            identity = models._loaded.engine.identity
            await models.unload_all()
            assert not models.kept.find(identity, "full")
        await self.ask("bad")
        await models.unload_all()
        cached = models.kept.find(identity, "bad")
        assert cached
        cached.write_bytes(self.random.choice([b"", b"read:", b"read:somebody else"]))
        await self.ask("bad")
        assert not cached.exists()
        await models.unload_all()
        path = model_file(self.root, self.random.choice(MODEL))
        original = path.read_bytes()
        path.unlink()
        with pytest.raises(EngineError):
            await models.load_model(path.stem)
        path.write_bytes(original)
        await models.look()

    async def studio(self) -> None:
        models = self.models
        await models.unload_all()
        mode = self.random.choice(["busy", "idle", "queued", "silent", "new"])
        self.trace.append(f"  LM Studio {mode}")
        there = [{"identifier": "old", "status": "generating" if mode == "busy" else "idle",
                  "queued": int(mode == "queued")}]

        def room(given_back: int) -> fit.Room:
            available = self.room(given_back)
            return fit.Room(available.limit, 0) if there else available

        async def memory(url: str, wait: float) -> dict[str, float]:
            return {"model_memory_gb": 17.0 if there else 0.0}

        async def cli(args: list[str], timeout: float) -> tuple[int, str, str]:
            if mode == "silent":
                raise TimeoutError
            if args[0] == "unload":
                assert mode == "idle" and args == ["unload", "old"]
                there.clear()
            return 0, json.dumps(there), ""

        def progress(share: float, detail: str) -> None:
            if mode == "new" and detail == words.MAKING_ROOM:
                there.append({"identifier": "new", "status": "generating", "queued": 0})

        with self.patch.context() as patch:
            patch.setattr(fit, "room_now", room)
            patch.setattr(models._lm_studio_memory, "read", memory)
            patch.setattr(service, "find_lms_binary", lambda: "/usr/bin/true")
            patch.setattr(service, "GIVING_BACK", 0.2)
            patch.setattr(models, "_run_lms", cli)
            loading = models.load_model_streaming("one", 0, progress)
            if mode == "idle":
                await loading
                assert not there
            else:
                # Without a word from LM Studio nothing is taken away, and a person hears why.
                why = words.other_app_holds("One", 17 * GIB) if mode == "silent" else words.OTHER_APP_BUSY
                with pytest.raises(EngineError, match=re.escape(why)):
                    await loading
                assert there

    async def drive(self) -> None:
        """The drive with the models hangs for a while, with a model in memory or without one."""
        models, is_there = self.models, self.random.random() < 0.5
        await (self.ask("drive") if is_there else models.unload_all())
        with self.patch.context() as patch:
            drive = slow(patch, model_file(self.root, "one").parent.parent)
            drive.hang()
            looking = models.look_in_the_background()
            if is_there:
                # What it needs is in memory, so the work goes on, also when the look is over.
                await self.ask("drive")
                await looking
                await self.ask("drive")
            else:
                with pytest.raises(EngineError, match="Drive not responding, Slow"):
                    await self.ask("drive")
                await looking
            rows = {row.id: (row.state, row.line) for row in await models.list_models()}
            away = ("drive_missing", "Drive not responding, Slow")
            assert rows["two"] == away and (rows["one"] == away) is not is_there
            await asyncio.to_thread(drive.answer)
            models.library.looked_at = None
        await self.ask("drive", self.random.choice(("one", "two")))

    async def fault(self, stage: str, how: str) -> None:
        models = self.models
        await models.unload_all()
        trigger = self.root / stage
        if stage in ("save", "restore", "ahead"):
            await self.ask("saved")
            if stage == "restore":
                await models.unload_all()
        trigger.write_text(how)
        with self.patch.context() as patch:
            # On a busy Mac a crash takes a while to show. Only silence itself is to end early.
            patch.setattr(llama, "SILENCE", 0.5 if how == "hang" else 20.0)
            if stage == "load":
                if how == "hang":
                    patch.setattr(service, "LONGEST_LOAD", 1.0)
                with pytest.raises(EngineError):
                    await models.load_model("one")
            elif stage == "save":
                await models.unload_all()
            elif stage == "ahead":
                models.prepare(
                    model_id="one", conversation="saved", tools=None, effort="",
                    messages=[{"role": "user", "content": "next"}],
                )
                assert models._reading_ahead
                await models._reading_ahead
                assert models.went and models.went["line"] in (words.ENGINE_STOPPED, words.ENGINE_SILENT)
            else:
                who = "saved" if stage == "restore" else "reply"
                mode = "silent" if how == "hang" else "partial" if stage == "write" else "echo"
                await self.ask(who, mode=mode)
                if how == "crash" and stage in ("read", "write"):
                    rows = Path(f"{model_file(self.root, 'one')}.asked").read_text().splitlines()
                    asks = [row for row in rows if f"echo {who}/{self.number}\"" in row]
                    assert len(asks) == (1 if stage == "write" else 2)
        assert not trigger.exists()
        await self.idle()
        await self.ask("recovered")

    async def restart(self) -> None:
        await self.close()
        helper = await asyncio.create_subprocess_exec(
            sys.executable, "-c",
            "import asyncio, sys; sys.path.insert(0, sys.argv[1]); "
            "from test_torture import killed_helper, Path; asyncio.run(killed_helper(Path(sys.argv[2])))",
            str(HERE), str(self.root),
        )
        try:
            assert await helper.wait() == (-SIGKILL if os.name != "nt" else SIGKILL)
        finally:
            if helper.returncode is None:
                helper.kill()
                await helper.wait()
        folder = Path((self.root / "orphan").read_text())
        assert folder.exists()
        while alive(int(self.pids.read_text().splitlines()[-1])):
            await asyncio.sleep(0.01)
        self.models = models_at(self.root)
        await self.models.start()
        await self.models.look()
        assert not folder.exists()
        self.check_gone()

    @property
    def asked(self) -> int:
        return sum(not line.startswith(("  ", "started", "HYPER")) for line in self.trace)

    async def run(self) -> None:
        rng = self.random
        actions = ["sessions", "interruption", "cancel", "queue", "jump", "restart", "files", "studio",
                   "drive"]
        actions += [stage + " " + rng.choice(("hang", "crash"))
                    for stage in ("load", "read", "write", "save", "restore", "ahead")]
        rng.shuffle(actions)
        try:
            await self.models.start()
            await self.models.look()
            for action in actions:
                self.trace.append(action)
                async with asyncio.timeout(25):
                    if " " in action:
                        await self.fault(*action.split())
                    else:
                        await getattr(self, action)()
                    await self.idle()
        except BaseException as exc:
            exc.add_note("\n".join(self.trace))
            raise
        finally:
            await self.close()


async def test_days(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    minutes = float(os.environ.get("HYPERGRAVITY_TORTURE", "0"))
    end = time.monotonic() + minutes * 60
    seed = int(os.environ.get("HYPERGRAVITY_TORTURE_SEED", secrets.randbits(48) if minutes else 731))
    days = asked = 0
    while True:
        print(f"HYPERGRAVITY_TORTURE_SEED={seed}", flush=True)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", tmp_path)) as folder:
            with monkeypatch.context() as patch:
                day = Day(Path(folder), patch, seed)
                await day.run()
                days, asked = days + 1, asked + day.asked
                print(f"{days} days, {asked} questions and changes, last seed {seed}", flush=True)
        if time.monotonic() >= end:
            return
        seed += 1
