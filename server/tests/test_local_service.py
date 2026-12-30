"""Our own engines behind the calls of LM Studio: loading, answering, waiting, and giving way."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from support.programs import script_program

from hypergravity_server.agent import AgentRunner, ApprovalManager, SessionBroadcaster
from hypergravity_server.config import GIB, ServerConfig
from hypergravity_server.conversation import BEGINNING, as_told
from hypergravity_server.db import Database
from hypergravity_server.drafts import DraftFollower
from hypergravity_server.lmstudio import LMStudioClient, StreamEvent, invoke_progress
from hypergravity_server.localmodels import fit, getting, keep, llama, mlx, sandbox, service, words
from hypergravity_server.localmodels.downloads import NoRoom
from hypergravity_server.localmodels.hub import HubError
from hypergravity_server.localmodels.library import Library
from hypergravity_server.localmodels.process import EngineError, LoadCancelled
from hypergravity_server.localmodels.service import Installed, LocalModels
from hypergravity_server.main import create_app
from hypergravity_server.models import Instructions
from hypergravity_server.platform import is_process_alive
from test_local_models import lm, make_gguf, make_mlx

SUPPORT = Path(__file__).parent / "support"
Make = Callable[..., LocalModels]


@pytest.fixture
async def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Make]:
    """Two small models, and a program that behaves like llama-server."""
    program = script_program(tmp_path / "llama-server", f"#!{sys.executable}\n" + (SUPPORT / "fake_llama.py").read_text(encoding="utf-8"))
    outside = tmp_path / "no-sandbox"
    outside.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    outside.chmod(0o755)
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", str(outside))
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    monkeypatch.setattr(fit, "graphics_limit", lambda: 24 * GIB)
    monkeypatch.setattr(fit, "room_now", lambda given_back=0: fit.Room(24 * GIB, 20 * GIB))
    made: list[LocalModels] = []

    def build(*, base_url: str = "http://127.0.0.1:9", **acts: dict[str, Any]) -> LocalModels:
        for name in ("one", "two"):
            file = make_gguf(lm(tmp_path) / f"maker/{name}/{name}.gguf", "qwen3")
            Path(f"{file}.json").write_text(json.dumps(acts.get(name, {})))
        engines = Installed(llama=program)
        library = Library(
            tmp_path / "settings", home=tmp_path / "home", env={}, use_spotlight=False,
            engines=engines.for_library(),
        )
        made.append(LocalModels(library, engines, base_url=base_url))
        return made[-1]

    yield build
    for models in made:
        await models.close()


async def ask(models: LocalModels, text: str = "hello", model: str = "one", **more: Any) -> list[Any]:
    messages = [{"role": "user", "content": text}]
    return [e async for e in models.stream_chat_completion(model_id=model, messages=messages, **more)]


def asked(tmp_path: Path, model: str = "one") -> list[dict[str, Any]]:
    """What the engine was asked for."""
    lines = (lm(tmp_path) / f"maker/{model}/{model}.gguf.asked").read_text().splitlines()
    return [json.loads(line) for line in lines]


def kinds(events: list[Any]) -> list[str]:
    return list(dict.fromkeys(e.kind for e in events))


# --- A whole session ---------------------------------------------------------------------------


class Listener:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["type"] == kind]


class Desk:
    """One session with its agent."""

    def __init__(self, folder: Path, models: LocalModels) -> None:
        self.folder, self.models, self.heard = folder, models, Listener()

    async def open(self, **more: Any) -> None:
        self.db = Database(self.folder / "sessions.db")
        await self.db.init()
        (self.folder / "work").mkdir(exist_ok=True)
        self.runner = AgentRunner(
            db=self.db, lmstudio=self.models, broadcaster=SessionBroadcaster(),
            approvals=ApprovalManager(),
        )
        session = await self.db.create_session(
            title="Work", workspace_path=str(self.folder / "work"), model_id="one",
            agent_mode="auto", **more,
        )
        self.session = session.id
        self.runner.broadcaster.connect(session.id, self.heard)  # type: ignore[arg-type]

    async def say(self, text: str) -> str:
        """Sends a message and waits for the end. Returns how it ended."""
        await self.runner.handle_user_message(self.session, text)
        async with asyncio.timeout(10):
            while self.runner.is_running(self.session):
                await asyncio.sleep(0.01)
        session = await self.db.get_session(self.session)
        assert session and session.last_run
        return session.last_run.outcome

    def asked(self, tmp_path: Path) -> list[dict[str, Any]]:
        return [a for a in asked(tmp_path) if a["what"] == "chat"]


async def test_a_session_works_with_a_model_of_ours(make: Make, tmp_path: Path) -> None:
    desk = Desk(tmp_path, make())
    await desk.open(reasoning_effort="low")
    assert await desk.say("tool") == "completed"
    assert (tmp_path / "work/a.py").read_text() == "x = 1\n"

    assert desk.heard.of("model_load_progress")[-1]["progress"] == 1.0
    drafts = desk.heard.of("tool_draft")
    assert "".join(d["text"] for d in drafts) == "x = 1\n"
    assert {(d["tool_name"], d["path"], d["field"], d["call"]) for d in drafts} == {
        ("write_file", "a.py", "content", 0)
    }
    # First the beginning, which all sessions share, then only what is new.
    totals = [e["total"] for e in desk.heard.of("model_reading")]
    assert totals[0] > 1000 > totals[-1]
    assert desk.heard.of("model_speed")[-1]["written"] == 20
    details = [s["detail"] for s in desk.heard.of("status")]
    assert details[0] == "Thinking" and details[1].startswith("Loading model into memory, ")

    first, second = desk.asked(tmp_path)
    assert first["id_slot"] == second["id_slot"]
    # The model gets its own thoughts and words back to the letter, or it reads them again.
    said = second["messages"][2]
    assert said["reasoning_content"] == "A file."
    assert said["tool_calls"][0]["function"]["arguments"] == '{"path": "a.py", "content": "x = 1\\n"}'
    assert second["messages"][:2] == first["messages"]
    # The beginning is the same for all sessions. The folder and the mode come later.
    assert first["messages"][0]["content"] == BEGINNING
    assert str(tmp_path / "work") in first["messages"][1]["content"]
    await desk.runner.shutdown()


async def test_a_conversation_that_is_too_long_is_cut_and_goes_on(make: Make, tmp_path: Path) -> None:
    desk = Desk(tmp_path, make(one={"room": 30_000}))
    await desk.open(context_length=32768)

    def lengths() -> list[int]:
        return [len(json.dumps([a["tools"], a["messages"]])) // 4 for a in desk.asked(tmp_path)]

    # A quotation mark is two letters for the model here, so there are more tokens than estimated.
    # It learns that from the first answers.
    for _ in range(5):
        assert await desk.say('"' * 20_000) == "completed"
    assert max(lengths()) <= 30_000 and len(lengths()) == 5
    # After a new start it does not know that any more, and the model refuses once.
    desk.runner._runtimes.clear()
    assert await desk.say('"' * 20_000) == "completed"
    assert [n > 30_000 for n in lengths()] == [False] * 5 + [True, False]
    await desk.runner.shutdown()


@pytest.mark.parametrize("can_be_longer", [True, False])
async def test_a_message_that_is_too_long_says_what_helps(make: Make, can_be_longer: bool) -> None:
    models = make(one={"room": 10})
    await models.look()
    entry = models.library.get("one")
    assert entry
    length = 8192 if can_be_longer else entry.found.context
    with pytest.raises(EngineError) as why:
        await ask(models, context_length=length)
    assert str(why.value) == words.conversation_too_long(length, can_be_longer)


# --- One model, one answer at a time -----------------------------------------------------------


async def test_a_second_session_waits_for_its_turn(make: Make) -> None:
    models = make()
    await models.load_model("one")
    first = models.stream_chat_completion(
        model_id="one", messages=[{"role": "user", "content": "forever"}], conversation="first"
    )
    while (await anext(first)).kind != "content_delta":
        pass
    about = await models.about_loaded()
    assert about and (about["doing"], about["session_id"]) == ("writing", "first")
    assert about["unloads_at"] is None
    assert about["memory_note"] == words.MEMORY_NOTE
    second = asyncio.create_task(ask(models))
    await asyncio.sleep(0.1)
    assert not second.done()
    await first.aclose()  # type: ignore[attr-defined]
    assert kinds(await second) == ["waiting", "reading", "content_delta", "speed", "done"]
    about = await models.about_loaded()
    assert about and about["doing"] is None and 20 < about["context_used"] < 40
    assert (about["read_per_second"], about["write_per_second"]) == (None, 20.0)
    assert about["unloads_at"].endswith("Z")


async def test_another_model_takes_the_place_of_the_first(make: Make) -> None:
    models = make()
    await models.load_model("one")
    assert models._loaded
    pid = models._loaded.engine.child.pid  # type: ignore[union-attr]
    assert await models.get_loaded_models() == ["one"]
    # Nobody has loaded the second one, so asking it does.
    assert kinds(await ask(models, model="two"))[0] == "loading"
    assert await models.get_loaded_models() == ["two"]
    assert pid and not is_process_alive(pid)
    rows = {m.id: m for m in await models.list_models()}
    assert (rows["two"].state, rows["one"].state) == ("loaded", "ready")
    assert rows["two"].context_length == 32768 and rows["two"].engine == "llama"


async def test_a_crash_is_told_and_the_next_message_loads_it_again(make: Make) -> None:
    models = make()
    with pytest.raises(EngineError, match="stopped unexpectedly"):
        await ask(models, "break")
    assert await models.get_loaded_models() == [] and await models.about_loaded() is None
    assert kinds(await ask(models)) == ["loading", "reading", "content_delta", "speed", "done"]


async def test_loading_can_be_cancelled(make: Make) -> None:
    models = make(one={"each_step": 5})
    loading = asyncio.create_task(models.load_model("one"))
    while not models.loading or models._starting is None:
        await asyncio.sleep(0.01)
    assert (await models.about_loaded() or {})["state"] == "loading"
    assert next(m for m in await models.list_models() if m.id == "one").state == "loading"
    assert models.cancel_load()
    with pytest.raises(LoadCancelled, match=words.LOAD_CANCELLED):
        await loading
    assert not models.loading and not models.cancel_load()
    assert not await models.is_model_loaded("one")


async def test_a_model_that_ends_before_the_first_word_is_asked_once_more(make: Make) -> None:
    models = make()
    events = await ask(models, "break once")
    assert [k for k in kinds(events) if k in ("loading", "content_delta")] == ["loading", "content_delta"]
    assert await models.get_loaded_models() == ["one"]


# --- What was read already ---------------------------------------------------------------------


SYSTEM = {"role": "system", "content": "You help with code. " * 400}


async def talk(models: LocalModels, who: str, text: str = "hello", model: str = "one") -> dict[str, Any]:
    """The figures of an answer in a session with the beginning that all have."""
    messages = [SYSTEM, {"role": "user", "content": text}]
    asking = models.stream_chat_completion(model_id=model, messages=messages, conversation=who)
    return next(e.figures for e in [e async for e in asking] if e.kind == "speed")


async def test_all_sessions_share_the_beginning(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    monkeypatch.setattr(service, "WORTH_SECONDS_FOR_ALL", -1.0)
    first = await talk(models, "a")
    assert first["kept"] == 0 and first["read"] > 2000
    # The second one does not take it from the first, which goes on where it was.
    assert (await talk(models, "b"))["kept"] > 2000
    assert (await talk(models, "a", "hello again"))["kept"] > 2000
    assert [a["what"] for a in asked(tmp_path)] == ["ahead", "save", "chat", "restore", "chat", "chat"]
    # It is there also after a pause.
    await models.unload_all()
    assert (await talk(models, "c"))["kept"] > 2000
    assert [a["what"] for a in asked(tmp_path)][-2:] == ["restore", "chat"]


async def test_sessions_of_a_project_share_what_it_asks_for(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    monkeypatch.setattr(service, "WORTH_SECONDS_FOR_ALL", -1.0)
    asks = as_told(Instructions(text="Use tabs. " * 800))
    general = (await talk(models, "elsewhere"))["read"] - 10
    # The words that all sessions share are there already. Only those of the project are read.
    first = await talk(models, "a", f"{asks}\n\n<session>/a</session>\n\nFix it")
    assert first["kept"] > general and first["read"] > 1500
    assert [a["what"] for a in asked(tmp_path)][-4:] == ["restore", "ahead", "save", "chat"]
    # Another copy of it, also after a pause.
    await models.unload_all()
    second = await talk(models, "b", f"{asks}\n\n<session>/b</session>\n\nTest it")
    assert second["kept"] > general + 1500 and second["read"] < 100
    assert [a["what"] for a in asked(tmp_path)][-2:] == ["restore", "chat"]


async def test_all_that_is_read_before_an_answer_is_one_reading(make: Make) -> None:
    asks = as_told(Instructions(text="Use tabs. " * 800))
    messages = [SYSTEM, {"role": "user", "content": f"{asks}\n\n<session>/a</session>\n\n{'x' * 8000}"}]
    asking = make().stream_chat_completion(model_id="one", messages=messages, conversation="a")
    events = [event async for event in asking]
    seen = [event.figures for event in events if event.kind == "reading"]
    speed = next(event.figures for event in events if event.kind == "speed")
    # Twice for what all sessions begin with, for the project, and for the rest.
    assert len(seen) == 7 and seen[0]["progress"] == 0 and seen[-1]["progress"] > 0.75
    for name in ("progress", "tokens"):
        assert [figures[name] for figures in seen] == sorted(figures[name] for figures in seen)
    assert speed["kept"] == 0 and speed["read"] == seen[-1]["total"] > 5500
    assert all(abs(figures["total"] - speed["read"]) < speed["read"] / 10 for figures in seen)
    assert seen[2]["seconds_left"] > seen[-1]["seconds_left"] > 0


async def test_a_conversation_is_there_after_a_pause(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    await talk(models, "short")
    await talk(models, "long", "x" * 12_000)
    await models.unload_all()
    saved = [a["what"] for a in asked(tmp_path)]
    # Only what takes long to read is written down.
    assert saved.count("save") == 1 and models.kept.size() > 12_000
    assert (await talk(models, "long", "x" * 12_000 + "y"))["kept"] > 5000
    # Nothing is new since then, so nothing is written again.
    await models.forget("long")
    await asyncio.gather(*models._later)
    assert models.kept.size() == 0
    await models.change_settings({"keep_read_gb": 0})
    await talk(models, "long", "x" * 12_000)
    await models.unload_all()
    assert models.kept.size() == 0


async def test_picture_status_while_the_first_picture_loads(make: Make, tmp_path: Path) -> None:
    desk = Desk(tmp_path, make())
    await desk.open()
    try:
        session = await desk.db.get_session(desk.session)
        assert session
        read = service.ReadFirst()
        event = dict(kept=3000, done=3000, total=3300, seconds=0.0)
        for seconds in (0.0, 2.1):
            picture = mlx._reading(dict(event, picture=True, seconds=seconds))
            await desk.runner._tell_before_words(session, read.add(picture))
        await desk.runner._tell_before_words(session, read.add(mlx._reading(dict(event, done=3300))))
        assert [e["detail"] for e in desk.heard.of("status")] == [words.READING_PICTURE, "Thinking"]
    finally:
        await desk.runner.shutdown()


async def test_the_status_says_what_happens_before_the_first_word(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "WORTH_SECONDS", 0.0)
    models = make()
    desk = Desk(tmp_path, models)
    await desk.open(reasoning_effort="low")
    await desk.say("Hello")
    for a_moment in (0, 1e9):
        monkeypatch.setattr(service, "A_MOMENT", a_moment)
        await models.unload_all()
        desk.heard.events.clear()
        assert await desk.say("Again") == "completed"
        details = [s["detail"] for s in desk.heard.of("status")]
        loaded = details.index(words.loading_into_memory(1.0))
        # What is over does not stay until the first word.
        coming = [words.REMEMBERING, "Thinking"] if a_moment == 0 else ["Thinking"]
        assert details[loaded + 1:][:len(coming)] == coming
    await desk.runner.shutdown()


async def test_nothing_is_written_when_enough_was_written_today(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    monkeypatch.setattr(service, "WORTH_SECONDS_FOR_ALL", -1.0)
    monkeypatch.setattr(service, "WORTH_SECONDS", 0.0)
    models.kept._written[keep._minute()] = keep._A_DAY - 1
    for who in ("a", "b"):
        await talk(models, who)
    await models.unload_all()
    # Not even by the engine, into its own folder.
    assert "save" not in [step["what"] for step in asked(tmp_path)]


async def test_what_was_written_counts_also_when_it_is_not_kept(tmp_path: Path) -> None:
    kept, file = keep.Kept(tmp_path / "read"), tmp_path / "made.bin"
    file.write_bytes(b"x" * 1000)
    assert not kept.take(file, "model", "a", limit=500) and not file.exists()
    assert sum(keep.Kept(tmp_path / "read")._written.values()) == 1000


async def test_a_conversation_never_gets_what_another_one_has_said(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There is one place for both. The first comes back and is broken off while its file is read."""
    models, copy = make(), llama.copy_file
    monkeypatch.setattr(fit, "conversations", lambda found, spare: 1)
    monkeypatch.setattr(service, "WORTH_SECONDS", 0.0)
    await talk(models, "a")
    assert models._loaded
    who = models._loaded.engine.identity
    await models.unload_all()
    assert models.kept.find(who, "a")
    await talk(models, "a")
    with monkeypatch.context() as full:
        full.setattr(models.kept, "has_room", lambda size, limit: False)
        await talk(models, "b", "a secret")
    loop, begun, go_on = asyncio.get_running_loop(), asyncio.Event(), threading.Event()

    def slowly(source: Path, target: Path) -> None:
        loop.call_soon_threadsafe(begun.set)
        go_on.wait(5)
        copy(source, target)

    monkeypatch.setattr(llama, "copy_file", slowly)
    asking = asyncio.create_task(talk(models, "a"))
    await begun.wait()
    asking.cancel()
    await asyncio.sleep(0)
    go_on.set()
    await asyncio.gather(asking, return_exceptions=True)
    assert not models._loaded.engine.holds("a")
    await models.unload_all()
    file = models.kept.find(who, "a")
    assert file is None or b"a secret" not in file.read_bytes()


