"""The helper asks the hands: questions side by side, a start after they ended, and what is said when no answer comes."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from support.fake_hands import PAGES, TEST_APP, Stage
from support.programs import script_program

from hypergravity_server.computer import hands as hands_module
from hypergravity_server.computer import words
from hypergravity_server.computer.hands import Hands, HandsGone, HandsProblem, find_hands

WORDS = {"badge": "Works here", "stop": "Stop"}


@pytest.fixture
def stage(tmp_path: Path) -> Stage:
    return Stage(tmp_path / "hands")


@pytest.fixture
async def hands(stage: Stage) -> AsyncIterator[Hands]:
    made = Hands(stage.program)
    yield made
    await made.close()


async def until(true: Callable[[], Any], what: str = "it") -> Any:
    for _ in range(500):
        if found := true():
            return found
        await asyncio.sleep(0.01)
    raise AssertionError(f"Waited in vain for {what}")


async def look(hands: Hands, app: str = TEST_APP, session: str = "a", **more: Any) -> dict[str, Any]:
    return await hands.ask("look", session=session, app=app, **more)


async def ready(hands: Hands, app: str = TEST_APP, session: str = "a") -> None:
    await hands.allow(session, app)
    await hands.watch(session, WORDS)


async def test_nothing_runs_before_the_first_question(hands: Hands, stage: Stage) -> None:
    assert hands.is_there and not hands.is_running and hands.generation == 0
    apps = (await hands.ask("apps"))["apps"]
    assert [app["name"] for app in apps] == ["Hands Test", "Mail", "Pages Test"]
    assert hands.is_running and hands.generation == 1
    assert [question["do"] for question in stage.asked()] == ["start", "apps"]


async def test_what_has_no_value_is_left_out(hands: Hands, stage: Stage) -> None:
    await hands.ask("apps", search=None)
    assert "search" not in stage.asked("apps")[0]


async def test_a_refusal_keeps_its_word_and_its_text(hands: Hands) -> None:
    with pytest.raises(HandsProblem) as problem:
        await look(hands)
    assert (problem.value.why, str(problem.value)) == ("not_allowed", "Nobody allowed this app yet.")
    # It was refused, so nothing was done, and nobody has to wonder.
    assert not problem.value.is_unsure


async def test_questions_are_answered_side_by_side(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    await hands.allow("a", PAGES)
    stage.play("press", slow=0.5)
    slow = asyncio.create_task(hands.ask("press", session="a", app=TEST_APP, thing=24))
    await until(lambda: stage.asked("press"))
    assert (await look(hands, PAGES))["app"]["name"] == "Pages Test"
    assert not slow.done()
    assert (await slow)["changed"] is False


async def test_an_app_is_allowed_once_and_forbidden_at_once(hands: Hands, stage: Stage) -> None:
    for _ in range(3):
        await hands.allow("a", TEST_APP)
    assert len(stage.asked("allow")) == 1
    await hands.allow("a", PAGES)
    await hands.forbid("a", TEST_APP.upper())
    with pytest.raises(HandsProblem, match="Nobody allowed"):
        await look(hands)
    assert await look(hands, PAGES)
    await hands.forbid("a")
    with pytest.raises(HandsProblem, match="Nobody allowed"):
        await look(hands, PAGES)
    # What was forbidden can be allowed again.
    await hands.allow("a", TEST_APP)
    assert await look(hands)


async def test_no_step_without_the_mark(hands: Hands, stage: Stage) -> None:
    await hands.allow("a", TEST_APP)
    with pytest.raises(HandsProblem, match="Say watch first"):
        await hands.ask("press", session="a", app=TEST_APP, thing=11)
    for _ in range(2):
        await hands.watch("a", WORDS)
    assert (await hands.ask("press", session="a", app=TEST_APP, thing=11))["changed"]
    await hands.unwatch("a")
    await hands.unwatch("a")
    with pytest.raises(HandsProblem, match="Say watch first"):
        await hands.ask("press", session="a", app=TEST_APP, thing=11)
    assert [question["on"] for question in stage.asked("watch")] == [True, False]


async def test_cancelling_the_first_look_still_returns_the_pointer_to_rest(
    hands: Hands, stage: Stage, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await hands.watch("a", WORDS, live=True, idle=True)
    changed = asyncio.Event()
    ask = hands.ask

    async def delayed_reply(what: str, **given: Any) -> dict[str, Any]:
        answer = await ask(what, **given)
        if what == "watch" and given.get("idle") is False:
            changed.set()
            await asyncio.Event().wait()
        return answer

    monkeypatch.setattr(hands, "ask", delayed_reply)
    pending = asyncio.create_task(hands.watch("a", WORDS, live=True))
    await asyncio.wait_for(changed.wait(), 3)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await hands.watch("a", WORDS, live=True, idle=True)
    assert [q["idle"] for q in stage.asked("watch")] == [True, False, True]
    stage.play(end=True)
    await until(lambda: not hands.is_running)
    await hands.ask("apps")
    restored = stage.asked("watch")[-1]
    assert restored["id"] == 0 and restored["idle"] and restored["live"] and not restored.get("front")


async def test_new_hands_hear_first_what_the_old_ones_knew(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    await hands.allow("b", PAGES)
    await hands.allow("c", PAGES)
    await hands.forbid("c")
    stage.play(end=True)
    await until(lambda: not hands.is_running, "the end")
    assert (await look(hands))["window"] == 301
    asked = stage.asked()
    new = asked[len(asked) - asked[::-1].index({"do": "start"}) :]
    assert [(question["do"], question.get("session")) for question in new] == [
        ("allow", "a"), ("allow", "b"), ("watch", "a"), ("look", "a"),
    ]  # fmt: skip
    assert hands.generation == 2


async def test_forbidden_while_nothing_runs_is_forbidden_for_the_next_ones(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    await hands.rest()
    await hands.forbid("a")
    await hands.unwatch("a")
    assert not hands.is_running
    with pytest.raises(HandsProblem, match="Nobody allowed"):
        await look(hands)
    assert not [question for question in stage.asked("watch") if question["id"] == 0]


async def test_a_step_without_an_answer_may_be_done(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    stage.play("press", end="after")
    with pytest.raises(HandsGone) as problem:
        await hands.ask("press", session="a", app=TEST_APP, thing=19)
    assert problem.value.why == "no_hands" and problem.value.is_unsure
    assert str(problem.value) == words.HANDS_ENDED
    # It was sent, and nothing ever sends it again.
    assert len(stage.did("sent")) == 1
    await look(hands)
    assert len(stage.did("sent")) == 1 and len(stage.asked("press")) == 1


async def test_numbers_of_an_old_start_are_not_used(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    first = hands.generation
    assert await look(hands, of=first)
    stage.play(end=True)
    await until(lambda: not hands.is_running, "the end")
    with pytest.raises(HandsProblem) as problem:
        await hands.ask("press", session="a", app=TEST_APP, thing=19, of=first)
    assert problem.value.why == "gone" and not problem.value.is_unsure
    assert not stage.asked("press")


async def test_nobody_waits_for_ever(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    stage.play("press", silent=True)
    with pytest.raises(HandsProblem) as problem:
        await hands.ask("press", session="a", app=TEST_APP, thing=11, limit=0.2)
    assert (problem.value.why, str(problem.value)) == ("busy", words.TOOK_TOO_LONG)
    assert problem.value.is_unsure
    cancel = await until(lambda: stage.asked("cancel"))
    assert cancel[0]["id"] == stage.asked("press")[0]["id"]


async def test_whoever_stops_waiting_ends_the_step(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    stage.play("press", slow=20)
    waiting = asyncio.create_task(hands.ask("press", session="a", app=TEST_APP, thing=19))
    await until(lambda: stage.asked("press"))
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    await until(lambda: stage.asked("cancel"))
    # The app is free again at once, and nothing was sent.
    await asyncio.wait_for(look(hands), 2)
    assert not stage.did("sent")


async def test_what_they_say_by_themselves_is_heard(hands: Hands, stage: Stage) -> None:
    heard: list[dict[str, Any]] = []
    hands.on_event = heard.append
    await ready(hands)
    stage.play(stop=["a"])
    await until(lambda: heard)
    assert heard == [{"event": "stopped", "by": "person", "sessions": ["a"]}]
    with pytest.raises(HandsProblem, match="stopped"):
        await look(hands)


async def test_noise_between_the_lines_does_no_harm(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    for noise in ("no json", '{"error": "This line is no question."}', '{"id": 999, "ok": {}}', "[1, 2]"):
        stage.play(say=noise)
    await until(lambda: stage.is_played)
    assert await look(hands)
    assert hands.generation == 1


async def test_they_rest_and_come_back(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    await hands.rest()
    assert not hands.is_running
    assert await hands.started() == 2
    assert await look(hands)
    # To rest is not to break down, however often.
    for _ in range(3):
        await hands.rest()
        await hands.started()
    assert hands.generation == 5


async def test_those_that_keep_ending_are_left_alone(hands: Hands, stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    await hands.allow("a", TEST_APP)
    for _ in range(3):
        stage.play("look", end="before")
        with pytest.raises(HandsGone, match="stopped by itself"):
            await look(hands)
    with pytest.raises(HandsGone) as problem:
        await look(hands)
    assert str(problem.value) == words.HANDS_KEEP_ENDING and not problem.value.is_unsure
    assert len(stage.asked("start")) == 3
    monkeypatch.setattr(hands_module, "_PAUSE_SECONDS", 0.0)
    assert await look(hands)


async def test_a_program_that_cannot_start(tmp_path: Path) -> None:
    broken = tmp_path / "hypergravity-hands"
    broken.write_text("#!/nowhere\n")
    broken.chmod(0o755)
    hands = Hands(broken)
    with pytest.raises(HandsGone) as problem:
        await hands.ask("apps")
    assert not problem.value.is_unsure
    await hands.close()


async def test_without_hands_and_after_the_end(stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_HANDS", "")
    assert find_hands() is None
    nobody = Hands()
    assert not nobody.is_there
    with pytest.raises(HandsGone, match="missing"):
        await nobody.ask("apps")
    await nobody.close()
    monkeypatch.setenv("HYPERGRAVITY_HANDS", str(stage.program))
    assert find_hands() == stage.program
    hands = Hands()
    await hands.ask("apps")
    await hands.close()
    with pytest.raises(HandsGone):
        await hands.ask("apps")
    assert not hands.is_running


async def test_they_get_nothing_they_do_not_need(stage: Stage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_SECRET", "secret")
    seen = tmp_path / "seen"
    program = script_program(
        tmp_path / "program",
        f"#!{sys.executable}\nimport os\n"
        f"open({str(seen)!r}, 'w', encoding='utf-8').write('\\n'.join([*(f'{{name}}=' for name in os.environ), os.getcwd()]))\n",
    )
    hands = Hands(program)
    with pytest.raises(HandsGone):
        await hands.ask("apps")
    await hands.close()
    said = seen.read_text().splitlines()
    names = {line.split("=")[0] for line in said if "=" in line}
    assert "SOME_SECRET" not in names and names <= {
        "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "PATH", "PWD", "SHLVL", "_", "OLDPWD", "__CF_USER_TEXT_ENCODING", "LC_CTYPE",
        *hands_module._SURROUNDINGS,
    }  # fmt: skip
    assert Path(said[-1]) == Path(program.anchor) != Path.cwd()


def test_find_hands_uses_only_sibling_bundle_or_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HYPERGRAVITY_HANDS", raising=False)
    fake_file = tmp_path / "server" / "hypergravity_server" / "computer" / "hands.py"
    fake_file.parent.mkdir(parents=True)
    fake_file.write_text("")
    monkeypatch.setattr(hands_module, "__file__", str(fake_file))
    monkeypatch.setattr(hands_module.sys, "executable", str(tmp_path / "python"))

    for place in ("release", "debug"):
        bare = tmp_path / "hands" / ".build" / place / hands_module.NAME
        bare.parent.mkdir(parents=True)
        bare.write_text("#!/bin/sh\n")
    assert find_hands() is None

    # An unbundled Python process must not pick up a separate built app bundle, which Own.allows rejects.
    bundled = (
        tmp_path / "mac" / "build" / "Hypergravity.app" / "Contents" / "Helpers"
        / hands_module.APP / "Contents" / "MacOS" / hands_module.NAME
    )
    bundled.parent.mkdir(parents=True)
    bundled.write_text("#!/bin/sh\n")
    assert find_hands() is None

    inside_exe = tmp_path / "App.app" / "Contents" / "Resources" / "helper" / "bin" / "python"
    inside_exe.parent.mkdir(parents=True)
    inside_exe.write_text("")
    packed = tmp_path / "App.app" / "Contents" / "Helpers" / hands_module.APP / "Contents" / "MacOS" / hands_module.NAME
    packed.parent.mkdir(parents=True)
    packed.write_text("#!/bin/sh\n")
    monkeypatch.setattr(hands_module.sys, "executable", str(inside_exe))
    assert find_hands() == packed


async def test_rest_if_idle_keeps_busy_hands_and_rest_does_not_hang(hands: Hands, stage: Stage) -> None:
    await ready(hands)
    assert not hands.is_busy
    stage.play("press", slow=0.4)
    in_flight = asyncio.create_task(hands.ask("press", session="a", app=TEST_APP, thing=24))
    await until(lambda: stage.asked("press"))
    assert hands.is_busy
    assert await hands.rest_if_idle() is False
    assert hands.is_running
    assert (await in_flight)["changed"] is False
    assert not hands.is_busy
    assert await hands.rest_if_idle() is True
    assert not hands.is_running

    # Starting again concurrently with rest() must never hang waiting on the new reader.
    await hands.started()
    old_reader = hands._reader
    assert old_reader is not None
    await asyncio.wait_for(hands.rest(), timeout=3)
    assert old_reader.done()
    assert await hands.started() == 3
