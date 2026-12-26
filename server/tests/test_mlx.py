"""The engine for MLX models as the service uses it, with a simple rule in place of the model."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.conversation import as_told, beginnings
from hypergravity_server.lmstudio import StreamEvent
from hypergravity_server.localmodels import mlx, process, words
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.mlx import MlxEngine
from hypergravity_server.models import Instructions

SYSTEM = {"role": "system", "content": "You help. " * 30}
TOOLS = [{"type": "function", "function": {"name": "read_file", "parameters": {
    "type": "object", "properties": {"path": {"type": "string"}},
}}}]


def user(text: str) -> dict[str, Any]:
    return {"role": "user", "content": text}


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    monkeypatch.setattr(mlx, "_PROGRAM", Path(__file__).parent / "support" / "fake_mlx.py")
    folder = tmp_path / "model"
    folder.mkdir()

    @asynccontextmanager
    async def loaded(context: int = 5000, **acts: Any) -> AsyncIterator[MlxEngine]:
        (folder / "rule.json").write_text(json.dumps(acts))
        found = Found(path=str(folder), form="mlx", family="qwen3_5", size=1, name="one")
        # In place of the libraries it gets what stands beside the worker.
        made = MlxEngine(Path(mlx.__file__).parent, found, context, base=tmp_path / "run")
        shares: list[float] = []

        async def progress(share: float) -> None:
            shares.append(share)

        try:
            await made.start(progress)
            assert shares == [0.0, 0.5, 1.0]
            yield made
        finally:
            await made.stop()
            assert made.child and not made.child.own.exists()

    return loaded


async def ask(engine: MlxEngine, *messages: dict[str, Any], name: str = "one") -> list[StreamEvent]:
    return [event async for event in engine.answer([SYSTEM, *messages], TOOLS, 0.0, name)]


def joined(events: list[StreamEvent], kind: str) -> str:
    return "".join(event.text for event in events if event.kind == kind)


async def test_an_answer(engine: Callable[..., Any]) -> None:
    async with engine() as one:
        events = await ask(one, user("Hello"))
        assert joined(events, "reasoning_delta") == "Hm." and joined(events, "content_delta") == "You said: Hello"
        assert events[0].kind == "reading" and events[0].figures["total"] > 100
        speed, done = events[-2:]
        assert speed.figures["kept"] == 0 and speed.figures["read"] > 100 < speed.figures["written"] + 100
        assert done.kind == "done" and done.finish_reason == "stop"
        # The next question only reads what is new.
        events = await ask(one, user("Hello"), {"role": "assistant", "content": "You said: Hello"}, user("Again"))
        assert joined(events, "content_delta") == "You said: Again"
        assert events[-2].figures["kept"] > 100 > events[-2].figures["read"]


async def test_a_call_of_a_tool(engine: Callable[..., Any]) -> None:
    async with engine() as one:
        events = await ask(one, user("Please read it"))
        drafts = [event for event in events if event.kind == "tool_draft"]
        assert {event.tool_name for event in drafts} == {"read_file"}
        # What is written of the arguments can be seen while they come.
        assert '{"path": "src/a' in [event.text for event in drafts]
        call, done = events[-2:]
        assert [json.loads(c.arguments_json) for c in call.tool_calls] == [{"path": 'src/a "b".py'}]
        assert call.tool_calls[0].name == "read_file" and call.tool_calls[0].id and done.finish_reason == "tool_calls"


async def test_stopping_in_the_middle(engine: Callable[..., Any]) -> None:
    async with engine(pause=0.02) as one:
        async with aclosing(one.answer([SYSTEM, user("Hello " * 200)], TOOLS, 0.0, "one")) as events:
            async for event in events:
                if event.kind == "content_delta":
                    break
        async with asyncio.timeout(3):
            assert joined(await ask(one, user("Hi")), "content_delta") == "You said: Hi"
        # Reading ahead is given up as soon as somebody asks something.
        async def read() -> None:
            async with aclosing(one.read_ahead([SYSTEM, user("word\n" * 1500)], TOOLS, "one")) as steps:
                async for step in steps:
                    assert step.kind == "reading"

        ahead = asyncio.create_task(read())
        await asyncio.sleep(0.1)
        ahead.cancel()
        async with asyncio.timeout(3):
            await ask(one, user("Hi"))


async def test_what_does_not_work(engine: Callable[..., Any]) -> None:
    async with engine(context=600) as one:
        with pytest.raises(process.ConversationTooLong) as why:
            await ask(one, user("word " * 600))
        assert why.value.used > 1000 and why.value.length == 600
        with pytest.raises(process.EngineError, match="odd messages"):
            await ask(one, {"role": "odd", "content": "word"})
        one.longest_answer = 5
        assert (await ask(one, user("Hi")))[-1].finish_reason == "length"
        with pytest.raises(process.EngineError) as ended:
            await ask(one, user("end now"))
        assert str(ended.value) == words.ENGINE_STOPPED and not one.alive


async def test_lines_that_are_no_events(engine: Callable[..., Any]) -> None:
    async with engine(babbles='[1, 2]\n"end"\nnothing\n') as one:
        assert joined(await ask(one, user("Hi")), "content_delta") == "You said: Hi"
        # When nobody listens any more, the next order doesn't wait for an answer.
        one._listening.cancel()
        await asyncio.wait([one._listening])
        assert not one.alive
        async with asyncio.timeout(3):
            with pytest.raises(process.EngineError):
                await ask(one, user("Hi"))


async def test_a_second_session_of_a_project(engine: Callable[..., Any]) -> None:
    asks = as_told(Instructions(files=["AGENTS.md"], text="- Test all of it.\n- No tabs.\n" * 20))
    async with engine() as one:
        one._room = 1000
        await ask(one, user(f"{asks}\n\nHello"))
        events = await ask(one, user(f"{asks}\n\nAgain"), name="two")
        assert events[-2].figures["read"] < 20 < 300 < events[-2].figures["kept"]


async def test_a_new_session_without_room_for_others(engine: Callable[..., Any]) -> None:
    """The way the app does it, see `_read_beginnings` in `service.py`: what was read for the
    beginning is left at once, so it goes first. But the answer that comes begins with it."""
    asks = as_told(Instructions(files=["AGENTS.md"], text="- Test all of it.\n- No tabs.\n" * 20))
    asked = [SYSTEM, user(f"{asks}\n\nHello")]
    async with engine() as one:
        one._room = 50
        for n, beginning in enumerate(beginnings(asked)):
            async for _ in one.read_ahead(beginning, TOOLS, f"beginning {n}"):
                pass
            one.let_go(f"beginning {n}")
        events = await ask(one, asked[1])
        assert events[-2].figures["read"] < 20 < 300 < events[-2].figures["kept"]
        assert set(one._held) == {"one"} and not one._left


async def test_a_program_that_says_nothing(engine: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    async with engine(pause=2) as one:
        monkeypatch.setattr(mlx, "SILENCE", 0.3)
        with pytest.raises(process.EngineError) as why:
            await ask(one, user("Hi"))
        assert str(why.value) == words.ENGINE_SILENT and not one.alive


async def test_waiting_behind_another_answer(engine: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """That one says something all the time, so the wait is no silence."""
    async with engine(context=9000, pause=0.02, says="Good") as one:
        monkeypatch.setattr(mlx, "SILENCE", 1.0)
        first = asyncio.create_task(ask(one, user("word " * 2000)))
        await asyncio.sleep(0.05)
        second = await ask(one, user("Hi"), name="two")
        assert first.done() and joined(second, "content_delta") == joined(await first, "content_delta") == "Good"


@pytest.mark.parametrize(("says", "line"), [
    ("no such file", words.damaged("one")), ("[METAL] Insufficient Memory", words.OUT_OF_MEMORY),
])
async def test_a_model_that_does_not_load(engine: Callable[..., Any], says: str, line: str) -> None:
    with pytest.raises(process.EngineError) as why:
        async with engine(breaks=says):
            pass
    assert str(why.value) == line


async def test_several_conversations(engine: Callable[..., Any], tmp_path: Path) -> None:
    async with engine() as one:
        one._room = 1000
        await ask(one, user("Hello"))
        await ask(one, user("Hi"), name="two")
        assert one.holds("one") and one.holds("two") and not one.gives_up_for("three")
        # Each takes 100 in this engine.
        one._room = 150
        assert one.gives_up_for("three") == one.gives_up_for("two") == ["one"]
        file = await one.save("one")
        assert file and file.parent == one.child.own and await one.save("none") is None
        kept = tmp_path / "kept"
        file.rename(kept)
        one.let_go("one")
        assert not one.holds("one") and one.gives_up_for("three") == []
        # It stays until its room is needed.
        assert await one.restore("one", kept) and one.holds("one")
        one.let_go("one")
        await ask(one, user("Good day"), name="three")
        assert one.holds("two") and one.holds("three") and "one" not in one._held
        assert await one.restore("one", kept) and kept.exists() and one.holds("one") and not one.holds("two")
        events = await ask(one, user("Hello"))
        assert events[-2].figures["read"] == 1
        kept.write_text("nothing")
        assert not await one.restore("four", kept) and not await one.restore("four", tmp_path / "none")
