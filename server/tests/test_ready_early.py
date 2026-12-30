"""A model on this Mac gets ready while somebody still types."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.localmodels import fit, service
from test_local_service import SYSTEM, Desk, Make, ask, asked, kinds, make  # noqa: F401

pytestmark = pytest.mark.asyncio


def coming(conversation: str = "", text: str = ".") -> service.Coming:
    async def write() -> tuple[str, list[dict[str, Any]], None, str]:
        return conversation, [SYSTEM, {"role": "user", "content": text}], None, ""

    return write


async def settled(models: service.LocalModels) -> None:
    async with asyncio.timeout(8):
        while models._early is not None and not models._early.done():
            await asyncio.sleep(0.01)
        if models._reading_ahead is not None:
            await models._reading_ahead


async def test_it_comes_and_reads_what_every_session_begins_with(make: Make, tmp_path: Path) -> None:
    models = make()
    assert await models.get_ready("one", 0, coming()) == "loading"
    assert await models.get_ready("one", 0, coming()) == "loading"
    await settled(models)
    assert [a["what"] for a in asked(tmp_path)][:1] == ["ahead"]
    messages = [SYSTEM, {"role": "user", "content": "hello"}]
    events = [e async for e in models.stream_chat_completion(model_id="one", messages=messages, conversation="a")]
    assert "loading" not in kinds(events)
    figures = next(e.figures for e in events if e.kind == "speed")
    assert figures["kept"] > 2000 > figures["read"]


async def test_a_message_goes_on_with_a_model_that_is_on_its_way(make: Make, tmp_path: Path) -> None:
    models = make(one={"each_step": 0.2})
    assert await models.get_ready("one", 0, coming()) == "loading"
    events = await ask(models, conversation="a")
    assert kinds(events)[0] == "loading" and "waiting" not in kinds(events)
    assert events[-1].kind == "done"
    await settled(models)
    assert models._loaded and models._loaded.entry.id == "one"


async def test_a_message_to_another_model_does_not_wait_for_it(make: Make, tmp_path: Path) -> None:
    models = make(one={"each_step": 1.5})
    assert await models.get_ready("one", 0, coming()) == "loading"
    async with asyncio.timeout(3):
        while models._starting is None:
            await asyncio.sleep(0.01)
    async with asyncio.timeout(3):
        assert (await ask(models, model="two", conversation="b"))[-1].kind == "done"
    await settled(models)
    assert models._loaded and models._loaded.entry.id == "two" and models._not_early_until == 0.0


async def test_a_session_that_was_put_away_comes_back(make: Make, tmp_path: Path) -> None:
    models = make()
    await ask(models, "hello", conversation="a")
    assert await models.get_ready("one", 0, coming("a", "hello")) == "reading"
    await settled(models)
    assert asked(tmp_path)[-1]["what"] == "ahead"


async def test_it_takes_nothing_from_others(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    models = make()
    await ask(models, conversation="a")
    assert models._loaded
    # The other one was used just now.
    assert await models.get_ready("two", 0, coming()) == ""
    models._loaded.doing = "writing"
    models._loaded.used_at -= service.ALONE_BEFORE + 1
    assert await models.get_ready("two", 0, coming()) == ""
    assert await models.get_ready("one", 0, coming()) == ""
    models._loaded.doing = None
    monkeypatch.setattr(fit, "is_memory_critical", lambda: True)
    assert await models.get_ready("two", 0, coming()) == ""
    monkeypatch.setattr(fit, "is_memory_critical", lambda: False)
    monkeypatch.setattr(fit, "fits", lambda *_: "tight")
    monkeypatch.setattr(service.LocalModels, "_lm_studio_is_here", True)
    held = [9.0]

    async def holds(_: Any) -> float:
        return held[0]

    monkeypatch.setattr(service.LocalModels, "_held_by_lm_studio", holds)
    assert await models.get_ready("two", 0, coming()) == ""
    held[0] = 0.0
    assert await models.get_ready("two", 0, coming()) == "loading"
    await settled(models)


async def test_what_a_person_took_out_stays_out(make: Make) -> None:
    models = make()
    await ask(models, conversation="a")
    await models.unload_all()
    assert await models.get_ready("one", 0, coming()) == ""
    models._not_early_until = 0.0
    assert await models.get_ready("one", 0, coming()) == "loading"
    await settled(models)
    assert models._loaded
    assert await models.get_ready("nobody", 0, coming()) == ""


async def test_a_model_that_does_not_start_says_so_only_to_the_message(make: Make) -> None:
    models = make(one={"damaged": True})
    state = await models.get_ready("one", 0, coming())
    assert state == "loading"
    await settled(models)
    assert models._loaded is None and models._loads_early == "" and models.loading is None


async def test_a_new_session_begins_with_what_was_read(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "WORTH_SECONDS_FOR_ALL", -1.0)
    monkeypatch.setattr(fit, "is_plugged_in", lambda: False)
    desk = Desk(tmp_path, make())
    await desk.open()
    (tmp_path / "work" / "AGENTS.md").write_text("Write tests first. " * 60)
    real = await desk.db.get_session(desk.session)
    assert real
    draft = real.model_copy(update={"id": "made-up"})
    assert await desk.runner.get_ready(draft, is_new=True) == "loading"
    await settled(desk.models)
    before = [a for a in asked(tmp_path) if a["what"] == "ahead"]
    assert len(before) == 2 and "Write tests first." in json.dumps(before[-1]["messages"])
    assert await desk.say("hello") == "completed"
    # Nothing of the beginning is read a second time.
    assert [a for a in asked(tmp_path) if a["what"] == "ahead"] == before
    assert await desk.runner.get_ready(real.model_copy(update={"agent_id": "claude"})) == ""
    await desk.runner.shutdown()