async def test_a_file_of_no_use_is_read_again(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    models = make()
    await talk(models, "long", "x" * 12_000)
    assert models._loaded
    identity = models._loaded.engine.identity
    await models.unload_all()
    file = models.kept.find(identity, "long")
    assert file
    file.write_text("damaged")
    assert (await talk(models, "long", "x" * 12_000))["read"] > 2000
    assert not file.exists()


async def test_the_next_message_is_prepared(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    is_plugged_in = [True]
    monkeypatch.setattr(fit, "is_plugged_in", lambda: is_plugged_in[0])
    desk = Desk(tmp_path, make(one={"ahead": 0.3}))
    await desk.open()
    assert await desk.say("hello") == "completed"
    # Read-ahead must start synchronously before idle is observable.
    assert desk.models._reading_ahead is not None
    about = await desk.models.about_loaded()
    assert about and (about["doing"], about["session_id"]) == ("preparing", desk.session)
    await desk.models._reading_ahead
    assert [a["what"] for a in asked(tmp_path)] == ["ahead", "chat", "ahead"]
    prepared = asked(tmp_path)[-1]["messages"]
    assert await desk.say("and now") == "completed"
    # Only its last message was a guess.
    assert desk.asked(tmp_path)[-1]["messages"][:-1] == prepared[:-1]
    # Wait until the read-ahead request reaches the engine before unplugging.
    async with asyncio.timeout(5):
        while len(asked(tmp_path)) < 5:
            await asyncio.sleep(0.01)
    # It stops when there is real work, and it does not use the battery for a guess.
    is_plugged_in[0] = False
    assert await desk.say("one more") == "completed"
    await asyncio.sleep(0.05)
    assert [a["what"] for a in asked(tmp_path)][-3:] == ["chat", "ahead", "chat"]
    about = await desk.models.about_loaded()
    assert about and about["doing"] is None
    await desk.runner.shutdown()


async def test_failed_read_ahead_keeps_completed_last_run(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(tmp_path, make())
    await desk.open()

    def boom(**_: Any) -> None:
        raise RuntimeError("prepare failed")

    monkeypatch.setattr(desk.models, "prepare", boom)
    assert await desk.say("hello") == "completed"
    await desk.runner.closed()
    assert desk.heard.of("error") == []
    idle = desk.heard.of("status")[-1]
    assert idle["state"] == "idle"
    assert idle["last_run"] is not None and idle["last_run"]["outcome"] == "completed"
    await desk.runner.shutdown()


async def test_a_file_that_is_written_anew_is_a_hint(make: Make, tmp_path: Path) -> None:
    desk, hints = Desk(tmp_path, make()), []
    await desk.open()
    (tmp_path / "work/a.py").write_text("x = 0\n")
    await desk.models.load_model("one")
    assert desk.models._loaded
    desk.models._loaded.engine.hint = lambda *told: hints.append(told)  # type: ignore[method-assign]
    assert await desk.say("tool") == "completed"
    assert hints == [(desk.session, "a.py", "x = 0\n")]
    await desk.runner.shutdown()


# --- Memory and lengths ------------------------------------------------------------------------


async def test_a_model_that_nobody_uses_is_unloaded(make: Make) -> None:
    models = make()
    await models.load_model("one")
    assert models._loaded
    models._loaded.used_at -= 14 * 60
    await models.unload_if_unused()
    assert await models.is_model_loaded("one")
    models._loaded.used_at -= 2 * 60
    models._loaded.doing = "writing"
    await models.unload_if_unused()
    assert await models.is_model_loaded("one")
    models._loaded.doing = None
    await models.unload_if_unused()
    assert not await models.is_model_loaded("one")
    # A person sees what became of it, until another one comes.
    assert models.went == {
        "model_id": "one", "display_name": "One", "line": "Unloaded after 15 minutes without use",
    }
    await models.load_model("two")
    assert models.went is None
    await models.load_model("one")
    await models.unload_all()
    assert models.went and models.went["line"] == words.UNLOADED


async def test_other_apps_get_the_memory_before_macos_runs_out(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    await models.load_model("one")
    assert models._loaded
    monkeypatch.setattr(fit, "is_memory_critical", lambda: True)
    await models.unload_if_unused()
    await models.unload_if_unused()
    # It was used a moment ago.
    assert await models.is_model_loaded("one")
    models._loaded.used_at -= 61
    await models.unload_if_unused()
    assert models.went and models.went["line"] == words.UNLOADED_FOR_MEMORY


async def test_an_answer_ends_when_the_model_does_not_stay_in_memory(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    models, share = make(), 0.0

    def look(engine: llama.LlamaEngine) -> None:
        engine.pushed_out = int(engine.found.size * share)

    monkeypatch.setattr(llama.LlamaEngine, "look", look)
    await models.load_model("one")
    answer = asyncio.create_task(ask(models, "forever"))
    while not models._loaded or models._loaded.doing != "writing":
        await asyncio.sleep(0.01)
    # Another app needs memory for a moment, and little of the model is read once more.
    for share in (0.3, 0.3, 0.01, 0.3, 0.3):  # noqa: B007
        await models.look_after_memory()
    await asyncio.sleep(0.05)
    assert not answer.done()
    await models.look_after_memory()
    with pytest.raises(EngineError, match="ran out of memory"):
        await answer
    assert models.went and models.went["line"] == words.OUT_OF_MEMORY
    assert not await models.is_model_loaded("one")
    # Nobody works with it, so nobody is told that an answer ended.
    share = 0.0
    await ask(models)
    share = 0.3
    for _ in range(service.TIMES_PUSHED_OUT + 1):
        await models.look_after_memory()
        await models.unload_if_unused()
    assert await models.is_model_loaded("one") and models._loaded
    models._loaded.used_at -= 61
    await models.unload_if_unused()
    assert models.went and models.went["line"] == words.UNLOADED_FOR_MEMORY


async def test_the_time_that_a_mac_sleeps_counts(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    models = make()
    await models.load_model("one")
    slept, now = 2 * 3600, service._now
    monkeypatch.setattr(service, "_now", lambda: now() + slept)
    await models.unload_if_unused()
    assert not await models.is_model_loaded("one")


async def test_never_means_never(make: Make) -> None:
    models = make()
    await models.change_settings({"idle_minutes": 0})
    await models.load_model("one")
    assert models._loaded
    models._loaded.used_at -= 10**6
    await models.unload_if_unused()
    assert await models.is_model_loaded("one")
    assert (await models.about_loaded() or {})["unloads_at"] is None


async def test_default_length_reaches_the_engine_and_respects_manual_loads(make: Make) -> None:
    models = make()
    await models.change_settings({"default_context_length": 16384})
    assert (await models.list_models())[0].context_auto == 16384
    await ask(models)
    assert models.context_in_use(0) == 16384
    await models.change_settings({"default_context_length": 262144})
    assert models.context_in_use(0) == 16384
    await models.unload_all()
    await ask(models)
    assert models.context_in_use(0) == 32768
    await models.unload_all()
    await ask(models, context_length=8192)
    assert models.context_in_use(0) == 8192
    await models.change_settings({"default_context_length": 0})
    assert (await models.list_models())[0].context_auto == 32768


async def test_the_length_is_what_was_wished_or_what_fits(make: Make) -> None:
    models = make()
    await models.load_model("one", 8192)
    assert models.context_in_use(0) == 8192 and models.context_in_use(4096) == 4096
    # A longer wish loads it anew, a shorter one does not. No model gets more than it was made for.
    assert await models.is_model_loaded("one", 4096)
    assert not await models.is_model_loaded("one", 16384)
    await models.load_model("one", 10**6)
    assert models.context_in_use(0) == 32768 and await models.is_model_loaded("one", 10**6)
    # Too short for work, and nobody chose it for this session.
    await models.load_model("one", 8192)
    assert await models.is_model_loaded("one", 0)
    await models.load_model("two", 4096)
    assert not await models.is_model_loaded("two", 0)


async def test_a_new_session_gets_a_model_that_is_there(make: Make) -> None:
    models = make()
    assert await models.default_model("two") == "two"
    # The one from the settings is not on this Mac.
    larger = models.library.get("one")
    assert larger
    larger.found.size *= 2
    assert await models.default_model("gone") == "one"
    await models.load_model("two", 8192)
    assert await models.default_model("gone") == "two"
    larger.found.uses_tools = False
    await models.unload_all()
    assert await models.default_model("gone") == "two"
    models.library._entries.clear()
    assert await models.default_model("gone") == "gone"


async def test_what_does_not_fit_is_said_before_the_other_model_goes(make: Make) -> None:
    models = make()
    await models.load_model("one", 8192)
    entry = models.library.get("two")
    assert entry
    entry.found.shape = {"per_token": 1_000_000}
    with pytest.raises(EngineError, match="29K doesn’t fit with Two"):
        await models.load_model("two", 30_000)
    entry.found.shape = {"per_token": 5_000_000}
    with pytest.raises(EngineError, match="Your computer gives models at most"):
        await models.load_model("two")
    assert await models.is_model_loaded("one")
    with pytest.raises(EngineError, match="is no longer on your computer"):
        await models.load_model("three")


# --- LM Studio beside us -----------------------------------------------------------------------


async def test_a_model_that_only_lm_studio_can_run_goes_there(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_mlx(lm(tmp_path) / "maker/three")
    index = tmp_path / "home/.lmstudio/.internal/model-index-cache.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({"models": [{
        "defaultIdentifier": "three@4bit", "format": "safetensors",
        "concreteModelDirAbsolutePath": str(lm(tmp_path) / "maker/three"),
    }]}))
    models = make()
    rows = {m.id: m for m in await models.list_models()}
    assert rows["three@4bit"].state == "unsupported" and rows["three@4bit"].engine is None
    monkeypatch.setattr(service, "find_lms_binary", lambda: "/usr/bin/true")
    monkeypatch.setattr(models, "_run_lms", _no_model)
    rows = {m.id: m for m in await models.list_models()}
    assert rows["three@4bit"].engine == "lmstudio" and rows["one"].engine == "llama"
    assert models.is_ours("one") and not models.is_ours("three@4bit")


async def _no_model(args: list[str], timeout: float = 0) -> tuple[int, str, str]:
    return 0, "[]", ""


@pytest.mark.parametrize(("status", "is_busy"), [("idle", False), ("generating", True)])
async def test_a_model_in_lm_studio_gives_way_when_nobody_uses_it(
    make: Make, monkeypatch: pytest.MonkeyPatch, status: str, is_busy: bool
) -> None:
    models, asked = make(), []
    there: list[dict[str, Any]] = [{"identifier": "big", "status": status, "queued": 0}]

    async def lms(args: list[str], timeout: float = 0) -> tuple[int, str, str]:
        asked.append(args[0])
        if args[0] == "unload":
            there.clear()
        return 0, json.dumps(there), ""

    async def held(url: str, wait: float = 0) -> dict[str, float | None]:
        return {"model_memory_gb": 17.0 if there else None}

    def room(given_back: int = 0) -> fit.Room:
        return fit.Room(24 * GIB, GIB // 2 if there else 20 * GIB)

    monkeypatch.setattr(service, "find_lms_binary", lambda: "/usr/bin/true")
    monkeypatch.setattr(models, "_run_lms", lms)
    monkeypatch.setattr(models._lm_studio_memory, "read", held)
    monkeypatch.setattr(fit, "room_now", room)
    told: list[str] = []
    loading = models.load_model_streaming("one", 0, lambda _, detail: told.append(detail))
    if is_busy:
        with pytest.raises(EngineError, match="LM Studio is busy"):
            await loading
        assert "unload" not in asked
    else:
        await loading
        assert told[0] == words.MAKING_ROOM and models.context_in_use(0) == 32768


@pytest.fixture
def theirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """LM Studio knows the model "one" as well. The list has what it was asked to do."""
    index, did = tmp_path / "home/.lmstudio/.internal/model-index-cache.json", list[str]()
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({"models": [{
        "defaultIdentifier": "one", "format": "gguf",
        "selfFiles": [{"absPath": str(lm(tmp_path) / "maker/one/one.gguf")}],
    }]}))

    async def load(self: LMStudioClient, model_id: str, length: int, progress: Any) -> None:
        did.append(f"load {model_id}")
        await invoke_progress(progress, 1.0, "Loaded")

    async def answer(self: LMStudioClient, **_: Any) -> AsyncIterator[StreamEvent]:
        did.append("answer")
        yield StreamEvent(kind="content_delta", text="from LM Studio")
        yield StreamEvent(kind="done", finish_reason="stop")

    async def lms(self: LMStudioClient, args: list[str], timeout: float = 0) -> tuple[int, str, str]:
        did.append(" ".join(args))
        return 0, "[]", ""

    async def is_online(self: LMStudioClient) -> bool:
        return True

    monkeypatch.setattr(service, "find_lms_binary", lambda: "/usr/bin/true")
    monkeypatch.setattr(LMStudioClient, "_load_unlocked", load)
    monkeypatch.setattr(LMStudioClient, "stream_chat_completion", answer)
    monkeypatch.setattr(LMStudioClient, "is_online", is_online)
    monkeypatch.setattr(LMStudioClient, "_run_lms", lms)
    return did


async def test_the_app_that_runs_the_models_changes_while_a_session_waits(
    make: Make, theirs: list[str]
) -> None:
    models = make()
    await models.load_model("one")
    first = models.stream_chat_completion(
        model_id="one", messages=[{"role": "user", "content": "forever"}], conversation="a"
    )
    async with aclosing(first) as events:  # type: ignore[type-var]
        while (await anext(events)).kind != "content_delta":
            pass
        second = asyncio.create_task(ask(models, conversation="b"))
        await asyncio.sleep(0.02)
        changing = asyncio.create_task(models.change_settings({"run_with": "lmstudio"}))
        await asyncio.sleep(0.02)
    await changing
    async with asyncio.timeout(5):
        got = await second
    assert [e.kind for e in got if e.kind != "loading"] == ["waiting", "content_delta", "done"]
    assert models._loaded is None and theirs.count("answer") == 1


async def test_what_lm_studio_has_loaded_for_us_goes_when_we_take_over(
    make: Make, theirs: list[str]
) -> None:
    models = make()
    await models.look()
    await models.change_settings({"run_with": "lmstudio"})
    # Until now it was not asked to do anything, and what it has loaded is not ours.
    assert "unload --all" not in theirs
    await models.load_model("one")
    await models.change_settings({"run_with": "own"})
    assert theirs[-1] == "unload --all" and models.library.settings["run_with"] == "own"


async def test_nothing_is_loaded_in_lm_studio_when_the_helper_ends(
    make: Make, theirs: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    models, asked, go_on = make(), asyncio.Event(), asyncio.Event()
    await models.look()
    await models.change_settings({"run_with": "lmstudio"})

    async def slowly(self: LMStudioClient) -> bool:
        asked.set()
        await go_on.wait()
        return True

    monkeypatch.setattr(LMStudioClient, "is_online", slowly)
    loading = asyncio.create_task(models.load_model("one"))
    await asked.wait()
    closing = asyncio.create_task(models.close())
    await asyncio.sleep(0.01)
    go_on.set()
    await closing
    with pytest.raises(LoadCancelled):
        await loading
    assert "load one" not in theirs


async def test_lm_studio_that_says_nothing_any_more_is_given_up(make: Make) -> None:
    is_asked, is_over = asyncio.Event(), asyncio.Event()

    async def hangs(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        if b"/v1/models" not in head:
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
            is_asked.set()
            await is_over.wait()
        writer.close()

    async with await asyncio.start_server(hangs, "127.0.0.1", 0) as server:
        models = make(base_url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
        models.check_every = 0.02
        asking = asyncio.create_task(ask(models, model="only there"))
        async with asyncio.timeout(5):
            await is_asked.wait()
            with pytest.raises(RuntimeError, match="LM Studio stopped"):
                await asking
            # Everything else could have waited for ever.
            await models.unload_all()
        is_over.set()


# --- Over the wire -----------------------------------------------------------------------------


def test_the_routes_for_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "settings/config.json"))
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    monkeypatch.setattr(service, "Library", lambda folder, engines: Library(
        folder, home=tmp_path / "home", env={}, use_spotlight=False, engines=engines))
    (tmp_path / "engines").mkdir()
    (tmp_path / "engines/llama-server").write_text("")
    (tmp_path / "engines/llama-server").chmod(0o755)
    monkeypatch.setenv("HYPERGRAVITY_ENGINES", str(tmp_path / "engines"))
    make_gguf(lm(tmp_path) / "maker/one/one.gguf", "qwen3")
    make_gguf(tmp_path / "mine/four.gguf", "qwen3")
    config = ServerConfig(
        token="t" * 32, port=18785, lm_studio_url="http://127.0.0.1:9", default_model="one",
        default_workspace=str(tmp_path),
    )
    app = create_app(
        config=config, db=Database(tmp_path / "x.db"), enable_mdns=False, enable_wormhole=False
    )
    key = {"Authorization": "Bearer " + "t" * 32}
    with TestClient(app, client=("127.0.0.1", 1)) as here:
        def models(again: str = "") -> dict[str, Any]:
            answer = here.get("/api/models" + again, headers=key).json()
            while answer["looking"]:
                answer = here.get("/api/models", headers=key).json()
            return answer

        listed = models()
        assert [m["id"] for m in listed["models"]] == ["one"]
        assert listed["engines"]["llama"] == {"there": True, "line": None}
        # Only a Mac can have it, so others are not told of it.
        assert listed["engines"].get("mlx", {"there": sys.platform == "darwin"})["there"] is False
        assert [(p["name"], p["models"]) for p in listed["places"]] == [("LM Studio", 1)]

        added = here.post("/api/models/places", headers=key, json={"path": str(tmp_path / "mine")})
        assert added.status_code == 200
        assert {m["id"] for m in models("?again=1")["models"]} == {"one", "four"}
        gone = here.request("DELETE", "/api/models/places", headers=key, json={"path": str(tmp_path / "mine")})
        assert gone.status_code == 200
        assert [m["id"] for m in models("?again=1")["models"]] == ["one"]
        for path in ("relative", str(tmp_path / "nowhere")):
            assert here.post("/api/models/places", headers=key, json={"path": path}).status_code == 400

        changed = here.patch("/api/models/settings", headers=key, json={"idle_minutes": 30})
        assert changed.json()["idle_minutes"] == 30
        assert changed.json()["folder_for_new"] == str(lm(tmp_path))
        assert here.patch("/api/models/settings", headers=key, json={"idle_minutes": -1}).status_code == 422
        assert changed.json()["default_context_length"] == 0
        for length in (0, 1024, 98304, 262144, 1048576):
            patch = here.patch("/api/models/settings", headers=key, json={"default_context_length": length})
            assert patch.json()["default_context_length"] == length and patch.json()["idle_minutes"] == 30
        for length in (-1, 1, 1023, 1048577):
            assert here.patch("/api/models/settings", headers=key, json={"default_context_length": length}).status_code == 422
        status = here.get("/api/status", headers=key).json()
        assert status["model"] is None and status["lm_studio_online"] is True
    # The key of the Mac counts on the Mac alone. A phone has one of its own.
    with TestClient(app, client=("192.168.1.9", 1)) as stranger:
        assert stranger.get("/api/models/settings", headers=key).status_code == 403
        assert stranger.patch("/api/models/settings", headers=key, json={}).status_code == 403


# --- A tool call while it is written -----------------------------------------------------------


def test_the_routes_for_getting_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    library = Library(tmp_path / "settings", home=tmp_path / "home", env={}, use_spotlight=False)
    make_gguf(lm(tmp_path) / "maker/one/one.gguf", "qwen3")
    models = LocalModels(library, Installed(llama=tmp_path), base_url="http://127.0.0.1:9")
    config = ServerConfig(
        token="t" * 32, port=18785, lm_studio_url="http://127.0.0.1:9", default_model="one",
        default_workspace=str(tmp_path), server_id="s",
    )
    app = create_app(
        config=config, db=Database(tmp_path / "s.db"), lmstudio=models, enable_mdns=False,
        enable_wormhole=False,
    )
    went: list[Path] = []
    monkeypatch.setattr(getting, "move_to_trash", lambda path: went.append(path) or True)
    with TestClient(app, headers={"Authorization": f"Bearer {'t' * 32}"}) as client:
        suggested = client.get("/api/models/suggested").json()["models"]
        assert suggested == client.get("/api/models/search").json()["models"] and suggested
        for problem, status in (
            (NoRoom("full"), 507), (HubError("away", is_offline=True), 503), (HubError("no"), 409),
        ):
            async def refuse(repo: str, name: str | None = None, problem: Exception = problem) -> None:
                raise problem

            monkeypatch.setattr(models.getting, "get", refuse)
            answer = client.post("/api/models/downloads", json={"repo": "maker/one"})
            assert (answer.status_code, answer.json()["detail"]) == (status, str(problem))
        for repo in ("one", "../one", "a/b/c", "a/", ""):
            assert client.post("/api/models/downloads", json={"repo": repo}).status_code == 422
        assert client.get("/api/models/downloads").json() == {"downloads": []}
        assert client.post("/api/models/downloads/x", json={"do": "pause"}).status_code == 404
        # The Trash: a question first, then it goes.
        client.get("/api/models")
        asked = client.post("/api/models/trash", json={"model_id": "one"})
        assert asked.status_code == 409 and asked.json()["apps"] == ["LM Studio"]
        assert asked.json()["question"] == asked.json()["detail"] and not went
        assert client.post("/api/models/trash", json={"model_id": "one", "confirmed": True}).is_success
        assert went == [lm(tmp_path) / "maker/one"]
        assert client.post("/api/models/trash", json={"model_id": "gone"}).status_code == 404


@pytest.mark.parametrize("size", [1, 3, 7, 1000])
def test_a_draft_is_read_in_pieces_of_any_size(size: int) -> None:
    path, old, new = "src/ä b.py", 'say("hi")\n\\', "say(\"\U0001f600 \x7f\")\t# \u2028"
    whole = json.dumps({"path": path, "old_text": old, "more": 5, "new_text": new})
    follower, told = DraftFollower(), []
    for end in range(size, len(whole) + size, size):
        told += follower.feed("edit_file", whole[:end])
    told += follower.rest()
    assert "".join(e["text"] for e in told if e["field"] == "old_text") == old
    assert "".join(e["text"] for e in told if e["field"] == "new_text") == new
    assert told[-1]["path"] == path and {e["call"] for e in told} == {0}
    # A half of a letter that has no other half can't be sent. It must not end the run.
    assert follower.feed("write_file", '{"content": "\\ud83d"')[0]["text"].encode()
    # The next call in the same answer begins at its own beginning.
    told = follower.feed("run_command", '{"command": "ls') + follower.rest()
    assert [(e["call"], e["text"]) for e in told] == [(2, "ls")]


def test_a_draft_waits_a_little_so_that_there_are_not_too_many() -> None:
    follower, letters = DraftFollower(), "x" * 5000
    told = [e for n in range(1, 5000) for e in follower.feed("write_file", '{"content": "' + letters[:n])]
    assert len(told) < 100
    assert sum(len(e["text"]) for e in told + follower.rest()) == 4999


async def test_cancelling_an_unload_still_reaps_the_engine(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    models = make()
    await ask(models, conversation="a")
    assert models._loaded
    engine = models._loaded.engine
    assert engine.child
    saving, stopping = asyncio.Event(), asyncio.Event()
    stop = engine.stop

    async def save(who: str) -> Path | None:
        saving.set()
        await asyncio.Future()

    async def slow_stop() -> None:
        stopping.set()
        await asyncio.sleep(0.01)
        await stop()

    monkeypatch.setattr(service, "WORTH_SECONDS", 0)
    monkeypatch.setattr(engine, "save", save)
    monkeypatch.setattr(engine, "stop", slow_stop)
    task = asyncio.create_task(models.unload_all())
    try:
        async with asyncio.timeout(2):
            await saving.wait()
            task.cancel()
            await stopping.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert engine.child.exit_code is not None and not engine.child.own.exists()
        assert not models._pending_model_change
        await models.load_model("two")
    finally:
        await stop()


@pytest.mark.parametrize("early", [True, False])
async def test_cancel_before_the_pid_or_at_the_last_progress(
    make: Make, monkeypatch: pytest.MonkeyPatch, early: bool
) -> None:
    models = make()
    spawn = asyncio.create_subprocess_exec

    def cancel() -> None:
        assert models.cancel_load()
        models.cancel_load()

    async def before_pid(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        if early:
            cancel()
        return await spawn(*args, **kwargs)

    def progress(share: float, _: str) -> None:
        if not early and share == 1:
            cancel()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", before_pid)
    with pytest.raises(LoadCancelled):
        await asyncio.wait_for(models.load_model_streaming("one", 0, progress), 3)
    assert models._loaded is models._starting is models.loading is None
    assert not models.cancel_load()


async def test_a_shorter_default_length_does_not_reload_forever(make: Make) -> None:
    models = make()
    await models.look()
    entry = models.library.get("one")
    assert entry
    entry.found.shape = {"per_token": 1_000_000}
    async with asyncio.timeout(2):
        events = await ask(models, context_length=service.DEFAULT_CONTEXT)
    assert events[-1].kind == "done"
    assert 8192 <= models.context_in_use(0) < service.DEFAULT_CONTEXT


@pytest.mark.parametrize("by_length", [False, True])
async def test_kept_state_belongs_to_the_loaded_file(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by_length: bool
) -> None:
    """A few models read differently when the conversation can be longer."""
    models = make()
    await models.look()
    for entry in models.library.entries():
        entry.found.shape["by_length"] = by_length
    monkeypatch.setattr(service, "WORTH_SECONDS", 0)
    await ask(models, conversation="a", context_length=8192)
    assert models._loaded
    engine = models._loaded.engine
    identity = engine.identity
    await ask(models, conversation="a", context_length=16384)
    steps = [step["what"] for step in asked(tmp_path)]
    assert steps == (["chat", "save", "chat"] if by_length else ["chat", "save", "restore", "chat"])
    assert models._loaded and (models._loaded.engine.identity != identity) is by_length
    loaded = models._loaded.engine
    before = loaded.identity
    Path(loaded.found.files[0]).unlink()
    assert loaded.identity == before


async def test_start_removes_a_fresh_partial_slot(make: Make) -> None:
    models = make()
    half = models.kept.folder / "model" / "a.half"
    half.parent.mkdir(parents=True)
    half.write_bytes(b"unfinished")
    await models.start()
    await models.look()
    assert not half.exists()


async def test_close_interrupts_a_load_and_its_waiters(make: Make) -> None:
    models = make(one={"each_step": 0.3})
    loading = asyncio.create_task(models.load_model("one"))
    waiting = asyncio.create_task(models.load_model("two"))
    try:
        async with asyncio.timeout(3):
            while models._starting is None:
                await asyncio.sleep(0.001)
            await models.close()
            results = await asyncio.gather(loading, waiting, return_exceptions=True)
        assert all(isinstance(result, LoadCancelled) for result in results)
        assert models._loaded is models._starting is models.loading is None
    finally:
        for task in (loading, waiting):
            task.cancel()
        await asyncio.gather(loading, waiting, return_exceptions=True)


async def test_close_releases_a_paused_answer_and_the_queue(make: Make) -> None:
    models = make()
    await models.load_model("one")
    events = models.stream_chat_completion(
        model_id="one", messages=[{"role": "user", "content": "forever"}], conversation="a"
    )
    await anext(events)
    other = asyncio.create_task(ask(models, conversation="b"))
    try:
        await asyncio.sleep(0.01)
        await asyncio.wait_for(models.close(), 2)
        assert not models._turns.is_taken and not models._turns.others_wait
        assert models._active_inferences == 0
        assert await anext(events, None) is None
        assert not await models.about_loaded()
    finally:
        other.cancel()
        await asyncio.gather(other, return_exceptions=True)
        await events.aclose()  # type: ignore[attr-defined]


async def test_forget_while_writing_removes_the_turn_and_the_slot(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    monkeypatch.setattr(service, "WORTH_SECONDS", 0)
    await ask(models, conversation="gone")
    events = models.stream_chat_completion(
        model_id="one", messages=[{"role": "user", "content": "forever"}], conversation="gone"
    )
    try:
        while (await anext(events)).kind != "content_delta":
            pass
        await models.forget("gone")
        await asyncio.wait_for(asyncio.gather(*models._later), 3)
        assert models._loaded and not models._loaded.engine.holds("gone")
        assert not models._turns.is_taken and "gone" not in models._loaded.read
        assert asked(tmp_path)[-1]["what"] == "erase"
    finally:
        await events.aclose()  # type: ignore[attr-defined]
    await models.unload_all()
    assert models.kept.size() == 0


async def test_forget_cannot_be_undone_by_an_unload(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    monkeypatch.setattr(service, "WORTH_SECONDS", 0)
    await ask(models, conversation="gone")
    assert models._loaded
    save, started, go = models._loaded.engine.save, asyncio.Event(), asyncio.Event()

    async def delayed(who: str) -> Path | None:
        started.set()
        await go.wait()
        return await save(who)

    monkeypatch.setattr(models._loaded.engine, "save", delayed)
    async with asyncio.timeout(5):
        unloading = asyncio.create_task(models.unload_all())
        await started.wait()
        await models.forget("gone")
        go.set()
        await unloading
        assert models.kept.size() == 0, "its note keeps the file from coming back"
        await asyncio.gather(*models._later)
    assert models.kept.size() == 0


async def test_making_room_spares_a_model_that_just_started(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    there = [{"identifier": "big", "status": "idle"}]

    async def held(url: str, wait: float) -> dict[str, float]:
        return {"model_memory_gb": 17.0}

    async def lms(args: list[str], timeout: float) -> tuple[int, str, str]:
        if args[0] == "unload":
            assert args == ["unload", "big"], "only the one that nobody uses"
            there.pop(0)
        return 0, json.dumps(there), ""

    def progress(share: float, detail: str) -> None:
        if detail == words.MAKING_ROOM:
            there.append({"identifier": "new", "status": "generating"})

    monkeypatch.setattr(service, "find_lms_binary", lambda: "/usr/bin/true")
    monkeypatch.setattr(models._lm_studio_memory, "read", held)
    monkeypatch.setattr(models, "_run_lms", lms)
    monkeypatch.setattr(fit, "room_now", lambda given_back: fit.Room(24 * GIB, 0))
    with pytest.raises(EngineError, match=words.OTHER_APP_BUSY):
        await models.load_model_streaming("one", 0, progress)
    assert there[-1]["identifier"] == "new" and models.loading is None


@pytest.mark.parametrize("answer", ["[]", "no list", '[{"identifier": "big"}]', None])
async def test_it_says_when_lm_studio_keeps_the_memory(
    make: Make, monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> None:
    """It lists no model, or not what the model does, or can't be asked."""
    models, asked = make(), []

    async def held(url: str, wait: float) -> dict[str, float]:
        return {"model_memory_gb": 17.0}

    async def lms(args: list[str], timeout: float) -> tuple[int, str, str]:
        asked.append(args[0])
        if answer is None:
            raise TimeoutError
        return 0, answer, ""

    monkeypatch.setattr(service, "find_lms_binary", lambda: "/usr/bin/true")
    monkeypatch.setattr(service, "GIVING_BACK", 0.1)
    monkeypatch.setattr(models._lm_studio_memory, "read", held)
    monkeypatch.setattr(models, "_run_lms", lms)
    monkeypatch.setattr(fit, "room_now", lambda given_back: fit.Room(24 * GIB, 0))
    with pytest.raises(EngineError, match=r"LM Studio is using 18\.3 GB of memory that One needs"):
        await models.load_model_streaming("one", 0)
    assert "unload" not in asked and models.loading is None and models._loaded is None


async def test_a_session_can_be_deleted_while_a_model_is_loading(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    monkeypatch.setattr(service, "WORTH_SECONDS", 0)
    await ask(models, conversation="gone")
    await models.unload_all()
    assert models.kept.size() > 0
    go, start = asyncio.Event(), llama.LlamaEngine.start

    async def slow(self: llama.LlamaEngine, progress: Any) -> None:
        await go.wait()
        await start(self, progress)

    monkeypatch.setattr(llama.LlamaEngine, "start", slow)
    async with asyncio.timeout(5):
        loading = asyncio.create_task(models.load_model_streaming("one", 0))
        while models._starting is None:
            await asyncio.sleep(0.01)
        began = time.monotonic()
        await models.forget("gone")
        assert time.monotonic() - began < 0.5 and models.kept.size() == 0 and not loading.done()
        # The note stays until no engine can bring it back.
        assert len(list(models.kept.folder.glob("*.gone"))) == 1
        go.set()
        await loading
        await asyncio.gather(*models._later)
    assert not list(models.kept.folder.glob("*.gone"))


async def test_lowering_the_disk_limit_also_removes_old_slots(make: Make) -> None:
    models = make()
    await ask(models, "x" * 12000, conversation="long")
    await models.unload_all()
    assert models.kept.size() > 0
    await models.change_settings({"keep_read_gb": 0})
    assert models.kept.size() == 0


async def test_memory_is_not_counted_again_after_an_unload(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = make()
    await models.load_model("one")
    assert models._loaded
    engine, loop = models._loaded.engine, asyncio.get_running_loop()
    measuring, resume = asyncio.Event(), threading.Event()

    def room(given_back: int) -> fit.Room:
        loop.call_soon_threadsafe(measuring.set)
        assert resume.wait(5)
        assert not given_back or engine.alive
        return fit.Room(24 * GIB, 20 * GIB)

    monkeypatch.setattr(fit, "room_now", room)
    monkeypatch.setattr(engine, "memory_bytes", lambda: GIB)
    reading = asyncio.create_task(models.list_models())
    async with asyncio.timeout(6):
        await measuring.wait()
        unloading = asyncio.create_task(models.unload_all())
        await asyncio.wait({unloading}, timeout=0.25)
        resume.set()
        await asyncio.gather(reading, unloading)
    assert not engine.alive


@pytest.mark.parametrize("how", ["crash", "hang"])
async def test_a_failed_preparation_releases_the_dead_engine(
    make: Make, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    models = make(one={"faults": {"ahead": how}})
    monkeypatch.setattr(fit, "is_plugged_in", lambda: True)
    await ask(models, conversation="a")
    assert models._loaded and models._loaded.engine.child
    child = models._loaded.engine.child
    monkeypatch.setattr(llama, "SILENCE", 0.25)
    models.prepare(
        model_id="one", messages=[{"role": "user", "content": "."}],
        conversation="a", tools=None, effort="",
    )
    assert models._reading_ahead
    await asyncio.wait_for(models._reading_ahead, 4)
    assert models.went and models.went["line"] in (words.ENGINE_STOPPED, words.ENGINE_SILENT)
    assert models._loaded is None and not child.own.exists()


async def test_a_busy_mac_loads_an_agent_with_room_for_the_next_request(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    models = make()
    await models.load_model("one", 8192)
    entry = models.library.get("two")
    assert entry and entry.found.uses_tools
    entry.found.size = 20 * 10**9
    entry.found.shape = {"per_token": 65536}
    room = fit.Room(27 * GIB, int(6.5 * GIB), 14 * GIB)
    monkeypatch.setattr(fit, "room_now", lambda given_back: room)
    monkeypatch.setattr(fit, "is_memory_critical", lambda: False)
    row = next(m for m in await models.list_models() if m.id == "two")
    assert row.context_auto == fit.USEFUL and row.fit == "tight"
    assert row.memory_bytes == fit.needed(entry.found, fit.USEFUL)
    # More than the estimate of what other apps can give, and it is tried all the same.
    assert not fit.can_make_room(entry.found, fit.USEFUL, room)
    pressed = True
    monkeypatch.setattr(fit, "is_memory_critical", lambda: pressed)
    with pytest.raises(EngineError, match="32K.*Close other apps"):
        await models.load_model("two", 0)
    assert await models.is_model_loaded("one", 8192)
    pressed = False
    await ask(models, model="two", context_length=0)
    loaded = models._loaded
    assert loaded and loaded.engine.context_length == fit.USEFUL
    await ask(models, model="two", context_length=0)
    assert models._loaded is loaded


async def test_critical_pressure_blocks_a_new_load_even_with_an_optimistic_count(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    models = make()
    monkeypatch.setattr(fit, "is_memory_critical", lambda: True)
    with pytest.raises(EngineError, match="Close other apps"):
        await models.load_model("one", 0)
    assert models._loaded is models._starting is None
